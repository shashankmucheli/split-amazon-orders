"""Run the purchase workspace inside a browser Python worker."""

import base64
import binascii
import csv
import hashlib
import io
import json
import re
import zipfile
from collections import defaultdict
from copy import deepcopy
from pathlib import PurePosixPath
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from .app import Splitter, item_for, row_value, same_marketplace, text_value
from .batch import (
    ASIN, ORDER_ID, REQUIRED_COLUMNS, BatchNotFoundError, category_group,
    date_value, empty_batch, import_batch, now, parse_row, selected_items,
)
from .finance import CANCELED_RETURNS


MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 1024
MAX_ROWS = 100_000
MAX_WARNINGS = 100
EXACT_USD = re.compile(r"\$?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?\Z")
LOCAL_FIELDS = {"account_key", "errors", "fetch_pending", "refund_routes"}
ORDERS_FILE = re.compile(r"(?:order[ _]?history|retail\.orderhistory(?:\.\d+)+)\.csv", re.I)
REFUNDS_FILE = re.compile(
    r"(?:refund[ _]?details|retail\.(?:ordersreturned\.payments|customerreturns)(?:\.\d+)+)\.csv", re.I
)
EXPORT_SUBARCHIVE = re.compile(
    r"(?:your[ _-]+(?:amazon[ _-]+)?orders|your[ _-]+returns(?:[ _&-]+refunds)?"
    r"|retail\.(?:orderhistory|ordersreturned\.payments|customerreturns)(?:\.\d+)+)\.zip", re.I
)
CARD_LABEL = re.compile(
    r"(?P<label>american express|amex|mastercard|visa|discover|credit ?card|debit ?card)"
    r"(?:[\s-]+(?:ending(?: in)?[\s-]+|(?:[xX*•][\s-]*)+)?(?P<last4>[0-9]{4}))?\Z", re.I
)
REFUND_AMOUNT_COLUMNS = ("refund amount", "refunded amount", "amount refunded", "amountrefunded")
BROWSER_ACTIONS = {
    "open_batch", "rename_batch", "delete_batch", "set_dates", "set_people", "assign",
    "bulk_assign", "clear_assignments", "plan_return", "undo", "item_review", "order_review",
    "acknowledge_return", "finalize", "trim_batch", "reopen_draft",
}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def public_batch(batch):
    return {key: value for key, value in batch.items() if key not in LOCAL_FIELDS}


class BrowserStore:
    """Use owner-scoped records provided by the browser for one workspace operation."""

    def __init__(self, batches, active_id):
        self.records = {
            record["id"]: {**empty_batch(), **deepcopy(public_batch(record))}
            for record in batches
        }
        self.active_id = active_id if active_id in self.records else None
        self.changed = {}

    def load(self, batch_id=None):
        key = self.active_id if batch_id is None else batch_id
        return deepcopy(self.records.get(key, empty_batch()))

    def all(self):
        return deepcopy(list(self.records.values()))

    def open(self, batch_id):
        batch = self.load_existing(batch_id)
        self.active_id = batch_id
        return batch

    def delete(self, batch_id):
        self.load_existing(batch_id)
        del self.records[batch_id]
        self.changed[batch_id] = {"id": batch_id, "delete": True}
        if self.active_id == batch_id:
            self.active_id = None
        return self.load()

    def load_existing(self, batch_id):
        if not isinstance(batch_id, str) or batch_id not in self.records:
            raise BatchNotFoundError("That batch could not be found.")
        return self.load(batch_id)

    def duplicate_snapshot(self, batch_id):
        batch = self.load_existing(batch_id)
        others = [
            other for other in self.all()
            if other["id"] != batch_id and other["start_date"] <= batch["end_date"]
            and batch["start_date"] <= other["end_date"]
        ]
        return batch, others

    def persist(self, batch):
        batch_id = batch["id"]
        if batch_id in self.records and public_batch(self.records[batch_id]) == public_batch(batch):
            return
        batch["saved_at"] = now()
        self.records[batch_id] = deepcopy(batch)
        self.changed[batch_id] = {"id": batch_id, "batch": deepcopy(public_batch(batch))}

    def create(self, candidate, prepare):
        batch = deepcopy(candidate)
        same = prepare(batch, self.load(), self.all())
        if same is not None:
            return self.open(same["id"])
        batch["id"] = self.active_id = uuid4().hex
        self.persist(batch)
        return deepcopy(batch)

    def change(self, mutate, *, batch_id=None, prepare=None):
        batch = self.load() if batch_id is None else self.load_existing(batch_id)
        if prepare is not None:
            prepare(batch, self.all())
        result = mutate(batch)
        if result is not None:
            batch = result
        if batch["id"]:
            self.persist(batch)
        return batch


