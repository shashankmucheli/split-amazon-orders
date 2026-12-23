"""Persist signed-in order history discovery before it becomes a saved batch."""

import json
from contextlib import closing
from datetime import date, timedelta
from hashlib import sha256
from threading import RLock
from uuid import uuid4

from .batch import category_group, date_value, empty_batch


def discovery_dates(payload, today=None):
    preset = payload.get("preset")
    if preset is not None:
        if str(preset) not in ("7", "30", "90"):
            raise ValueError("Choose 7, 30, or 90 days, or enter a custom range.")
        today = today or date.today()
        return (today - timedelta(days=int(preset) - 1)).isoformat(), today.isoformat()
    start = date_value(payload.get("start_date"))
    end = date_value(payload.get("end_date"))
    if start > end:
        raise ValueError("The end date must be on or after the start date.")
    return start, end


def history_batch(draft):
    """Convert a discovery checkpoint into the same state as a CSV import."""
    start, end = draft["start_date"], draft["end_date"]
    result = empty_batch()
    result.update(
        source="amazon", source_key=draft.get("account_key"),
        account_key=draft.get("account_key"), filename="Amazon order history",
        start_date=start, end_date=end, available_start=start, available_end=end,
        discovery_complete=draft["complete"], creation_key=draft["id"],
    )
    for order_id, order in draft["orders"].items():
        evidence = dict(order["evidence"])
        result["orders"][order_id] = {"evidence": evidence}
        seed = sha256(
            f"{draft.get('account_key') or ''}|amazon.com|{order_id}".encode("utf-8")
        ).hexdigest()
        remote_items = evidence.get("items") or []
        for ordinal, line in enumerate(remote_items or [{}], start=1):
            quantity = line.get("quantity")
            valid_quantity = type(quantity) is int and quantity > 0
            placeholder = not line.get("title") or not valid_quantity
            status = str(line.get("return_hint") or "").lower()
            price = line.get("price_cents")
            source_cents = price if not placeholder and type(price) is int and price >= 0 else None
            category = line.get("category") or ""
            result["items"].append({
                "id": f"{seed}-{ordinal}",
                "order_id": order_id,
                "date": order["date"],
                "title": line.get("title") or "Item details needed",
                "asin": line.get("asin") or "",
                "product_url": line.get("product_url"),
                "quantity": quantity if valid_quantity else 1,
                "source_cents": source_cents,
                "category": category,
                "category_group": category_group(category),
                "order_url": f"https://www.amazon.com/your-orders/order-details?orderID={order_id}",
                "shipment_id": line.get("shipment_id") or "",
                "return_hint": status if status in ("initiated", "received", "complete", "issued") else None,
                "canceled": order.get("canceled") is True,
                "placeholder": placeholder,
                "assignments": [],
                "returns": [],
            })
    return result


