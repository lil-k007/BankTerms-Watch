import unittest

from bankterms import Database, ValidationError


class PageTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.url = "https://demo.example/products"
        self.db.add_source("demo", "Учебный банк", self.url)
        self.base = {
            "product_id": "demo_debit",
            "product_name": "Карта",
            "product_type": "debit_card",
            "offer_id": "base",
            "extra_data": {"rewards": {"percent": 1}, "fee": 0},
        }
        self.plus = dict(self.base, offer_id="plus", extra_data={"cashback_percent": 5})

    def check(self, day, items, *, complete=True, **kwargs):
        return self.db.record_check(
            self.url, f"2026-12-{day}T00:00:00Z", items, complete=complete, **kwargs
        )

    def test_variants_baseline_then_added_removed_returned(self):
        self.check(10, [self.base])
        self.assertEqual(self.db.get_changes(), [])
        self.check(13, [self.base, self.plus])
        self.check(17, [self.plus])
        self.assertEqual([x["offer_id"] for x in self.db.get_latest_products()], ["plus"])
        result = self.check(20, [self.plus, self.base])
        self.assertEqual(result.versions, 0)
        events = self.db.get_changes()
        self.assertEqual([e["event"] for e in events], ["returned", "removed", "added"])
        self.assertEqual(events[0]["previous_snapshot_id"], events[0]["snapshot_id"])
        self.assertEqual(len(self.db.get_latest_products()), 2)
        with self.assertRaises(ValidationError):
            self.db.compare_versions(1, 2)

    def test_failure_does_not_remove_products(self):
        self.check(10, [self.base, self.plus])
        self.check(13, [self.plus], complete=False)
        self.check(17, [], status="error", message="timeout")
        self.check(20, [self.base], status="partial")
        with self.assertRaises(ValidationError):
            self.check(21, [])
        self.assertEqual(len(self.db.get_latest_products()), 2)
        self.assertEqual(self.db.get_changes(), [])
        status = self.db.get_parsing_status()[0]
        self.assertEqual(status["status"], "partial")
        self.assertTrue(status["last_success_at"].startswith("2026-12-13"))
        self.check(22, [], confirm_empty=True)
        self.assertEqual(len(self.db.get_changes()), 2)
        self.assertEqual(self.db.get_latest_products(), [])

    def test_atomic_batch_when_second_offer_invalid(self):
        self.check(10, [self.base, self.plus])
        changed = dict(self.base, product_name="Карта 2")
        invalid = dict(self.plus, product_id="other")
        with self.assertRaises(ValidationError):
            self.check(14, [changed, invalid])
        self.assertEqual(self.db.get_changes(), [])
        self.assertEqual(len(self.db.get_history()), 2)
        self.assertEqual(self.db.get_logs()[0]["status"], "partial")
        retry = self.check(14, [changed, self.plus])
        self.assertEqual(retry.versions, 1)
        self.assertEqual(self.db.get_changes()[0]["old_value"], "Карта")

    def test_nested_extra_and_no_change_on_reorder(self):
        self.check(10, [self.base])
        row = dict(self.base, extra_data={"fee": 0, "rewards": {"percent": 1.0}})
        self.assertEqual(self.check(14, [row]).versions, 0)
        row["extra_data"]["rewards"]["percent"] = 3
        self.check(17, [row])
        event = self.db.get_changes()[0]
        self.assertEqual(event["field"], "extra_data.rewards.percent")
        self.assertEqual(event["delta"], 2)
        self.assertEqual(event["priority"], 2)

    def test_whitelist_and_source_scope(self):
        other = self.url + "/other"
        with self.assertRaises(ValidationError):
            self.db.record_check(other, "2026-12-10T00:00Z", [self.plus])
        self.check(10, [self.base])
        self.db.add_source("demo", "Учебный банк", other)
        self.db.record_check(other, "2026-12-10T00:00Z", [self.plus], complete=True)
        self.check(13, [], confirm_empty=True)
        self.assertEqual(self.db.get_latest_products()[0]["offer_id"], "plus")
        with self.assertRaises(ValidationError):
            self.db.add_source("different", "Другой", other)
        self.db.add_source("demo", "Учебный банк", self.url, enabled=False)
        self.assertEqual([s["source_url"] for s in self.db.get_sources()], [other])
        with self.assertRaises(ValidationError):
            self.check(17, [self.base])

    def test_duplicates_and_required_extra_field(self):
        with self.assertRaises(ValidationError):
            self.check(13, [self.base, self.base])
        self.db.add_source("demo", "Учебный банк", self.url, required_fields=["extra_data.fee"])
        self.check(14, [self.base])
        with self.assertRaises(ValidationError):
            self.check(17, [self.plus])
        self.assertEqual(len(self.db.get_history()), 1)

    def test_false_is_valid_but_empty_payload_is_not(self):
        for value in (None, {}, ["  "], {"cashback": None}):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                self.check(13, [dict(self.base, extra_data={"key": value})])
        self.check(14, [dict(self.base, extra_data={"cashback_enabled": False})])
        self.assertIs(self.db.get_latest_products()[0]["extra_data"]["cashback_enabled"], False)

    def test_same_product_new_terms_after_return(self):
        self.check(10, [self.base])
        self.check(13, [], confirm_empty=True)
        self.check(16, [dict(self.base, product_name="Карта 2")])
        changes = self.db.get_changes(date_from="2026-12-16")
        self.assertEqual([item["event"] for item in changes], ["returned", "changed"])
        self.assertEqual(changes[1]["snapshot_id"], 2)