class BrowserWorkspace(Splitter):
    def __init__(self, store):
        self.store = store
        self.bridge = self

    @staticmethod
    def status():
        return {"available": False, "message": "Import Amazon order files on this device."}

    @staticmethod
    def set_dates(batch, payload):
        Splitter.set_dates(batch, payload)
        if batch["id"] and (
            batch["start_date"] < batch["available_start"] or batch["end_date"] > batch["available_end"]
        ):
            raise ValueError("Import additional purchase dates as a new batch.")

    @staticmethod
    def item_review(batch, payload):
        item = item_for(batch, payload.get("item_id"))
        before = {event["id"]: deepcopy(event) for event in item["returns"]}
        if "quantity" in payload:
            quantity = payload["quantity"]
            if type(quantity) is not int or not 1 <= quantity <= 99_999_999:
                raise ValueError("Enter a positive whole quantity.")
            if not item.get("placeholder") and quantity != item["quantity"]:
                raise ValueError("Only an unknown purchased quantity can be confirmed.")
            item["quantity"] = quantity
            item["placeholder"] = False
        if "category" in payload:
            category = payload["category"]
            if not isinstance(category, str) or len(category.strip()) > 400:
                raise ValueError("Enter a category of up to 400 characters or leave it blank.")
            category = category.strip()
            item.update(category=category, category_group=category_group(category))
            payload = {key: value for key, value in payload.items() if key != "category"}
        Splitter.item_review(batch, payload)
        order = batch["orders"][item["order_id"]]
        pending = order.get("refund_review", [])
        for event in item["returns"]:
            old = before.get(event["id"], {})
            if old.get("source_refs"):
                event["source_refs"] = old["source_refs"]
            if event != old and event["status"] == "issued":
                matches = [
                    row for row in pending
                    if row["amount_cents"] == event.get("issued_cents")
                    and (not row["asin"] or row["asin"] == (item.get("asin") or "").upper())
                    and compatible_quantity(row["quantity"], event["quantity"])
                ]
                if len(matches) == 1:
                    record = matches[0]
                    event["source_refs"] = sorted(set(event.get("source_refs", [])) | {record["ref"]})
                    pending.remove(record)
        if not pending:
            order.pop("refund_review", None)

    def import_preview(self, payload, *, save=False):
        batch, refunds = read_order_source(payload)
        if "start_date" in payload or "end_date" in payload:
            self.set_dates(batch, payload)
        preview_rows = selected_items(batch)
        batch["items"] = preview_rows
        order_ids = {item["order_id"] for item in preview_rows}
        batch["orders"] = {key: batch["orders"][key] for key in order_ids}
        # Fingerprints and stable row IDs describe the projected business data.
        rekey(batch)
        if not save:
            summary = apply_refund_records(order_ids, refunds, batch, self.store.all())
            preview = self.preview_batch(batch)
            preview["errors"] = [*preview["errors"], *summary["warnings"]][:MAX_WARNINGS]
            preview["order_ids"] = sorted(order_ids)
            return preview
        batch["available_start"] = batch["start_date"]
        batch["available_end"] = batch["end_date"]
        result = self.create_batch(batch, {**payload, "new_batch": True})
        if refunds:
            current = self.store.load()
            summary = self.import_refunds(refunds, current, apply=True)
            result = self.state()
            result["refund_import"] = summary
        return result

    def import_refunds(self, refunds, current, *, apply):
        if not current["id"]:
            raise ValueError("Open a batch before importing refunds.")
        order_ids = {item["order_id"] for item in selected_items(current)}
        other_batches = [batch for batch in self.store.all() if batch["id"] != current["id"]]
        summary = apply_refund_records(order_ids, refunds, current, other_batches)
        if apply:
            for batch in [current, *other_batches]:
                self.store.persist(batch)
        return summary


