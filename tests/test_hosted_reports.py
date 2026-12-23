import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode

from amazon_splitter.app import Splitter
from amazon_splitter.browser_workspace import dispatch
from amazon_splitter.hosted_store import validate_batch


VISA = "Visa •••• 0001"
FIRST = "111-1000001-1000001"
SECOND = "111-1000002-1000002"
CSV = "order id,order date,description,quantity,price,category\n" + (
    f"{FIRST},2026-01-04,=Desk lamp,1,30.01,Home › Lighting\n"
    f"{FIRST},2026-01-04,Desk mat,1,9.00,Home › Office\n"
    f"{SECOND},2026-01-05,Book,1,5.00,Books\n"
)


class OfflineBridge:
    def status(self):
        return {}


class HostedReportTests(unittest.TestCase):
    def test_report_and_both_exports_match_local_finance(self):
        with tempfile.TemporaryDirectory() as directory:
            local = Splitter(Path(directory), OfflineBridge())
            batches = []
            active = None

            def work(path, payload=None):
                nonlocal batches, active
                outcome = dispatch(path, payload, batches, active)
                active = outcome["active_id"]
                for entry in outcome["changes"]:
                    validate_batch(entry["batch"], entry["id"])
                    batches = [batch for batch in batches if batch["id"] != entry["id"]] + [entry["batch"]]
                return outcome["result"]

            upload = {"name": "orders.csv", "csv": CSV}
            browser = work("/api/import", upload)
            original = local.upload(upload)

            def configure(state, action):
                items = state["batch"]["items"]
                roster = action("set_people", people=[{"name": "=Alice"}, {"name": "Bea"}])["batch"]["people"]
                action("order_review", order_id=FIRST, manual={"total_cents": 3901, "cards": [
                    {"label": VISA, "charge_cents": 2000}, {"label": "Mastercard •••• 0002", "charge_cents": 1901},
                ]})
                action("order_review", order_id=SECOND, manual={"total_cents": 500, "cards": [
                    {"label": "Debit •••• 0003", "charge_cents": 500},
                ]})
                action("assign", item_id=items[0]["id"], assignments=[{"person_id": person["id"]} for person in roster])
                action("assign", item_id=items[1]["id"], assignments=[{"person_id": roster[0]["id"]}])
                action("plan_return", item_id=items[1]["id"], planned=True)
                return [person["id"] for person in roster]

            ids = configure(browser, lambda name, **payload: work("/api/action", {"action": name, **payload}))
            configure(original, lambda name, **payload: local.action({"action": name, **payload}))
            filters = {"scope": "filtered", "card": VISA, "basis": "net"}
            query = urlencode(filters)
            report = work("/api/report?" + query)
            category, = report["category_spend"]
            self.assertEqual((category["category"], category["cents"]), ("Home", 3001))
            self.assertEqual(category["person_cents"], {ids[0]: 1501, ids[1]: 1500})
            self.assertEqual(report["planned_return_cents"], 900)
            for kind in ("items", "totals"):
                result = work(f"/api/export/{kind}.csv?{query}")
                self.assertEqual(result.encode("utf-8"), local.export(kind, filters))
                self.assertIn("'=Alice", result)
                self.assertNotIn("Book", result)
