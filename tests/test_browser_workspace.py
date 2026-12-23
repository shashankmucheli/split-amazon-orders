import base64
import io
import json
import unittest
import zipfile

from amazon_splitter.browser_workspace import dispatch
from amazon_splitter.hosted_store import validate_batch


OLD_ORDER = "101-2222222-3333333"
NEW_ORDER = "102-2222222-3333333"
ASIN = "B012345678"
LEGACY = (
    "Order ID,Order Date,Description,Quantity,Price,ASIN,Category\n"
    f"{OLD_ORDER},2025-12-31,Outside selection,1,8.00,{ASIN},Office\n"
    f"{NEW_ORDER},2026-01-01,Desk lamp,1,24.01,{ASIN},Home\n"
)
ARCHIVE_HEADER = (
    "Website,Order ID,Order Date,Currency,Product Name,ASIN,Original Quantity,"
    "Total Amount,Payment Method Type,Order Status,Shipping Address\n"
)


def archive(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, mode="w", compression=zipfile.ZIP_DEFLATED) as output:
        for name, data in files.items():
            output.writestr(name, data)
    return stream.getvalue()


def exported_orders(*amounts):
    contents = ARCHIVE_HEADER + "".join(
        f"Amazon.com,{NEW_ORDER},2026-01-01T18:40:00Z,USD,Desk lamp,{ASIN},2,{amount},"
        "Visa ending in 0842,Closed,private shipping address\n"
        for amount in amounts
    )
    return {
        "name": "Orders.zip",
        "archive": base64.b64encode(archive({"Your Amazon Orders/Order History.csv": contents})).decode(),
    }


def refund_csv(amount="4.20"):
    return {
        "name": "Retail.OrdersReturned.Payments.1.csv",
        "csv": f"OrderID,AmountRefunded,RefundCompletionDate\n{NEW_ORDER},{amount},2026-02-01T01:00:00Z\n",
    }


class Workspace:
    def __init__(self):
        self.batches = {}
        self.active_id = None

    def request(self, path, payload=None):
        outcome = dispatch(path, payload, list(self.batches.values()), self.active_id)
        self.active_id = outcome["active_id"]
        for change in outcome["changes"]:
            if change.get("delete"):
                del self.batches[change["id"]]
            else:
                encoded = json.dumps(change["batch"], allow_nan=False)
                self.batches[change["id"]] = validate_batch(json.loads(encoded), change["id"])
        return outcome

    def act(self, action, **payload):
        return self.request("/api/action", {"action": action, "batch_id": self.active_id, **payload})["result"]

    def current(self):
        return self.batches[self.active_id]


