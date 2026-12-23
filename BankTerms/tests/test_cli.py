import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bankterms import Database
from bankterms.export import export_changes
from examples.demo import populate


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db_path = Path(directory.name) / "test.db"
        self.report = self.db_path.with_suffix(".csv")

    def cli(self, *args):
        process = subprocess.run(
            [sys.executable, "-m", "bankterms", "--db", self.db_path, *args],
            check=False,
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout)

    def test_from_original_json_to_rate_history(self):
        self.cli("init", "--sources", "examples/sources.json")
        self.assertEqual(self.cli("ingest", "examples/vtb.json")["versions"], 1)
        self.assertTrue(self.cli("ingest", "examples/vtb.json")["replayed"])
        rows = self.cli(
            "rates", "--product-id", "vtb_credit_cash", "--from", "2026-12-01", "--to", "2027-01-01"
        )
        self.assertEqual(rows[0]["annual_rate_percent_min"], 9.6)
        self.assertEqual(self.cli("status")[0]["status"], "success")

    def test_csv_and_compare(self):
        with Database(self.db_path) as db:
            populate(db)
        self.assertEqual(self.cli("compare", "1", "2")[0]["new_value"], 10.6)
        self.assertEqual(self.cli("changes", "--bank-id", "vtb", "--csv", self.report)["rows"], 1)
        with self.report.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file, delimiter=";"))
        self.assertEqual(
            (rows[0]["Банк"], rows[0]["Было"], rows[0]["Стало"]), ("ВТБ", "9,6", "10,6")
        )

    def test_safe_csv_text(self):
        with Database(":memory:") as db:
            populate(db)
            rows = db.get_changes()
        rows[0]["product_name"] = " =1+1"
        export_changes(rows, self.report)
        with self.report.open(encoding="utf-8-sig", newline="") as file:
            self.assertEqual(next(csv.DictReader(file, delimiter=";"))["Продукт"], "' =1+1")
