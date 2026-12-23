"""Запуск из корня проекта через python -m examples.demo. Сеть не используется."""

import json
from pathlib import Path

from bankterms import Database
from bankterms.export import export_changes

HERE = Path(__file__).parent


def read(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def populate(db: Database):
    for source in read("sources.json"):
        db.add_source(**source)
    vtb = read("vtb.json")
    db.save_snapshot(vtb)
    db.save_snapshot(dict(vtb, observed_at="2026-12-19T10:00:00Z"))
    db.save_snapshot(dict(vtb, observed_at="2026-12-23T10:00:00Z", annual_rate_percent_min=10.6))

    catalog = read("catalog.json")
    url = catalog["source_url"]
    db.add_source("demo", "Учебный банк", url)
    db.record_check(**catalog, complete=True)
    db.record_check(url, "2026-12-19T12:00:00Z", status="error", message="Тайм-аут")
    cards = {card["product_id"]: card for card in catalog["items"]}
    cards["demo_debit"]["extra_data"]["cashback_percent"] = 5
    cards["demo_cash"]["rate_conditions"] = "При подключении услуги на весь срок"
    catalog["items"].remove(cards["demo_auto"])
    db.record_check(url, "2026-12-23T12:00:00Z", catalog["items"], complete=True)


def main():
    directory = Path("data")
    directory.mkdir(exist_ok=True)
    with Database(directory / "demo.db") as db:
        if not db.get_logs():
            populate(db)
        print("Учебные данные. Пример ВТБ и вымышленные изменения.")
        for row in db.get_rate_history("vtb_credit_cash"):
            print(
                row["observed_at"][:10],
                "версия",
                row["snapshot_id"],
                "ставка от",
                row["annual_rate_percent_min"],
                "%, ПСК от",
                row["psk_percent_min"],
                "%",
            )
        changes = db.get_changes()
        export_changes(changes, directory / "demo.csv")
        print(f"Всего проверок: {len(db.get_logs())}. Изменений: {len(changes)}.")
        print("Файлы: data/demo.db и data/demo.csv")


if __name__ == "__main__":
    main()
