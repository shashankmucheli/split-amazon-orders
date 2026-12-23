"""PostgreSQL storage and the normalized-data boundary for the hosted app."""

import hashlib
import json
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from .batch import ORDER_ID, amazon_product_url
from .product_images import safe_image_url


SCHEMA_VERSION = 1
MAX_CHANGES = 50
MAX_BATCH_BYTES = 12 * 1024 * 1024
IDENTIFIER = re.compile(r"[a-f0-9]{32}\Z")
REFERENCE = re.compile(r"[a-zA-Z0-9_:-]{1,240}\Z")
FINGERPRINT = re.compile(r"[a-f0-9]{64}\Z")
LONG_NUMBER = re.compile(r"(?<![0-9])(?:[0-9][ .-]?){12}[0-9]")


class StoreError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _valid(condition, label="saved batch"):
    if not condition:
        raise StoreError(f"Invalid {label}.")


def _record(value, fields, label, required=()):
    _valid(isinstance(value, dict), label)
    _valid(set(value) <= fields.keys() and set(required) <= value.keys(), label)
    for key, entry in value.items():
        fields[key](entry)


def _text(maximum):
    def validate(value):
        _valid(isinstance(value, str) and 0 < len(value) <= maximum
               and not any((ord(char) < 32 and char not in "\t\r\n") or 0xD800 <= ord(char) <= 0xDFFF
                           for char in value), "text value")
    return validate


def _optional(check):
    def validate(value):
        if value is not None:
            check(value)
    return validate


def _blank(check):
    def validate(value):
        if value != "":
            check(value)
    return validate


def _match(pattern, label):
    def validate(value):
        _valid(isinstance(value, str) and pattern.fullmatch(value) is not None, label)
    return validate


def _choice(*choices):
    def validate(value):
        _valid(isinstance(value, str) and value in choices, "field value")
    return validate


def _integer(minimum=0, maximum=10**15):
    def validate(value):
        _valid(type(value) is int and minimum <= value <= maximum, "number")
    return validate


def _list(check, maximum=50_000):
    def validate(value):
        _valid(isinstance(value, list) and len(value) <= maximum, "list")
        for entry in value:
            check(entry)
    return validate


def _dict(key, check, maximum=50_000):
    def validate(value):
        _valid(isinstance(value, dict) and len(value) <= maximum, "record map")
        for name, entry in value.items():
            key(name)
            check(entry)
    return validate


def _fields(fields, label, required=()):
    return lambda value: _record(value, fields, label, required)


def _boolean(value):
    _valid(type(value) is bool, "boolean")


def _date(value):
    try:
        _valid(isinstance(value, str) and date.fromisoformat(value).isoformat() == value, "date")
    except ValueError:
        raise StoreError("Invalid date.") from None


def _timestamp(value):
    try:
        _text(40)(value)
        _valid(datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset() is not None, "timestamp")
    except ValueError:
        raise StoreError("Invalid timestamp.") from None


def _payment_label(value):
    _text(80)(value)
    _valid(LONG_NUMBER.search(value) is None, "masked payment label")


def _product_url(value):
    _valid(isinstance(value, str) and amazon_product_url(value) == value, "product URL")


def _image_url(value):
    _valid(isinstance(value, str) and safe_image_url(value) == value, "item image URL")


def _order_url(value):
    _text(200)(value)
    match = re.fullmatch(r"https://www\.amazon\.com/your-orders/order-details\?orderID=([A-Z0-9-]+)", value)
    _valid(match is not None and ORDER_ID.fullmatch(match[1]) is not None, "order URL")