class Discovery:
    """A single recoverable import preview, separate from saved workspaces."""

    def __init__(self, app):
        self.app = app
        self.bridge = app.bridge
        self.lock = RLock()
        with closing(self.app.store.connect()) as connection, connection:
            connection.execute("CREATE TABLE IF NOT EXISTS amazon_discovery (id INTEGER PRIMARY KEY, state TEXT NOT NULL)")

    def _load(self):
        with closing(self.app.store.connect()) as connection:
            return self._read(connection)

    @staticmethod
    def _read(connection):
        row = connection.execute("SELECT state FROM amazon_discovery WHERE id = 1").fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _write(connection, draft):
        if draft is None:
            connection.execute("DELETE FROM amazon_discovery WHERE id = 1")
        else:
            connection.execute(
                "INSERT INTO amazon_discovery (id, state) VALUES (1, ?) "
                "ON CONFLICT(id) DO UPDATE SET state=excluded.state",
                (json.dumps(draft, ensure_ascii=False),),
            )

    def _save(self, draft, *, expected_id=None):
        with closing(self.app.store.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if expected_id is not None and (self._read(connection) or {}).get("id") != expected_id:
                return
            self._write(connection, draft)

    def state(self):
        draft = self._load()
        bridge = self.bridge.status()
        busy = bool(bridge.get("busy"))
        same_connection = bool(draft and draft.get("account_key") == bridge.get("account_key"))
        discovering = busy and bridge.get("operation") == "discovery" and same_connection
        public = {
            "phase": "discovering" if discovering else "idle",
            "busy": busy,
            "complete": False,
            "available": bool(bridge.get("available")),
            "connected": bool(bridge.get("connected")),
            "message": bridge.get("message") or "",
            "retry_at": bridge.get("retry_at"),
            "order_count": 0,
            "item_count": 0,
            "orders": [],
        }
        if not draft:
            return public
        orders = sorted(draft["orders"].values(), key=lambda item: (item["date"], item["order_id"]), reverse=True)
        summaries = []
        for order in orders:
            items = order["evidence"].get("items") or []
            summaries.append({
                "order_id": order["order_id"],
                "date": order["date"],
                "title": items[0].get("title") if items else None,
                "item_count": len(items) if items else None,
            })
        public.update(
            discovery_id=draft["id"],
            start_date=draft["start_date"], end_date=draft["end_date"],
            order_count=len(summaries), item_count=sum(row["item_count"] or 0 for row in summaries),
            orders=summaries, complete=draft["complete"], skipped=draft.get("skipped", 0),
            connection_changed=not same_connection,
        )
        if draft["complete"]:
            message = "Order search complete." if orders else "No orders found for these dates."
            if public["skipped"]:
                message += f" Amazon returned {public['skipped']} records without usable order details."
            public.update(phase="complete", message=message)
            if orders:
                public["preview"] = self.app.preview_batch(history_batch(draft))
        elif not discovering:
            public["phase"] = "paused"
            if not same_connection:
                public["message"] = "Amazon sign-in changed. Start this date range again to use the current connection."
            elif bridge.get("operation") != "discovery":
                public["message"] = "Order discovery is incomplete. Resume when you are ready."
        return public

    def start(self, payload):
        start, end = discovery_dates(payload)
        with self.lock:
            status = self.bridge.status()
            if not status.get("available") or not status.get("connected"):
                raise RuntimeError(status.get("message") or "Sign in to Amazon before searching your orders.")
            if status.get("busy"):
                raise RuntimeError("Wait for the current Amazon action to finish.")
            account = status.get("account_key")
            draft = self._load()
            if not draft or (draft["start_date"], draft["end_date"], draft.get("account_key")) != (start, end, account):
                draft = {
                    "id": uuid4().hex, "account_key": account, "start_date": start, "end_date": end,
                    "cursor": None, "orders": {}, "complete": False, "skipped": 0,
                }
                self._save(draft)
            if draft["complete"]:
                return self.state()
            token = draft["id"]

            def checkpoint(page):
                with closing(self.app.store.connect()) as connection, connection:
                    connection.execute("BEGIN IMMEDIATE")
                    current = self._read(connection)
                    if not current or current["id"] != token:
                        return
                    for order in page.get("orders", []):
                        if start <= order["date"] <= end:
                            evidence = dict(order.get("evidence") or {})
                            if account:
                                evidence["account_key"] = account
                            current["orders"][order["order_id"]] = {**order, "evidence": evidence}
                    current["cursor"] = page.get("cursor")
                    current["complete"] = page.get("complete") is True
                    current["skipped"] += page.get("skipped", 0)
                    self._write(connection, current)

            self.bridge.start_discovery(start, end, draft.get("cursor"), checkpoint)
            return self.state()

    def cancel(self):
        with self.lock:
            status = self.bridge.status()
            if status.get("busy") and status.get("operation") == "discovery":
                self.bridge.pause()
            self._save(None)
            return self.state()

    def commit(self, payload):
        with self.lock:
            draft = self._load()
            if not draft or not draft["complete"] or not draft["orders"]:
                raise ValueError("Finish discovering at least one order before creating the batch.")
            for key, recorded in (("discovery_id", draft["id"]), ("start_date", draft["start_date"]), ("end_date", draft["end_date"])):
                if key in payload and payload[key] != recorded:
                    raise ValueError("The order history preview changed. Review the current preview before creating a batch.")
            result = self.app.create_batch(history_batch(draft), payload)
            self._save(None, expected_id=draft["id"])
            return result
