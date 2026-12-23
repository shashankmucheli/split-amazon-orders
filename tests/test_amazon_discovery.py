"""Offline verification of the Amazon history adapter and its checkpoints."""

from datetime import date, datetime, timezone
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from amazon_splitter.amazon import AmazonBridge, _discovered_order


def order(number, placed, **fields):
    return SimpleNamespace(
        order_number=f"111-0000000-{number:07d}",
        order_placed_date=placed,
        **fields,
    )


def history_page(items, cursor=None):
    return SimpleNamespace(items=items, cursor=cursor)


class AmazonDiscoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.bridge = AmazonBridge(self.directory)

    def test_history_pages_include_both_boundaries_across_years(self):
        next_page = {"start_index": 10, "time_filter": "year-2026", "order_filter": None}
        orders = Mock()
        orders.get_orders_page.side_effect = [
            history_page([order(1, date(2026, 1, 4)), order(2, date(2026, 1, 2))], next_page),
            history_page([order(3, date(2026, 1, 1))]),
            history_page([order(4, date(2025, 12, 30)), order(5, date(2025, 12, 29))]),
        ]
        checkpoint = Mock()
        with patch.object(self.bridge._stop, "wait", return_value=False):
            self.bridge._discover_pages(
                orders, date(2025, 12, 30), date(2026, 1, 2), 2026, None, "sample", checkpoint,
            )
        self.assertEqual(
            [call.kwargs for call in orders.get_orders_page.call_args_list],
            [{"limit": 1, "year": 2026}, {"limit": 1, "cursor": next_page}, {"limit": 1, "year": 2025}],
        )
        events = [call.args[0] for call in checkpoint.call_args_list]
        self.assertEqual(
            [event["orders"][0]["date"] for event in events],
            ["2026-01-02", "2026-01-01", "2025-12-30"],
        )
        self.assertTrue(all(len(event["orders"]) == 1 for event in events))
        self.assertEqual(events[0]["cursor"], {"year": 2026, "page": next_page, "account_key": "sample"})
        self.assertEqual(events[1]["cursor"], {"year": 2025, "page": None, "account_key": "sample"})
        self.assertTrue(events[-1]["complete"])
        self.assertIsNone(events[-1]["cursor"])

    def test_pause_checkpoints_current_page_before_resuming_the_next(self):
        start, end = date(2026, 1, 1), date(2026, 1, 2)
        next_page = {"start_index": 10, "time_filter": "year-2026", "order_filter": None}
        orders = Mock()
        orders.get_orders_page.side_effect = [
            history_page([order(1, start)], next_page),
            history_page([order(2, end)]),
        ]
        events = []
        with patch.object(self.bridge._stop, "wait", return_value=True):
            with self.assertRaises(InterruptedError):
                self.bridge._discover_pages(orders, start, end, 2026, None, "sample", events.append)
        self.assertEqual(len(events), 1)
        self.assertFalse(events[0]["complete"])
        cursor = events[0]["cursor"]
        self.bridge._discover_pages(orders, start, end, cursor["year"], cursor["page"], "sample", events.append)
        self.assertEqual(len(events), 2)
        self.assertTrue(events[1]["complete"])
        self.assertNotEqual(events[0]["orders"][0]["order_id"], events[1]["orders"][0]["order_id"])

    def test_connection_partition_persists_then_rotates_for_interactive_login(self):
        directory = self.directory / "amazon"
        directory.mkdir()
        (directory / "cookies.json").touch()  # Presence signal only; no real cookie is stored.
        with patch("amazon_splitter.amazon.find_spec", return_value=True):
            initial = AmazonBridge(self.directory)
            reopened = AmazonBridge(self.directory)
            key = initial.status()["account_key"]
            self.assertEqual(key, reopened.status()["account_key"])
            with patch("amazon_splitter.amazon.threading.Thread"):
                signing_in = reopened.start_login()
            self.assertNotEqual(key, signing_in["account_key"])
            self.assertEqual(signing_in["operation"], "login")
            next_process = AmazonBridge(self.directory)
            with self.assertRaisesRegex(ValueError, "earlier Amazon sign-in"):
                next_process.start_discovery("2026-01-01", "2026-01-02", {"account_key": key}, Mock())

    def test_history_summary_does_not_claim_a_reconciled_total(self):
        source = order(
            1, datetime(2026, 1, 2, 12, tzinfo=timezone.utc), grand_total=23.75,
            cancelled=True, items=[SimpleNamespace(title="Example", quantity=2, price=10)],
        )
        item = _discovered_order(source, date(2026, 1, 1), date(2026, 1, 3), "sample")
        self.assertTrue(item["canceled"])
        self.assertEqual(item["evidence"]["reported_total_cents"], 2375)
        self.assertNotIn("total_cents", item["evidence"])
        self.assertEqual(item["evidence"]["items"][0]["price_basis"], "unknown")
        self.assertEqual(item["evidence"]["status"], "partial")


if __name__ == "__main__":
    unittest.main()
