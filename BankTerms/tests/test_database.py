import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bankterms import Database, ValidationError
from examples.demo import populate, read


class VersionTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.data = read("vtb.json")
        self.source = read("sources.json")[0]
        self.db.add_source(**self.source)

    def save(self, day, **changes):
        return self.db.save_snapshot(
            dict(self.data, observed_at=f"2026-12-{day}T08:00:00Z", **changes)
        )

    def test_exact_vtb_input(self):
        result = self.db.save_snapshot(self.data)
        self.assertEqual((result.observations, result.versions, result.changes), (1, 1, 0))
        v = self.db.conn.execute("SELECT * FROM snapshots").fetchone()
        self.assertEqual((v["annual_rate_min_bp"], v["annual_rate_max_bp"]), (960, 4090))
        self.assertEqual((v["psk_min_bp"], v["psk_max_bp"]), (1990, 5540))
        self.assertEqual(v["amount_min_minor"], 3000000)
        self.assertEqual(json.loads(v["raw_json"]), self.data)
        self.assertEqual(self.db.get_latest_products()[0]["amount_max"], 7000000)
        self.assertEqual(self.db.get_snapshot(v["snapshot_id"])["raw_json"], self.data)

    def test_repeated_observations_and_return_to_old_terms(self):
        self.save(16)
        self.save(19, rate_conditions="  При   подключении услуги «Максимум выгоды» ")
        self.save(23, annual_rate_percent_min=10.6)
        self.save(26)
        history = self.db.get_history("vtb_credit_cash")
        self.assertEqual([x["snapshot_id"] for x in history], [1, 1, 2, 3])
        self.assertEqual(history[1]["version_since"], history[0]["observed_at"])
        self.assertEqual(self.db.get_latest_products(), history[-1:])
        self.assertEqual(len(self.db.get_logs()), 4)
        self.assertEqual(self.db.compare_versions(1, 3), [])
        events = self.db.get_changes()
        self.assertEqual([x["delta"] for x in events], [-1, 1])
        self.assertEqual(events[0]["delta_unit"], "п. п.")
        self.assertEqual(events[0]["priority"], 3)
        self.assertEqual(events[0]["field"], "annual_rate_percent_min")

    def test_filter_by_observation_not_version_creation(self):
        self.save(16)
        self.save(19)
        self.save(23, psk_percent_min=20.1)
        rows = self.db.get_rate_history("vtb_credit_cash", "2026-12-19", "2026-12-23")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["snapshot_id"], 1)
        self.assertEqual(self.db.get_changes(date_to="2026-12-23"), [])
        self.assertEqual(self.db.get_changes(min_priority=3), [])
        self.assertEqual(self.db.get_changes()[0]["delta"], 0.2)
        self.assertEqual(self.db.get_history(bank_id="other"), [])
        self.assertEqual(self.db.get_latest_products(product_id="x' OR 1=1 --"), [])
        with self.assertRaises(ValidationError):
            self.db.get_history(date_from="2027-01-01", date_to="2026-01-01")

    def test_utc_and_replay(self):
        self.save(16)
        result = self.db.save_snapshot(dict(self.data, observed_at="2026-12-16T11:00:00+03:00"))
        self.assertTrue(result.replayed)
        self.assertEqual(result.log_id, 1)
        self.assertEqual(len(self.db.get_logs()), 1)
        self.save(19)
        self.assertTrue(self.save(16).replayed)
        with self.assertRaises(ValidationError):
            self.save(19, amount_max=9000000)
        with self.assertRaises(ValidationError):
            self.save(18)
        self.assertEqual(len(self.db.get_history()), 2)

    def test_invalid_inputs_never_publish(self):
        for bad in [
            {"annual_rate_percent_min": 9.666},
            {"amount_min": -1},
            {"amount_min": 10.001},
            {"amount_min": 8000000},
            {"currency": None},
            {"term_months_min": 2.5},
            {"term_months_min": True},
            {"psk_percent_min": 60},
            {"annual_rate_percent_max": "40,9%"},
            {"annual_rate_percent_min": float("inf")},
            {"rate_condition": "typo"},
            {"product_id": ""},
            {"bank": "Другой банк"},
            {"psk_percent_min": None},
            {"bank_id": "wrong"},
            {"schema_version": "2.0"},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                self.save(16, **bad)
        self.assertEqual(self.db.get_latest_products(), [])
        self.assertTrue(all(log["status"] == "partial" for log in self.db.get_logs()))
        with self.assertRaises(ValidationError):
            self.db.save_snapshot(dict(self.data, observed_at="2026-12-13T10:00:00"))

    def test_money_and_zero(self):
        self.save(16, amount_min=0)
        self.save(19, amount_min=30000.45)
        self.assertEqual(self.db.get_changes()[0]["delta"], 30000.45)
        self.save(23, amount_min=30001, currency="JPY")
        change = next(
            c for c in self.db.get_changes() if c["snapshot_id"] == 3 and c["field"] == "amount_min"
        )
        self.assertIsNone(change["delta"])
        self.assertEqual(self.db.get_latest_products()[0]["amount_min"], 30001)

    def test_removed_field_needs_confirmation(self):
        self.save(16)
        with self.assertRaises(ValidationError):
            self.save(19, rate_conditions=None)
        self.assertEqual(len(self.db.get_history()), 1)
        data = dict(self.data, observed_at="2026-12-19T08:00:00Z", rate_conditions=None)
        self.db.record_check(data["source_url"], data["observed_at"], [data], allow_missing=True)
        self.assertIsNone(self.db.get_changes()[0]["new_value"])

    def test_days_filter(self):
        now = datetime.now(timezone.utc)
        for days, rate in ((20, 10), (15, 11), (1, 12)):
            self.db.save_snapshot(
                dict(
                    self.data,
                    observed_at=(now - timedelta(days=days)).isoformat(),
                    annual_rate_percent_min=rate,
                )
            )
        self.assertEqual(len(self.db.get_changes(days=7)), 1)
        for invalid in ({"days": 0}, {"days": 1, "date_to": "2026-12-10"}, {"min_priority": 4}):
            with self.assertRaises(ValidationError):
                self.db.get_changes(**invalid)

    def test_reopen_and_integrity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "monitoring.db"
            with Database(path) as db:
                populate(db)
            with Database(path) as db:
                self.assertEqual(db.conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(db.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(len(db.get_changes()), 4)
                self.assertEqual(len(db.get_logs()), 6)
                self.assertEqual(len(db.get_history()), 20)
                self.assertEqual(len(db.get_latest_products()), 9)
                self.assertEqual(len(db.get_latest_products(product_type="insurance")), 1)
                self.assertEqual(
                    db.conn.execute("SELECT count(*) FROM v_deposit_rates").fetchone()[0], 4
                )
                self.assertEqual(
                    db.conn.execute("SELECT count(*) FROM snapshots").fetchone()[0], 13
                )
                with self.assertRaises(sqlite3.IntegrityError):
                    db.conn.execute("DELETE FROM banks")

    def test_unrelated_file_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "other.db"
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE other(code TEXT)")
            conn.close()
            with self.assertRaises(ValueError):
                Database(path)
