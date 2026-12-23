import os
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from datetime import date, datetime, timedelta, timezone

from amazon_splitter.hosted_store import HostedStore, SCHEMA_VERSION, StoreError, _validate_commit, validate_batch


ORDER = "111-1111111-1111111"
DAY = "2026-12-20"
TEST_DATABASE = os.environ.get("HOSTED_TEST_DATABASE_URL")


def batch_fixture(batch_id=None, name="Synthetic batch"):
    return {
        "id": batch_id or uuid4().hex, "name": name, "source": "csv", "available_start": DAY,
        "available_end": DAY, "start_date": DAY, "end_date": DAY, "saved_at": f"{DAY}T00:00:00+00:00",
        "finalized": False, "people": [], "groups": [], "return_ledger": {},
        "orders": {ORDER: {}}, "items": [{
            "id": "synthetic-line-1", "order_id": ORDER, "date": DAY, "title": "Synthetic order item",
            "quantity": 1, "assignments": [], "returns": [], "source_cents": 2500,
        }],
    }


def change(batch, revision=None):
    return {"id": batch["id"], "expected_revision": revision, "batch": batch}


def operation(*changes):
    return {"schema_version": SCHEMA_VERSION, "operation_id": uuid4().hex, "changes": list(changes)}


class HostedSchemaTests(unittest.TestCase):
    def test_browser_archive_outputs_valid_order_records_without_address_data(self):
        from amazon_splitter.browser_workspace import dispatch

        data = ("Website,Order ID,Order Date,Currency,Product Name,ASIN,Original Quantity,Total Amount,"
                "Payment Method Type,Order Status,Shipping Address\n"
                f"Amazon.com,{ORDER},{DAY},USD,Example product,B000000001,2,25.00,"
                "Visa ending in 0842,Closed,Synthetic private address\n")
        outcome = dispatch("/api/import", {"name": "Order History.csv", "csv": data}, [], None)
        saved, = outcome["changes"]
        batch = validate_batch(saved["batch"], saved["id"])
        self.assertNotIn("Synthetic private address", str(batch))
        self.assertEqual(batch["items"][0]["source_price_basis"], "line")
        self.assertEqual(batch["orders"][ORDER]["evidence"]["cards"], [{"label": "Visa •••• 0842", "charge_cents": None}])

    def test_preserves_normalized_price_and_evidence_without_connector_secrets(self):
        batch = batch_fixture()
        batch["items"][0]["source_price_basis"] = "line"
        batch["orders"][ORDER]["refund_review"] = [{"ref": "a" * 64, "amount_cents": 250, "asin": "", "quantity": None}]
        self.assertEqual(validate_batch(batch, batch["id"]), batch)
        for label in ("cookies", "api_token", "request_headers", "raw_file", "account_key"):
            invalid = deepcopy(batch)
            invalid["orders"][ORDER]["evidence"] = {"total_cents": 2500, label: "synthetic excluded value"}
            with self.subTest(label=label), self.assertRaises(StoreError):
                validate_batch(invalid, invalid["id"])

    def test_rejects_unapproved_urls_and_unmasked_cards(self):
        batch = batch_fixture()
        item = batch["items"][0]
        item["product_url"] = "https://www.amazon.com/dp/B000000001?tracking=synthetic"
        with self.assertRaises(StoreError):
            validate_batch(batch, batch["id"])
        item["product_url"] = "https://www.amazon.com/dp/B000000001"
        batch["orders"][ORDER]["manual"] = {"cards": [{"label": "Visa 1234", "charge_cents": 2500}]}
        self.assertEqual(validate_batch(batch, batch["id"]), batch)
        batch["orders"][ORDER]["manual"]["cards"][0]["label"] = "Visa 0000 0000 0000 0000"
        with self.assertRaises(StoreError):
            validate_batch(batch, batch["id"])

    def test_rejects_old_schema_and_duplicate_batch_writes(self):
        batch = batch_fixture()
        bad_version = operation(change(batch))
        bad_version["schema_version"] = 0
        with self.assertRaises(StoreError) as error:
            _validate_commit(bad_version)
        self.assertEqual(error.exception.status, 426)
        with self.assertRaises(StoreError):
            _validate_commit(operation(change(batch), change(batch)))

    def test_deletion_marker_uses_only_validated_ids_and_retains_no_order_data(self):
        with TemporaryDirectory() as journal:
            store = HostedStore("unused", journal)
            owner, batch_id = uuid4().hex, uuid4().hex
            store._write_marker(owner, batch_id)
            self.assertEqual(list(Path(journal).iterdir()), [store._marker(owner, batch_id)])
            self.assertEqual(store._marker(owner, batch_id).read_bytes(), b"")