class BrowserWorkspaceTests(unittest.TestCase):
    def test_projected_import_and_duplicate_preview_keep_previous_assignments(self):
        workspace = Workspace()
        source = {"name": "orders.csv", "csv": LEGACY}
        start = {"start_date": "2026-01-01", "end_date": "2026-01-01"}
        outcome = workspace.request("/api/import", {**source, **start})
        self.assertNotIn(OLD_ORDER, json.dumps(outcome["changes"]))
        self.assertNotIn("Outside selection", json.dumps(outcome["changes"]))
        self.assertNotIn("fetch_pending", workspace.current())
        item = workspace.current()["items"][0]
        workspace.act("set_people", people=[{"name": "Jo"}, {"name": "Lee"}])
        first, second = workspace.current()["people"]
        result = workspace.act("assign", item_id=item["id"], assignments=[
            {"person_id": first["id"]}, {"person_id": second["id"]},
        ])
        self.assertEqual([row["net_cents"] for row in result["calculation"]["items"][item["id"]]["allocations"]], [1201, 1200])
        previous = workspace.active_id
        preview = workspace.request("/api/import/preview", source)["result"]
        self.assertEqual([row["order_id"] for row in preview["overlaps"]], [NEW_ORDER])
        workspace.request("/api/import", source)
        self.assertNotEqual(previous, workspace.active_id)
        self.assertTrue(workspace.batches[previous]["items"][0]["assignments"])
        self.assertEqual(workspace.current()["items"][1]["assignments"], [])
        csv_text = workspace.request(f"/api/export/items.csv?scope=whole&batch_id={previous}")["result"]
        self.assertIn("12.01", csv_text)
        self.assertIn("12.00", csv_text)

    def test_archive_line_totals_and_masked_card_for_repeated_multi_unit_items(self):
        workspace = Workspace()
        result = workspace.request("/api/import", exported_orders("24.01", "20.48"))
        batch = workspace.current()
        items = batch["items"]
        self.assertEqual([item["quantity"] for item in items], [2, 2])
        self.assertTrue(all(item["source_price_basis"] == "line" for item in items))
        gross = result["result"]["calculation"]["items"]
        self.assertEqual([gross[item["id"]]["gross_cents"] for item in items], [2401, 2048])
        self.assertEqual(batch["orders"][NEW_ORDER]["evidence"]["cards"], [{"label": "Visa •••• 0842", "charge_cents": None}])
        self.assertNotIn("private shipping address", json.dumps(result["changes"]))
        self.assertNotIn("archive", json.dumps(result["changes"]))

    def test_preview_exposes_selected_order_ids_only_to_browser(self):
        result = dispatch("/api/import/preview", {
            "name": "orders.csv", "csv": LEGACY, "start_date": "2026-01-01", "end_date": "2026-01-01",
        }, [], None)
        self.assertEqual(result["result"]["order_ids"], [NEW_ORDER])
        self.assertEqual(result["changes"], [])

    def test_nested_current_orders_and_legacy_refund_zip(self):
        orders = ARCHIVE_HEADER + f"amazon.com,{NEW_ORDER},2026-01-01,USD,Desk lamp,{ASIN},1,24.01,Visa,Closed,address\n"
        binary = archive({
            "Your Amazon Orders.zip": archive({"Order History.csv": orders}),
            "Your Amazon Orders/Order History.csv": orders,
            "Retail.OrdersReturned.Payments.1.zip": archive({"Retail.OrdersReturned.Payments.1.csv": refund_csv()["csv"]}),
            "Retail.AddressBook.1.zip": archive({"Address.csv": "address\nprivate\n"}),
        })
        workspace = Workspace()
        result = workspace.request("/api/import", {"name": "Your Orders.zip", "archive": base64.b64encode(binary).decode()})
        self.assertEqual(result["result"]["refund_import"]["matched"], 1)
        self.assertEqual(len(workspace.current()["items"]), 1)
        item = workspace.current()["items"][0]
        self.assertEqual(item["returns"][0]["issued_cents"], 420)
        self.assertEqual(result["result"]["calculation"]["items"][item["id"]]["credit_cents"], 420)

    def test_refund_import_upgrades_counted_return_and_deduplicates_retry(self):
        workspace = Workspace()
        workspace.request("/api/import", exported_orders("24.01"))
        workspace.act("set_people", people=[{"name": "Jo"}])
        item = workspace.current()["items"][0]
        workspace.act("assign", item_id=item["id"], assignments=[{"person_id": workspace.current()["people"][0]["id"]}])
        workspace.act("item_review", item_id=item["id"], returns=[
            {"id": "manual-reference", "status": "expected", "quantity": 1, "expected_cents": 400},
        ])
        workspace.act("finalize", scope="whole")
        preview = workspace.request("/api/hosted/refunds/preview", refund_csv())
        self.assertEqual(preview["changes"], [])
        self.assertEqual(preview["result"]["matched"], 1)
        result = workspace.request("/api/hosted/refunds/apply", refund_csv())["result"]
        self.assertEqual(result["calculation"]["items"][item["id"]]["credit_cents"], 420)
        self.assertEqual(result["calculation"]["return_updates"][0]["difference_cents"], 20)
        self.assertEqual(workspace.current()["items"][0]["returns"][0]["id"], "manual-reference")
        replay = workspace.request("/api/hosted/refunds/apply", refund_csv())
        self.assertEqual(replay["changes"], [])
        self.assertEqual(replay["result"]["refund_import"]["already_recorded"], 1)

    def test_refund_import_routes_to_saved_origin_across_batches(self):
        workspace = Workspace()
        workspace.request("/api/import", exported_orders("24.01"))
        workspace.act("set_people", people=[{"name": "Jo"}])
        item = workspace.current()["items"][0]
        workspace.act("assign", item_id=item["id"], assignments=[{"person_id": workspace.current()["people"][0]["id"]}])
        workspace.act("item_review", item_id=item["id"], returns=[
            {"id": "saved-credit", "status": "issued", "quantity": 1, "issued_cents": 420},
        ])
        workspace.act("finalize", scope="whole")
        origin = workspace.active_id
        workspace.request("/api/import", exported_orders("24.01"))
        active = workspace.active_id
        result = workspace.request("/api/hosted/refunds/apply", refund_csv())
        self.assertEqual([change["id"] for change in result["changes"]], [origin])
        self.assertEqual(workspace.batches[active]["items"][0]["returns"], [])
        self.assertEqual(len(workspace.batches[origin]["items"][0]["returns"][0]["source_refs"]), 1)
        self.assertEqual(result["result"]["calculation"]["items"][item["id"]]["credit_cents"], 0)

    def test_ambiguous_credit_remains_reviewable_until_manual_item_match(self):
        workspace = Workspace()
        workspace.request("/api/import", exported_orders("24.01", "20.48"))
        result = workspace.request("/api/hosted/refunds/apply", refund_csv())["result"]
        self.assertEqual(result["refund_import"]["needs_review"], 1)
        self.assertIn("refund_import_review", {entry["code"] for entry in result["calculation"]["review"]})
        self.assertTrue(all(not item["returns"] for item in workspace.current()["items"]))
        chosen = workspace.current()["items"][1]
        workspace.act("item_review", item_id=chosen["id"], returns=[
            {"id": "confirmed-archive-return", "status": "issued", "quantity": 1, "issued_cents": 420},
        ])
        self.assertNotIn("refund_review", workspace.current()["orders"][NEW_ORDER])
        self.assertEqual(workspace.current()["items"][1]["returns"][0]["issued_cents"], 420)
        replay = workspace.request("/api/hosted/refunds/apply", refund_csv())
        self.assertEqual(replay["changes"], [])
        self.assertEqual(replay["result"]["refund_import"]["already_recorded"], 1)

    def test_transport_rejects_connector_actions_and_bad_archives(self):
        with self.assertRaisesRegex(ValueError, "unavailable in the hosted workspace"):
            dispatch("/api/action", {"action": "amazon_fetch"}, [], None)
        with self.assertRaisesRegex(ValueError, "could not be read"):
            dispatch("/api/import", {"name": "Orders.zip", "archive": "invalid"}, [], None)
        workspace = Workspace()
        workspace.request("/api/import", exported_orders("24.01"))
        with self.assertRaisesRegex(ValueError, "active batch changed"):
            workspace.request("/api/hosted/refunds/apply", {**refund_csv(), "batch_id": "another"})


if __name__ == "__main__":
    unittest.main()
