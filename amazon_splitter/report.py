"""Select an export scope and write CSV reports."""

import csv
import io
from collections import defaultdict

from .batch import category_group, selected_items


RETURN_FILTERS = {
    "all": None,
    "none": {"none", "unaffected"},
    "unaffected": {"none", "unaffected"},
    "full": {"full"},
    "partial": {"partial"},
    "no-full": {"none", "unaffected", "partial", "unknown", "pending", "planned"},
}
REFUND_REVIEW = {
    "conflicting_refund_totals", "credit_exceeds_cost", "grouped_refund", "invalid_return_shares", "refund_difference",
    "unassigned_credit", "unknown_return_amount", "unknown_return_quantity", "unmatched_order_refund",
}
ASSIGNMENT_REVIEW = {"unassigned", "unassigned_quantity"}


def report_filters(filters):
    """Select the report settings independently of the item browser."""
    selection = filters.get("scope") or "filtered"
    if selection not in ("whole", "filtered"):
        raise ValueError("Choose the whole date range or the current filters.")
    card = "all" if selection == "whole" else filters.get("card") or "all"
    returns = "all" if selection == "whole" else filters.get("returns") or "all"
    basis = filters.get("basis") or "net"
    if not isinstance(card, str) or not isinstance(returns, str) or returns not in RETURN_FILTERS:
        raise ValueError("Choose valid card and return filters.")
    if basis not in ("gross", "net"):
        raise ValueError("Choose amounts before or after credits.")
    return {"scope": selection, "card": card, "returns": returns, "basis": basis}


def scope(batch, calculation, filters):
    card = filters.get("card") or "all"
    returns = filters.get("returns") or "all"
    allowed = RETURN_FILTERS.get(returns)
    items = []
    for item in selected_items(batch):
        order = calculation["orders"].get(item["order_id"], {})
        labels = [entry["label"] for entry in order.get("cards", []) if entry.get("label")]
        if card == "unknown" and labels:
            continue
        if card not in ("all", "unknown") and card not in labels:
            continue
        result = calculation["items"].get(item["id"], {})
        state = result.get("refund_state") or "none"
        if returns == "unaffected" and result.get("return_affected"):
            continue
        if returns == "none" and state == "pending":
            items.append((item, result))
            continue
        if allowed is not None and state not in allowed:
            continue
        items.append((item, result))
    return items


def review_for_scope(items, calculation):
    item_ids = {item["id"] for item, _ in items}
    order_ids = {item["order_id"] for item, _ in items}
    return [
        review for review in calculation.get("review", [])
        if review.get("order_id") in order_ids
        and (not review.get("item_id") or review["item_id"] in item_ids)
    ]


def incomplete(item, result):
    if result.get("planned_return"):
        return False
    if item["canceled"] and result.get("gross_cents") == 0:
        return False
    gross = result.get("gross_cents")
    return (
        gross is None
        or result.get("allocated_gross_cents") != gross
        or (gross > 0 and not result.get("allocations"))
    )


def report_status(items, calculation, filters):
    review = review_for_scope(items, calculation)
    if filters.get("basis") == "gross":
        review = [
            entry for entry in review
            if entry.get("code") not in REFUND_REVIEW and not entry.get("code", "").startswith("refund_")
        ]
    draft = any(entry.get("blocking", True) for entry in review) or any(
        incomplete(item, result) for item, result in items
    )
    return "Draft" if draft else "Reconciled", review


def is_unassigned(item, result=None):
    if item.get("canceled") or (result or {}).get("planned_return"):
        return False
    assignments = item.get("assignments") or []
    return not assignments or (
        all("quantity" in entry for entry in assignments)
        and sum(entry["quantity"] for entry in assignments) < item["quantity"]
    )


def allocation_values(result, basis):
    for share in result.get("allocations", []):
        gross = share.get("gross_cents")
        if gross is not None:
            credit = (share.get("credit_cents") or 0) if basis == "net" else 0
            yield share["person_id"], gross, credit, gross - credit


