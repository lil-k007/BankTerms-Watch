"""CSV для открытия в Excel и LibreOffice."""

import csv
from pathlib import Path

from .models import dumps

COLUMNS = {
    "observed_at": "Дата проверки (UTC)",
    "bank": "Банк",
    "product_type": "Тип",
    "product_name": "Продукт",
    "offer_id": "Код варианта",
    "variant_name": "Вариант",
    "event": "Событие",
    "field": "Параметр",
    "old_value": "Было",
    "new_value": "Стало",
    "delta": "Разница",
    "delta_unit": "Единица разницы",
    "priority": "Приоритет",
    "previous_currency": "Валюта до",
    "currency": "Валюта после",
    "previous_snapshot_id": "Версия до",
    "snapshot_id": "Версия после",
    "source_url": "Источник",
}
EVENTS = {
    "changed": "Изменение",
    "added": "Появление",
    "removed": "Исчезновение",
    "returned": "Возврат",
}


def _cell(value):
    if isinstance(value, (list, dict)):
        return dumps(value)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    if isinstance(value, float):
        return str(value).replace(".", ",")
    return value


def export_changes(rows: list[dict], path: str | Path) -> None:
    path = Path(path)
    if path.suffix.lower() != ".csv":
        raise ValueError("Отчёт должен иметь расширение .csv")
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file, delimiter=";")
        writer.writerow(COLUMNS.values())
        for row in rows:
            translated = dict(row, event=EVENTS[row["event"]])
            writer.writerow(_cell(translated[key]) for key in COLUMNS)
