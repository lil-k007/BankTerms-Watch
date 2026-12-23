"""Запросы для API. Периоды полуоткрытые, даты без времени означают полночь UTC."""

import json
import sqlite3
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from .diff import compare, delta
from .models import AMOUNTS, RATES, ValidationError, public_terms, utc


def _filters(
    *, bank_id=None, product_type=None, product_id=None, offer_id=None, date_from=None, date_to=None
):
    clauses, values = [], []
    for key, value in (
        ("bank_id", bank_id),
        ("product_type", product_type),
        ("product_id", product_id),
        ("offer_id", offer_id),
    ):
        if value is not None:
            clauses.append(key + " = ?")
            values.append(value)
    start = utc(date_from, allow_date=True) if date_from is not None else None
    end = utc(date_to, allow_date=True) if date_to is not None else None
    if start and end and start >= end:
        raise ValidationError("Начало периода должно быть раньше конца")
    if start:
        clauses.append("observed_at >= ?")
        values.append(start)
    if end:
        clauses.append("observed_at < ?")
        values.append(end)
    return " AND ".join(clauses) or "1", values


def _card(row):
    result = dict(row)
    result.update(public_terms(row))
    for key in AMOUNTS:
        result.pop(key + "_minor")
    return result


class Queries:
    conn: sqlite3.Connection

    def get_latest_products(
        self, *, bank_id=None, product_type=None, product_id=None, offer_id=None
    ) -> list[dict]:
        """Последнее успешное наблюдение каждого активного варианта."""
        where, values = _filters(
            bank_id=bank_id, product_type=product_type, product_id=product_id, offer_id=offer_id
        )
        rows = self.conn.execute(
            f"SELECT * FROM v_latest_offers WHERE {where} ORDER BY bank_id, product_id, offer_id",
            values,
        )
        return [_card(row) for row in rows]

    def get_history(
        self,
        product_id=None,
        date_from=None,
        date_to=None,
        *,
        offer_id=None,
        bank_id=None,
        product_type=None,
    ) -> list[dict]:
        """По одной записи на наблюдение, включая повторные подтверждения."""
        where, values = _filters(
            product_id=product_id,
            offer_id=offer_id,
            bank_id=bank_id,
            product_type=product_type,
            date_from=date_from,
            date_to=date_to,
        )
        rows = self.conn.execute(
            f"SELECT * FROM v_history WHERE {where} ORDER BY observed_at, offer_id", values
        )
        return [_card(row) for row in rows]

    def get_rate_history(
        self,
        product_id=None,
        date_from=None,
        date_to=None,
        *,
        offer_id=None,
        bank_id=None,
        product_type=None,
    ) -> list[dict]:
        where, values = _filters(
            product_id=product_id,
            offer_id=offer_id,
            bank_id=bank_id,
            product_type=product_type,
            date_from=date_from,
            date_to=date_to,
        )
        rows = self.conn.execute(
            f"""SELECT observed_at, bank_id, product_id, offer_id, snapshot_id,
                       annual_rate_percent_min, annual_rate_percent_max,
                       psk_percent_min, psk_percent_max
                FROM v_history WHERE {where} AND coalesce(annual_rate_percent_min,
                    annual_rate_percent_max, psk_percent_min, psk_percent_max) IS NOT NULL
                ORDER BY observed_at, offer_id""",
            values,
        )
        return [dict(row) for row in rows]

    def get_changes(
        self,
        *,
        days=None,
        date_from=None,
        date_to=None,
        bank_id=None,
        product_type=None,
        product_id=None,
        offer_id=None,
        min_priority=1,
    ) -> list[dict]:
        """Вначале более важные изменения. Числа и строки возвращаются как в JSON."""
        if days is not None:
            if date_from is not None or date_to is not None or type(days) is not int or days <= 0:
                raise ValidationError("Укажите положительное число дней или явные даты")
            date_to = datetime.now(timezone.utc)
            date_from = date_to - timedelta(days=days)
        if min_priority not in (1, 2, 3):
            raise ValidationError("Приоритет от 1 до 3")
        where, values = _filters(
            product_id=product_id,
            offer_id=offer_id,
            bank_id=bank_id,
            product_type=product_type,
            date_from=date_from,
            date_to=date_to,
        )
        rows = self.conn.execute(
            f"""SELECT * FROM v_changes WHERE {where} AND priority >= ?
                ORDER BY priority DESC, observed_at DESC, change_id""",
            [*values, min_priority],
        )
        result = []
        for row in rows:
            change = dict(row)
            old = change["old_value"] = json.loads(change.pop("old_json"))
            new = change["new_value"] = json.loads(change.pop("new_json"))
            change["delta"] = delta(old, new)
            change["delta_unit"] = (
                "п. п."
                if (change["field"] in RATES or (change["field"] or "").endswith("_percent"))
                else None
            )
            if change["field"] in AMOUNTS:
                if change["previous_currency"] != change["currency"]:
                    change["delta"] = None
                change["delta_unit"] = change["currency"]
            result.append(change)
        return result

    def get_sources(self) -> list[dict]:
        """Белый список для планировщика. Только включённые источники."""
        rows = self.conn.execute(
            """SELECT s.source_url, b.bank_id, b.name AS bank, s.required_fields
               FROM sources s JOIN banks b USING (bank_id)
               WHERE s.enabled = 1 ORDER BY b.bank_id, s.source_url"""
        )
        return [dict(row, required_fields=json.loads(row["required_fields"])) for row in rows]

    def get_parsing_status(self) -> list[dict]:
        return [
            dict(row)
            for row in self.conn.execute("SELECT * FROM v_parsing_status ORDER BY source_url")
        ]

    def get_logs(self, source_url=None) -> list[dict]:
        rows = self.conn.execute(
            """SELECT l.*, s.source_url FROM parsing_logs l JOIN sources s USING (source_id)
               WHERE ? IS NULL OR s.source_url = ? ORDER BY observed_at DESC, log_id DESC""",
            (source_url, source_url),
        )
        return [dict(row) for row in rows]

    def get_snapshot(self, snapshot_id: int) -> dict:
        row = self.conn.execute(
            "SELECT * FROM snapshots WHERE snapshot_id = ?", (snapshot_id,)
        ).fetchone()
        if not row:
            raise KeyError(f"Версия {snapshot_id} не найдена")
        return {
            "snapshot_id": snapshot_id,
            "offer_id": row["offer_id"],
            "terms": public_terms(row),
            "raw_json": json.loads(row["raw_json"]),
        }

    def compare_versions(self, before_id: int, after_id: int) -> list[dict]:
        before, after = self.get_snapshot(before_id), self.get_snapshot(after_id)
        if before["offer_id"] != after["offer_id"]:
            raise ValidationError("Выберите версии одного варианта предложения")
        return [asdict(d) for d in compare(before["terms"], after["terms"])]
