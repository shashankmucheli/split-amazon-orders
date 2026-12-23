"""Exercise named groups through saved batches and item assignments."""

import csv
import io
import tempfile
import unittest
from pathlib import Path

from amazon_splitter.app import Splitter


CSV = (
    "order id,order date,description,quantity,price\n"
    "111-0000001-0000001,2026-01-03,Notebook,1,10.00\n"
    "111-0000002-0000002,2026-01-04,Calendar,1,9.00\n"
)
PEOPLE = [
    {"name": "Alex", "client_id": "alex"},
    {"name": "Bea", "client_id": "bea"},
    {"name": "Charlie", "client_id": "charlie"},
]


class OfflineBridge:
    def status(self):
        return {"connected": False}


class GroupsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.app = Splitter(self.directory, OfflineBridge())
        self.upload()

    def upload(self, **extra):
        return self.app.upload({"name": "orders.csv", "csv": CSV, "new_batch": True, **extra})["batch"]

    def action(self, action, **payload):
        return self.app.action({"action": action, **payload})

    def create_group(self):
        return self.action("set_people", people=PEOPLE, groups=[
            {"name": "Household", "member_ids": [person["client_id"] for person in PEOPLE]},
        ])["batch"]

    def test_group_splits_to_the_cent_and_edits_keep_saved_members(self):
        batch = self.create_group()
        item_id = batch["items"][0]["id"]
        group, = batch["groups"]
        people = batch["people"]
        person_ids = {person["id"] for person in people}
        self.assertEqual(set(group["member_ids"]), person_ids)

        assigned = self.action("assign", item_id=item_id, group_id=group["id"])
        allocations = assigned["calculation"]["items"][item_id]["allocations"]
        self.assertEqual({row["person_id"] for row in allocations}, person_ids)
        self.assertEqual(sorted(row["gross_cents"] for row in allocations), [333, 333, 334])

        retained_members = [person["id"] for person in people[:2]]
        edited = self.action("set_people", people=people, groups=[{**group, "member_ids": retained_members}])
        self.assertEqual(edited["calculation"]["items"][item_id]["allocations"], allocations)

        other_id = batch["items"][1]["id"]
        assigned = self.action("assign", item_id=other_id, group_id=group["id"])
        self.assertEqual(
            {row["person_id"]: row["gross_cents"] for row in assigned["calculation"]["items"][other_id]["allocations"]},
            dict.fromkeys(retained_members, 450),
        )
        report = self.app.export("totals", {}).decode("utf-8-sig")
        self.assertEqual(
            {row["Person"]: row["Allocated Net USD"] for row in csv.DictReader(io.StringIO(report))},
            {"Alex": "7.84", "Bea": "7.83", "Charlie": "3.33"},
        )

    def test_invalid_groups_leave_people_and_groups_unchanged(self):
        for member_ids in (["alex"], ["alex", "alex"], ["alex", "missing"]):
            with self.subTest(member_ids=member_ids):
                with self.assertRaises(ValueError):
                    self.action("set_people", people=PEOPLE, groups=[{"name": "Household", "member_ids": member_ids}])
                saved = self.app.state()["batch"]
                self.assertEqual(saved["people"], [])
                self.assertEqual(saved["groups"], [])

    def test_groups_persist_and_are_copied_only_with_the_roster(self):
        original = self.create_group()
        self.app = Splitter(self.directory, OfflineBridge())
        self.assertEqual(self.app.state()["batch"]["groups"], original["groups"])

        independent = self.upload()
        self.assertEqual(independent["groups"], [])
        with self.assertRaises(ValueError):
            self.action("assign", item_id=independent["items"][0]["id"], group_id=original["groups"][0]["id"])

        copied = self.upload(reuse_people_from=original["id"])
        self.assertEqual(copied["people"], original["people"])
        self.assertEqual(copied["groups"], original["groups"])
        self.action("set_people", people=copied["people"], groups=[])
        self.assertEqual(self.action("open_batch", batch_id=original["id"])["batch"]["groups"], original["groups"])

    def test_bulk_group_assignment_skips_existing_assignments_and_undo_restores_rows(self):
        batch = self.create_group()
        first, second = [item["id"] for item in batch["items"]]
        personal_assignment = [{"person_id": batch["people"][0]["id"]}]
        self.action("assign", item_id=first, assignments=personal_assignment)

        assigned = self.action("bulk_assign", item_ids=[first, second], group_id=batch["groups"][0]["id"])["batch"]
        self.assertEqual(assigned["items"][0]["assignments"], personal_assignment)
        self.assertEqual(
            {row["person_id"] for row in assigned["items"][1]["assignments"]},
            {person["id"] for person in batch["people"]},
        )
        restored = self.action("undo")["batch"]
        self.assertEqual([item["assignments"] for item in restored["items"]], [personal_assignment, []])


if __name__ == "__main__":
    unittest.main()
