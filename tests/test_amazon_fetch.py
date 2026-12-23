"""Exercise the Amazon fetch worker pool with local, scheduled substitutes."""

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from amazon_splitter import amazon


FIRST, SECOND, THIRD, FOURTH = tuple(f"111-1234567-{number:07d}" for number in range(4))


class AmazonFetchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.bridge = amazon.AmazonBridge(self.directory)
        (self.directory / "amazon").mkdir(exist_ok=True)
        self.order_ids = [FIRST, SECOND, THIRD, FOURTH]
        self.bridge._update(phase="fetching", busy=True, total=len(self.order_ids), pending=len(self.order_ids))
        self.saved = []
        self.saved_lock = threading.Lock()
        interval = patch.object(amazon, "_ORDER_START_INTERVAL", 0)
        interval.start()
        self.addCleanup(interval.stop)

    def run_fetch(self, get_order, get_transactions):
        clients = [
            (SimpleNamespace(get_order=get_order), SimpleNamespace(get_transactions=get_transactions))
            for _ in range(2)
        ]
        self.bridge._fetch_orders(self.order_ids, self.save, clients)

    def save(self, order_id, observation):
        with self.saved_lock:
            self.saved.append((order_id, observation.copy()))

    def wait_for(self, event):
        if not event.wait(3):
            raise AssertionError("The expected concurrent request did not run.")

    def test_fetch_verifies_once_and_uses_independent_cookie_jars(self):
        primary, secondary = Mock(), Mock()
        primary.check_session.return_value = True
        copied_cookies = primary.session.cookies.copy.return_value
        order_client, payment_client = Mock(), Mock()

        def finish_fetch(order_ids, save, clients):
            self.assertEqual(order_ids, self.order_ids)
            self.assertEqual(len(clients), 2)
            save(FIRST, {"status": "ok"})

        self.bridge._update(account_key="sample-account")
        connectors = {
            "amazonorders.orders": SimpleNamespace(AmazonOrders=order_client),
            "amazonorders.transactions": SimpleNamespace(AmazonTransactions=payment_client),
        }
        with patch.dict(sys.modules, connectors), patch.object(amazon, "_session", side_effect=[primary, secondary]) as sessions:
            with patch.object(self.bridge, "_fetch_orders", side_effect=finish_fetch):
                self.bridge._fetch(self.order_ids, self.save)

        primary.check_session.assert_called_once_with(verify=True)
        secondary.check_session.assert_not_called()
        order_client.assert_any_call(primary)
        order_client.assert_any_call(secondary)
        payment_client.assert_any_call(primary)
        payment_client.assert_any_call(secondary)
        self.assertIs(secondary.session.cookies, copied_cookies)
        self.assertIsNot(secondary.session.cookies, primary.session.cookies)
        self.assertFalse(sessions.call_args_list[1].kwargs["persist_cookies"])
        primary.session.close.assert_called_once()
        secondary.session.close.assert_called_once()
        self.assertEqual(self.saved, [(FIRST, {"status": "ok", "account_key": "sample-account"})])
        self.assertEqual(self.bridge.status()["phase"], "complete")
        self.assertFalse(self.bridge.status()["busy"])

    def test_two_workers_spread_orders_and_checkpoint_before_payment(self):
        simultaneous_orders = threading.Barrier(2, timeout=3)
        started = []

        def get_order(order_id):
            started.append(order_id)
            if order_id in (FIRST, SECOND):
                simultaneous_orders.wait()
            return SimpleNamespace(order_number=order_id)

        def get_transactions(order_id):
            with self.saved_lock:
                checkpoint, = [evidence for key, evidence in self.saved if key == order_id]
            self.assertTrue(checkpoint["in_progress"])
            return []

        self.run_fetch(get_order, get_transactions)

        self.assertCountEqual(started, self.order_ids)
        self.assertEqual(set(started[:2]), {FIRST, SECOND})
        self.assertCountEqual(
            [(order, evidence["status"]) for order, evidence in self.saved],
            [(order, status) for order in self.order_ids for status in ("partial", "ok")],
        )
        state = self.bridge.status()
        self.assertEqual((state["completed"], state["failed"], state["pending"]), (4, 0, 0))

    def test_rate_limit_stops_queue_and_survives_late_success_and_restart(self):
        first_payment_started = threading.Event()
        rate_limit_recorded = threading.Event()
        started = []

        def reject_request():
            self.wait_for(first_payment_started)
            raise amazon.RetryLater(45)

        def get_order(order_id):
            started.append(order_id)
            if order_id == SECOND:
                try:
                    return self.bridge._fetch_request(reject_request)
                finally:
                    rate_limit_recorded.set()
            return self.bridge._fetch_request(lambda: SimpleNamespace(order_number=order_id))

        def finish_payment():
            first_payment_started.set()
            self.wait_for(rate_limit_recorded)
            return []

        with self.assertRaises(amazon.RetryLater):
            self.run_fetch(get_order, lambda order_id: self.bridge._fetch_request(finish_payment))

        self.assertCountEqual(started, [FIRST, SECOND])
        self.assertEqual([(order, row["status"]) for order, row in self.saved], [(FIRST, "partial"), (FIRST, "ok")])
        self.assertEqual(self.bridge.status()["pending"], 3)
        retry_at = self.bridge.status()["retry_at"]
        self.assertIsNotNone(retry_at)
        self.assertEqual(amazon.AmazonBridge(self.directory).status()["retry_at"], retry_at)

    def test_manual_pause_keeps_in_flight_evidence_and_skips_next_request(self):
        second_detail_started = threading.Event()
        paused = threading.Event()
        payment_orders = []

        def complete_detail(order_id):
            if order_id == SECOND:
                second_detail_started.set()
                self.wait_for(paused)
            return SimpleNamespace(order_number=order_id)

        def get_transactions(order_id):
            def complete_payment():
                payment_orders.append(order_id)
                self.wait_for(second_detail_started)
                self.bridge.pause()
                paused.set()
                return []

            return self.bridge._fetch_request(complete_payment)

        with self.assertRaises(InterruptedError):
            self.run_fetch(
                lambda order_id: self.bridge._fetch_request(lambda: complete_detail(order_id)),
                get_transactions,
            )

        self.assertEqual(payment_orders, [FIRST])
        self.assertCountEqual(
            [(order, evidence["status"]) for order, evidence in self.saved],
            [(FIRST, "partial"), (FIRST, "ok"), (SECOND, "partial")],
        )
        state = self.bridge.status()
        self.assertEqual((state["completed"], state["failed"], state["pending"]), (1, 0, 3))
        self.assertIsNone(state["retry_at"])


if __name__ == "__main__":
    unittest.main()
