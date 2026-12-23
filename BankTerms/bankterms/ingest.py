"""Запись одной успешной проверки в открытой транзакции."""

from dataclasses import asdict

from .diff import compare
from .models import Card, CheckResult, ValidationError, dumps, public_terms


def add_log(conn, source_id, timestamp, status, complete, count, message):
    return conn.execute(
        """INSERT INTO parsing_logs
           (source_id, observed_at, status, complete, item_count, message)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (source_id, timestamp, status, complete, count, message),
    ).lastrowid


def _check_identity(conn, card, source):
    product = conn.execute(
        "SELECT bank_id, product_type, product_subtype FROM products WHERE product_id = ?",
        (card.product_id,),
    ).fetchone()
    expected = (source["bank_id"], card.product_type, card.product_subtype)
    if product and tuple(product) != expected:
        raise ValidationError(f"{card.product_id}: изменился банк, тип или подтип")
    offer = conn.execute(
        "SELECT product_id, source_id, active FROM offers WHERE offer_id = ?",
        (card.offer_id,),
    ).fetchone()
    if offer and (offer["product_id"], offer["source_id"]) != (
        card.product_id,
        source["source_id"],
    ):
        raise ValidationError(f"{card.offer_id}: изменился продукт или источник")
    return offer


def _replay(conn, log, source, cards, complete):
    # Повтор той же доставки после сбоя сети не создаёт вторую проверку.
    found = conn.execute(
        """SELECT v.* FROM observations a JOIN snapshots v USING (snapshot_id)
           WHERE a.log_id = ?""",
        (log["log_id"],),
    )
    versions = {row["offer_id"]: public_terms(row) for row in found}
    if log["complete"] == complete and versions.keys() == cards.keys():
        for key, card in cards.items():
            _check_identity(conn, card, source)
            if compare(versions[key], public_terms(card.terms)):
                break
        else:
            return CheckResult(log["log_id"], "success", len(cards), replayed=True)
    raise ValidationError("Для этого URL и времени уже есть другая успешная проверка")


def _event(
    conn,
    log_id,
    offer_id,
    event,
    previous,
    current,
    *,
    field=None,
    old_value=None,
    new_value=None,
    priority=3,
):
    conn.execute(
        """INSERT INTO changes (log_id, offer_id, event, previous_snapshot_id,
           snapshot_id, field, old_json, new_json, priority)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            log_id,
            offer_id,
            event,
            previous,
            current,
            field,
            dumps(old_value),
            dumps(new_value),
            priority,
        ),
    )


def _save_card(conn, source, log_id, card: Card, has_baseline, allow_missing):
    offer = _check_identity(conn, card, source)
    if not offer:
        conn.execute(
            """INSERT OR IGNORE INTO products (product_id, bank_id, product_type, product_subtype)
               VALUES (?, ?, ?, ?)""",
            (card.product_id, source["bank_id"], card.product_type, card.product_subtype),
        )
        conn.execute(
            "INSERT INTO offers (offer_id, product_id, source_id) VALUES (?, ?, ?)",
            (card.offer_id, card.product_id, source["source_id"]),
        )
    previous = conn.execute(
        "SELECT * FROM snapshots WHERE offer_id = ? ORDER BY log_id DESC LIMIT 1",
        (card.offer_id,),
    ).fetchone()
    old_id = previous["snapshot_id"] if previous else None
    diff = compare(public_terms(previous), public_terms(card.terms)) if previous else []
    if not allow_missing:
        missing = [d.field for d in diff if d.new_value is None]
        if missing:
            raise ValidationError(f"{card.offer_id}: пропали параметры {', '.join(missing)}")

    current_id = old_id
    if not previous or diff:
        # Имена столбцов задаёт только parse_card, значения передаются параметрами.
        values = dict(card.terms, offer_id=card.offer_id, log_id=log_id, raw_json=card.raw_json)
        columns = ", ".join(values)
        markers = ", ".join("?" for _ in values)
        current_id = conn.execute(
            f"INSERT INTO snapshots ({columns}) VALUES ({markers})", tuple(values.values())
        ).lastrowid
    conn.execute(
        """INSERT INTO observations (log_id, observed_at, offer_id, snapshot_id)
           SELECT log_id, observed_at, ?, ? FROM parsing_logs WHERE log_id = ?""",
        (card.offer_id, current_id, log_id),
    )
    if not offer and has_baseline:
        _event(conn, log_id, card.offer_id, "added", None, current_id)
    elif offer and not offer["active"]:
        conn.execute("UPDATE offers SET active = 1 WHERE offer_id = ?", (card.offer_id,))
        _event(conn, log_id, card.offer_id, "returned", old_id, current_id)
    for change in diff:
        _event(conn, log_id, card.offer_id, "changed", old_id, current_id, **asdict(change))
    return current_id != old_id


def _mark_absent(conn, source_id, log_id):
    absent = conn.execute(
        """SELECT o.offer_id,
                  (SELECT snapshot_id FROM snapshots WHERE offer_id = o.offer_id
                   ORDER BY log_id DESC LIMIT 1) AS previous
           FROM offers o WHERE o.source_id = ? AND o.active = 1
           AND NOT EXISTS (SELECT 1 FROM observations a
                           WHERE a.log_id = ? AND a.offer_id = o.offer_id)""",
        (source_id, log_id),
    ).fetchall()
    for row in absent:
        conn.execute("UPDATE offers SET active = 0 WHERE offer_id = ?", (row["offer_id"],))
        _event(conn, log_id, row["offer_id"], "removed", row["previous"], None)


def save_cards(conn, source, timestamp, items, *, complete, message, allow_missing):
    source_id = source["source_id"]
    cards = {card.offer_id: card for card in items}
    if len(cards) != len(items):
        raise ValidationError("Повтор offer_id в одной проверке. Укажите разные варианты")
    previous = conn.execute(
        """SELECT log_id, complete FROM parsing_logs
           WHERE source_id = ? AND observed_at = ? AND status = 'success'""",
        (source_id, timestamp),
    ).fetchone()
    if previous:
        return _replay(conn, previous, source, cards, complete)
    if conn.execute(
        """SELECT 1 FROM parsing_logs WHERE source_id = ?
           AND status = 'success' AND observed_at > ? LIMIT 1""",
        (source_id, timestamp),
    ).fetchone():
        raise ValidationError("Загружайте историю одного URL в хронологическом порядке")

    has_baseline = conn.execute(
        "SELECT 1 FROM parsing_logs WHERE source_id = ? AND complete = 1 LIMIT 1",
        (source_id,),
    ).fetchone()
    log_id = add_log(conn, source_id, timestamp, "success", complete, len(cards), message)
    versions = sum(
        _save_card(conn, source, log_id, card, has_baseline, allow_missing)
        for card in cards.values()
    )
    if complete:
        _mark_absent(conn, source_id, log_id)
    count = conn.execute("SELECT count(*) FROM changes WHERE log_id = ?", (log_id,)).fetchone()[0]
    return CheckResult(log_id, "success", len(cards), versions, count)