def report_preview(batch, calculation, filters):
    filters = report_filters(filters)
    items = scope(batch, calculation, filters)
    status, review = report_status(items, calculation, filters)
    amount_review = [entry for entry in review if entry.get("code") not in ASSIGNMENT_REVIEW]
    hold_count = unpriced_holds = known_hold_cents = 0
    totals = {person["id"]: 0 for person in batch["people"]}
    category_spend = defaultdict(lambda: defaultdict(int))
    category_items = defaultdict(list)
    for item, result in items:
        if result.get("planned_return"):
            hold_count += 1
            amount = result.get("planned_return_cents")
            if amount is None:
                unpriced_holds += 1
            else:
                known_hold_cents += amount
            continue
        path = item.get("category") or item.get("category_group") or ""
        category = category_group(path)
        amounts = defaultdict(int)
        for person_id, _, _, net in allocation_values(result, filters["basis"]):
            if person_id in totals:
                totals[person_id] += net
                category_spend[category][person_id] += net
                amounts[person_id] += net
        if amounts:
            category_items[category].append({
                "item_id": item["id"], "title": item["title"], "order_id": item["order_id"],
                "order_date": item["date"], "cents": sum(amounts.values()), "person_cents": dict(amounts),
            })
    return {
        **filters,
        "status": status,
        "item_count": len(items),
        "item_ids": [item["id"] for item, _ in items],
        "order_count": len({item["order_id"] for item, _ in items}),
        "unassigned_count": sum(is_unassigned(item, result) for item, result in items),
        "planned_return_count": hold_count,
        "planned_return_cents": None if hold_count and hold_count == unpriced_holds else known_hold_cents,
        "planned_return_unpriced_count": unpriced_holds,
        "review_count": len(amount_review),
        "review": amount_review,
        "person_totals": totals,
        "category_spend": [
            {"category": category, "cents": sum(amounts.values()), "person_cents": dict(amounts),
             "items": category_items[category]}
            for category, amounts in category_spend.items()
        ],
        "start_date": batch["start_date"],
        "end_date": batch["end_date"],
        "cutoff": batch["cutoff"],
        "finalized": bool(batch.get("finalized")) and (
            batch.get("finalized_scope") == {key: filters[key] for key in ("card", "returns", "basis")}
        ),
    }


def spreadsheet_text(value):
    """Escape strings that a spreadsheet could interpret as formulas."""
    value = str(value or "")
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def dollars(cents):
    if cents is None:
        return ""
    magnitude = abs(cents)
    sign = "-" if cents < 0 else ""
    return f"{sign}{magnitude // 100}.{magnitude % 100:02d}"


def csv_export(batch, calculation, filters, kind):
    filters = report_filters(filters)
    items = scope(batch, calculation, filters)
    status, review = report_status(items, calculation, filters)
    basis = filters["basis"]
    summary = defaultdict(lambda: [0, 0, 0])
    rows = []
    people = {person["id"]: person["name"] for person in batch["people"]}
    metadata = [
        status,
        batch["start_date"] or "",
        batch["end_date"] or "",
        batch["cutoff"] or "",
        spreadsheet_text(filters["card"]),
        filters["returns"],
        basis,
    ]
    for item, result in items:
        if result.get("planned_return"):
            rows.append(item_row(item, "", None, None, None, result, "", metadata))
            continue
        for person_id, gross, credit, net in allocation_values(result, basis):
            amounts = summary[person_id]
            amounts[0] += gross
            amounts[1] += credit
            amounts[2] += net
            rows.append(item_row(item, people.get(person_id, person_id), gross, credit, net, result, "", metadata))
        if incomplete(item, result):
            gross = result.get("gross_cents")
            remainder = None if gross is None else gross - (result.get("allocated_gross_cents") or 0)
            rows.append(item_row(item, "", remainder, None, None, result, "Unassigned or unresolved cost", metadata))
        if basis == "net" and result.get("unassigned_credit_cents"):
            rows.append(item_row(
                item, "", None, result["unassigned_credit_cents"], None, result, "Unassigned refund credit", metadata,
            ))

    if kind == "items":
        headers = [
            "Order ID", "Order Date", "Item", "Category", "ASIN", "Person",
            "Allocated Purchase USD", "Allocated Refund USD", "Allocated Net USD", "Refund Status",
            "Review", "Order URL",
        ]
        for issue in review:
            if issue.get("code") == "planned_return":
                continue
            order_id = issue.get("order_id", "")
            item = next((item for item, _ in items if item["id"] == issue.get("item_id")), None)
            rows.append(item_row(
                item or {"order_id": order_id}, "", None, None, None, {},
                issue.get("message", "Needs review"), metadata,
            ))
    else:
        headers = ["Person", "Allocated Purchase USD", "Allocated Refund USD", "Allocated Net USD", "Review Entries"]
        rows = [
            [spreadsheet_text(name), *(dollars(cents) for cents in summary[person_id]), len(review), *metadata]
            for person_id, name in people.items()
        ]
    headers.extend([
        "Report Status", "Orders From", "Orders Through", "Refund Evidence Through",
        "Card Filter", "Return Filter", "Amount View",
    ])
    if kind == "items":
        headers.append("Planned Return USD")
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(headers)
    writer.writerows(rows)
    return output.getvalue().encode("utf-8-sig")


def item_row(item, person, gross, credit, net, result, review, metadata):
    return [
        spreadsheet_text(item.get("order_id")),
        item.get("date", ""),
        spreadsheet_text(item.get("title")),
        spreadsheet_text(item.get("category")),
        spreadsheet_text(item.get("asin")),
        spreadsheet_text(person),
        dollars(gross),
        dollars(credit),
        dollars(net),
        "Planned return" if result.get("planned_return") else result.get("credit_status") or "",
        spreadsheet_text(review),
        item.get("order_url", ""),
        *metadata,
        dollars(result.get("planned_return_cents")),
    ]
