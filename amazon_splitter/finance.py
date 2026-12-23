"""Calculate purchase allocations from local, normalized evidence in cents."""

from collections import defaultdict


CANCELED_RETURNS = {"canceled", "cancelled", "reversed"}


def _amount(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _split(total, weights):
    """Allocate every cent with stable ties in the source order."""
    weights = [(key, weight) for key, weight in weights if weight > 0]
    denominator = sum(weight for _, weight in weights)
    if not denominator:
        return {}
    shares, remainders = {}, []
    for key, weight in weights:
        shares[key], remainder = divmod(abs(total) * weight, denominator)
        remainders.append((key, remainder))
    remainder_count = abs(total) - sum(shares.values())
    for key, _ in sorted(remainders, key=lambda pair: -pair[1])[:remainder_count]:
        shares[key] += 1
    if total < 0:
        return {key: -value for key, value in shares.items()}
    return shares


def _positive_int(value):
    return _amount(value) is not None and value > 0


def _candidate(source, remote):
    asin = source.get("asin")
    if asin and remote.get("asin"):
        same_product = asin.upper() == remote["asin"].upper()
    else:
        left = (source.get("title") or "").casefold()
        right = (remote.get("title") or "").casefold()
        same_product = bool(left and left == right)
    return (
        same_product
        and (remote.get("quantity") in (None, source["quantity"]))
        and (
            not source.get("shipment_id")
            or not remote.get("shipment_id")
            or source["shipment_id"] == remote["shipment_id"]
        )
    )


def _match_items(items, remote_items):
    """Accept only unique matches in both directions, including repeated ASINs."""
    candidates = {}
    uses = defaultdict(int)
    for item in items:
        if item.get("canceled"):
            continue
        matches = [index for index, remote in enumerate(remote_items) if _candidate(item, remote)]
        candidates[item["id"]] = matches
        for index in matches:
            uses[index] += 1
    matched, ambiguous = {}, set()
    for item_id, matches in candidates.items():
        if len(matches) == 1 and uses[matches[0]] == 1:
            matched[item_id] = remote_items[matches[0]]
        elif matches:
            ambiguous.add(item_id)
    return matched, ambiguous


def _line_amount(item, remote, issues):
    if item.get("canceled"):
        return 0, "line", "canceled"
    amount = _amount(item.get("manual_cents"))
    if amount is not None and amount >= 0:
        return amount, "line", "manual"
    evidence_price = _amount(remote.get("price_cents"))
    basis = remote.get("price_basis")
    if evidence_price is not None and evidence_price >= 0:
        if basis == "unit":
            return evidence_price * item["quantity"], "unit", "amazon"
        if basis in {"line", "line_total", "total"} or item["quantity"] == 1:
            return evidence_price, "line", "amazon"
    source_price = _amount(item.get("source_cents"))
    if source_price is not None and source_price >= 0 and (
        item.get("source_price_basis") == "line" or item["quantity"] == 1
    ):
        return source_price, "line", "csv"
    if source_price is not None or evidence_price is not None:
        issues.append(("ambiguous_price", "Confirm the line total. The source price can be per unit or per line."))
    else:
        issues.append(("missing_price", "Enter the purchase price for this line."))
    return None, "unknown", None


def _item_adjustments(items, snapshots, evidence, issues):
    active = [item for item in items if not item.get("canceled")]
    if not active:
        return
    total = _amount(evidence.get("adjustments_cents"))
    manual = evidence.get("adjustment_allocations")
    if not total and not manual:
        return
    if any(snapshots[item["id"]]["base_cents"] is None for item in active):
        issues.append(("adjustments_need_prices", "Confirm all eligible item prices before allocating order adjustments."))
        return
    active_ids = {item["id"] for item in active}
    if manual is not None:
        if any(key not in active_ids or _amount(value) is None for key, value in manual.items()):
            issues.append(("invalid_adjustments", "Review the item IDs and amounts in the order adjustments."))
            return
        if total is not None and sum(manual.values()) != total:
            issues.append(("unallocated_adjustments", "The entered adjustments do not add up to the documented amount."))
        allocations = manual
    else:
        eligible = evidence.get("eligible_item_ids", active_ids)
        weights = [(item["id"], snapshots[item["id"]]["base_cents"]) for item in active if item["id"] in eligible]
        allocations = _split(total, weights)
        if not allocations:
            issues.append(("unallocated_adjustments", "There is no priced, eligible line to allocate this adjustment to."))
            return
    if any(snapshots[item_id]["base_cents"] + adjustment < 0 for item_id, adjustment in allocations.items()):
        issues.append(("invalid_adjustments", "An adjustment would make an item price negative."))
        return
    for item_id, adjustment in allocations.items():
        snapshots[item_id]["adjustment_cents"] = adjustment
        snapshots[item_id]["gross_cents"] += adjustment


def _assignment_amounts(item, gross, people, issues):
    if gross is None or item.get("canceled"):
        return {}
    requested = item.get("assignments") or []
    if not requested:
        issues.append(("unassigned", "Assign this item."))
        return {}
    ids = [row.get("person_id") for row in requested]
    if len(set(ids)) != len(ids) or any(person not in people for person in ids):
        issues.append(("invalid_assignment", "Choose distinct people from this batch."))
        return {}
    modes = {(row.get("quantity") is not None, row.get("cents") is not None) for row in requested}
    if modes == {(False, False)}:
        return _split(gross, [(person, 1) for person in ids])
    if modes == {(True, False)} and all(_positive_int(row["quantity"]) for row in requested):
        remaining = item["quantity"] - sum(row["quantity"] for row in requested)
        if remaining >= 0:
            if remaining:
                issues.append(("unassigned_quantity", f"Assign the remaining {remaining} unit(s)."))
            shares = _split(gross, [(row["person_id"], row["quantity"]) for row in requested] + [(None, remaining)])
            shares.pop(None, None)
            return shares
    if modes == {(False, True)} and all(_amount(row["cents"]) is not None and row["cents"] >= 0 for row in requested):
        if sum(row["cents"] for row in requested) == gross:
            return {row["person_id"]: row["cents"] for row in requested}
    issues.append(("invalid_assignment", "Check the split. Quantities must fit the line and custom dollars must equal its gross cost."))
    return {}


def _return_events(item, known_refund):
    events = item.get("returns") or []
    if events:
        if known_refund is not None and len(events) == 1:
            event = events[0]
            status = str(event.get("status") or "").lower()
            if _amount(event.get("issued_cents")) is None and status not in CANCELED_RETURNS:
                return [{**event, "status": "issued", "issued_cents": known_refund}]
        return events
    if known_refund is not None:
        return [{"id": "source", "status": "issued", "issued_cents": known_refund}]
    if item.get("return_hint") not in (None, False, "", "none", "unknown") and not item.get("canceled"):
        return [{"id": "source", "status": "initiated"}]
    return []


def _refund_amount(event, item, gross, issues):
    status = str(event.get("status") or "").lower()
    if status in CANCELED_RETURNS:
        return 0, "canceled"
    issued = _amount(event.get("issued_cents"))
    if issued is not None and issued >= 0:
        return issued, "issued"
    expected = _amount(event.get("expected_cents"))
    if expected is not None and expected >= 0:
        return expected, "expected"
    quantity = event.get("quantity")
    if quantity is None and item["quantity"] == 1:
        quantity = 1
    if not _positive_int(quantity) or quantity > item["quantity"]:
        issues.append(("unknown_return_quantity", "Enter the returned quantity or the confirmed refund amount."))
        return None, "expected"
    if gross is None:
        issues.append(("unknown_return_amount", "Confirm the item cost or enter the expected refund amount."))
        return None, "expected"
    estimate = _split(gross, [("returned", quantity), ("remaining", item["quantity"] - quantity)])["returned"]
    return estimate, "expected"


def _return_credit_shares(event, amount, allocation, gross, people, prior_shares, issues):
    if not amount:
        return {}
    manual = event.get("shares")
    if manual is not None:
        valid = all(person in people and _amount(value) is not None and value >= 0 for person, value in manual.items())
        if valid and sum(manual.values()) == amount:
            return dict(manual)
        issues.append(("invalid_return_shares", "Check the refund split. The shares must add up to the credit amount."))
        return {None: amount}
    if not allocation:
        prior_weights = [(person, value) for person, value in prior_shares.items() if _positive_int(value)]
        return _split(amount, prior_weights) or {None: amount}
    if gross is None:
        return {None: amount}
    unassigned = gross - sum(allocation.values())
    shares = _split(amount, [*allocation.items(), (None, unassigned)])
    return shares or {None: amount}


def _apply_returns(item, snapshot, allocation, people, events, ledger, issues):
    gross = snapshot["gross_cents"]
    known_credit = 0
    shares = defaultdict(int)
    statuses, seen = set(), set()
    updates = []
    for index, event in enumerate(events):
        return_id = str(event.get("id") or index)
        if return_id in seen:
            continue
        seen.add(return_id)
        amount, status = _refund_amount(event, item, gross, issues)
        key = f"{item['order_id']}:{item['id']}:{return_id}"
        prior = ledger.get(key, {})
        if status != "canceled":
            statuses.add(status)
        if amount is None:
            continue
        known_credit += amount
        prior_shares = prior.get("shares") or {}
        event_shares = _return_credit_shares(event, amount, allocation, gross, people, prior_shares, issues)
        for person, credit in event_shares.items():
            shares[person] += credit
        prior_amount = _amount(prior.get("applied_cents"))
        actual = amount if status in {"issued", "canceled"} else None
        difference = actual - prior_amount if actual is not None and prior_amount is not None else None
        counted_shares = {person: value for person, value in event_shares.items() if person is not None}
        differences = {
            person: counted_shares.get(person, 0) - prior_shares.get(person, 0)
            for person in dict.fromkeys([*prior_shares, *counted_shares])
            if counted_shares.get(person, 0) != prior_shares.get(person, 0)
        } if difference is not None else {}
        if difference or differences:
            issues.append(("refund_difference", "The final refund differs from the credit already counted on this order."))
        updates.append({
            "key": key, "order_id": item["order_id"], "item_id": item["id"], "return_id": return_id,
            "applied_cents": amount, "previously_applied_cents": prior_amount, "actual_cents": actual,
            "difference_cents": difference, "shares": counted_shares, "difference_shares": differences,
            "unassigned_cents": event_shares.get(None, 0), "status": status,
        })
    if gross is not None and known_credit > gross:
        issues.append(("credit_exceeds_cost", "Review the return entries. Their credits exceed the adjusted item cost."))
    if shares.get(None):
        issues.append(("unassigned_credit", "Assign the remaining refund credit."))
    if not statuses:
        refund_state = "none"
    elif known_credit == 0:
        refund_state = "pending"
    elif gross is not None and known_credit >= gross:
        refund_state = "full"
    else:
        refund_state = "partial"
    snapshot.update({
        "credit_cents": known_credit,
        "net_cents": gross - known_credit if gross is not None else None,
        "credit_status": "mixed" if len(statuses) > 1 else next(iter(statuses), None),
        "refund_state": refund_state,
        "return_affected": bool(statuses),
        "allocated_gross_cents": sum(allocation.values()),
        "allocated_credit_cents": sum(amount for person, amount in shares.items() if person is not None),
        "unassigned_gross_cents": gross - sum(allocation.values()) if gross is not None else None,
        "unassigned_credit_cents": shares.get(None, 0),
        "allocations": [
            {"person_id": person, "gross_cents": allocation.get(person, 0), "credit_cents": shares.get(person, 0),
             "net_cents": allocation.get(person, 0) - shares.get(person, 0)}
            for person in dict.fromkeys([*allocation, *(person for person in shares if person is not None)])
        ],
    })
    return updates


def order_refund_evidence(evidence, order_id):
    """Keep posted and reported order totals separate. Never apportion a combined transaction."""
    transactions = evidence.get("transactions") or []
    posted = 0
    seen = set()
    grouped = False
    for transaction in transactions:
        if not transaction.get("is_refund"):
            continue
        order_ids = transaction.get("order_ids") or []
        if order_id not in order_ids:
            continue
        if len(order_ids) != 1:
            grouped = True
            continue
        identity = transaction.get("id")
        if identity and identity in seen:
            continue
        if identity:
            seen.add(identity)
        amount = _amount(transaction.get("amount_cents"))
        if amount is not None:
            posted += abs(amount)
    reported = _amount(evidence.get("refund_total_cents"))
    return posted or None, abs(reported) if reported is not None else None, grouped


def _review(issues, order_id, item_id=None):
    return [
        {"order_id": order_id, "item_id": item_id, "code": code, "message": message}
        for code, message in issues
    ]


def _is_planned_return(item, events, ledger, attributable_refund):
    if item.get("planned_return") is not True or item.get("canceled") or attributable_refund is not None:
        return False
    for index, event in enumerate(events):
        status = str(event.get("status") or "").lower()
        if status not in CANCELED_RETURNS:
            return False
        return_id = str(event.get("id") or index)
        key = f"{item['order_id']}:{item['id']}:{return_id}"
        if ledger.get(key, {}).get("applied_cents"):
            return False
    return True


def calculate(batch):
    """Return all item and order totals, independent of the display filters."""
    result = {"items": {}, "orders": {}, "review": [], "return_updates": []}
    people = {person["id"] for person in batch.get("people", [])}
    ledger = batch.get("return_ledger", {})
    items_by_order = defaultdict(list)
    for item in batch.get("items", []):
        items_by_order[item["order_id"]].append(item)
    for order_id, items in items_by_order.items():
        order = batch.get("orders", {}).get(order_id, {})
        fetched = order.get("evidence") or {}
        lookup = order.get("latest_evidence") or fetched
        manual = order.get("manual") or {}
        evidence = {**fetched, **manual}
        matched, ambiguous = _match_items(items, evidence.get("items") or [])
        order_issues = []
        if order.get("refund_review"):
            order_issues.append(("refund_import_review", "Review the imported refunds before applying another credit."))
        item_issues = defaultdict(list)
        snapshots = result["items"]
        for item in items:
            item_id = item["id"]
            remote = matched.get(item_id, {})
            issues = item_issues[item_id]
            base, basis, source = _line_amount(item, remote, issues)
            if item_id in ambiguous and source != "manual":
                issues.append(("ambiguous_item_match", "More than one item could match the Amazon item details."))
            snapshots[item_id] = {
                "base_cents": base, "gross_cents": base, "adjustment_cents": 0,
                "price_basis": basis, "price_source": source,
                "source_cents": item.get("source_cents"), "evidence_cents": remote.get("price_cents"),
                "evidence_price_basis": remote.get("price_basis"),
            }
        _item_adjustments(items, snapshots, evidence, order_issues)
        all_priced = all(snapshots[item["id"]]["gross_cents"] is not None for item in items)
        known_gross = sum(snapshots[item["id"]]["gross_cents"] or 0 for item in items)
        target = _amount(evidence.get("total_cents"))
        if target is None and any(not item.get("canceled") for item in items):
            order_issues.append(("missing_order_total", "Confirm the purchase total to reconcile this order."))
        elif target is not None and all_priced and target != known_gross:
            order_issues.append(("order_difference", "Item prices and adjustments differ from the documented purchase total."))

        active_items = [item for item in items if not item.get("canceled")]
        posted_refund, reported_refund, grouped_refund = order_refund_evidence(fetched, order_id)
        forwarded = order.get("forwarded_refund") or {}
        if forwarded and (forwarded.get("fetched_at") or "") >= (fetched.get("fetched_at") or ""):
            posted_refund = forwarded.get("posted_cents")
            reported_refund = forwarded.get("reported_cents")
            grouped_refund = forwarded.get("grouped", False)
        routes = batch.get("refund_routes", {}).get(order_id, [])
        recorded_here = any(
            entry.get("order_id") == order_id and entry.get("batch_id", batch.get("id")) == batch.get("id")
            for entry in ledger.values()
        )
        routed_elsewhere = bool(routes) and not recorded_here
        confirmed_refund = _amount(manual.get("refund_total_cents"))
        refund_conflict = posted_refund is not None and reported_refund is not None and posted_refund != reported_refund
        attributable_refund = confirmed_refund
        if confirmed_refund is None and not routed_elsewhere:
            if grouped_refund:
                order_issues.append(("grouped_refund", "A refund spans multiple orders. Confirm this order's amount."))
            if refund_conflict:
                order_issues.append(("conflicting_refund_totals", "The posted refunds and order summary differ. Confirm this order's amount."))
            if not grouped_refund and not refund_conflict:
                attributable_refund = posted_refund
        single_item_refund = attributable_refund if len(active_items) == 1 and attributable_refund else None
        issued_credit = 0
        order_credit = 0
        for item in items:
            item_id = item["id"]
            snapshot = snapshots[item_id]
            issues = item_issues[item_id]
            item_refund = single_item_refund if not item.get("canceled") else None
            events = [] if routed_elsewhere else _return_events(item, item_refund)
            planned = not routed_elsewhere and _is_planned_return(item, events, ledger, item_refund)
            gross = snapshot["gross_cents"]
            allocation = {} if planned else _assignment_amounts(item, gross, people, issues)
            updates = _apply_returns(item, snapshot, allocation, people, [] if planned else events, ledger, issues)
            snapshot.update(planned_return=planned, planned_return_cents=gross if planned else None)
            if planned:
                snapshot.update(refund_state="planned", return_affected=True, unassigned_gross_cents=0 if gross is not None else None)
                issues.append(("planned_return", "Confirm the return or clear the plan before finalizing this item."))
            if routed_elsewhere and (posted_refund or reported_refund or item.get("returns") or item.get("return_hint")):
                snapshot["return_affected"] = True
            issued_credit += sum(update["actual_cents"] or 0 for update in updates)
            order_credit += snapshot["credit_cents"]
            result["return_updates"].extend(updates)
            snapshot["issues"] = _review(issues, order_id, item_id)
            result["review"].extend(snapshot["issues"])
        observed_refund = confirmed_refund if confirmed_refund is not None else posted_refund
        if observed_refund is None:
            observed_refund = reported_refund
        if observed_refund is not None and issued_credit != observed_refund and not routed_elsewhere:
            order_issues.append(("unmatched_order_refund", "The order refund differs from the issued credits assigned to items. Review the order."))
        review = _review(order_issues, order_id)
        if routed_elsewhere:
            names = ", ".join(entry.get("batch_name") or "Saved batch" for entry in routes)
            review.append({
                "order_id": order_id, "item_id": None, "code": "refund_recorded_elsewhere",
                "message": f"Return credit is recorded in {names}. Review any refund difference there.",
                "linked_batches": routes, "blocking": False,
            })
        result["orders"][order_id] = {
            "gross_cents": known_gross if all_priced else None, "known_gross_cents": known_gross,
            "target_cents": target, "difference_cents": target - known_gross if target is not None and all_priced else None,
            "credit_cents": order_credit, "net_cents": known_gross - order_credit if all_priced else None,
            "posted_refund_cents": posted_refund, "reported_refund_cents": reported_refund,
            "confirmed_refund_cents": confirmed_refund,
            "cards": evidence.get("cards") or [], "issues": review,
            "source_status": lookup.get("status"), "source_error": lookup.get("error"),
        }
        result["review"].extend(review)
    result["retained_returns"] = retained_returns(batch)
    return result


def retained_returns(batch):
    """Keep the financial reference for credited items trimmed from this batch."""
    current_ids = {item["id"] for item in batch.get("items", [])}
    entries = []
    for key, record in batch.get("return_ledger", {}).items():
        if record.get("batch_id", batch.get("id")) != batch.get("id") or record["item_id"] in current_ids:
            continue
        observed = (batch["orders"].get(record["order_id"]) or {}).get("forwarded_refund") or {}
        others = [
            value for value in batch["return_ledger"].values()
            if value["order_id"] == record["order_id"]
            and value.get("batch_id", batch.get("id")) == batch.get("id")
        ]
        posted = observed.get("posted_cents")
        reported = observed.get("reported_cents")
        difference = None
        if len(others) == 1 and posted is not None and reported in (None, posted) and not observed.get("grouped"):
            difference = posted - record["applied_cents"]
        entries.append({**record, "key": key, "difference_cents": difference})
    return entries