_id = _match(IDENTIFIER, "identifier")
_ref = _match(REFERENCE, "reference")
_order_id = _match(ORDER_ID, "order identifier")
_money = _optional(_integer(-10**15))
_quantity = _optional(_integer(1, 99_999_999))
_asin = _optional(_blank(_match(re.compile(r"[a-zA-Z0-9]{10}\Z"), "ASIN")))
_shares = _dict(_id, _money, 1000)
_status = _choice("initiated", "issued", "canceled", "cancelled", "received", "expected", "complete", "pending")
_range_fields = {"card": _payment_label, "returns": _text(25), "basis": _choice("net", "gross")}
_assignment = _fields({"person_id": _id, "quantity": _quantity, "cents": _money}, "assignment", ("person_id",))
_return = _fields({
    "id": _ref, "status": _status, "quantity": _quantity, "expected_cents": _money, "issued_cents": _money,
    "shares": _shares, "event_date": _optional(_date), "source_refs": _list(_match(FINGERPRINT, "refund origin"), 1000),
}, "return", ("id", "status"))
_item = _fields({
    "id": _ref, "order_id": _order_id, "date": _date, "title": _text(4000), "asin": _asin,
    "product_url": _optional(_product_url), "image_url": _optional(_image_url), "quantity": _integer(1, 99_999_999),
    "source_cents": _money, "manual_cents": _money, "source_price_basis": _choice("line", "unit", "unknown"),
    "category": _blank(_text(1500)), "category_group": _text(1500), "order_url": _optional(_order_url),
    "shipment_id": _optional(_blank(_ref)), "return_hint": _optional(_status), "canceled": _boolean,
    "planned_return": _boolean, "placeholder": _boolean, "assignments": _list(_assignment, 1000),
    "returns": _list(_return, 1000),
}, "order item", ("id", "order_id", "date", "title", "quantity", "assignments", "returns"))
_remote_item = _fields({
    "asin": _asin, "title": _optional(_text(4000)), "quantity": _quantity, "price_cents": _money,
    "price_basis": _choice("line", "unit", "unknown"), "shipment_id": _optional(_blank(_ref)),
    "image_url": _optional(_image_url), "product_url": _optional(_product_url),
    "category": _optional(_blank(_text(1500))),
}, "item evidence")
_card = _fields({"label": _payment_label, "charge_cents": _money}, "card", ("label",))
_transaction = _fields({
    "amount_cents": _money, "is_refund": _boolean, "completed_date": _optional(_date),
    "payment_label": _optional(_payment_label), "order_ids": _list(_order_id, 1000), "id": _ref,
}, "transaction", ("amount_cents", "is_refund", "order_ids"))
_manual_fields = {name: _money for name in ("total_cents", "adjustments_cents", "subtotal_cents", "refund_total_cents")}
_manual_fields.update({"cards": _list(_card, 1000), "adjustment_allocations": _dict(_ref, _money)})
_evidence_fields = {
    **_manual_fields,
    **{name: _money for name in ("reported_total_cents", "tax_cents", "shipping_cents", "discount_cents", "gift_card_cents")},
    "fetched_at": _optional(_timestamp), "items": _list(_remote_item), "transactions": _list(_transaction),
    "status": _choice("ok", "partial", "imported"),
}
_order = _fields({
    "manual": _fields(_manual_fields, "order correction"),
    "evidence": _fields(_evidence_fields, "order evidence"),
    "latest_evidence": _fields(_evidence_fields, "order evidence"),
    "forwarded_refund": _optional(_fields({
        "posted_cents": _money, "reported_cents": _money, "grouped": _boolean,
        "fetched_at": _blank(_timestamp), "source_batch_id": _id,
    }, "linked return evidence")),
    "refund_review": _list(_fields({
        "ref": _match(FINGERPRINT, "refund origin"), "amount_cents": _integer(1), "asin": _asin, "quantity": _quantity,
    }, "refund needing review", ("ref", "amount_cents")), 1000),
}, "order record")
_ledger_entry = _fields({
    "key": _ref, "order_id": _order_id, "item_id": _ref, "return_id": _ref, "batch_id": _id,
    **{name: _money for name in ("applied_cents", "previously_applied_cents", "actual_cents", "difference_cents", "unassigned_cents")},
    "shares": _shares, "difference_shares": _shares,
    "status": _choice("issued", "expected", "canceled", "unknown", "mixed"),
}, "recorded return", ("order_id", "item_id", "applied_cents"))


def _undo_entry(value):
    if type(value) is not bool:
        _list(_assignment, 1000)(value)


