"""Verify planned returns, per-person spend, and report scope together."""

import csv
import io
import tempfile
import unittest
from pathlib import Path

from amazon_splitter.app import Splitter


FIRST = "111-0000001-0000001"
SECOND = "111-0000002-0000002"
VISA = "Visa ending in 0001"
OTHER = "Card ending in 0002"
CSV = "order id,order date,description,quantity,price,category\n" + (
    f"{FIRST},2026-01-04,Notebook,1,10.00,Home › Office\n"
    f"{FIRST},2026-01-04,Lamp,1,20.00,Home › Lighting\n"
    f"{SECOND},2026-01-05,Book,1,5.00,Books\n"
)


class OfflineBridge:
    def status(self):
        return {"connected": False}


class PlannedReturnAndCategoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.app = Splitter(self.directory, OfflineBridge())
        self.items = self.app.upload({"name": "orders.csv", "csv": CSV})["batch"]["items"]
        self.alex, self.bea = [person["id"] for person in self.action("set_people", people=[
            {"name": "Alex"}, {"name": "Bea"},
        ])["batch"]["people"]]
        self.action("order_review", order_id=FIRST, manual={
            "total_cents": 2700, "adjustments_cents": -300,
            "cards": [{"label": VISA, "charge_cents": 2700}],
        })
        self.action("order_review", order_id=SECOND, manual={
            "total_cents": 500, "cards": [{"label": OTHER, "charge_cents": 500}],
        })
        for item, owner in zip(self.items, [self.alex, self.bea, self.alex]):
            self.action("assign", item_id=item["id"], assignments=[{"person_id": owner}])

    def action(self, action, **payload):
        return self.app.action({"action": action, **payload})

    def test_plan_holds_adjusted_cost_in_draft_and_undo_restores_the_split(self):
        held_id = self.items[0]["id"]
        state = self.action("plan_return", item_id=held_id, planned=True)
        item = state["calculation"]["items"][held_id]
        self.assertEqual(item["planned_return_cents"], 900)
        self.assertEqual(item["credit_cents"], 0)
        self.assertEqual(item["allocations"], [])
        self.assertEqual(state["calculation"]["orders"][FIRST]["gross_cents"], 2700)
        self.assertEqual(state["batch"]["items"][0]["assignments"], [{"person_id": self.alex}])

        self.app = Splitter(self.directory, OfflineBridge())
        report = self.app.report({"scope": "whole"})
        self.assertEqual(report["person_totals"], {self.alex: 500, self.bea: 1800})
        self.assertEqual(report["planned_return_count"], 1)
        self.assertEqual(report["planned_return_cents"], 900)
        self.assertEqual(report["unassigned_count"], 0)
        self.assertEqual(report["status"], "Draft")
        rows = list(csv.DictReader(io.StringIO(self.app.export("items", {"scope": "whole"}).decode("utf-8-sig"))))
        planned, = [row for row in rows if row["Refund Status"] == "Planned return"]
        self.assertEqual(planned["Person"], "")
        self.assertEqual(planned["Planned Return USD"], "9.00")
        with self.assertRaises(ValueError):
            self.action("finalize", scope="whole")
        with self.assertRaises(ValueError):
            self.action("bulk_assign", item_ids=[held_id], assignments=[{"person_id": self.bea}], replace=True)

        self.action("undo")
        self.assertEqual(self.app.report({"scope": "whole"})["person_totals"], {self.alex: 1400, self.bea: 1800})

    def test_category_spend_uses_report_scope_and_signed_person_shares(self):
        held_id = self.items[0]["id"]
        self.action("plan_return", item_id=held_id, planned=True)
        self.action("item_review", item_id=held_id, returns=[{
            "id": "returned", "status": "issued", "quantity": 1,
            "issued_cents": 500, "shares": {self.bea: 500},
        }])
        report = self.app.report({"scope": "filtered", "card": VISA})
        category, = report["category_spend"]
        self.assertEqual(category["category"], "Home")
        self.assertEqual(category["cents"], 2200)
        self.assertEqual(category["person_cents"], {self.alex: 900, self.bea: 1300})
        self.assertEqual([row["item_id"] for row in category["items"]], [item["id"] for item in self.items[:2]])
        self.assertEqual([row["cents"] for row in category["items"]], [400, 1800])
        self.assertEqual(category["items"][0]["person_cents"], {self.alex: 900, self.bea: -500})
        self.assertEqual(report["item_ids"], [item["id"] for item in self.items[:2]])
        self.assertEqual(report["planned_return_count"], 0)
        self.assertEqual(report["person_totals"], category["person_cents"])

        self.action("item_review", item_id=self.items[2]["id"], returns=[{
            "id": "book-refund", "status": "issued", "quantity": 1,
            "issued_cents": 500, "shares": {self.bea: 500},
        }])
        whole = self.app.report({"scope": "whole"})
        books = next(row for row in whole["category_spend"] if row["category"] == "Books")
        self.assertEqual(books["person_cents"][self.bea], -500)
        self.assertEqual(books["cents"], 0)
        gross = self.app.report({"scope": "whole", "basis": "gross"})
        self.assertEqual(sum(row["cents"] for row in gross["category_spend"]), 3200)


if __name__ == "__main__":
    unittest.main()
