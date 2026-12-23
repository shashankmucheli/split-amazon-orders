"""Exercise indexed, read-only duplicate detection across saved batches."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from amazon_splitter.app import Splitter
from amazon_splitter.batch import BatchStore, import_batch


FIRST = "111-0000001-0000001"
SECOND = "111-0000002-0000002"
LATER = "111-0000003-0000003"
VISA = "Visa ending in 0001"
OTHER = "Card ending in 0002"
CSV = "order id,order date,description,quantity,price\n" + (
    f"{FIRST},2026-01-04,Notebook,1,10.00\n"
    f"{SECOND},2026-01-05,Calendar,1,5.00\n"
    f"{LATER},2026-02-05,Pen,1,2.00\n"
)


class OfflineBridge:
    def status(self):
        return {"connected": False}


class DuplicateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.app = Splitter(self.directory, OfflineBridge())

    def create(self, name, content=CSV, *, start="2026-01-01", end="2026-01-31"):
        return self.app.upload({
            "name": "orders.csv", "batch_name": name, "csv": content,
            "new_batch": True, "start_date": start, "end_date": end,
        })["batch"]

    def action(self, action, **payload):
        return self.app.action({"action": action, **payload})

    def test_scan_distinguishes_order_overlap_exact_row_and_finalized_scope(self):
        settled = self.create("Selected card")
        alex, = self.action("set_people", people=[{"name": "Alex"}])["batch"]["people"]
        for item, card in zip(settled["items"], [VISA, OTHER]):
            self.action("assign", item_id=item["id"], assignments=[{"person_id": alex["id"]}])
            self.action("order_review", order_id=item["order_id"], manual={
                "total_cents": item["source_cents"],
                "cards": [{"label": card, "charge_cents": item["source_cents"]}],
            })
        self.action("finalize", scope="filtered", card=VISA)
        different = self.create("Different export", CSV.replace("Notebook", "Deluxe notebook"))
        self.create("February", start="2026-02-01", end="2026-02-28")
        current = self.create("Current batch")

        result = self.app.find_duplicates({"batch_id": current["id"]})

        self.assertEqual(result["compared_batch_count"], 2)
        first, second = current["items"][:2]
        self.assertEqual({match["batch_id"] for match in result["orders"][FIRST]}, {settled["id"], different["id"]})
        first_match, = result["items"][first["id"]]
        second_match, = result["items"][second["id"]]
        self.assertEqual(first_match["people"], ["Alex"])
        self.assertTrue(first_match["counted"])
        self.assertFalse(second_match["counted"])
        self.assertEqual(self.app.store.load()["id"], current["id"])
        self.assertFalse(self.app.store.load()["items"][0]["assignments"])

    def test_date_backfill_skips_non_overlapping_state_before_decoding(self):
        directory = self.directory / "older"
        directory.mkdir()
        original = import_batch("orders.csv", CSV)
        with sqlite3.connect(directory / "batch.sqlite3") as connection:
            connection.execute("CREATE TABLE saved_batches (id TEXT PRIMARY KEY, state TEXT NOT NULL)")
            connection.execute("CREATE TABLE selected_batch (slot INTEGER PRIMARY KEY, batch_id TEXT)")
            connection.execute("INSERT INTO selected_batch VALUES (1, 'current')")
            for batch_id, start, end in (
                ("current", "2026-01-04", "2026-01-06"),
                ("touches", "2026-01-01", "2026-01-04"),
                ("disjoint", "2026-02-01", "2026-02-28"),
            ):
                state = {**original, "id": batch_id, "start_date": start, "end_date": end}
                connection.execute("INSERT INTO saved_batches VALUES (?, ?)", (batch_id, json.dumps(state)))
        store = BatchStore(directory)
        with sqlite3.connect(store.path) as connection:
            connection.execute("UPDATE saved_batches SET state = 'not json' WHERE id = 'disjoint'")

        current, candidates = BatchStore(directory).duplicate_snapshot("current")

        self.assertEqual(current["id"], "current")
        self.assertEqual([batch["id"] for batch in candidates], ["touches"])


if __name__ == "__main__":
    unittest.main()