def rekey(batch):
    keys = (
        "order_id", "date", "title", "asin", "quantity", "source_cents",
        "source_price_basis", "category", "shipment_id", "return_hint", "canceled",
    )
    projected = [
        [item.get(key) for key in keys]
        for item in batch["items"]
    ]
    batch["source_key"] = digest(["orders-v1", projected, batch["orders"]])
    repeats = defaultdict(int)
    for item, fields in zip(batch["items"], projected):
        identity = digest(fields)
        repeats[identity] += 1
        item["id"] = f"{identity}-{repeats[identity]}"


def table_rows(text):
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
    if not reader.fieldnames:
        raise ValueError("The selected CSV has no header.")
    reader.fieldnames = [heading.strip().casefold() for heading in reader.fieldnames]
    if len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError("The selected CSV contains duplicate column names.")
    if len(reader.fieldnames) > 150:
        raise ValueError("The selected CSV contains too many columns.")
    return reader


def rows(reader):
    for index, raw in enumerate(reader, start=1):
        if index > MAX_ROWS:
            raise ValueError("The export contains too many rows. Choose a smaller order or refund file.")
        yield reader.line_num, (
            {key: value.strip() for key, value in raw.items()}
            if None not in raw and None not in raw.values() else None
        )


def read_source(payload):
    text = payload.get("csv")
    if isinstance(text, str) and text.strip():
        if len(text.encode()) > MAX_FILE_BYTES:
            raise ValueError("Choose a file smaller than 32 MB.")
        return [("table", text)]
    archive = payload.get("archive")
    if not isinstance(archive, str) or len(archive) > (MAX_FILE_BYTES * 4 // 3) + 4:
        raise ValueError("Choose an Amazon CSV or ZIP export smaller than 32 MB.")
    try:
        binary = base64.b64decode(archive, validate=True)
        if len(binary) > MAX_FILE_BYTES:
            raise ValueError("Choose a file smaller than 32 MB.")
        return list(archive_tables(binary))
    except (binascii.Error, zipfile.BadZipFile, UnicodeDecodeError, RuntimeError, NotImplementedError) as exc:
        raise ValueError("The Amazon ZIP export could not be read.") from exc


def archive_tables(binary):
    """Read only recognized CSV entries in memory, with limits across nesting."""
    remaining = MAX_FILE_BYTES
    entries = MAX_ARCHIVE_ENTRIES
    read_tables = set()

    def visit(contents, depth):
        nonlocal remaining, entries
        with zipfile.ZipFile(io.BytesIO(contents)) as archive:
            entries -= len(archive.infolist())
            if entries < 0:
                raise ValueError("The Amazon ZIP export has too many entries.")
            seen = set()
            for member in archive.infolist():
                name = PurePosixPath(member.filename.replace("\\", "/")).name
                nested = depth < 2 and EXPORT_SUBARCHIVE.fullmatch(name)
                kind = "orders" if ORDERS_FILE.fullmatch(name) else "refunds" if REFUNDS_FILE.fullmatch(name) else None
                if member.is_dir() or not (kind or nested):
                    continue
                if member.filename in seen:
                    raise ValueError("The Amazon ZIP export contains duplicate order or refund files.")
                seen.add(member.filename)
                if member.file_size > remaining:
                    raise ValueError("The uncompressed order and refund files exceed 32 MB.")
                with archive.open(member) as stream:
                    raw = stream.read(remaining + 1)
                remaining -= len(raw)
                if remaining < 0:
                    raise ValueError("The uncompressed order and refund files exceed 32 MB.")
                if nested:
                    yield from visit(raw, depth + 1)
                else:
                    fingerprint = (kind, hashlib.sha256(raw).digest())
                    if fingerprint not in read_tables:
                        read_tables.add(fingerprint)
                        yield kind, raw.decode("utf-8-sig")

    yield from visit(binary, 0)


def value_of(row, *columns):
    return next((row.get(column) for column in columns if row.get(column)), "")


def recorded_cents(value):
    if len(value) <= 18 and EXACT_USD.fullmatch(value):
        dollars, _, cents = value.lstrip("$").replace(",", "").partition(".")
        amount = int(dollars) * 100 + int(cents.ljust(2, "0"))
        return amount if amount <= 10**12 else None
    return None


def quantity_value(value):
    if value.isascii() and value.isdigit() and len(value) <= 8 and int(value) > 0:
        return int(value)
    return None


def payment_label(value):
    # The export can label payment rails and masked card ends, not a per-card split.
    matched = CARD_LABEL.fullmatch(value)
    if matched:
        label = matched["label"].title()
        return f"{label} •••• {matched['last4']}" if matched["last4"] else label
    if value.casefold() in {"gift card", "gift certificate", "amazon gift card", "giftcertificate"}:
        return "Gift card"
    return None


def add_warning(warnings, row, message):
    if len(warnings) < MAX_WARNINGS:
        warnings.append({"line": row, "message": message})


def parse_official_orders(reader, batch):
    for row_number, row in rows(reader):
        if not row:
            add_warning(batch["errors"], row_number, "Column count differs from the header.")
            continue
        currency = row.get("currency", "").upper()
        website = row.get("website", "").casefold()
        if currency != "USD" or website not in ("", "amazon.com", "www.amazon.com"):
            add_warning(batch["errors"], row_number, "This workspace supports US orders with USD prices.")
            continue
        quantity = quantity_value(value_of(row, "quantity", "original quantity"))
        amount = recorded_cents(value_of(row, "total owed", "total amount"))
        raw_category = row.get("category", "")
        category = raw_category[:400]
        try:
            item = parse_row("working", row_number, {
                "order id": row.get("order id", ""),
                "order date": row.get("order date", "")[:10],
                "description": row.get("product name", "")[:1000],
                "quantity": str(quantity or 1),
                "price": "",
                "asin": row["asin"].upper() if ASIN.fullmatch(row.get("asin", "")) else "",
                "category": category,
                "shipping status": " ".join((row.get("order status", ""), row.get("shipment status", ""))).strip(),
            })
        except ValueError:
            add_warning(batch["errors"], row_number, "Missing a valid order ID, order date, or product name.")
            continue
        if quantity is None:
            item["placeholder"] = True
            add_warning(batch["errors"], row_number, "Quantity is unavailable. Review this order before assigning it.")
        if amount is not None:
            item.update(source_cents=amount, source_price_basis="line")
        batch["items"].append(item)
        order = batch["orders"].setdefault(item["order_id"], {"evidence": {}})
        card = payment_label(value_of(row, "payment instrument type", "payment method type"))
        if card:
            cards = order["evidence"].setdefault("cards", [])
            label = {"label": card, "charge_cents": None}
            if label not in cards:
                cards.append(label)


def is_official_orders(fields):
    return (
        {"order id", "order date", "product name", "currency"} <= fields
        and bool(fields & {"total owed", "total amount"})
    )


def is_refunds(fields):
    return bool(fields & {"order id", "orderid"}) and bool(fields.intersection(REFUND_AMOUNT_COLUMNS))


def parse_refunds(reader):
    refunds = []
    for _, row in rows(reader):
        if not row:
            continue
        order_id = value_of(row, "order id", "orderid")
        amount = recorded_cents(value_of(row, *REFUND_AMOUNT_COLUMNS).lstrip("-"))
        currency = value_of(row, "refund currency", "refundcurrency", "currency", "currency code", "currencycode").upper()
        status = value_of(row, "refund status", "refundstatus", "status", "return status").casefold()
        # Legacy refund-payment tables omit the currency. Those records can
        # only be applied to an already selected, supported USD purchase.
        if currency not in ("", "USD") or not ORDER_ID.fullmatch(order_id) or not amount:
            continue
        completed = value_of(row, "refund completion date", "refundcompletiondate", "refund date", "refunddate")
        if status in {"canceled", "cancelled", "failed", "pending", "reversed", "requested", "initiated"}:
            continue
        if not completed and status not in {"complete", "completed", "issued", "processed", "refunded", "successful"}:
            continue
        if completed:
            try:
                completed = date_value(completed[:10])
            except ValueError:
                continue
        asin = value_of(row, "asin").upper()
        asin = asin if ASIN.fullmatch(asin) else ""
        title = value_of(row, "product name", "item title").casefold()[:1000]
        quantity = quantity_value(value_of(row, "return quantity", "returned quantity", "returnquantity", "quantity"))
        reference = value_of(row, "refund id", "refundid", "refund transaction id", "transaction id")
        ref = digest(["refund-v1", order_id, reference] if reference else [
            "refund-v1", order_id, asin, title, amount, quantity, completed,
        ])
        refunds.append((order_id, {
            "ref": ref, "amount_cents": amount, "asin": asin, "quantity": quantity,
        }, title, bool(reference)))
    return refunds


def read_order_source(payload):
    name = text_value(payload.get("name"), "a file name")
    batch = empty_batch()
    batch.update(source="csv", filename=PurePosixPath(name.replace("\\", "/")).name[:240] or "Amazon orders.csv")
    refunds = []
    for kind, text in read_source(payload):
        reader = table_rows(text)
        fields = set(reader.fieldnames)
        if kind != "refunds" and REQUIRED_COLUMNS <= fields:
            imported = import_batch(batch["filename"], text)
            batch["items"].extend(imported["items"])
            batch["orders"].update(imported["orders"])
            batch["errors"].extend(imported["errors"][:MAX_WARNINGS])
        elif kind != "refunds" and is_official_orders(fields):
            parse_official_orders(reader, batch)
        elif kind != "orders" and is_refunds(fields):
            refunds.extend(parse_refunds(reader))
        if len(batch["items"]) + len(refunds) > MAX_ROWS:
            raise ValueError("The export contains too many rows. Choose a smaller order or refund file.")
    if not batch["items"]:
        raise ValueError("Choose an order CSV or a ZIP export containing supported order records in USD.")
    dates = [item["date"] for item in batch["items"]]
    batch["available_start"] = batch["start_date"] = min(dates)
    batch["available_end"] = batch["end_date"] = max(dates)
    by_order = defaultdict(list)
    for item in batch["items"]:
        by_order[item["order_id"]].append(item)
    for order_id, items in by_order.items():
        active = [item for item in items if not item["canceled"]]
        if active and all(item.get("source_price_basis") == "line" for item in active):
            batch["orders"][order_id].setdefault("evidence", {})["total_cents"] = sum(
                item["source_cents"] for item in active
            )
    return batch, refunds


def refunds_from_source(payload):
    refunds = []
    for kind, text in read_source(payload):
        if kind == "orders":
            continue
        reader = table_rows(text)
        if is_refunds(set(reader.fieldnames)):
            refunds.extend(parse_refunds(reader))
    if not refunds:
        raise ValueError("No completed USD refund records could be read from that file.")
    return refunds


def compatible_quantity(left, right):
    return left is None or right is None or left == right


def candidate_batches(batch, others, order_id):
    candidates = [
        other for other in others
        if same_marketplace(batch, other) and order_id in other["orders"]
    ]
    recorded = [
        other for other in [batch, *candidates]
        if any(entry.get("order_id") == order_id for entry in other["return_ledger"].values())
    ]
    if recorded:
        return recorded
    already_started = [
        other for other in [batch, *candidates]
        if any(
            any(event["status"] not in CANCELED_RETURNS for event in item["returns"])
            for item in other["items"] if item["order_id"] == order_id
        )
    ]
    return already_started or [batch]


def attach_refund(record, candidates, order_id, title):
    if len(candidates) != 1:
        return False
    batch = candidates[0]
    eligible = [
        item for item in batch["items"]
        if item["order_id"] == order_id and not item["canceled"] and not item.get("placeholder")
        and (record["quantity"] is None or record["quantity"] <= item["quantity"])
    ]
    if record["asin"]:
        eligible = [item for item in eligible if (item.get("asin") or "").upper() == record["asin"]]
    elif title:
        eligible = [item for item in eligible if item["title"].casefold() == title]
    if len(eligible) != 1:
        return False
    item = eligible[0]
    quantity = record["quantity"]
    existing = [
        event for event in item["returns"]
        if event["status"] not in CANCELED_RETURNS and compatible_quantity(event.get("quantity"), quantity)
        and (event.get("issued_cents") in (None, record["amount_cents"]))
    ]
    if len(existing) == 1 and not existing[0].get("source_refs"):
        event = existing[0]
    elif existing or batch["finalized"] or item["returns"]:
        # A second import of different evidence cannot create another credit implicitly.
        return False
    else:
        event = {"id": record["ref"], "quantity": quantity}
        item["returns"].append(event)
    event.update(status="issued", issued_cents=record["amount_cents"], source_refs=[record["ref"]])
    item.pop("planned_return", None)
    return True


def apply_refund_records(order_ids, refunds, batch, others):
    summary = {"matched": 0, "already_recorded": 0, "needs_review": 0, "warnings": []}
    seen = {
        ref for source in [batch, *others] for item in source["items"]
        for event in item["returns"] for ref in event.get("source_refs", [])
    }
    grouped = defaultdict(list)
    for order_id, record, title, reference_known in refunds:
        if order_id in order_ids:
            grouped[record["ref"]].append((order_id, record, title, reference_known))
    for ref, values in grouped.items():
        order_id, record, title, reference_known = values[0]
        candidates = candidate_batches(batch, others, order_id)
        order = batch["orders"][order_id]
        already = ref in seen
        same_observations = all(value == values[0] for value in values)
        unique = len(values) == 1 or (reference_known and same_observations)
        if already:
            summary["already_recorded"] += 1
        elif unique and attach_refund(record, candidates, order_id, title):
            seen.add(ref)
            summary["matched"] += 1
        else:
            summary["needs_review"] += 1
            pending = order.setdefault("refund_review", [])
            if all(entry["ref"] != ref for entry in pending):
                pending.append(record)
            amount = f"${record['amount_cents'] // 100}.{record['amount_cents'] % 100:02d}"
            add_warning(summary["warnings"], None, f"Review the {amount} refund for order {order_id} before applying a credit.")
            continue
        if order.get("refund_review"):
            order["refund_review"] = [entry for entry in order["refund_review"] if entry["ref"] != ref]
            if not order["refund_review"]:
                del order["refund_review"]
    return summary


def dispatch(path, payload, batches, active_id):
    """Return the UI response and normalized batch changes for an in-browser action."""
    workspace = BrowserWorkspace(BrowserStore(batches, active_id))
    store = workspace.store
    location = urlsplit(path)
    payload = {} if payload is None else row_value(payload, "request")
    filters = {key: values[0] for key, values in parse_qs(location.query, max_num_fields=12).items()}
    endpoint = location.path
    try:
        if endpoint == "/api/state":
            result = workspace.state()
        elif endpoint == "/api/import/preview":
            result = workspace.import_preview(payload)
        elif endpoint == "/api/import":
            result = workspace.import_preview(payload, save=True)
        elif endpoint == "/api/action" and isinstance(payload.get("action"), str) and payload["action"] in BROWSER_ACTIONS:
            result = workspace.action(payload)
        elif endpoint == "/api/batch/duplicates":
            result = workspace.find_duplicates(payload)
        elif endpoint == "/api/batch/trim-preview":
            result = workspace.trim_preview()
        elif endpoint == "/api/report":
            result = workspace.report(filters)
        elif endpoint in ("/api/export/items.csv", "/api/export/totals.csv"):
            kind = "items" if endpoint.endswith("/items.csv") else "totals"
            result = workspace.export(kind, filters).decode("utf-8")
        elif endpoint in ("/api/hosted/refunds/preview", "/api/hosted/refunds/apply"):
            apply = endpoint.endswith("/apply")
            if payload.get("batch_id") is not None and payload["batch_id"] != store.active_id:
                raise ValueError("The active batch changed. Open the batch and try again.")
            result = workspace.import_refunds(refunds_from_source(payload), store.load(), apply=apply)
            if apply:
                result = {**workspace.state(), "refund_import": result}
        else:
            raise ValueError("This action is unavailable in the hosted workspace.")
    except csv.Error as exc:
        raise ValueError("The selected CSV could not be parsed.") from exc
    return {"result": result, "active_id": store.active_id, "changes": list(store.changed.values())}
