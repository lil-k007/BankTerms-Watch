"""Точка входа для парсера, API и скриптов."""

import sqlite3
from pathlib import Path

from .ingest import add_log, save_cards
from .models import (
    FIELDS,
    CheckResult,
    ValidationError,
    clean,
    dumps,
    identifier,
    parse_card,
    utc,
    validate_url,
)
from .queries import Queries


class Database(Queries):
    """Одно соединение на поток. Используйте как контекстный менеджер."""

    def __init__(self, path="monitoring.db"):
        self.conn = sqlite3.connect(path, timeout=10)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute("PRAGMA foreign_keys = ON")
            version = self.conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                    raise ValueError("Файл содержит таблицы неизвестной базы")
                schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
                self.conn.executescript(schema)
            elif (
                version != 1
                or not self.conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='metadata' AND type='table'"
                ).fetchone()
            ):
                raise ValueError("Неподдерживаемая схема базы данных")
        except Exception:
            self.close()
            raise

    def close(self):
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def add_source(
        self, bank_id: str, bank: str, source_url: str, *, required_fields=(), enabled: bool = True
    ):
        """Разрешить URL или обновить его правила без смены владельца."""
        identifier(bank_id, "bank_id")
        bank = clean(bank, "bank")
        validate_url(source_url)
        if type(enabled) is not bool:
            raise ValidationError("enabled должен быть логическим значением")
        if not isinstance(required_fields, (list, tuple)):
            raise ValidationError("required_fields должен быть списком")
        for field in required_fields:
            if not isinstance(field, str) or (
                field not in FIELDS and not field.startswith("extra_data.")
            ):
                raise ValidationError(f"Неизвестный параметр правила: {field}")
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            self.conn.execute("INSERT OR IGNORE INTO banks VALUES (?, ?)", (bank_id, bank))
            current = self.conn.execute(
                "SELECT name FROM banks WHERE bank_id = ?", (bank_id,)
            ).fetchone()
            if bank != current["name"]:
                raise ValidationError("Другое название для существующего bank_id")
            result = self.conn.execute(
                """INSERT INTO sources (bank_id, source_url, enabled, required_fields)
                   VALUES (?, ?, ?, ?) ON CONFLICT(source_url) DO UPDATE SET
                   enabled = excluded.enabled, required_fields = excluded.required_fields
                   WHERE sources.bank_id = excluded.bank_id""",
                (bank_id, source_url, enabled, dumps(list(required_fields))),
            )
            if result.rowcount != 1:
                raise ValidationError("Этот URL уже закреплён за другим банком")

    def save_snapshot(self, data: dict) -> CheckResult:
        """Сохранить одну карточку, не делая выводов о других предложениях."""
        if not isinstance(data, dict):
            raise ValidationError("Карточка должна быть объектом JSON")
        return self.record_check(data.get("source_url"), data.get("observed_at"), [data])

    def record_check(
        self,
        source_url: str,
        observed_at,
        items=(),
        *,
        complete=False,
        status="success",
        message="",
        confirm_empty=False,
        allow_missing=False,
    ) -> CheckResult:
        """Атомарно обработать страницу. Ошибки карточек сохраняются как partial."""
        validate_url(source_url)
        timestamp = utc(observed_at)
        if status not in ("success", "partial", "error"):
            raise ValidationError("Неизвестный статус проверки")
        if not all(type(v) is bool for v in (complete, confirm_empty, allow_missing)):
            raise ValidationError("Флаги должны быть логическими значениями")
        if not isinstance(items, (list, tuple)) or not isinstance(message, str):
            raise ValidationError("Ожидаются список items и строка message")
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            source = self.conn.execute(
                """SELECT s.*, b.name FROM sources s JOIN banks b USING (bank_id)
                   WHERE s.source_url = ? AND s.enabled = 1""",
                (source_url,),
            ).fetchone()
            if not source:
                raise ValidationError("URL отсутствует в белом списке или отключён")
            if status != "success":
                log = add_log(
                    self.conn, source["source_id"], timestamp, status, False, len(items), message
                )
                return CheckResult(log, status)
            self.conn.execute("SAVEPOINT batch")
            try:
                if not items and not (complete and confirm_empty):
                    raise ValidationError("Пустая выдача. Проверьте полноту страницы")
                cards = [parse_card(data, source, timestamp) for data in items]
                result = save_cards(
                    self.conn,
                    source,
                    timestamp,
                    cards,
                    complete=complete,
                    message=message,
                    allow_missing=allow_missing,
                )
            except ValidationError as exc:
                self.conn.execute("ROLLBACK TO batch")
                add_log(
                    self.conn,
                    source["source_id"],
                    timestamp,
                    "partial",
                    False,
                    len(items),
                    str(exc),
                )
                failure = exc
            else:
                return result
        # Журнал должен сохраниться до передачи ошибки вызывающей стороне.
        raise failure