_batch_fields = {
    "id": _id, "name": _text(120), "source": _choice("csv", "amazon", "amazon_export"),
    "source_key": _match(FINGERPRINT, "file fingerprint"), "filename": _optional(_text(240)),
    "marketplace": _match(re.compile(r"amazon\.[a-z.]{2,16}\Z"), "marketplace"),
    "available_start": _date, "available_end": _date, "start_date": _date, "end_date": _date,
    "cutoff": _optional(_timestamp), "saved_at": _timestamp, "finalized": _boolean,
    "finalized_scope": _optional(_fields(_range_fields, "finalized scope")),
    "finalized_item_ids": _list(_ref),
    "people": _list(_fields({"id": _id, "name": _text(120)}, "person", ("id", "name")), 1000),
    "groups": _list(_fields({"id": _id, "name": _text(120), "member_ids": _list(_id, 1000)},
                            "group", ("id", "name", "member_ids")), 1000),
    "items": _list(_item), "orders": _dict(_order_id, _order),
    "undo": _optional(_dict(_ref, _undo_entry)),
    "undo_type": _optional(_choice("assignment", "bulk", "clear_assignments", "planned_return")),
    "return_ledger": _dict(_ref, _ledger_entry),
}


def validate_batch(batch, batch_id):
    _record(batch, _batch_fields, "normalized batch", (
        "id", "name", "source", "available_start", "available_end", "start_date", "end_date",
        "saved_at", "finalized", "people", "groups", "items", "orders", "return_ledger",
    ))
    _valid(batch["id"] == batch_id and batch["available_start"] <= batch["start_date"] <= batch["end_date"]
           <= batch["available_end"], "batch identity or date range")
    people = {person["id"] for person in batch["people"]}
    _valid(len(people) == len(batch["people"]), "people")
    _valid(len({group["id"] for group in batch["groups"]}) == len(batch["groups"]), "groups")
    for group in batch["groups"]:
        members = group["member_ids"]
        _valid(len(set(members)) == len(members) >= 2 and set(members) <= people, "group membership")
    item_ids = {item["id"] for item in batch["items"]}
    _valid(bool(item_ids) and len(item_ids) == len(batch["items"]), "order item identity")
    for item in batch["items"]:
        _valid(item["order_id"] in batch["orders"] and batch["available_start"] <= item["date"]
               <= batch["available_end"], "order item date or order")
        if item.get("order_url"):
            _valid(item["order_url"].endswith("orderID=" + item["order_id"]), "order reference")
        assignees = {entry["person_id"] for entry in item["assignments"]}
        _valid(len(assignees) == len(item["assignments"]) and assignees <= people, "assignees")
        for entry in item["returns"]:
            _valid(set(entry.get("shares", {})) <= people, "return shares")
    _valid(set(batch.get("finalized_item_ids") or ()) <= item_ids, "finalized items")
    _valid(len(_encode(batch)) <= MAX_BATCH_BYTES, "batch size")
    return batch


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")


def _summary(batch):
    items = [item for item in batch["items"] if batch["start_date"] <= item["date"] <= batch["end_date"]]
    unassigned = 0
    for item in items:
        if item.get("planned_return") or item.get("canceled"):
            continue
        assignments = item["assignments"]
        if not assignments or (all(entry.get("quantity") is not None for entry in assignments)
                               and sum(entry["quantity"] for entry in assignments) < item["quantity"]):
            unassigned += 1
    return {
        **{key: batch.get(key) for key in ("id", "name", "filename", "saved_at", "start_date", "end_date", "source")},
        "status": "finalized" if batch["finalized"] else "draft", "item_count": len(items),
        "order_count": len({item["order_id"] for item in items}), "unassigned_count": unassigned,
        "assignment_count": sum(bool(item["assignments"]) for item in batch["items"]),
        "order_ids": sorted(set(batch["orders"]) | {entry["order_id"] for entry in batch["return_ledger"].values()}),
    }


def _cross_batch_references(batch):
    refs = {entry.get("batch_id") for entry in batch["return_ledger"].values()}
    refs.update((order.get("forwarded_refund") or {}).get("source_batch_id") for order in batch["orders"].values())
    return refs - {None, batch["id"]}


