"""Select a small, redacted Amazon coverage pilot from a source CSV."""

import argparse
from collections import Counter, defaultdict
import csv
from decimal import Decimal, InvalidOperation
import os
from pathlib import Path
import time

from .amazon import AmazonBridge, _ORDER_ID


def select_cases(path, limit, selected=()):
    groups = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            order_id = (row.get("order id") or "").strip()
            quantity = (row.get("quantity") or "").strip()
            if not _ORDER_ID.fullmatch(order_id) or not quantity.isdecimal():
                continue
            if int(quantity) and row.get("description"):
                groups[order_id].append(row)
    candidates = {}
    for order_id, rows in groups.items():
        statuses = [str(row.get("shipping status") or "").casefold() for row in rows]
        shipments = {row["shipment id"] for row in rows if row.get("shipment id")}
        asins = Counter(row["ASIN"] for row in rows if row.get("ASIN"))
        tags = set()
        if any("return started" in status for status in statuses):
            tags.add("initiated return")
        if any("return complete" in status for status in statuses):
            tags.add("completed return")
        if any(int(row["quantity"]) > 1 for row in rows):
            tags.add("multiple units")
        if len(shipments) > 1:
            tags.add("split shipments")
        if any(count > 1 for count in asins.values()):
            tags.add("repeated ASIN")
        if len(rows) == 1 and not tags:
            tags.add("single line")
        candidates[order_id] = tags
    if selected:
        if any(order_id not in groups for order_id in selected):
            raise ValueError("Every chosen order must exist in the CSV.")
        return [(order_id, groups[order_id], sorted(candidates[order_id])) for order_id in selected]
    covered = set()
    accepted = []
    newest_first = sorted(groups, key=lambda order_id: groups[order_id][0].get("order date") or "", reverse=True)
    for _ in range(min(limit, len(groups))):
        order_id = max(newest_first, key=lambda key: len(candidates[key] - covered))
        newest_first.remove(order_id)
        tags = candidates[order_id]
        covered.update(tags)
        accepted.append((order_id, groups[order_id], sorted(tags)))
    return accepted


def _csv_price_matches(rows, subtotal):
    if subtotal is None:
        return "unknown"
    try:
        prices = [int(Decimal(row["price"].strip().removeprefix("$").replace(",", "")) * 100) for row in rows]
    except (AttributeError, InvalidOperation, TypeError, ValueError):
        return "unknown"
    matches = []
    if sum(prices) == subtotal:
        matches.append("CSV line prices")
    if sum(price * int(row["quantity"]) for price, row in zip(prices, rows)) == subtotal:
        matches.append("CSV unit prices")
    return " / ".join(matches) or "different"


def _print_result(number, rows, evidence):
    csv_asins = Counter(row["ASIN"] for row in rows if row.get("ASIN"))
    items = evidence.get("items", [])
    fetched_asins = Counter(item["asin"] for item in items if item.get("asin"))
    transactions = evidence.get("transactions", [])
    refunds = [row for row in transactions if row["is_refund"]]
    cards_confirmed = sum(row["charge_cents"] is not None for row in evidence.get("cards", []))
    print(
        f"Case {number}: {evidence['status']}; "
        f"item rows {len(rows)} CSV / {len(items)} Amazon; "
        f"ASIN occurrences {'agree' if csv_asins == fetched_asins else 'differ'}; "
        f"price against subtotal: {_csv_price_matches(rows, evidence.get('subtotal_cents'))}; "
        f"order total {'available' if evidence.get('total_cents') is not None else 'missing or unverified'}; "
        f"cards with charge amounts {cards_confirmed}; "
        f"refund transactions {len(refunds)}; "
        f"refund summary {'available' if evidence.get('refund_total_cents') is not None else 'missing'}; "
        f"gift balance {'present' if evidence.get('gift_card_cents') else 'unconfirmed'}"
    )


def _wait(bridge):
    while bridge.status()["busy"]:
        time.sleep(0.25)
    return bridge.status()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path)
    default_directory = Path.home() / "Library" / "Application Support" / "Amazon Order Splitter"
    parser.add_argument(
        "--data-dir", type=Path,
        default=os.environ.get("AMAZON_SPLITTER_DATA_DIR") or default_directory,
    )
    parser.add_argument("--limit", type=int, choices=range(1, 9), default=6)
    parser.add_argument("--order-id", action="append", default=[], help="Choose a CSV order for the sample. Repeat up to eight times.")
    parser.add_argument("--connect", action="store_true", help="Open Amazon's own browser sign-in before fetching.")
    parser.add_argument("--live", action="store_true", help="Fetch the selected pilot orders. Default is read-only CSV preview.")
    parser.add_argument("--show-order-numbers", action="store_true", help="Include private order numbers for a manual comparison.")
    args = parser.parse_args()
    selected = list(dict.fromkeys(args.order_id))
    if len(selected) > 8:
        parser.error("Choose at most eight pilot orders.")
    try:
        cases = select_cases(args.csv_path, args.limit, selected)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    by_id = {order_id: (index, rows) for index, (order_id, rows, _) in enumerate(cases, 1)}
    for index, (order_id, rows, tags) in enumerate(cases, 1):
        label = f" [{order_id}]" if args.show_order_numbers else ""
        print(f"Case {index}{label}: {', '.join(tags) or 'additional order'} ({len(rows)} source rows)")
    if not args.live and not args.connect:
        print("Preview only. No Amazon requests were made.")
        return

    bridge = AmazonBridge(args.data_dir.expanduser())
    if not bridge.status()["available"]:
        parser.error(bridge.status()["message"])
    if args.connect:
        bridge.start_login()
        print("Finish signing in on Amazon's browser page, then return here.", flush=True)
        print(_wait(bridge)["message"], flush=True)
    if not args.live:
        return
    results = {}
    try:
        bridge.start_fetch(by_id, results.__setitem__)
    except (RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    outcome = _wait(bridge)
    for order_id, evidence in results.items():
        number, rows = by_id[order_id]
        _print_result(number, rows, evidence)
    print(outcome["message"])
    print("Compare these coverage observations with Amazon's receipts, payments, and returns.")


if __name__ == "__main__":
    main()
