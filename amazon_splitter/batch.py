"""Import the item CSV and persist the active batch."""

import csv
import hashlib
import io
import json
import re
from copy import deepcopy
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4


ORDER_ID = re.compile(r"(?:[0-9]{3}|D[0-9]{2})-[0-9]{7}-[0-9]{7}")
PRICE = re.compile(r"\$?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)\.[0-9]{2}")
REQUIRED_COLUMNS = {"order id", "order date", "description", "quantity", "price"}
ASIN = re.compile(r"[a-z0-9]{10}", re.IGNORECASE | re.ASCII)
PRODUCT_PATH = re.compile(r"/(?:dp|gp/product|product)/([a-z0-9]{10})(?=/|$)", re.IGNORECASE | re.ASCII)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def category_group(category):
    return category.split("›", 1)[0].strip() or "Uncategorized"


def amazon_product_url(link=None, asin=None):
    """Return the product page using a known Amazon link or its catalog ID."""
    try:
        source = urlsplit(link.strip()) if isinstance(link, str) else None
    except ValueError:
        source = None
    if source and (
        (source.scheme == "https" and source.netloc.lower() in {"www.amazon.com", "amazon.com"})
        or (not source.scheme and not source.netloc and source.path.startswith("/"))
    ):
        match = PRODUCT_PATH.search(source.path)
        if match:
            asin = match.group(1)
    if isinstance(asin, str) and ASIN.fullmatch(asin.strip()):
        return f"https://www.amazon.com/dp/{asin.strip().upper()}"
    return None


def empty_batch():
    return {
        "id": None,
        "name": None,
        "source": None,
        "source_key": None,
        "account_key": None,
        "filename": None,
        "available_start": None,
        "available_end": None,
        "start_date": None,
        "end_date": None,
        "cutoff": None,
        "saved_at": None,
        "finalized": False,
        "finalized_scope": None,
        "people": [],
        "groups": [],
        "items": [],
        "orders": {},
        "fetch_pending": [],
        "errors": [],
        "undo": None,
        "undo_type": None,
        "return_ledger": {},
        "refund_routes": {},
    }