_SCHEMA = (
    """CREATE TABLE hosted_accounts (
        id text PRIMARY KEY, subject text NOT NULL UNIQUE
    )""",
    """CREATE TABLE hosted_sessions (
        digest text PRIMARY KEY, owner_id text NOT NULL REFERENCES hosted_accounts(id),
        expires_at timestamptz NOT NULL
    )""",
    "CREATE INDEX hosted_sessions_expiry ON hosted_sessions (expires_at)",
    """CREATE TABLE hosted_batches (
        id text PRIMARY KEY, owner_id text NOT NULL REFERENCES hosted_accounts(id),
        revision bigint NOT NULL CHECK (revision > 0),
        start_date date NOT NULL, end_date date NOT NULL, saved_at timestamptz NOT NULL,
        data jsonb NOT NULL, summary jsonb NOT NULL
    )""",
    "CREATE INDEX hosted_batches_owner_dates ON hosted_batches (owner_id, start_date, end_date)",
    "CREATE INDEX hosted_batches_owner_saved ON hosted_batches (owner_id, saved_at DESC, id)",
    """CREATE TABLE hosted_operations (
        owner_id text NOT NULL REFERENCES hosted_accounts(id),
        operation_id text NOT NULL, fingerprint text NOT NULL, result jsonb NOT NULL,
        PRIMARY KEY (owner_id, operation_id)
    )""",
)


def _validate_commit(payload):
    fields = {"schema_version", "operation_id", "changes"}
    _valid(isinstance(payload, dict) and payload.keys() == fields, "save request")
    if type(payload["schema_version"]) is not int or payload["schema_version"] != SCHEMA_VERSION:
        raise StoreError("Reload this page before saving. The batch format changed.", 426)
    _id(payload["operation_id"])
    changes = payload["changes"]
    _valid(isinstance(changes, list) and 0 < len(changes) <= MAX_CHANGES, "changes")
    seen = set()
    for change in changes:
        _valid(isinstance(change, dict), "change")
        deleting = change.get("delete") is True
        _valid(change.keys() == {"id", "expected_revision", "delete" if deleting else "batch"}, "change")
        _id(change["id"])
        _valid(change["id"] not in seen, "repeated batch")
        seen.add(change["id"])
        revision = change["expected_revision"]
        if revision is not None or deleting:
            _integer(1)(revision)
        if deleting:
            _valid(len(changes) == 1, "deletion transaction")
        else:
            validate_batch(change["batch"], change["id"])
    return changes


def _record_for(row):
    if row is None:
        return None
    return {"id": row[0], "revision": row[1], "batch": row[2]}