@unittest.skipUnless(TEST_DATABASE, "Set HOSTED_TEST_DATABASE_URL for PostgreSQL integration tests.")
class HostedPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo

        cls.schema = "test_hosted_" + uuid4().hex
        cls.journal = TemporaryDirectory()
        cls.addClassCleanup(cls.journal.cleanup)
        with psycopg.connect(TEST_DATABASE) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.addClassCleanup(cls.drop_schema)
        url = make_conninfo(TEST_DATABASE, options=f"-c search_path={cls.schema},pg_catalog")
        cls.store = HostedStore(url, cls.journal.name)
        cls.store.migrate()
        cls.store.migrate()

    @classmethod
    def drop_schema(cls):
        import psycopg
        from psycopg import sql

        with psycopg.connect(TEST_DATABASE) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema)))

    def setUp(self):
        self.first = self.store.owner_for("test-first-" + uuid4().hex)
        self.other = self.store.owner_for("test-other-" + uuid4().hex)

    def test_session_and_batch_scope(self):
        self.assertTrue(self.store.ping())
        digest = uuid4().hex * 2
        self.store.put_session(self.first, digest, datetime.now(timezone.utc) + timedelta(minutes=2))
        self.assertEqual(self.store.session_owner(digest), self.first)
        batch = batch_fixture()
        self.store.commit(self.first, operation(change(batch)), session_digest=digest)
        self.assertEqual(self.store.list_batches(self.first)[0]["batch"]["order_ids"], [ORDER])
        self.assertIsNone(self.store.get_batch(self.other, batch["id"]))
        self.assertEqual(self.store.list_batches(self.other), [])
        with self.assertRaises(StoreError) as error:
            self.store.commit(self.other, operation(change(batch, 1)))
        self.assertEqual(error.exception.status, 404)
        with self.assertRaises(StoreError) as error:
            self.store.commit(self.other, operation(change(batch)), session_digest=digest)
        self.assertEqual(error.exception.status, 401)
        self.store.drop_session(digest)
        self.assertIsNone(self.store.session_owner(digest))
        with self.assertRaises(StoreError) as error:
            self.store.commit(self.first, operation(change(batch, 1)), session_digest=digest)
        self.assertEqual(error.exception.status, 401)

    def test_lost_acknowledgement_and_atomic_related_revision_update(self):
        left, right = batch_fixture(), batch_fixture()
        installed = operation(change(left), change(right))
        self.assertEqual(self.store.commit(self.first, installed), self.store.commit(self.first, installed))
        left["name"] = "Renamed, once"
        stale = operation(change(left, 1), change(right, 3))
        with self.assertRaises(StoreError) as error:
            self.store.commit(self.first, stale)
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.store.get_batch(self.first, left["id"])["batch"]["name"], "Synthetic batch")
        write = operation(change(left, 1), change(right, 1))
        applied = self.store.commit(self.first, write)
        self.assertEqual([row["revision"] for row in applied["records"]], [2, 2])
        later = {**left, "name": "Renamed twice"}
        self.store.commit(self.first, operation(change(later, 2)))
        self.assertEqual(self.store.commit(self.first, write), applied)
        self.assertEqual(self.store.get_batch(self.first, left["id"])["batch"]["name"], later["name"])
        altered = {**write, "changes": [change(left, 3)]}
        with self.assertRaises(StoreError):
            self.store.commit(self.first, altered)

    def test_post_backup_deletion_reapplies_without_touching_other_owner(self):
        target, other_batch = batch_fixture(), batch_fixture()
        creation = operation(change(target))
        self.store.commit(self.first, creation)
        self.store.commit(self.other, operation(change(other_batch)))
        removal = operation({"id": target["id"], "expected_revision": 1, "delete": True})
        self.assertEqual(self.store.commit(self.first, removal), self.store.commit(self.first, removal))
        with self.store._connect() as conn:
            # Simulate the older backed-up row appearing in a restored database.
            from psycopg.types.json import Jsonb
            conn.execute(
                """INSERT INTO hosted_batches (id, owner_id, revision, start_date, end_date, saved_at, data, summary)
                   VALUES (%s, %s, 1, %s, %s, %s, %s, %s)""",
                (target["id"], self.first, date.fromisoformat(DAY), date.fromisoformat(DAY),
                 datetime.fromisoformat(target["saved_at"]), Jsonb(target), Jsonb({"id": target["id"]})),
            )
        self.assertIsNone(self.store.get_batch(self.first, target["id"]))
        self.assertEqual(self.store.reapply_deletions(), 1)
        self.assertEqual(self.store.reapply_deletions(), 0)
        self.assertIsNotNone(self.store.get_batch(self.other, other_batch["id"]))
        for request in (creation, operation(change(target))):
            with self.subTest(operation=request["operation_id"]), self.assertRaises(StoreError) as error:
                self.store.commit(self.first, request)
            self.assertEqual(error.exception.status, 410)


if __name__ == "__main__":
    unittest.main()
