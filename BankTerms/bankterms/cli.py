"""Команды для запуска без отдельного приложения."""

import argparse
import json
import sqlite3
from dataclasses import asdict
from pathlib import Path

from .database import Database
from .export import export_changes


def _parser():
    parser = argparse.ArgumentParser(prog="bankterms", description="Мониторинг условий продуктов")
    parser.add_argument("--db", default="monitoring.db", help="путь к файлу SQLite")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="создать базу или обновить список источников")
    init.add_argument("--sources", type=Path, help="конфигурация источников JSON")
    load = commands.add_parser("ingest", help="записать карточку или результат проверки URL")
    load.add_argument("file", type=Path)
    load.add_argument("--complete", action="store_true", help="полный список предложений URL")
    load.add_argument("--confirm-empty", action="store_true", help="подтвердить пустой список")
    load.add_argument("--allow-missing", action="store_true", help="подтвердить удаление полей")
    commands.add_parser("status", help="последние проверки источников")
    commands.add_parser("logs", help="журнал всех попыток")
    diff = commands.add_parser("compare", help="сравнить две версии одного предложения")
    diff.add_argument("before", type=int)
    diff.add_argument("after", type=int)
    for name, description in (
        ("latest", "активные варианты"),
        ("history", "все наблюдения"),
        ("rates", "история ставок и ПСК"),
        ("changes", "изменения по приоритету"),
    ):
        query = commands.add_parser(name, help=description)
        for key in ("bank-id", "product-type", "product-id", "offer-id"):
            query.add_argument("--" + key)
        if name != "latest":
            query.add_argument("--from", dest="date_from", help="начало включительно, UTC")
            query.add_argument("--to", dest="date_to", help="конец исключительно, UTC")
        if name == "changes":
            query.add_argument("--days", type=int)
            query.add_argument("--min-priority", type=int, default=1)
            query.add_argument("--csv", type=Path)
    return parser


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _run(db, args):
    if args.command == "init":
        if args.sources:
            for source in _read(args.sources):
                db.add_source(**source)
        return db.get_parsing_status()
    if args.command == "ingest":
        data = _read(args.file)
        if not isinstance(data, dict):
            raise ValueError("Файл должен содержать объект JSON")
        batch = "items" in data
        result = db.record_check(
            data["source_url"],
            data["observed_at"],
            data["items"] if batch else [data],
            status=data.get("status", "success") if batch else "success",
            message=data.get("message", "") if batch else "",
            complete=args.complete,
            allow_missing=args.allow_missing,
            confirm_empty=args.confirm_empty,
        )
        return asdict(result)
    if args.command == "compare":
        return db.compare_versions(args.before, args.after)
    queries = {
        "latest": db.get_latest_products,
        "history": db.get_history,
        "rates": db.get_rate_history,
        "changes": db.get_changes,
        "logs": db.get_logs,
        "status": db.get_parsing_status,
    }
    options = {k: v for k, v in vars(args).items() if k not in ("db", "command", "csv")}
    rows = queries[args.command](**options)
    if args.command == "changes" and args.csv:
        export_changes(rows, args.csv)
        return {"file": str(args.csv), "rows": len(rows)}
    return rows


def main():
    parser = _parser()
    args = parser.parse_args()
    try:
        if args.command != "init" and not Path(args.db).is_file():
            raise ValueError("Сначала создайте базу командой init")
        with Database(args.db) as db:
            result = _run(db, args)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
