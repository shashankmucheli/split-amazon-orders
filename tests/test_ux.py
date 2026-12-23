"""Exercise the approved workspace interactions through the local HTTP handler."""

import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

from amazon_splitter.__main__ import SplitterHandler
from amazon_splitter.app import Splitter


FIRST = "111-0000001-0000001"
SECOND = "111-0000002-0000002"
OUTSIDE = "111-0000003-0000003"
NEW = "111-0000004-0000004"
VISA = "Visa ending in 0001"
OTHER_CARD = "Card ending in 0002"
CUTOFF = "2026-01-09T12:00:00+00:00"
HEADER = "order id,order date,description,quantity,price,asin,category\n"
ORIGINAL = HEADER + (
    f"{FIRST},2026-01-03,Shared item,1,30.00,ABC,Home › Kitchen\n"
    f"{FIRST},2026-01-03,Return item,1,10.00,DEF,Home › Kitchen\n"
    f"{SECOND},2026-01-04,Other card item,1,8.00,GHI,Tools\n"
    f"{OUTSIDE},2026-01-05,Outside dates,1,20.00,JKL,Books\n"
)
REPLACEMENT = HEADER + f"{NEW},2026-01-08,Replacement item,1,5.00,MNO,Books\n"


class MemoryConnection:
    """Provide the two stream operations used by the HTTP request handler."""

    def __init__(self, request):
        self.input = io.BytesIO(request)
        self.output = bytearray()

    def makefile(self, *_args):
        return self.input

    def sendall(self, data):
        self.output.extend(data)


class WorkspaceUXTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        bridge = SimpleNamespace(status=lambda: {"available": False, "connected": False})
        self.app = Splitter(Path(directory.name), bridge)
        self.server = SimpleNamespace(server_address=("127.0.0.1", 8765), app=self.app)

    def request(self, path, *, body=None, query=None, status=200):
        if query:
            path += "?" + urlencode(query)
        method = "POST" if body is not None else "GET"
        data = json.dumps(body).encode() if body is not None else b""
        headers = [f"{method} {path} HTTP/1.0", "Host: 127.0.0.1:8765"]
        if body is not None:
            headers.extend(["Content-Type: application/json", f"Content-Length: {len(data)}"])
        connection = MemoryConnection(("\r\n".join(headers) + "\r\n\r\n").encode() + data)
        SplitterHandler(connection, ("127.0.0.1", 12345), self.server)
        response_head, _, response_body = bytes(connection.output).partition(b"\r\n\r\n")
        actual_status = int(response_head.split(b" ")[1])
        self.assertEqual(actual_status, status, response_body.decode(errors="replace")[:250])
        return response_body

    def json_request(self, path, **kwargs):
        return json.loads(self.request(path, **kwargs))

    def action(self, action, **values):
        return self.json_request("/api/action", body={"action": action, **values})

    def upload(self, content=ORIGINAL, **values):
        return self.json_request("/api/import", body={"name": "orders.csv", "csv": content, **values})

    def csv_rows(self, kind, **params):
        data = self.request(f"/api/export/{kind}.csv", query=params)
        return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))

    def ready_batch(self):
        initial = self.upload()["batch"]
        alex, bea = [
            entry["id"] for entry in self.action("set_people", people=[{"name": "Alex"}, {"name": "Bea"}])["batch"]["people"]
        ]
        self.action("set_dates", start_date="2026-01-03", end_date="2026-01-04")
        self.action("order_review", order_id=FIRST, manual={
            "total_cents": 4000, "cards": [{"label": VISA, "charge_cents": 4000}],
        })
        self.action("order_review", order_id=SECOND, manual={
            "total_cents": 800, "cards": [{"label": OTHER_CARD, "charge_cents": 800}],
        })
        shared, returned, other, _outside = initial["items"]
        self.action("assign", item_id=shared["id"], assignments=[{"person_id": alex}, {"person_id": bea}])
        self.action("assign", item_id=returned["id"], assignments=[{"person_id": alex}])
        self.action("item_review", item_id=returned["id"], returns=[
            {"id": "source", "quantity": 1, "status": "initiated", "expected_cents": 400},
        ])
        return initial, (alex, bea), other

    def test_preview_download_and_cancel_preserve_active_batch_then_confirm(self):
        _, (_alex, bea), other = self.ready_batch()
        self.action("assign", item_id=other["id"], assignments=[{"person_id": bea}])
        before = self.action("finalize", scope="whole", basis="net")["batch"]
        self.assertTrue(before["return_ledger"])

        incoming = {"name": "replacement.csv", "csv": REPLACEMENT}
        preview = self.json_request("/api/import/preview", body=incoming)
        self.assertEqual(preview["filename"], "replacement.csv")
        self.assertEqual((preview["start_date"], preview["end_date"]), ("2026-01-08", "2026-01-08"))
        self.assertEqual((preview["item_count"], preview["order_count"]), (1, 1))
        self.assertTrue(preview["requires_confirmation"])
        self.assertEqual(preview["batch_id"], before["id"])

        reports = self.csv_rows("items", scope="whole", basis="net")
        self.assertEqual({row["Item"] for row in reports}, {"Shared item", "Return item", "Other card item"})
        # Cancel leaves the preview unused. Neither previewing nor exporting writes to the batch.
        self.assertEqual(self.json_request("/api/state")["batch"], before)

        invalid = {**incoming, "csv": "wrong,columns\nmissing,A"}
        self.json_request("/api/import/preview", body=invalid, status=400)
        self.json_request("/api/import", body={**invalid, "confirmed_batch_id": before["id"]}, status=400)
        self.json_request("/api/import", body=incoming, status=400)
        self.assertEqual(self.json_request("/api/state")["batch"], before)

        after = self.json_request("/api/import", body={**incoming, "confirmed_batch_id": preview["batch_id"]})["batch"]
        self.assertNotEqual(after["id"], before["id"])
        self.assertEqual([item["title"] for item in after["items"]], ["Replacement item"])
        self.assertEqual(after["items"][0]["assignments"], [])
        self.assertEqual(after["people"], before["people"])
        self.assertEqual(after["return_ledger"], before["return_ledger"])

    def test_stale_replacement_confirmation_does_not_discard_a_newer_batch(self):
        original = self.upload()["batch"]
        incoming = {"name": "replacement.csv", "csv": REPLACEMENT}
        preview = self.json_request("/api/import/preview", body=incoming)
        newer = self.upload(REPLACEMENT.replace("Replacement item", "Newer batch"), confirmed_batch_id=original["id"])["batch"]
        self.json_request("/api/import", body={**incoming, "confirmed_batch_id": preview["batch_id"]}, status=400)
        self.assertEqual(self.json_request("/api/state")["batch"], newer)

    def test_single_person_assignment_can_undo_exact_previous_custom_split(self):
        initial, (alex, bea), _ = self.ready_batch()
        item_id = initial["items"][0]["id"]
        custom = [{"person_id": alex, "cents": 1001}, {"person_id": bea, "cents": 1999}]
        old = self.action("assign", item_id=item_id, assignments=custom)
        after = self.action("assign", item_id=item_id, assignments=[{"person_id": bea}])
        self.assertEqual(after["batch"]["items"][0]["assignments"], [{"person_id": bea}])
        self.assertEqual(after["batch"]["undo_type"], "assignment")
        restored = self.action("undo")
        self.assertEqual(restored["batch"]["items"][0]["assignments"], custom)
        self.assertEqual(restored["calculation"]["items"][item_id], old["calculation"]["items"][item_id])

    def test_report_preview_finalize_and_both_downloads_share_the_explicit_scope(self):
        _, (_alex, bea), other = self.ready_batch()
        def confirm_refund_check(batch):
            batch["cutoff"] = CUTOFF

        self.app.store.change(confirm_refund_check)
        browsing = {"card": VISA, "returns": "unaffected", "basis": "net", "search": "missing", "unassigned": "true"}
        filtered = {"scope": "filtered", **browsing}
        whole_range = {"scope": "whole", **browsing}

        whole_before = self.json_request("/api/report", query=whole_range)
        self.assertEqual((whole_before["item_count"], whole_before["order_count"], whole_before["unassigned_count"]), (3, 2, 1))
        self.assertEqual(whole_before["review_count"], 0)
        self.assertEqual((whole_before["card"], whole_before["returns"], whole_before["status"]), ("all", "all", "Draft"))
        whole_draft = self.csv_rows("items", **whole_range)
        self.assertEqual({row["Report Status"] for row in whole_draft}, {"Draft"})
        self.assertTrue(any(row["Item"] == "Other card item" and not row["Person"] for row in whole_draft))

        preview = self.json_request("/api/report", query=filtered)
        self.assertEqual((preview["item_count"], preview["order_count"], preview["unassigned_count"]), (1, 1, 0))
        self.assertEqual(sorted(preview["person_totals"].values()), [1500, 1500])
        self.assertEqual((preview["start_date"], preview["end_date"]), ("2026-01-03", "2026-01-04"))
        self.assertEqual(preview["cutoff"], CUTOFF)
        self.assertEqual((preview["card"], preview["returns"], preview["basis"], preview["status"]), (VISA, "unaffected", "net", "Reconciled"))
        self.assertFalse(preview["finalized"])
        self.action("finalize", **filtered)
        self.assertTrue(self.json_request("/api/report", query=filtered)["finalized"])
        self.assertFalse(self.json_request("/api/report", query=whole_range)["finalized"])

        items = self.csv_rows("items", **filtered)
        totals = self.csv_rows("totals", **filtered)
        self.assertEqual({row["Item"] for row in items}, {"Shared item"})
        self.assertEqual({row["Person"]: row["Allocated Net USD"] for row in totals}, {"Alex": "15.00", "Bea": "15.00"})
        for row in [*items, *totals]:
            self.assertEqual(
                (row["Report Status"], row["Orders From"], row["Orders Through"], row["Card Filter"], row["Return Filter"], row["Amount View"]),
                ("Reconciled", "2026-01-03", "2026-01-04", VISA, "unaffected", "net"),
            )
            self.assertEqual(row["Refund Evidence Through"], CUTOFF)

        self.action("reopen_draft")
        self.action("assign", item_id=other["id"], assignments=[{"person_id": bea}])
        self.action("finalize", **whole_range)
        self.assertTrue(self.json_request("/api/report", query=whole_range)["finalized"])
        whole_items = self.csv_rows("items", **whole_range)
        whole_totals = self.csv_rows("totals", **whole_range)
        self.assertEqual({row["Order ID"] for row in whole_items}, {FIRST, SECOND})
        self.assertEqual({row["Person"]: row["Allocated Net USD"] for row in whole_totals}, {"Alex": "21.00", "Bea": "23.00"})
        self.assertEqual(sorted(self.json_request("/api/report", query=whole_range)["person_totals"].values()), [2100, 2300])
        self.assertEqual({row["Card Filter"] for row in [*whole_items, *whole_totals]}, {"all"})

        before_credits = {**whole_range, "basis": "gross"}
        self.assertFalse(self.json_request("/api/report", query=before_credits)["finalized"])
        gross_totals = self.csv_rows("totals", **before_credits)
        self.assertEqual({row["Person"]: row["Allocated Net USD"] for row in gross_totals}, {"Alex": "25.00", "Bea": "23.00"})
        self.assertEqual({row["Allocated Refund USD"] for row in gross_totals}, {"0.00"})


if __name__ == "__main__":
    unittest.main()
