"""Application actions shared by the loopback UI and local verification."""

from collections import defaultdict
from copy import deepcopy
from uuid import uuid4

from .batch import ASIN, BatchNotFoundError, BatchStore, amazon_product_url, category_group, date_value, import_batch, selected_items
from .finance import calculate, order_refund_evidence
from .product_images import item_image_urls, retain_item_image_urls
from .report import (
    allocation_values, csv_export, incomplete, is_unassigned, report_filters, report_preview, report_status, scope,
)


def text_value(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Enter {label}.")
    return value.strip()


def cents(value, label, *, negative=False):
    if value is None:
        return None
    if type(value) is not int or abs(value) > 10**12 or (value < 0 and not negative):
        raise ValueError(f"Enter a valid amount for {label}.")
    return value


def list_value(value, label):
    if not isinstance(value, list):
        raise ValueError(f"Enter a valid list of {label}.")
    return value


def row_value(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"Enter a valid {label}.")
    return value


def item_for(batch, item_id):
    for item in selected_items(batch):
        if item["id"] == item_id:
            return item
    raise ValueError("That item is outside the current batch selection.")


def order_for(batch, order_id):
    if order_id not in {item["order_id"] for item in selected_items(batch)}:
        raise ValueError("That order is outside the current batch selection.")
    return batch["orders"][order_id]


def person_ids(batch):
    return {person["id"] for person in batch["people"]}


def batch_summary(batch, calculation=None):
    chosen = selected_items(batch)
    if calculation is None and any(item.get("planned_return") and is_unassigned(item) for item in chosen):
        calculation = calculate(batch)
    items = (calculation or {}).get("items", {})
    return {
        "id": batch["id"], "name": batch["name"] or batch["filename"], "source": batch["source"],
        "filename": batch["filename"] if batch["source"] == "csv" else None,
        "start_date": batch["start_date"], "end_date": batch["end_date"],
        "status": "finalized" if batch["finalized"] else "draft", "saved_at": batch["saved_at"],
        "item_count": len(chosen), "order_count": len({item["order_id"] for item in chosen}),
        "assignment_count": sum(bool(item.get("assignments")) for item in batch["items"]),
        "unassigned_count": sum(is_unassigned(item, items.get(item["id"])) for item in chosen),
    }


def same_marketplace(left, right):
    return (left.get("marketplace") or "amazon.com") == (right.get("marketplace") or "amazon.com")


def same_amazon_scope(left, right):
    accounts = (left.get("account_key"), right.get("account_key"))
    return same_marketplace(left, right) and (not all(accounts) or accounts[0] == accounts[1])


def counted_item_ids(rows, basis):
    return [
        item["id"] for item, result in rows
        if not item["canceled"] and not is_unassigned(item) and not incomplete(item, result)
        and any(allocation_values(result, basis))
    ]


def finalized_matches(batch, order_ids):
    if not batch["finalized"]:
        return set()
    if "finalized_item_ids" in batch:
        return set(batch["finalized_item_ids"])
    filters = batch.get("finalized_scope") or {}
    # A later refund can change membership under an older return filter. Without
    # a saved list of item IDs, only a scope including all returns is verifiable.
    if (filters.get("returns") != "all" or not filters.get("card")
            or filters.get("basis") not in ("gross", "net")):
        return set()
    relevant = {**batch, "items": [item for item in batch["items"] if item["order_id"] in order_ids]}
    matches = scope(relevant, calculate(relevant), filters)
    return set(counted_item_ids(matches, filters["basis"]))


def owns_credit(batch, entry):
    owner = entry.get("batch_id")
    return owner == batch["id"] if owner else any(item["id"] == entry.get("item_id") for item in batch["items"])


def return_origins(batch, saved):
    """Find existing counted credits before calculating another batch's totals."""
    routes = {}
    for other in saved:
        if other["id"] == batch["id"] or not same_marketplace(batch, other):
            continue
        for entry in other["return_ledger"].values():
            order_id = entry.get("order_id")
            if order_id in batch["orders"] and owns_credit(other, entry):
                route = {"batch_id": other["id"], "batch_name": other["name"] or other["filename"]}
                entries = routes.setdefault(order_id, [])
                if route not in entries:
                    entries.append(route)
    batch["refund_routes"] = routes


class Splitter:
    def __init__(self, directory, bridge):
        self.store = BatchStore(directory)
        self.bridge = bridge

    def state(self, batch=None):
        batch = self.store.load() if batch is None else batch
        saved = self.store.all()
        return_origins(batch, saved)
        result = calculate(batch)
        chosen = selected_items(batch)
        batch["selected_item_count"] = len(chosen)
        batch["selected_order_count"] = len({item["order_id"] for item in chosen})
        images = item_image_urls(chosen, batch["orders"])
        items = []
        for item in batch["items"]:
            product = amazon_product_url(item.get("product_url"), item.get("asin"))
            item = {**item, "product_url": product}
            if item["id"] in images:
                item["image_url"] = images[item["id"]]
            else:
                item.pop("image_url", None)
            items.append(item)
        batch = {**batch, "items": items}
        batches = sorted(
            (batch_summary(item, result if item["id"] == batch["id"] else None) for item in saved),
            key=lambda item: item["saved_at"] or "", reverse=True,
        )
        return {"batch": batch, "batches": batches, "calculation": result, "amazon": self.bridge.status()}

    @staticmethod
    def parse_upload(payload):
        name = text_value(payload.get("name"), "a file name")
        content = payload.get("csv")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Choose an Amazon item CSV.")
        imported = import_batch(name, content)
        if "start_date" in payload or "end_date" in payload:
            Splitter.set_dates(imported, payload)
        return imported

    def preview_upload(self, payload):
        imported = self.parse_upload(payload)
        return self.preview_batch(imported)

    def find_duplicates(self, payload):
        row_value(payload, "duplicate search")
        batch_id = text_value(payload.get("batch_id"), "a saved batch")
        batch, overlapping = self.store.duplicate_snapshot(batch_id)
        candidates = [other for other in overlapping if same_marketplace(batch, other)]
        chosen = selected_items(batch)
        order_ids = {item["order_id"] for item in chosen}
        row_order = {item["id"]: item["order_id"] for item in chosen if not item["canceled"]}
        csv_key = batch.get("source_key") if batch.get("source") == "csv" else None
        orders = defaultdict(list)
        items = defaultdict(list)
        for other in candidates:
            matches = defaultdict(list)
            for item in selected_items(other):
                if item["order_id"] in order_ids:
                    matches[item["order_id"]].append(item)
            if not matches:
                continue

            metadata = {
                "batch_id": other["id"], "name": other.get("name") or other.get("filename") or "Saved batch",
                "status": "finalized" if other["finalized"] else "draft",
                "start_date": other["start_date"], "end_date": other["end_date"],
            }
            same_file = csv_key and other.get("source") == "csv" and csv_key == other.get("source_key")
            people = {person["id"]: person["name"] for person in other["people"]}
            counted = None
            for order_id, lines in matches.items():
                assigned = []
                for line in lines:
                    if line.get("canceled") or not line.get("assignments"):
                        continue
                    item_id = line["id"]
                    names = [people[entry["person_id"]] for entry in line["assignments"] if entry["person_id"] in people]
                    assigned.append({"item_id": item_id, "title": line["title"], "people": names})
                    if same_file and row_order.get(item_id) == order_id:
                        if counted is None:
                            counted = finalized_matches(other, matches)
                        items[item_id].append({**metadata, "counted": item_id in counted, "people": names})
                orders[order_id].append({**metadata, "assigned": assigned})
        return {
            "batch_id": batch["id"], "start_date": batch["start_date"], "end_date": batch["end_date"],
            "compared_batch_count": len(candidates), "orders": dict(orders), "items": dict(items),
        }

    def preview_batch(self, batch):
        active = self.store.load()
        chosen = selected_items(batch)
        order_ids = {item["order_id"] for item in chosen}
        matches = {}
        identical = None
        for saved in self.store.all():
            if not same_marketplace(batch, saved):
                continue
            same_source = batch.get("source_key") and batch.get("source_key") == saved.get("source_key")
            same_dates = (batch["start_date"], batch["end_date"]) == (saved["start_date"], saved["end_date"])
            summary = batch_summary(saved)
            if same_source and same_dates and batch["source"] == saved["source"]:
                if identical is None or saved["id"] == active["id"]:
                    identical = summary
            for overlap in order_ids.intersection(item["order_id"] for item in selected_items(saved)):
                matches.setdefault(overlap, []).append(summary)
        return {
            "source": batch["source"], "filename": batch["filename"],
            "start_date": batch["start_date"], "end_date": batch["end_date"],
            "available_start": batch["available_start"], "available_end": batch["available_end"],
            "item_count": len(chosen), "order_count": len(order_ids), "errors": batch["errors"],
            "requires_confirmation": bool(active["id"] and not (
                batch["source"] == active["source"] and batch["source_key"] == active["source_key"]
            )),
            "batch_id": active["id"], "match": identical,
            "overlaps": [{"order_id": key, "batches": entries} for key, entries in sorted(matches.items())],
        }

    def upload(self, payload):
        imported = self.parse_upload(payload)
        return self.create_batch(imported, payload)

    def create_batch(self, batch, payload):
        new_batch = payload.get("new_batch") is True or batch["source"] == "amazon"
        roster_source = payload.get("reuse_people_from")
        if roster_source is not None and not isinstance(roster_source, str):
            raise ValueError("Choose a saved batch to reuse its people.")
        name = payload.get("batch_name")
        if name is not None:
            name = text_value(name, "a batch name")
            if len(name) > 120:
                raise ValueError("Use a batch name of up to 120 characters.")
        if not selected_items(batch):
            raise ValueError("There are no orders in the selected date range.")
        connection = self.bridge.status()

        def prepare(candidate, active, saved):
            creation_key = candidate.get("creation_key")
            if creation_key:
                prior = next((entry for entry in saved if entry.get("creation_key") == creation_key), None)
                if prior is not None:
                    return prior
            if not new_batch and active["id"]:
                if candidate["source"] == active["source"] and candidate["source_key"] == active["source_key"]:
                    return active
                if payload.get("confirmed_batch_id") != active["id"]:
                    raise ValueError("Review the new CSV and confirm creating a batch.")
                candidate["people"] = deepcopy(active["people"])
                # Retain compatibility for the older client while new batches only
                # reference previously applied credits on their originating records.
                candidate["return_ledger"] = deepcopy(active["return_ledger"])
            if roster_source:
                roster = next((entry for entry in saved if entry["id"] == roster_source), None)
                if roster is None:
                    raise ValueError("The saved batch for these people is unavailable.")
                candidate["people"] = deepcopy(roster["people"])
                candidate["groups"] = deepcopy(roster["groups"])
            candidate["name"] = name or f"{candidate['start_date']} to {candidate['end_date']}"
            candidate["account_key"] = candidate["account_key"] or connection.get("account_key")
            self.seed_evidence(candidate, saved)
            if candidate["source"] == "amazon":
                self.seed_categories(candidate, saved)

        return self.state(self.store.create(batch, prepare))

    @staticmethod
    def seed_categories(batch, saved):
        categories = defaultdict(set)
        for other in saved:
            if other["source"] != "csv" or not same_marketplace(batch, other):
                continue
            for item in other["items"]:
                asin = (item.get("asin") or "").strip().upper()
                category = (item.get("category") or "").strip()
                if ASIN.fullmatch(asin) and category:
                    categories[asin].add(category)

        for item in batch["items"]:
            matches = categories.get((item.get("asin") or "").strip().upper(), ())
            if not item.get("category") and len(matches) == 1:
                category = next(iter(matches))
                item.update(category=category, category_group=category_group(category))

    @staticmethod
    def seed_evidence(batch, saved):
        account = batch["account_key"]
        if not account:
            return
        evidence = {}
        for other in saved:
            if not same_amazon_scope(batch, other):
                continue
            for order_id, order in other["orders"].items():
                details = order.get("latest_evidence") or order.get("evidence") or {}
                if details.get("account_key") != account or details.get("status") != "ok":
                    continue
                if (details.get("fetched_at") or "") > (evidence.get(order_id, {}).get("fetched_at") or ""):
                    evidence[order_id] = details
        for order_id, order in batch["orders"].items():
            cached = evidence.get(order_id)
            if cached and (cached.get("fetched_at") or "") > ((order.get("evidence") or {}).get("fetched_at") or ""):
                retain_item_image_urls(batch["items"], {order_id: order})
                order["evidence"] = deepcopy(cached)
                Splitter.hydrate_placeholder(batch, order_id, cached)
                batch["cutoff"] = max(batch["cutoff"] or "", cached["fetched_at"])

    def trim_preview(self):
        batch = self.store.load()
        retained = {item["id"] for item in selected_items(batch)}
        excluded = [item for item in batch["items"] if item["id"] not in retained]
        dates = sorted({item["date"] for item in excluded})
        return {
            "batch_id": batch["id"], "start_date": batch["start_date"], "end_date": batch["end_date"],
            "item_count": len(excluded), "order_count": len({item["order_id"] for item in excluded}),
            "assignment_count": sum(bool(item.get("assignments")) for item in excluded),
            "excluded_start": dates[0] if dates else None, "excluded_end": dates[-1] if dates else None,
            "finalized": batch["finalized"],
        }

    @staticmethod
    def trim_batch(batch, payload):
        if payload.get("confirmed") is not True:
            raise ValueError("Preview and confirm trimming the selected dates.")
        for key in ("start_date", "end_date"):
            if key in payload and payload[key] != batch[key]:
                raise ValueError("The selected dates changed. Preview the trim again.")
        retained = selected_items(batch)
        if not retained:
            raise ValueError("Select dates with items before trimming.")
        orders = {item["order_id"] for item in retained}
        credited = {entry.get("order_id") for entry in batch["return_ledger"].values() if owns_credit(batch, entry)}
        batch["items"] = retained
        batch["orders"] = {
            key: value if key in orders else {"forwarded_refund": value.get("forwarded_refund")}
            for key, value in batch["orders"].items() if key in orders or key in credited
        }
        batch["fetch_pending"] = [key for key in batch["fetch_pending"] if key in orders]
        batch["available_start"] = min(item["date"] for item in retained)
        batch["available_end"] = max(item["date"] for item in retained)

    def action(self, payload):
        action = payload.get("action")
        if action == "open_batch":
            return self.state(self.store.open(payload.get("batch_id")))
        if action == "rename_batch":
            return self.rename_batch(payload)
        if action == "delete_batch":
            if payload.get("confirmed") is not True:
                raise ValueError("Confirm deletion of the saved batch.")
            return self.state(self.store.delete(payload.get("batch_id")))
        if action == "amazon_login":
            self.bridge.start_login()
            return self.state()
        if action == "amazon_fetch":
            self.fetch(refresh=payload.get("refresh") is True)
            return self.state()
        if action == "amazon_stop":
            self.bridge.pause()
            return self.state()

        actions = {
            "set_dates": self.set_dates,
            "set_people": self.set_people,
            "assign": self.assign,
            "bulk_assign": self.bulk_assign,
            "clear_assignments": self.clear_assignments,
            "plan_return": self.plan_return,
            "undo": self.undo,
            "item_review": self.item_review,
            "order_review": self.order_review,
            "acknowledge_return": self.acknowledge_return,
            "finalize": self.finalize,
            "trim_batch": self.trim_batch,
            "reopen_draft": self.reopen_draft,
        }
        if not isinstance(action, str) or action not in actions:
            raise ValueError("This action is unavailable.")

        def mutate(batch):
            if action != "set_people" and not batch["id"]:
                raise ValueError("Import a batch first.")
            if payload.get("batch_id") and payload["batch_id"] != batch["id"]:
                raise ValueError("The active batch changed. Open the batch and try again.")
            if batch["finalized"] and action not in ("reopen_draft", "finalize", "acknowledge_return"):
                raise ValueError("Reopen this batch as a draft before editing it.")
            actions[action](batch, payload)
            if action != "finalize":
                batch["finalized"] = False
                batch["finalized_scope"] = None
                batch.pop("finalized_item_ids", None)
            if action not in ("assign", "bulk_assign", "clear_assignments", "plan_return", "undo"):
                batch["undo"] = None
                batch["undo_type"] = None

        return self.state(self.store.change(mutate, prepare=return_origins))

    def rename_batch(self, payload):
        batch_id = text_value(payload.get("batch_id"), "a saved batch")
        name = payload.get("name")
        if not isinstance(name, str):
            raise ValueError("Enter a batch name or leave it blank to use the dates.")
        name = name.strip()
        if len(name) > 120:
            raise ValueError("Use a batch name of up to 120 characters.")

        def rename(batch):
            start, end = batch["start_date"], batch["end_date"]
            default = f"{start} to {end}" if start and end else batch["filename"] or "Saved orders"
            batch["name"] = name or default

        self.store.change(rename, batch_id=batch_id)
        return self.state()

    @staticmethod
    def reopen_draft(batch, _payload):
        batch["finalized"] = False
        retain_item_image_urls(batch["items"], batch["orders"])
        for order_id, order in batch["orders"].items():
            latest = order.pop("latest_evidence", None)
            if latest:
                order["evidence"] = latest
                Splitter.hydrate_placeholder(batch, order_id, latest)
                if latest.get("fetched_at") and latest.get("status") == "ok":
                    batch["cutoff"] = max(batch["cutoff"] or "", latest["fetched_at"])

    @staticmethod
    def set_dates(batch, payload):
        start = date_value(payload.get("start_date"))
        end = date_value(payload.get("end_date"))
        if start > end:
            raise ValueError("The end date must be on or after the start date.")
        batch["start_date"], batch["end_date"] = start, end

    @staticmethod
    def set_people(batch, payload):
        submitted = list_value(payload.get("people"), "people")
        people = []
        existing = person_ids(batch)
        used_names = set()
        people_by_reference = {}
        for entry in submitted:
            row_value(entry, "person")
            name = text_value(entry.get("name"), "a person's name")
            if len(name) > 120 or name.casefold() in used_names:
                raise ValueError("Give each person a different name of up to 120 characters.")
            person_id = entry.get("id")
            if person_id is None:
                person_id = uuid4().hex
            elif not isinstance(person_id, str) or person_id not in existing:
                raise ValueError("That person could not be found.")
            if person_id in people_by_reference:
                raise ValueError("Each person can only appear once.")
            used_names.add(name.casefold())
            people_by_reference[person_id] = person_id
            client_id = entry.get("client_id")
            if client_id is not None:
                if (
                    entry.get("id") is not None
                    or not isinstance(client_id, str) or not client_id.strip()
                    or client_id in existing or client_id in people_by_reference
                ):
                    raise ValueError("Use a unique temporary ID for each new person.")
                people_by_reference[client_id] = person_id
            people.append({"id": person_id, "name": name})
        protected = set()
        for item in batch["items"]:
            protected.update(entry["person_id"] for entry in item.get("assignments", []))
            for entry in item.get("returns", []):
                protected.update(entry.get("shares") or {})
        for entry in batch.get("return_ledger", {}).values():
            if entry.get("status") == "expected":
                protected.update(entry.get("shares") or {})
        if protected.difference(people_by_reference.values()):
            raise ValueError("This person still has an item assignment or an open return credit.")
        groups = Splitter.group_rows(batch, payload.get("groups", batch["groups"]), people_by_reference)
        batch["people"] = people
        batch["groups"] = groups

    @staticmethod
    def group_rows(batch, rows, people_by_reference):
        groups = []
        existing = {group["id"] for group in batch["groups"]}
        used_names = set()
        used_ids = set()
        for entry in list_value(rows, "groups"):
            row_value(entry, "group")
            name = text_value(entry.get("name"), "a group name")
            if len(name) > 120 or name.casefold() in used_names:
                raise ValueError("Give each group a different name of up to 120 characters.")
            group_id = entry.get("id")
            if group_id is None:
                group_id = uuid4().hex
            elif not isinstance(group_id, str) or group_id not in existing:
                raise ValueError("That group could not be found.")
            if group_id in used_ids:
                raise ValueError("Each group can only appear once.")
            members = list_value(entry.get("member_ids"), "group members")
            member_ids = [
                people_by_reference.get(member) if isinstance(member, str) else None
                for member in members
            ]
            if None in member_ids:
                raise ValueError("Choose group members from this batch and update groups before removing their members.")
            if len(member_ids) < 2 or len(set(member_ids)) != len(member_ids):
                raise ValueError("Choose at least two different people for each group.")
            used_names.add(name.casefold())
            used_ids.add(group_id)
            groups.append({"id": group_id, "name": name, "member_ids": member_ids})
        return groups

    @staticmethod
    def assignment_selection(batch, payload):
        if "group_id" not in payload:
            return payload.get("assignments")
        if "assignments" in payload:
            raise ValueError("Choose either a group or individual shares.")
        group_id = payload.get("group_id")
        group = next((entry for entry in batch["groups"] if entry["id"] == group_id), None)
        if group is None:
            raise ValueError("Choose a group from this batch.")
        return [{"person_id": member_id} for member_id in group["member_ids"]]

    @staticmethod
    def assignment_rows(batch, item, rows, gross):
        cleaned = []
        seen = set()
        modes = set()
        allowed = person_ids(batch)
        for row in list_value(rows, "assignments"):
            row_value(row, "assignment")
            person_id = row.get("person_id")
            if not isinstance(person_id, str) or person_id not in allowed or person_id in seen:
                raise ValueError("Choose a different person from the batch for each share.")
            seen.add(person_id)
            result = {"person_id": person_id}
            if row.get("quantity") is not None:
                quantity = row["quantity"]
                if type(quantity) is not int or quantity <= 0:
                    raise ValueError("Enter a positive whole number for each quantity.")
                result["quantity"] = quantity
            if row.get("cents") is not None:
                result["cents"] = cents(row["cents"], "the share")
            if len(result) > 2:
                raise ValueError("Use either quantities or dollar amounts for a split.")
            modes.add(next((key for key in ("quantity", "cents") if key in result), "equal"))
            cleaned.append(result)
        if len(modes) > 1:
            raise ValueError("Use the same split method for each person on this item.")
        if "quantity" in modes and sum(row["quantity"] for row in cleaned) > item["quantity"]:
            raise ValueError("Assigned quantities exceed the number purchased.")
        if "cents" in modes and (gross is None or sum(row["cents"] for row in cleaned) != gross):
            raise ValueError("Custom shares must add up to the adjusted item cost.")
        return cleaned

    def assign(self, batch, payload):
        item = item_for(batch, payload.get("item_id"))
        rows = self.assignment_selection(batch, payload)
        result = calculate(batch)["items"][item["id"]]
        if result.get("planned_return"):
            raise ValueError("Clear the planned return before assigning this item.")
        assignments = self.assignment_rows(batch, item, rows, result["gross_cents"])
        if assignments != item["assignments"]:
            batch["undo"] = {item["id"]: item["assignments"]}
            batch["undo_type"] = "assignment"
            item["assignments"] = assignments

    def bulk_assign(self, batch, payload):
        item_ids = list_value(payload.get("item_ids"), "selected items")
        if any(not isinstance(item_id, str) for item_id in item_ids):
            raise ValueError("Choose valid item rows.")
        ids = set(item_ids)
        selected = [item for item in selected_items(batch) if item["id"] in ids]
        if len(selected) != len(ids):
            raise ValueError("Only rows in the active date range can be assigned.")
        calculated = calculate(batch)["items"]
        selected = [
            item for item in selected if not item["canceled"]
            and not calculated[item["id"]].get("planned_return")
            and (payload.get("replace") is True or not item["assignments"])
        ]
        if not selected:
            raise ValueError("There are no selected rows eligible for bulk assignment.")
        rows = self.assignment_selection(batch, payload)
        previous = {}
        for item in selected:
            previous[item["id"]] = item["assignments"]
            item["assignments"] = self.assignment_rows(
                batch, item, rows, calculated[item["id"]]["gross_cents"],
            )
        batch["undo"] = previous
        batch["undo_type"] = "bulk"

    @staticmethod
    def clear_assignments(batch, payload):
        if payload.get("confirmed") is not True or payload.get("batch_id") != batch["id"]:
            raise ValueError("Confirm clearing assignments for this batch.")
        assigned = [item for item in batch["items"] if item.get("assignments")]
        if not assigned:
            return
        if "assignment_count" in payload and (
            type(payload["assignment_count"]) is not int or payload["assignment_count"] != len(assigned)
        ):
            raise ValueError("The number of assigned items changed. Review the batch and confirm again.")
        batch["undo"] = {item["id"]: item["assignments"] for item in assigned}
        batch["undo_type"] = "clear_assignments"
        for item in assigned:
            item["assignments"] = []

    @staticmethod
    def plan_return(batch, payload):
        item = item_for(batch, payload.get("item_id"))
        planned = payload.get("planned")
        if type(planned) is not bool:
            raise ValueError("Choose whether you plan to return this item.")
        previous = bool(item.get("planned_return"))
        if planned == previous:
            return
        if planned:
            if item["canceled"] or item.get("placeholder"):
                raise ValueError("A planned return is available for purchased items without an existing return.")
            item["planned_return"] = True
            if not calculate(batch)["items"][item["id"]].get("planned_return"):
                item.pop("planned_return", None)
                raise ValueError("A planned return is available for purchased items without an existing return.")
        else:
            item.pop("planned_return", None)
        batch["undo"] = {item["id"]: previous}
        batch["undo_type"] = "planned_return"

    @staticmethod
    def undo(batch, _payload):
        if not batch["undo"]:
            raise ValueError("There is no assignment to undo.")
        for item in batch["items"]:
            if item["id"] in batch["undo"]:
                previous = batch["undo"][item["id"]]
                if batch["undo_type"] == "planned_return":
                    if previous:
                        item["planned_return"] = True
                    else:
                        item.pop("planned_return", None)
                else:
                    item["assignments"] = previous
        batch["undo"] = None
        batch["undo_type"] = None

    @staticmethod
    def item_review(batch, payload):
        item = item_for(batch, payload.get("item_id"))
        if "category" in payload:
            category = payload["category"]
            if batch["source"] != "amazon" or not isinstance(category, str):
                raise ValueError("Enter a category for the Amazon item or leave it blank.")
            category = category.strip()
            item.update(category=category, category_group=category_group(category))
        if "manual_cents" in payload:
            item["manual_cents"] = cents(payload["manual_cents"], "the verified line price")
        if type(payload.get("canceled")) is bool:
            item["canceled"] = payload["canceled"]
            if item["canceled"]:
                item.pop("planned_return", None)
        if "returns" not in payload:
            return
        events = []
        seen = set()
        allowed = person_ids(batch)
        for entry in list_value(payload["returns"], "returns"):
            row_value(entry, "return")
            event_id = entry.get("id") or uuid4().hex
            if not isinstance(event_id, str) or ":" in event_id or event_id in seen:
                raise ValueError("Each return needs a unique reference.")
            seen.add(event_id)
            status = entry.get("status", "initiated")
            if status not in ("initiated", "issued", "canceled", "cancelled", "received", "expected"):
                raise ValueError("Choose a return status from the list.")
            quantity = entry.get("quantity")
            if quantity is not None and (type(quantity) is not int or not 1 <= quantity <= item["quantity"]):
                raise ValueError("Returned quantity must be within the purchased quantity.")
            event = {"id": event_id, "status": status, "quantity": quantity}
            for key in ("expected_cents", "issued_cents"):
                if key in entry:
                    event[key] = cents(entry[key], "the refund")
            if entry.get("shares"):
                shares = row_value(entry["shares"], "refund share")
                if not shares.keys() <= allowed:
                    raise ValueError("Choose refund recipients from the batch.")
                event["shares"] = {person: cents(amount, "the refund share") for person, amount in shares.items()}
            events.append(event)
        if sum(event["quantity"] or 0 for event in events if event["status"] not in ("canceled", "cancelled")) > item["quantity"]:
            raise ValueError("The total returned quantity exceeds the quantity purchased.")
        item["returns"] = events
        if any(event["status"] not in ("canceled", "cancelled") for event in events):
            item.pop("planned_return", None)

    @staticmethod
    def order_review(batch, payload):
        order = order_for(batch, payload.get("order_id"))
        manual = row_value(payload.get("manual"), "order correction")
        cleaned = {}
        for key in ("total_cents", "subtotal_cents", "adjustments_cents", "refund_total_cents"):
            if key in manual:
                cleaned[key] = cents(manual[key], key.replace("_cents", ""), negative=key == "adjustments_cents")
        if "cards" in manual:
            cleaned["cards"] = []
            for card in list_value(manual["cards"], "cards"):
                row_value(card, "card")
                label = text_value(card.get("label"), "a card nickname or masked label")
                if len(label) > 80:
                    raise ValueError("Use a shorter card label.")
                cleaned["cards"].append({"label": label, "charge_cents": cents(card.get("charge_cents"), "the card charge")})
        if manual.get("adjustment_allocations") is not None:
            allocations = row_value(manual["adjustment_allocations"], "order adjustment")
            eligible = {
                item["id"] for item in selected_items(batch)
                if item["order_id"] == payload.get("order_id") and not item["canceled"]
            }
            if not allocations.keys() <= eligible:
                raise ValueError("Choose eligible lines from this order.")
            cleaned["adjustment_allocations"] = {
                item_id: cents(value, "the adjustment", negative=True)
                for item_id, value in allocations.items() if value is not None
            }
        order["manual"] = cleaned

    @staticmethod
    def acknowledge_return(batch, payload):
        key = payload.get("key")
        selected = {item["id"] for item in selected_items(batch)}
        for update in calculate(batch).get("return_updates", []):
            if (
                update["key"] == key and update["item_id"] in selected
                and (update.get("difference_cents") or update.get("difference_shares"))
            ):
                if update.get("unassigned_cents"):
                    raise ValueError("Resolve the outstanding credit allocation before acknowledging the change.")
                batch["return_ledger"][key] = {**update, "batch_id": batch["id"]}
                return
        raise ValueError("This return has no outstanding adjustment in the selected date range.")

    @staticmethod
    def finalize(batch, payload):
        filters = report_filters(payload)
        result = calculate(batch)
        items = scope(batch, result, filters)
        if not items:
            raise ValueError("Select at least one order item before finalizing.")
        status, _ = report_status(items, result, filters)
        if status != "Reconciled":
            raise ValueError("Resolve the amounts and assignments in this selection before finalizing.")
        if filters["basis"] != "gross":
            selected = {item["id"] for item, _ in items}
            for update in result.get("return_updates", []):
                if update["item_id"] in selected:
                    batch["return_ledger"][update["key"]] = {**update, "batch_id": batch["id"]}
        batch["finalized"] = True
        batch["finalized_scope"] = {key: filters[key] for key in ("card", "returns", "basis")}
        batch["finalized_item_ids"] = counted_item_ids(items, filters["basis"])

    def fetch(self, *, refresh=False):
        snapshot = self.store.load()
        connection = self.bridge.status()
        if not connection.get("available") or not connection.get("connected") or connection.get("busy"):
            raise RuntimeError(connection.get("message") or "Connect to Amazon before fetching orders.")
        account_key = connection.get("account_key")
        orders = list(dict.fromkeys(item["order_id"] for item in selected_items(snapshot)))
        if not refresh:
            pending = set(snapshot.get("fetch_pending", []))
            orders = [
                order_id for order_id in orders
                if order_id in pending or (
                    snapshot["orders"][order_id].get("latest_evidence")
                    or snapshot["orders"][order_id].get("evidence") or {}
                ).get("status") != "ok"
            ]
        if not orders:
            raise ValueError("There are no pending orders in this date range.")

        def queue(batch):
            batch["fetch_pending"] = list(dict.fromkeys([*batch.get("fetch_pending", []), *orders]))

        def checkpoint(order_id, evidence):
            if account_key:
                evidence = {**evidence, "account_key": account_key}

            def update(batch):
                if order_id not in batch["orders"]:
                    return
                order = batch["orders"][order_id]
                destination = "latest_evidence" if batch["finalized"] else "evidence"
                existing = order.get(destination) or order.get("evidence") or {}
                retain_item_image_urls(batch["items"], {order_id: order})
                status = evidence.get("status")
                if status in ("ok", "partial") and account_key:
                    batch["account_key"] = batch["account_key"] or account_key
                if status in ("error", "partial") and existing:
                    collected = {key: value for key, value in evidence.items() if value is not None}
                    for key in ("cards", "transactions", "items"):
                        if not collected.get(key):
                            collected.pop(key, None)
                    if existing.get("transactions") or any(
                        card.get("charge_cents") is not None for card in existing.get("cards", [])
                    ):
                        collected.pop("cards", None)
                    order[destination] = {
                        **{key: value for key, value in existing.items() if key != "in_progress"},
                        **collected,
                        "status": "partial",
                        "fetched_at": existing.get("fetched_at") if status == "error" else evidence.get("fetched_at"),
                    }
                else:
                    order[destination] = evidence
                self.hydrate_placeholder(batch, order_id, order[destination])
                refund = self.refund_observation(order_id, evidence) if batch["finalized"] else None
                if batch["finalized"]:
                    if refund:
                        order["forwarded_refund"] = refund
                if status == "ok":
                    batch["fetch_pending"] = [key for key in batch.get("fetch_pending", []) if key != order_id]
                if evidence.get("fetched_at") and status == "ok" and (
                    not batch["finalized"] or refund
                ):
                    batch["cutoff"] = max(batch.get("cutoff") or "", evidence["fetched_at"])

            try:
                self.store.change(
                    update, batch_id=snapshot["id"],
                    related=lambda batch, saved: self.route_refund(batch, saved, order_id, evidence),
                )
            except BatchNotFoundError:
                raise InterruptedError() from None

        self.store.change(queue, batch_id=snapshot["id"])
        self.bridge.start_fetch(orders, checkpoint)

    @staticmethod
    def hydrate_placeholder(batch, order_id, evidence):
        if batch["source"] != "amazon" or batch["finalized"]:
            return
        current = [item for item in batch["items"] if item["order_id"] == order_id]
        placeholders = [item for item in current if item.get("placeholder")]
        if len(placeholders) != 1:
            return
        placeholder = placeholders[0]
        if placeholder["assignments"] or placeholder["returns"] or placeholder.get("manual_cents") is not None:
            return
        def matches(source, detail):
            if source.get("shipment_id") and detail.get("shipment_id") and source["shipment_id"] != detail["shipment_id"]:
                return False
            asin = source.get("asin")
            remote_asin = detail.get("asin")
            if asin and remote_asin:
                return asin.casefold() == remote_asin.casefold()
            return source["title"].casefold() == (detail.get("title") or "").casefold()

        details = list(enumerate(evidence.get("items") or []))
        generic = not placeholder.get("asin") and placeholder["title"] == "Item details needed"
        if len(current) != 1 or not generic:
            details = [
                (index, detail) for index, detail in details if matches(placeholder, detail)
                and not any(item is not placeholder and matches(item, detail) for item in current)
            ]
            if len(details) != 1:
                return
        normalized = []
        for index, detail in details:
            title = detail.get("title")
            quantity = detail.get("quantity")
            if not title or type(quantity) is not int or quantity < 1:
                continue
            category = placeholder["category"] or detail.get("category") or ""
            normalized.append({
                **placeholder, "id": f"{placeholder['id']}-{index}" if len(details) > 1 else placeholder["id"],
                "placeholder": False, "category": category,
                "category_group": category_group(category),
                "title": title, "quantity": quantity, "asin": detail.get("asin") or "",
                "product_url": detail.get("product_url"),
                "shipment_id": detail.get("shipment_id") or "", "source_cents": None,
            })
        if normalized:
            index = batch["items"].index(placeholder)
            batch["items"][index:index + 1] = normalized

    @staticmethod
    def refund_observation(order_id, evidence):
        posted, reported, grouped = order_refund_evidence(evidence, order_id)
        if posted is None and reported is None and not grouped:
            return None
        return {
            "posted_cents": posted, "reported_cents": reported, "grouped": grouped,
            "fetched_at": evidence.get("fetched_at") or "",
        }

    @staticmethod
    def route_refund(batch, saved, order_id, evidence):
        if order_id not in batch["orders"]:
            return []
        return_origins(batch, saved)
        routes = batch["refund_routes"].get(order_id, [])
        observation = Splitter.refund_observation(order_id, evidence)
        if len(routes) != 1 or not observation:
            return []
        origin = next(entry for entry in saved if entry["id"] == routes[0]["batch_id"])
        if not same_amazon_scope(batch, origin):
            original_evidence = (origin["orders"].get(order_id) or {}).get("evidence") or {}
            if not (
                original_evidence.get("account_key") and evidence.get("account_key")
                and original_evidence.get("status") in ("ok", "partial")
                and evidence.get("status") in ("ok", "partial")
            ):
                return []
        timestamp = observation["fetched_at"]
        order = origin["orders"].setdefault(order_id, {})
        previous = order.get("forwarded_refund") or {}
        local = order.get("evidence") or {}
        if timestamp < max(previous.get("fetched_at") or "", local.get("fetched_at") or ""):
            return []
        order["forwarded_refund"] = {**observation, "source_batch_id": batch["id"]}
        return [origin]

    def export(self, kind, filters):
        batch = self.report_batch(filters)
        return_origins(batch, self.store.all())
        return csv_export(batch, calculate(batch), filters, kind)

    def report(self, filters):
        batch = self.report_batch(filters)
        return_origins(batch, self.store.all())
        return report_preview(batch, calculate(batch), filters)

    def report_batch(self, filters):
        batch_id = filters.get("batch_id") or None
        batch = self.store.load(batch_id)
        if batch_id and not batch["id"]:
            raise ValueError("That saved batch is unavailable.")
        return batch