def date_value(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Enter dates in YYYY-MM-DD format.")
    return date.fromisoformat(value).isoformat()


def return_hint(status, delivered):
    if "refund issued" in status or status == "refunded":
        return "issued"
    if "return complete" in status or "return completed" in status:
        return "complete"
    if "return received" in status:
        return "received"
    if re.search(r"\breturn (?:started|requested|initiated)\b", status):
        return "initiated"
    return "complete" if delivered.lower() == "returned" else None


def import_batch(name, data):
    reader = csv.DictReader(io.StringIO(data.lstrip("\ufeff"), newline=""), strict=True)
    if not reader.fieldnames:
        raise ValueError("The file needs a header with Amazon item columns.")
    reader.fieldnames = [heading.strip().lower() for heading in reader.fieldnames]
    if len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError("The CSV has duplicate column headings.")
    missing = REQUIRED_COLUMNS.difference(reader.fieldnames)
    if missing:
        raise ValueError("Missing CSV columns: " + ", ".join(sorted(missing)))

    batch = empty_batch()
    fingerprint = hashlib.sha256(data.lstrip("\ufeff").encode("utf-8")).hexdigest()
    batch["source"] = "csv"
    batch["source_key"] = fingerprint
    batch["filename"] = Path(name).name[:240] or "Amazon orders.csv"
    for index, row in enumerate(reader, start=1):
        if None in row or any(value is None for value in row.values()):
            batch["errors"].append({"line": reader.line_num, "message": "Column count differs from the header."})
            continue
        row = {key: value.strip() for key, value in row.items()}
        try:
            item = parse_row(fingerprint, index, row)
        except ValueError as error:
            batch["errors"].append({"line": reader.line_num, "message": str(error)})
            continue
        batch["items"].append(item)
        batch["orders"].setdefault(item["order_id"], {})

    if not batch["items"]:
        raise ValueError("The CSV has no usable item rows.")
    batch["available_start"] = batch["start_date"] = min(item["date"] for item in batch["items"])
    batch["available_end"] = batch["end_date"] = max(item["date"] for item in batch["items"])
    return batch


def parse_row(fingerprint, index, row):
    order_id = row["order id"]
    if not ORDER_ID.fullmatch(order_id) or not row["description"]:
        raise ValueError("Missing item description or valid Amazon order ID.")
    placed = date_value(row["order date"])
    if not row["quantity"].isascii() or not row["quantity"].isdigit() or len(row["quantity"]) > 8:
        raise ValueError("Item quantity must be a positive whole number.")
    quantity = int(row["quantity"])
    if quantity <= 0:
        raise ValueError("Item quantity must be a positive whole number.")
    price = row["price"]
    source_cents = int(Decimal(price.lstrip("$").replace(",", "")) * 100) if PRICE.fullmatch(price) else None
    status = row.get("shipping status", "").lower()
    return_canceled = bool(re.search(r"\breturn(?: (?:was|is|has been))? cancell?ed\b", status))
    category = row.get("category", "")
    return {
        "id": f"{fingerprint}-{index}",
        "order_id": order_id,
        "date": placed,
        "title": row["description"],
        "asin": row.get("asin", ""),
        "product_url": amazon_product_url(row.get("item url"), row.get("asin")),
        "quantity": quantity,
        "source_cents": source_cents,
        "category": category,
        "category_group": category_group(category),
        "order_url": f"https://www.amazon.com/your-orders/order-details?orderID={order_id}",
        "shipment_id": row.get("shipment id", ""),
        "return_hint": None if return_canceled else return_hint(status, row.get("delivered", "")),
        "canceled": not return_canceled and bool(re.search(r"\bcancell?ed\b", status)),
        "assignments": [],
        "returns": [],
    }


def selected_items(batch):
    start, end = batch["start_date"], batch["end_date"]
    if not start or not end:
        return []
    return [item for item in batch["items"] if start <= item["date"] <= end]


class BatchNotFoundError(ValueError):
    """The requested saved batch does not exist."""


class BatchStore:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = directory / "batch.sqlite3"
        self.path.touch(mode=0o600, exist_ok=True)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS saved_batches "
                "(id TEXT PRIMARY KEY, state TEXT NOT NULL, start_date TEXT, end_date TEXT)"
            )
            self._index_date_ranges(connection)
            connection.execute("CREATE TABLE IF NOT EXISTS selected_batch (slot INTEGER PRIMARY KEY, batch_id TEXT)")
            if not connection.execute("SELECT 1 FROM selected_batch WHERE slot = 1").fetchone():
                legacy_table = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'active_batch'"
                ).fetchone()
                row = connection.execute("SELECT state FROM active_batch WHERE id = 1").fetchone() if legacy_table else None
                legacy = json.loads(row[0]) if row else empty_batch()
                if legacy.get("id"):
                    legacy["source"] = "csv"
                    legacy["source_key"] = legacy["id"]
                    legacy["name"] = legacy.get("filename") or "Saved orders"
                    for credit in legacy.get("return_ledger", {}).values():
                        if any(item["id"] == credit.get("item_id") for item in legacy["items"]):
                            credit.setdefault("batch_id", legacy["id"])
                    self.write(connection, legacy)
                connection.execute("INSERT INTO selected_batch VALUES (1, ?)", (legacy.get("id"),))

    @staticmethod
    def _index_date_ranges(connection):
        columns = {row[1] for row in connection.execute("PRAGMA table_info(saved_batches)")}
        missing = {"start_date", "end_date"} - columns
        if missing:
            for column in sorted(missing):
                connection.execute(f"ALTER TABLE saved_batches ADD COLUMN {column} TEXT")
            dates = []
            for batch_id, state in connection.execute("SELECT id, state FROM saved_batches"):
                batch = json.loads(state)
                dates.append((batch.get("start_date"), batch.get("end_date"), batch_id))
            connection.executemany("UPDATE saved_batches SET start_date = ?, end_date = ? WHERE id = ?", dates)
        connection.execute("CREATE INDEX IF NOT EXISTS saved_batches_dates ON saved_batches (end_date, start_date)")

    def connect(self):
        import sqlite3

        return sqlite3.connect(self.path, timeout=10)

    @staticmethod
    def read(connection, batch_id=None):
        if batch_id is None:
            selected = connection.execute("SELECT batch_id FROM selected_batch WHERE slot = 1").fetchone()
            batch_id = selected[0] if selected else None
        row = connection.execute("SELECT state FROM saved_batches WHERE id = ?", (batch_id,)).fetchone()
        return {**empty_batch(), **json.loads(row[0])} if row else empty_batch()

    @staticmethod
    def write(connection, batch):
        connection.execute(
            "INSERT INTO saved_batches (id, state, start_date, end_date) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET state=excluded.state, "
            "start_date=excluded.start_date, end_date=excluded.end_date",
            (batch["id"], json.dumps(batch, ensure_ascii=False), batch.get("start_date"), batch.get("end_date")),
        )

    @staticmethod
    def read_all(connection):
        return [{**empty_batch(), **json.loads(row[0])} for row in connection.execute(
            "SELECT state FROM saved_batches"
        )]

    def load(self, batch_id=None):
        with closing(self.connect()) as connection:
            return self.read(connection, batch_id)

    def all(self):
        with closing(self.connect()) as connection:
            return self.read_all(connection)

    def duplicate_snapshot(self, batch_id):
        """Read one batch and its date overlaps from the same saved snapshot."""
        if not isinstance(batch_id, str) or not batch_id:
            raise ValueError("Choose a saved batch.")
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN")
            batch = self.read(connection, batch_id)
            if not batch["id"]:
                raise BatchNotFoundError("That batch could not be found.")
            overlaps = connection.execute(
                "SELECT state FROM saved_batches WHERE end_date >= ? AND start_date <= ? AND id != ?",
                (batch["start_date"], batch["end_date"], batch_id),
            )
            return batch, [{**empty_batch(), **json.loads(state)} for (state,) in overlaps]

    def open(self, batch_id):
        if not isinstance(batch_id, str) or not batch_id:
            raise ValueError("Choose a saved batch.")
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            batch = self.read(connection, batch_id)
            if not batch["id"]:
                raise BatchNotFoundError("That batch could not be found.")
            connection.execute("UPDATE selected_batch SET batch_id = ? WHERE slot = 1", (batch_id,))
            return batch

    def delete(self, batch_id):
        if not isinstance(batch_id, str) or not batch_id:
            raise ValueError("Choose a saved batch.")
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            deleted = connection.execute("DELETE FROM saved_batches WHERE id = ?", (batch_id,))
            if not deleted.rowcount:
                raise BatchNotFoundError("That batch could not be found.")
            connection.execute("UPDATE selected_batch SET batch_id = NULL WHERE slot = 1 AND batch_id = ?", (batch_id,))
            return self.read(connection)

    def create(self, candidate, prepare):
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            active = self.read(connection)
            batches = self.read_all(connection)
            batch = deepcopy(candidate)
            suggested = prepare(batch, active, batches)
            if suggested is not None:
                connection.execute("UPDATE selected_batch SET batch_id = ? WHERE slot = 1", (suggested["id"],))
                return suggested
            batch["id"] = uuid4().hex
            batch["saved_at"] = now()
            self.write(connection, batch)
            connection.execute("UPDATE selected_batch SET batch_id = ? WHERE slot = 1", (batch["id"],))
            return batch

    def change(self, mutate, *, batch_id=None, prepare=None, related=None):
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            batch = self.read(connection, batch_id)
            if batch_id is not None and not batch["id"]:
                raise BatchNotFoundError("That batch could not be found.")
            if prepare is not None:
                prepare(batch, self.read_all(connection))
            updated = mutate(batch)
            if updated is not None:
                batch = updated
            if batch["id"]:
                batch["saved_at"] = now()
                if related is not None:
                    for linked in related(batch, self.read_all(connection)):
                        linked["saved_at"] = batch["saved_at"]
                        self.write(connection, linked)
                self.write(connection, batch)
            return batch