class HostedStore:
    def __init__(self, dsn, deletion_directory):
        self.dsn = dsn
        self.deletion_directory = Path(deletion_directory)

    def _connect(self):
        import psycopg

        return psycopg.connect(self.dsn, connect_timeout=8)

    def migrate(self):
        self.deletion_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(741028110)")
            conn.execute("""CREATE TABLE IF NOT EXISTS hosted_schema (
                version integer PRIMARY KEY
            )""")
            versions = [row[0] for row in conn.execute("SELECT version FROM hosted_schema ORDER BY version")]
            if versions == []:
                for statement in _SCHEMA:
                    conn.execute(statement)
                conn.execute("INSERT INTO hosted_schema VALUES (1)")
            elif versions != [1]:
                raise RuntimeError("The hosted database has an incompatible migration version.")

    def ping(self):
        with self._connect() as conn:
            return conn.execute("SELECT 1 FROM hosted_schema WHERE version = 1").fetchone() == (1,)

    def owner_for(self, subject):
        _text(256)(subject)
        with self._connect() as conn:
            row = conn.execute("SELECT id FROM hosted_accounts WHERE subject = %s", (subject,)).fetchone()
            if row:
                return row[0]
            return conn.execute(
                """INSERT INTO hosted_accounts (id, subject) VALUES (%s, %s)
                   ON CONFLICT (subject) DO UPDATE SET subject = EXCLUDED.subject RETURNING id""",
                (uuid4().hex, subject),
            ).fetchone()[0]

    def put_session(self, owner, digest, expires_at):
        _id(owner)
        _match(FINGERPRINT, "session digest")(digest)
        if type(expires_at) in (int, float):
            expires_at = datetime.fromtimestamp(expires_at, timezone.utc)
        _valid(isinstance(expires_at, datetime) and expires_at.utcoffset() is not None, "session expiration")
        with self._connect() as conn:
            conn.execute("DELETE FROM hosted_sessions WHERE expires_at <= CURRENT_TIMESTAMP")
            conn.execute(
                "INSERT INTO hosted_sessions (digest, owner_id, expires_at) VALUES (%s, %s, %s)",
                (digest, owner, expires_at),
            )

    def session_owner(self, digest):
        if not isinstance(digest, str) or FINGERPRINT.fullmatch(digest) is None:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT owner_id FROM hosted_sessions WHERE digest = %s AND expires_at > CURRENT_TIMESTAMP",
                (digest,),
            ).fetchone()
            return row[0] if row else None

    def drop_session(self, digest):
        if not isinstance(digest, str) or FINGERPRINT.fullmatch(digest) is None:
            return
        with self._connect() as conn:
            row = conn.execute("SELECT owner_id FROM hosted_sessions WHERE digest = %s", (digest,)).fetchone()
            if row:
                self._lock_owner(conn, row[0])
                conn.execute("DELETE FROM hosted_sessions WHERE digest = %s", (digest,))

    def purge_sessions(self):
        """Invalidate sessions before an isolated, restored database goes live."""
        with self._connect() as conn:
            conn.execute("DELETE FROM hosted_sessions")

    @staticmethod
    def _lock_owner(conn, owner):
        exists = conn.execute("SELECT id FROM hosted_accounts WHERE id = %s FOR UPDATE", (owner,)).fetchone()
        if not exists:
            raise StoreError("Sign in to open this workspace.", 401)

    def _marker(self, owner, batch_id):
        return self.deletion_directory / f"{owner}-{batch_id}.deleted"

    def _write_marker(self, owner, batch_id):
        destination = self._marker(owner, batch_id)
        if destination.exists():
            return
        pending = None
        try:
            with NamedTemporaryFile(dir=self.deletion_directory, prefix=".pending-", delete=False) as outfile:
                pending = Path(outfile.name)
                outfile.flush()
                os.fsync(outfile.fileno())
            os.replace(pending, destination)
            directory = os.open(self.deletion_directory, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)

    def reapply_deletions(self):
        """Reapply externally retained deletions after restoring an older database."""
        marker_pattern = re.compile(r"([a-f0-9]{32})-([a-f0-9]{32})\.deleted\Z")
        removed = 0
        with self._connect() as conn:
            for marker in sorted(self.deletion_directory.glob("*.deleted")):
                match = marker_pattern.fullmatch(marker.name)
                if match is None:
                    raise RuntimeError("The hosted deletion journal contains an invalid marker.")
                owner, batch_id = match.groups()
                with conn.transaction():
                    if conn.execute("SELECT id FROM hosted_accounts WHERE id = %s FOR UPDATE", (owner,)).fetchone():
                        removed += conn.execute("DELETE FROM hosted_batches WHERE owner_id = %s AND id = %s",
                                                (owner, batch_id)).rowcount
        return removed

    def list_batches(self, owner):
        _id(owner)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, revision, summary FROM hosted_batches WHERE owner_id = %s ORDER BY saved_at DESC, id",
                (owner,),
            )
            return [_record_for(row) for row in rows if not self._marker(owner, row[0]).exists()]

    def get_batch(self, owner, batch_id):
        _id(owner)
        _id(batch_id)
        with self._connect() as conn:
            row = conn.execute("SELECT id, revision, data FROM hosted_batches WHERE owner_id = %s AND id = %s",
                               (owner, batch_id)).fetchone()
            return None if self._marker(owner, batch_id).exists() else _record_for(row)

    def _validate_references(self, conn, owner, changes):
        references = set()
        for change in changes:
            if "batch" in change:
                references.update(_cross_batch_references(change["batch"]))
        references.difference_update(change["id"] for change in changes if "batch" in change)
        if not references:
            return
        known = {row[0] for row in conn.execute(
            "SELECT id FROM hosted_batches WHERE owner_id = %s AND id = ANY(%s)",
            (owner, list(references)),
        )}
        _valid(all(self._marker(owner, batch_id).exists() for batch_id in references - known), "linked batch")

    def commit(self, owner, payload, *, session_digest=None):
        """Save all affected records together or return the original acknowledgement."""
        from psycopg.types.json import Jsonb

        _id(owner)
        changes = _validate_commit(payload)
        fingerprint = hashlib.sha256(_encode(payload)).hexdigest()
        operation_id = payload["operation_id"]
        with self._connect() as conn:
            self._lock_owner(conn, owner)
            if session_digest is not None:
                active = conn.execute(
                    """SELECT 1 FROM hosted_sessions
                       WHERE owner_id = %s AND digest = %s AND expires_at > CURRENT_TIMESTAMP""",
                    (owner, session_digest),
                ).fetchone()
                if not active:
                    raise StoreError("Sign in to open this workspace.", 401)
            prior = conn.execute(
                "SELECT fingerprint, result FROM hosted_operations WHERE owner_id = %s AND operation_id = %s",
                (owner, operation_id),
            ).fetchone()
            if prior:
                if prior[0] != fingerprint:
                    raise StoreError("This save identifier belongs to a different change. Reload and review.", 409)
                if any(not record.get("deleted") and self._marker(owner, record["id"]).exists()
                       for record in prior[1]["records"]):
                    raise StoreError("This batch was deleted.", 410)
                return prior[1]
            self._validate_references(conn, owner, changes)
            records = []
            deletion = None
            for change in changes:
                batch_id, expected = change["id"], change["expected_revision"]
                if self._marker(owner, batch_id).exists():
                    raise StoreError("This batch was deleted.", 410)
                row = conn.execute("SELECT revision FROM hosted_batches WHERE owner_id = %s AND id = %s",
                                   (owner, batch_id)).fetchone()
                if expected is not None and row is None:
                    raise StoreError("This batch is unavailable.", 404)
                if row and expected != row[0]:
                    raise StoreError("Another change was saved first. Reload and review.", 409)
                revision = (expected or 0) + 1
                if change.get("delete"):
                    conn.execute("DELETE FROM hosted_batches WHERE owner_id = %s AND id = %s", (owner, batch_id))
                    deletion = batch_id
                    records.append({"id": batch_id, "revision": revision, "deleted": True})
                    continue
                batch = change["batch"]
                values = (revision, date.fromisoformat(batch["start_date"]), date.fromisoformat(batch["end_date"]),
                          datetime.fromisoformat(batch["saved_at"].replace("Z", "+00:00")),
                          Jsonb(batch), Jsonb(_summary(batch)))
                if expected is None:
                    inserted = conn.execute(
                        """INSERT INTO hosted_batches (revision, start_date, end_date, saved_at, data, summary, owner_id, id)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING RETURNING id""",
                        (*values, owner, batch_id),
                    ).fetchone()
                    if not inserted:
                        raise StoreError("This batch could not be created. Reload and review.", 409)
                else:
                    conn.execute(
                        """UPDATE hosted_batches SET revision = %s, start_date = %s, end_date = %s,
                           saved_at = %s, data = %s, summary = %s WHERE owner_id = %s AND id = %s""",
                        (*values, owner, batch_id),
                    )
                records.append({"id": batch_id, "revision": revision})
            result = {"schema_version": SCHEMA_VERSION, "records": records}
            conn.execute(
                "INSERT INTO hosted_operations (owner_id, operation_id, fingerprint, result) VALUES (%s, %s, %s, %s)",
                (owner, operation_id, fingerprint, Jsonb(result)),
            )
            if deletion:
                # Finalize the independently durable deletion intent before acknowledgment.
                # A restart can finish this authorized, single-batch operation if the DB loses its commit.
                self._write_marker(owner, deletion)
            return result
