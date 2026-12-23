"""Exercise saved batch isolation, migration, and routed return credits."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from amazon_splitter.app import Splitter
from amazon_splitter.batch import import_batch


ORDER = "111-1234567-1234567"
OTHER_ORDER = "111-7654321-7654321"
CSV = (
    "order id,order date,description,quantity,price\n"
    f"{ORDER},2026-01-04,Notebook,1,10.00\n"
    f"{OTHER_ORDER},2026-02-04,Desk calendar,1,5.00\n"
)


class Bridge:
    account_key = "signed-session"

    def status(self):
        return {"available": True, "connected": True, "busy": False, "account_key": self.account_key}

    def start_fetch(self, order_ids, checkpoint):
        self.order_ids = order_ids
        self.checkpoint = checkpoint


class SavedBatchesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.bridge = Bridge()
        self.app = Splitter(self.directory, self.bridge)

    def create(self, start="2026-01-01", end="2026-01-31", **extra):
        return self.app.upload({
            "csv": CSV, "name": "Orders.csv", "new_batch": True,
            "start_date": start, "end_date": end, **extra,
        })["batch"]

    def action(self, action, **kwargs):
        return self.app.action({"action": action, **kwargs})

    def test_delete_requires_confirmation_and_removes_only_the_named_batch(self):
        january = self.create()
        alex, = self.action("set_people", people=[{"name": "Alex"}])["batch"]["people"]
        self.action("assign", item_id=january["items"][0]["id"], assignments=[{"person_id": alex["id"]}])
        self.action("order_review", order_id=ORDER, manual={"total_cents": 1000})
        self.action("finalize", scope="whole")
        february = self.create("2026-02-01", "2026-02-28", reuse_people_from=january["id"])
        with self.assertRaises(ValueError):
            self.action("delete_batch", batch_id=january["id"])
        self.assertTrue(self.app.store.load(january["id"])["finalized"])

        remaining = self.action("delete_batch", batch_id=january["id"], confirmed=True)
        self.assertEqual(remaining["batch"]["id"], february["id"])
        self.assertEqual(remaining["batch"]["people"], [alex])
        self.assertEqual([entry["id"] for entry in remaining["batches"]], [february["id"]])
        self.assertIsNone(self.app.store.load(january["id"])["id"])

        empty = self.action("delete_batch", batch_id=february["id"], confirmed=True)
        self.assertIsNone(empty["batch"]["id"])
        self.assertEqual(Splitter(self.directory, self.bridge).state()["batches"], [])

    def test_deleting_a_batch_stops_late_fetch_checkpoints(self):
        january = self.create()
        self.app.fetch()
        february = self.create("2026-02-01", "2026-02-28")
        self.action("delete_batch", batch_id=january["id"], confirmed=True)
        with self.assertRaises(InterruptedError):
            self.bridge.checkpoint(ORDER, {"status": "ok", "total_cents": 1000})
        self.assertIsNone(self.app.store.load(january["id"])["id"])
        self.assertEqual(self.app.store.load()["id"], february["id"])
        self.assertEqual(self.app.store.load()["orders"][OTHER_ORDER], {})

    def test_rename_preserves_saved_allocations_and_active_batch_selection(self):
        january = self.create(batch_name="Household orders")
        alex, = self.action("set_people", people=[{"name": "Alex"}])["batch"]["people"]
        self.action("assign", item_id=january["items"][0]["id"], assignments=[{"person_id": alex["id"]}])
        self.action("rename_batch", batch_id=january["id"], name="January draft")
        self.assertEqual(self.app.store.load()["undo_type"], "assignment")

        self.action("order_review", order_id=ORDER, manual={"total_cents": 1000})
        finalized = self.action("finalize", scope="whole")["batch"]
        february = self.create("2026-02-01", "2026-02-28")
        renamed_state = self.action("rename_batch", batch_id=january["id"], name="  Household January  ")
        renamed = self.app.store.load(january["id"])
        self.assertEqual(renamed["name"], "Household January")
        self.assertTrue(renamed["finalized"])
        self.assertEqual(renamed["finalized_item_ids"], finalized["finalized_item_ids"])
        self.assertEqual(renamed["items"], finalized["items"])
        summary = next(entry for entry in renamed_state["batches"] if entry["id"] == january["id"])
        self.assertEqual(summary["filename"], "Orders.csv")
        self.assertEqual(self.app.store.load()["id"], february["id"])

        self.action("rename_batch", batch_id=january["id"], name=" ")
        self.assertEqual(self.app.store.load(january["id"])["name"], "2026-01-01 to 2026-01-31")

    def test_confirmed_clear_assignments_resets_all_dates_and_preserves_batch_data(self):
        target = self.create(end="2026-02-28")
        alex, = self.action("set_people", people=[{"name": "Alex"}])["batch"]["people"]
        for item in target["items"]:
            self.action("assign", item_id=item["id"], assignments=[{"person_id": alex["id"]}])
            self.action("order_review", order_id=item["order_id"], manual={"total_cents": item["source_cents"]})
        self.action("item_review", item_id=target["items"][0]["id"], returns=[{
            "id": "return", "status": "initiated", "quantity": 1, "expected_cents": 400,
        }])
        self.action("finalize", scope="whole")
        with self.assertRaises(ValueError):
            self.action("clear_assignments", batch_id=target["id"], confirmed=True)
        self.action("reopen_draft")
        self.action("plan_return", item_id=target["items"][1]["id"], planned=True)
        self.action("set_dates", start_date="2026-01-01", end_date="2026-01-31")

        other = self.create(batch_name="Another batch")
        self.action("open_batch", batch_id=target["id"])
        original = self.app.store.load()
        self.assertTrue(original["return_ledger"])
        for invalid in ({}, {"confirmed": True, "assignment_count": 1}):
            with self.assertRaises(ValueError):
                self.action("clear_assignments", batch_id=target["id"], **invalid)
        with self.assertRaises(ValueError):
            self.action("clear_assignments", batch_id=other["id"], confirmed=True)

        state = self.action("clear_assignments", batch_id=target["id"], confirmed=True, assignment_count=2)
        cleared = state["batch"]
        self.assertEqual(cleared["items"], [{**item, "assignments": []} for item in original["items"]])
        self.assertEqual(cleared["orders"], original["orders"])
        self.assertEqual(cleared["people"], original["people"])
        self.assertEqual(cleared["return_ledger"], original["return_ledger"])
        self.assertEqual(cleared["undo_type"], "clear_assignments")
        self.assertEqual(self.app.store.load(other["id"])["name"], other["name"])

        self.action("clear_assignments", batch_id=target["id"], confirmed=True)
        restored = self.action("undo")["batch"]
        self.assertEqual(restored["items"], original["items"])

    def test_migrate_legacy_saved_state_on_repeated_launch(self):
        directory = self.directory / "legacy"
        directory.mkdir()
        legacy = import_batch("Legacy.csv", CSV)
        legacy["id"] = "legacy-csv-fingerprint"
        legacy["fetch_pending"] = [ORDER]
        item_id = legacy["items"][0]["id"]
        key = f"{ORDER}:{item_id}:source"
        legacy["return_ledger"][key] = {"order_id": ORDER, "item_id": item_id, "applied_cents": 100}
        legacy["people"] = [{"id": "alex", "name": "Alex"}]
        legacy["items"][0]["assignments"] = [{"person_id": "alex"}]
        legacy["orders"][ORDER]["manual"] = {"total_cents": 1000}
        with sqlite3.connect(directory / "batch.sqlite3") as connection:
            connection.execute("CREATE TABLE active_batch (id INTEGER PRIMARY KEY, state TEXT NOT NULL)")
            connection.execute("INSERT INTO active_batch VALUES (1, ?)", (json.dumps(legacy),))
        for _ in range(2):
            reopened = Splitter(directory, self.bridge).state()
            self.assertEqual(len(reopened["batches"]), 1)
            batch = reopened["batch"]
            self.assertEqual(batch["id"], legacy["id"])
            self.assertEqual(batch["fetch_pending"], [ORDER])
            self.assertEqual(batch["items"][0]["assignments"], legacy["items"][0]["assignments"])
            self.assertEqual(batch["orders"][ORDER]["manual"], {"total_cents": 1000})
            self.assertEqual(batch["return_ledger"][key]["batch_id"], legacy["id"])

    def test_same_file_distinct_ranges_overlap_reports_and_rosters(self):
        january = self.create()
        people = self.action("set_people", people=[{"name": "Alex"}])["batch"]["people"]
        self.action("assign", item_id=january["items"][0]["id"], assignments=[{"person_id": people[0]["id"]}])
        preview = self.app.preview_upload({
            "csv": CSV, "name": "Orders.csv", "start_date": "2026-01-01", "end_date": "2026-01-31",
        })
        self.assertEqual(preview["match"]["id"], january["id"])
        self.assertEqual(preview["overlaps"][0]["batches"][0]["id"], january["id"])
        february = self.create("2026-02-01", "2026-02-28", reuse_people_from=january["id"])
        self.assertNotEqual(february["id"], january["id"])
        self.assertEqual(february["people"], people)
        self.assertFalse(february["items"][0]["assignments"])
        self.action("set_people", people=[{"id": people[0]["id"], "name": "A."}])
        newest = self.create()
        self.assertFalse(newest["people"])
        self.assertEqual(self.app.report({"batch_id": february["id"]})["start_date"], "2026-02-01")
        recovered = self.action("open_batch", batch_id=january["id"])["batch"]
        self.assertEqual(recovered["people"], people)
        self.assertEqual(recovered["items"][0]["assignments"], [{"person_id": people[0]["id"]}])

    def test_queued_fetch_stays_with_original_batch_across_restart(self):
        batch = self.create()
        self.action("amazon_fetch")
        other = self.create("2026-02-01", "2026-02-28")
        self.bridge.checkpoint(ORDER, {
            "status": "partial", "fetched_at": "2026-02-08T10:00:00+00:00", "total_cents": 1000,
            "items": [], "cards": [], "transactions": [],
        })
        reopened = Splitter(self.directory, self.bridge)
        self.assertEqual(reopened.store.load()["id"], other["id"])
        self.assertNotIn("evidence", reopened.store.load()["orders"][ORDER])
        self.assertEqual(reopened.store.load(batch["id"])["orders"][ORDER]["evidence"]["total_cents"], 1000)
        self.assertEqual(reopened.store.load(batch["id"])["fetch_pending"], [ORDER])

    def test_trim_is_explicit_and_leaves_overlapping_batch_intact(self):
        original = self.create()
        separate = self.create("2026-02-01", "2026-02-28")
        self.assertEqual(self.app.trim_preview()["item_count"], 1)
        with self.assertRaisesRegex(ValueError, "confirm"):
            self.action("trim_batch")
        self.assertEqual(len(self.app.store.load()["items"]), 2)
        trimmed = self.action("trim_batch", confirmed=True)["batch"]
        self.assertEqual([item["order_id"] for item in trimmed["items"]], [OTHER_ORDER])
        self.assertIn(ORDER, self.app.store.load(original["id"])["orders"])
        self.assertEqual(trimmed["id"], separate["id"])

    def test_hydrating_named_placeholder_does_not_duplicate_known_rows(self):
        source = import_batch("Discovery.csv", CSV)
        source.update(source="amazon", account_key="signed-session", source_key="signed-session")
        found, placeholder = source["items"]
        placeholder.update(order_id=ORDER, date=found["date"], asin="target", placeholder=True)
        discovered = self.app.create_batch(source, {})["batch"]
        self.assertEqual(len(discovered["items"]), 2)
        self.action("amazon_fetch")
        self.bridge.checkpoint(ORDER, {
            "status": "ok", "fetched_at": "2026-02-08T10:00:00+00:00",
            "items": [{"title": "Notebook", "quantity": 1}, {"title": "Desk calendar", "asin": "target", "quantity": 2}],
        })
        resulting = self.app.state()["batch"]["items"]
        self.assertEqual([(item["id"], item["quantity"]) for item in resulting], [(found["id"], 1), (placeholder["id"], 2)])
        self.assertFalse(resulting[1]["placeholder"])

    def test_finalized_refresh_stores_latest_prices_without_changing_settled_prices(self):
        initial = self.create()
        person = self.action("set_people", people=[{"name": "Alex"}])["batch"]["people"][0]
        self.action("amazon_fetch")
        def send(amount, fetched_at):
            self.bridge.checkpoint(ORDER, {
                "status": "ok", "fetched_at": fetched_at, "total_cents": amount,
                "items": [{"title": "Notebook", "quantity": 1, "price_cents": amount, "price_basis": "line"}],
            })

        send(1000, "2026-01-10T00:00:00+00:00")
        self.action("assign", item_id=initial["items"][0]["id"], assignments=[{"person_id": person["id"]}])
        self.action("finalize")
        self.action("amazon_fetch", refresh=True)
        send(1200, "2026-01-11T00:00:00+00:00")
        inspected = Splitter(self.directory, self.bridge).state()
        order = inspected["batch"]["orders"][ORDER]
        self.assertEqual(order["evidence"]["total_cents"], 1000)
        self.assertEqual(order["latest_evidence"]["total_cents"], 1200)
        self.assertEqual(inspected["calculation"]["orders"][ORDER]["gross_cents"], 1000)
        reopened = self.action("reopen_draft")
        self.assertEqual(reopened["calculation"]["orders"][ORDER]["gross_cents"], 1200)

    def test_later_refund_routes_to_original_credit_without_double_counting(self):
        original = self.create()
        entry = original["items"][0]
        person = self.action("set_people", people=[{"name": "Alex"}])["batch"]["people"][0]
        self.action("assign", item_id=entry["id"], assignments=[{"person_id": person["id"]}])
        self.action("order_review", order_id=ORDER, manual={"total_cents": 1000})
        self.action("item_review", item_id=entry["id"], returns=[
            {"id": "original", "status": "expected", "quantity": 1, "expected_cents": 200},
        ])
        original_finalized = self.action("finalize")["batch"]
        with self.assertRaisesRegex(ValueError, "draft"):
            self.action("assign", item_id=entry["id"], assignments=[])
        self.assertEqual(self.app.store.load(), self.app.store.load(original["id"]))
        duplicate = self.create()
        self.action("amazon_fetch")
        self.bridge.checkpoint(ORDER, {
            "status": "ok", "fetched_at": "2026-02-08T10:00:00+00:00", "total_cents": 1000,
            "items": [], "cards": [], "transactions": [{"is_refund": True, "order_ids": [ORDER], "amount_cents": 300}],
        })
        later = self.app.state()
        self.assertEqual(later["batch"]["id"], duplicate["id"])
        self.assertEqual(later["calculation"]["orders"][ORDER]["credit_cents"], 0)
        link = later["batch"]["refund_routes"][ORDER][0]
        self.assertEqual(link["batch_id"], original["id"])
        restored = self.action("open_batch", batch_id=original["id"])
        self.assertTrue(restored["batch"]["finalized"])
        self.assertEqual(restored["batch"]["return_ledger"], original_finalized["return_ledger"])
        self.assertEqual(restored["calculation"]["return_updates"][0]["difference_cents"], 100)
        reopened = self.action("reopen_draft")["batch"]
        self.assertFalse(reopened["finalized"])
        self.assertEqual(reopened["return_ledger"], original_finalized["return_ledger"])
        self.assertEqual(reopened["items"][0]["assignments"], original_finalized["items"][0]["assignments"])


if __name__ == "__main__":
    unittest.main()
