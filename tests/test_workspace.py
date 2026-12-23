import csv
import io
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from amazon_splitter.app import Splitter
from amazon_splitter.batch import selected_items


FIRST_ORDER = "111-0000001-0000001"
LATER_ORDER = "111-0000002-0000002"
FIXTURE = (
    "order id,order date,description,quantity,price,asin,category\n"
    f"{FIRST_ORDER},2026-01-03,Shared item,1,30.00,ABC,Home › Kitchen\n"
    f"{FIRST_ORDER},2026-01-03,Other item,1,10.00,DEF,\n"
    f"{LATER_ORDER},2026-01-04,Return item,1,8.00,GHI,Tools › Hardware\n"
)


class FakeBridge:
    def __init__(self):
        self.orders = {}
        self.requests = []

    def status(self):
        return {"status": "ready", "available": True, "connected": True}

    def start_fetch(self, order_ids, checkpoint):
        self.requests.append(list(order_ids))
        for order_id in order_ids:
            evidence = {"status": "ok", "fetched_at": "2026-01-10T00:00:00+00:00", **self.orders[order_id]}
            checkpoint(order_id, evidence)
            if evidence.get("in_progress"):
                break


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.bridge = FakeBridge()
        self.app = Splitter(self.directory, self.bridge)

    def action(self, name, **arguments):
        return self.app.action({"action": name, **arguments})

    def upload(self, content=FIXTURE, name="orders.csv"):
        return self.app.upload({"name": name, "csv": content})["batch"]

    def people(self, *names):
        batch = self.action("set_people", people=[{"name": name} for name in names])["batch"]
        return [person["id"] for person in batch["people"]]

    def set_day(self, value):
        return self.action("set_dates", start_date=value, end_date=value)["batch"]

    def test_real_export_preview_subset_and_restore(self):
        file = Path(__file__).resolve().parent.parent / "amazon_order_history (8).csv"
        if not file.is_file():
            self.skipTest("The optional private orders export is unavailable.")
        content = file.read_text(encoding="utf-8-sig")
        initial = self.upload(content, file.name)
        self.assertEqual((initial["selected_item_count"], initial["selected_order_count"], len(initial["errors"])), (573, 366, 1))
        self.assertEqual((initial["available_start"], initial["available_end"]), ("2026-01-04", "2026-11-11"))
        person, = self.people("Sample reviewer")
        identified = self.set_day(initial["available_end"])
        chosen = selected_items(identified)
        self.assertTrue(0 < len(chosen) < 573)
        self.assertTrue(all(item["date"] == initial["available_end"] for item in chosen))
        item = chosen[0]
        self.action("assign", item_id=item["id"], assignments=[{"person_id": person}])
        reopened = Splitter(self.directory, FakeBridge())
        restored = reopened.upload({"name": file.name, "csv": content})["batch"]
        restored_item = next(candidate for candidate in restored["items"] if candidate["id"] == item["id"])
        self.assertTrue(restored_item["assignments"] == [{"person_id": person}])
        self.assertTrue(restored_item["category"] == item["category"])
        self.assertEqual(restored["selected_item_count"], len(chosen))

    def test_card_and_date_scope_shared_csv_arithmetic_and_bulk_undo(self):
        initial = self.upload()
        shared, other, later = initial["items"]
        people = self.people("Alex", "Bea", "Charlie")
        self.set_day("2026-01-03")
        self.bridge.orders[FIRST_ORDER] = {
            "total_cents": 4000, "cards": [{"label": "Visa ending in 0010", "charge_cents": 700}],
        }
        self.action("amazon_fetch")
        self.assertEqual(self.bridge.requests, [[FIRST_ORDER]])
        self.action("assign", item_id=shared["id"], assignments=[{"person_id": person} for person in people])
        self.action("bulk_assign", item_ids=[shared["id"], other["id"]], assignments=[{"person_id": people[0]}])
        after_bulk = self.app.state()["batch"]["items"]
        self.assertEqual(after_bulk[0]["assignments"], [{"person_id": person} for person in people])
        self.assertEqual(after_bulk[1]["assignments"], [{"person_id": people[0]}])
        self.action("undo")
        self.assertFalse(self.app.state()["batch"]["items"][1]["assignments"])

        filters = {"card": "Visa ending in 0010", "basis": "net"}
        drafted = csv_rows(self.app.export("items", filters))
        self.assertEqual({row["Report Status"] for row in drafted}, {"Draft"})
        self.assertTrue(any(row["Item"] == "Other item" and not row["Person"] for row in drafted))
        self.action("assign", item_id=other["id"], assignments=[{"person_id": people[0]}])
        self.action("finalize", **filters)

        rows = csv_rows(self.app.export("items", filters))
        totals = csv_rows(self.app.export("totals", filters))
        self.assertEqual(len(rows), 4)
        self.assertEqual({row["Order ID"] for row in rows}, {FIRST_ORDER})
        self.assertNotIn(later["title"], [row["Item"] for row in rows])
        category = {row["Category"] for row in rows if row["Item"] == "Shared item"}
        self.assertEqual(category, {"Home › Kitchen"})
        self.assertEqual({row["Report Status"] for row in rows}, {"Reconciled"})
        self.assertEqual({row["Person"]: row["Allocated Net USD"] for row in totals}, {
            "Alex": "20.00", "Bea": "10.00", "Charlie": "10.00",
        })
        self.assertEqual(sum(Decimal(row["Allocated Net USD"]) for row in rows), Decimal("40.00"))
        order = self.app.state()["calculation"]["orders"][FIRST_ORDER]
        self.assertEqual(order["cards"][0]["charge_cents"], 700)
        self.assertEqual(other["category_group"], "Uncategorized")

    def test_posted_refund_changes_only_the_difference_after_reopening(self):
        initial = self.upload()
        return_item = initial["items"][2]
        alex, bea = self.people("Alex", "Bea")
        self.set_day("2026-01-04")
        self.bridge.orders[LATER_ORDER] = {"total_cents": 800}
        self.action("amazon_fetch")
        self.action("assign", item_id=return_item["id"], assignments=[{"person_id": alex}, {"person_id": bea}])
        self.action("item_review", item_id=return_item["id"], returns=[
            {"id": "source", "quantity": 1, "status": "initiated", "expected_cents": 300},
        ])
        self.action("finalize", basis="net")
        self.assertEqual([row["Allocated Net USD"] for row in csv_rows(self.app.export("totals", {}))], ["2.50", "2.50"])

        self.app = Splitter(self.directory, self.bridge)
        self.bridge.orders[LATER_ORDER]["transactions"] = [
            {"is_refund": True, "amount_cents": 200, "order_ids": [LATER_ORDER]},
        ]
        refreshed = self.action("amazon_fetch", refresh=True)["calculation"]
        update, = refreshed["return_updates"]
        self.assertEqual(update["difference_cents"], -100)
        self.assertEqual(update["difference_shares"], {alex: -50, bea: -50})
        self.assertEqual({row["Report Status"] for row in csv_rows(self.app.export("items", {}))}, {"Draft"})
        self.action("acknowledge_return", key=update["key"])
        posted = self.app.state()["calculation"]["return_updates"][0]
        self.assertEqual(posted["difference_cents"], 0)
        reports = csv_rows(self.app.export("totals", {}))
        self.assertEqual([row["Allocated Net USD"] for row in reports], ["3.00", "3.00"])
        self.assertEqual({row["Report Status"] for row in reports}, {"Reconciled"})

    def test_interrupted_refresh_keeps_evidence_and_resumes_remaining_orders(self):
        self.upload()
        original_cards = [{"label": "Visa ending in 0010", "charge_cents": 800}]
        original_transactions = [{"is_refund": False, "amount_cents": 800, "order_ids": [LATER_ORDER]}]
        self.bridge.orders = {
            FIRST_ORDER: {"total_cents": 4000},
            LATER_ORDER: {"total_cents": 800, "cards": original_cards, "transactions": original_transactions},
        }
        self.action("amazon_fetch")
        self.bridge.orders[LATER_ORDER] = {
            "status": "partial", "in_progress": True, "total_cents": None, "transactions": [],
            "cards": [{"label": "Unverified card", "charge_cents": None}],
        }
        interrupted = self.action("amazon_fetch", refresh=True)["batch"]
        retained = interrupted["orders"][LATER_ORDER]["evidence"]
        self.assertEqual(retained["status"], "partial")
        self.assertEqual(retained["total_cents"], 800)
        self.assertEqual(retained["cards"], original_cards)
        self.assertEqual(retained["transactions"], original_transactions)
        self.assertEqual(interrupted["fetch_pending"], [LATER_ORDER])

        self.bridge = FakeBridge()
        self.app = Splitter(self.directory, self.bridge)
        self.bridge.orders[LATER_ORDER] = {
            "total_cents": 800, "cards": original_cards, "transactions": original_transactions,
        }
        result = self.action("amazon_fetch")["batch"]
        self.assertEqual(self.bridge.requests, [[LATER_ORDER]])
        self.assertEqual(result["orders"][LATER_ORDER]["evidence"]["status"], "ok")
        self.assertEqual(result["fetch_pending"], [])


if __name__ == "__main__":
    unittest.main()
