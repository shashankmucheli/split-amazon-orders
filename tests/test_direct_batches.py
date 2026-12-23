"""Verify online batch intake with a scripted Amazon connector."""

import csv
import io
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from amazon_splitter.app import Splitter
from amazon_splitter.discovery import Discovery, discovery_dates


OLD = "111-1111111-1111111"
NEW = "111-2222222-2222222"
UNAVAILABLE = "111-3333333-3333333"
DATES = {"start_date": "2025-12-30", "end_date": "2026-01-04"}


class ScriptedAmazon:
    def __init__(self, pages=()):
        self.pages = iter(pages)
        self.calls = []

    def status(self):
        return {"available": True, "connected": True, "account_key": "test-connection", "operation": "discovery"}

    def start_discovery(self, start, end, cursor, checkpoint):
        self.calls.append((start, end, cursor))
        checkpoint(next(self.pages))


def order(order_id, day, title=None):
    items = [{"title": title, "asin": "ASIN", "quantity": 1, "price_cents": 1234, "price_basis": "line"}] if title else []
    return {
        "order_id": order_id, "date": day,
        "evidence": {
            "items": items, "status": "partial",
            "fetched_at": "2026-01-08T00:00:00+00:00",
            "reported_total_cents": 1234,
        },
    }


class DirectBatchTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)

    def test_presets_are_inclusive_local_calendar_dates(self):
        today = date(2026, 1, 3)
        self.assertEqual(discovery_dates({"preset": "7"}, today), ("2025-12-28", "2026-01-03"))
        self.assertEqual(discovery_dates({"preset": 30}, today), ("2025-12-05", "2026-01-03"))
        self.assertEqual(discovery_dates({"preset": "90"}, today), ("2025-10-06", "2026-01-03"))
        with self.assertRaises(ValueError):
            discovery_dates({"start_date": "2026-01-04", "end_date": "2026-01-03"})

    def test_restart_retains_preview_and_committed_evidence(self):
        first_order = order(OLD, "2025-12-30", "Mixing bowl")
        outside_dates = order(UNAVAILABLE, "2025-12-29", "Outside the range")
        next_order = order(NEW, "2026-01-04")
        first = ScriptedAmazon([{"orders": [first_order, outside_dates], "cursor": {"page": 1}, "complete": False}])
        app = Splitter(self.directory, first)
        search = Discovery(app)
        preview = search.start(DATES)
        self.assertEqual(preview["order_count"], 1)
        self.assertFalse(preview["complete"])
        self.assertFalse(app.state()["batch"]["id"])
        with self.assertRaises(ValueError):
            search.commit({})

        second = ScriptedAmazon([{"orders": [first_order, next_order], "cursor": None, "complete": True}])
        app = Splitter(self.directory, second)
        search = Discovery(app)
        self.assertEqual(search.state()["order_count"], 1)
        preview = search.start(DATES)
        self.assertEqual(second.calls, [(*DATES.values(), {"page": 1})])
        self.assertTrue(preview["complete"])
        self.assertEqual(preview["order_count"], 2)
        state = search.commit({"batch_name": "Direct import test"})
        self.assertEqual(state["batch"]["source"], "amazon")
        self.assertEqual(set(state["batch"]["orders"]), {OLD, NEW})
        self.assertEqual(state["batch"]["orders"][OLD]["evidence"]["items"][0]["price_cents"], 1234)
        self.assertTrue(any(item["placeholder"] for item in state["batch"]["items"]))

        offline = ScriptedAmazon()
        app = Splitter(self.directory, offline)
        reopened = app.state()["batch"]
        self.assertEqual(reopened["id"], state["batch"]["id"])
        self.assertEqual(reopened["orders"], state["batch"]["orders"])
        self.assertEqual(offline.calls, [])
        person = app.action({"action": "set_people", "people": [{"name": "Alex"}]})["batch"]["people"][0]
        item_id = next(item["id"] for item in reopened["items"] if item["order_id"] == OLD)
        app.action({"action": "assign", "item_id": item_id, "assignments": [{"person_id": person["id"]}]})
        item_rows = list(csv.DictReader(io.StringIO(app.export("items", {"scope": "whole"}).decode("utf-8-sig"))))
        totals = list(csv.DictReader(io.StringIO(app.export("totals", {"scope": "whole"}).decode("utf-8-sig"))))
        self.assertTrue(any(row["Item"] == "Mixing bowl" and row["Person"] == "Alex" for row in item_rows))
        self.assertEqual(totals[0]["Allocated Net USD"], "12.34")

    def test_discard_preview_preserves_current_batch(self):
        fake = ScriptedAmazon([{"orders": [order(OLD, "2025-12-30", "Mixing bowl")], "cursor": None, "complete": True}])
        app = Splitter(self.directory, fake)
        existing = app.upload({
            "name": "original.csv",
            "csv": f"order id,order date,description,quantity,price\n{OLD},2025-12-30,Original item,1,7.00\n",
        })["batch"]
        search = Discovery(app)
        self.assertEqual(search.start(DATES)["order_count"], 1)
        self.assertEqual(search.cancel()["order_count"], 0)
        self.assertEqual(app.state()["batch"], existing)

    def test_direct_batch_reuses_agreed_csv_categories_and_saves_edits(self):
        purchase = order(NEW, "2026-01-04", "Mixing bowl")
        purchase["evidence"]["items"] = [
            {**purchase["evidence"]["items"][0], "asin": asin, "title": title}
            for asin, title in (("B000000001", "Mixing bowl"), ("B000000002", "Conflicting item"))
        ]
        fake = ScriptedAmazon([{"orders": [purchase], "cursor": None, "complete": True}])
        app = Splitter(self.directory, fake)
        app.upload({
            "name": "prior.csv",
            "csv": "order id,order date,description,quantity,price,asin,category\n"
            f"{OLD},2025-11-01,Prior bowl,1,12.34,b000000001,Home & Kitchen › Bakeware\n"
            f"{OLD},2025-11-01,Conflicting item,1,12.34,B000000002,Outdoors\n"
            f"{OLD},2025-11-01,Conflicting item,1,12.34,B000000002,Tools\n",
        })
        search = Discovery(app)
        search.start(DATES)
        bowl, unknown = search.commit({})["batch"]["items"]
        self.assertEqual((bowl["category"], bowl["category_group"]), ("Home & Kitchen › Bakeware", "Home & Kitchen"))
        self.assertEqual((unknown["category"], unknown["category_group"]), ("", "Uncategorized"))

        person, = app.action({"action": "set_people", "people": [{"name": "Alex"}]})["batch"]["people"]
        app.action({"action": "assign", "item_id": unknown["id"], "assignments": [{"person_id": person["id"]}]})
        app.action({"action": "item_review", "item_id": unknown["id"], "category": "  Tools › Fasteners  "})

        reopened = Splitter(self.directory, ScriptedAmazon())
        edited = reopened.state()["batch"]["items"][1]
        self.assertEqual((edited["category"], edited["category_group"]), ("Tools › Fasteners", "Tools"))
        amounts = {entry["category"]: entry["cents"] for entry in reopened.report({})["category_spend"]}
        self.assertEqual(amounts, {"Tools": 1234})
        exported = csv.DictReader(io.StringIO(reopened.export("items", {}).decode("utf-8-sig")))
        self.assertTrue(any(row["Person"] == "Alex" and row["Category"] == "Tools › Fasteners" for row in exported))

    def test_completed_preview_can_be_saved_without_an_idle_amazon_session(self):
        fake = ScriptedAmazon([{"orders": [order(OLD, "2025-12-30", "Mixing bowl")],
                                "cursor": None, "complete": True}])
        search = Discovery(Splitter(self.directory, fake))
        preview = search.start(DATES)

        class BusyAmazon(ScriptedAmazon):
            def status(self):
                return {**super().status(), "busy": True, "operation": "fetch"}

        busy = BusyAmazon()
        reopened = Discovery(Splitter(self.directory, busy))
        state = reopened.commit({key: preview[key] for key in ("discovery_id", "start_date", "end_date")})
        self.assertEqual(state["batch"]["source"], "amazon")
        self.assertEqual(set(state["batch"]["orders"]), {OLD})
        self.assertEqual(busy.calls, [])


if __name__ == "__main__":
    unittest.main()
