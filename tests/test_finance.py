import unittest

from amazon_splitter.finance import calculate


def item(item_id="line", **values):
    return {
        "id": item_id, "order_id": "order", "title": "Product", "asin": "sample",
        "quantity": 1, "source_cents": 1001,
        "assignments": [{"person_id": "a"}, {"person_id": "b"}],
        **values,
    }


def batch(*items, evidence=None, manual=None, ledger=None):
    return {
        "people": [{"id": person, "name": person.upper()} for person in "abc"],
        "items": list(items),
        "orders": {"order": {"evidence": evidence or {}, "manual": manual or {}}},
        "return_ledger": ledger or {},
    }


class FinanceTests(unittest.TestCase):
    def test_equal_shares_and_partial_refund_reconcile_every_cent(self):
        line = item(assignments=[{"person_id": person} for person in "abc"], returns=[{"issued_cents": 101}])
        result = calculate(batch(line, evidence={"total_cents": 1001}))
        shares = result["items"]["line"]["allocations"]
        self.assertEqual([row["gross_cents"] for row in shares], [334, 334, 333])
        self.assertEqual([row["credit_cents"] for row in shares], [34, 34, 33])
        self.assertEqual(sum(row["net_cents"] for row in shares), 900)
        self.assertEqual(result["items"]["line"]["refund_state"], "partial")
        self.assertFalse(result["review"])

    def test_partial_quantity_leaves_unassigned_cost_and_credit(self):
        line = item(quantity=3, manual_cents=1000, assignments=[{"person_id": "a", "quantity": 1}],
                    returns=[{"quantity": 1}])
        result = calculate(batch(line, evidence={"total_cents": 1000}))["items"]["line"]
        self.assertEqual(result["unassigned_gross_cents"], 667)
        self.assertEqual(result["credit_cents"], 333)
        self.assertEqual(result["unassigned_credit_cents"], 222)
        self.assertEqual(result["credit_status"], "expected")
        self.assertTrue(result["return_affected"])

    def test_ambiguous_price_and_evidence_are_not_guessed(self):
        lines = [item("one", quantity=2), item("two", quantity=2)]
        evidence = {"items": [{"asin": "sample", "quantity": 2, "price_cents": 199, "price_basis": "unit"}]}
        result = calculate(batch(*lines, evidence=evidence))
        for identity in ("one", "two"):
            self.assertIsNone(result["items"][identity]["gross_cents"])
            codes = {issue["code"] for issue in result["items"][identity]["issues"]}
            self.assertEqual(codes, {"ambiguous_item_match", "ambiguous_price"})

    def test_unit_evidence_and_order_adjustments(self):
        lines = [item("one", quantity=2, shipment_id="A"), item("two", quantity=2, shipment_id="B")]
        evidence = {
            "items": [
                {"asin": "sample", "quantity": 2, "shipment_id": "A", "price_cents": 200, "price_basis": "unit"},
                {"asin": "sample", "quantity": 2, "shipment_id": "B", "price_cents": 300, "price_basis": "unit"},
            ],
            "total_cents": 899, "adjustments_cents": -101,
            "cards": [{"label": "Visa", "charge_cents": 600}],
        }
        result = calculate(batch(*lines, evidence=evidence))
        self.assertEqual(result["items"]["one"]["adjustment_cents"], -40)
        self.assertEqual(result["items"]["two"]["adjustment_cents"], -61)
        self.assertEqual(result["orders"]["order"]["net_cents"], 899)
        self.assertEqual(result["orders"]["order"]["cards"][0]["charge_cents"], 600)
        self.assertFalse(result["review"])

    def test_refund_posting_reports_only_change_from_counted_credit(self):
        base = item(source_cents=4000, returns=[{"id": "source", "expected_cents": 3000}])
        expected = calculate(batch(base, evidence={"total_cents": 4000}))
        original = expected["return_updates"][0]
        ledger = {original["key"]: original}
        for amount, status, difference in [(3000, "issued", 0), (2600, "issued", -400), (None, "canceled", -3000)]:
            with self.subTest(status=status, amount=amount):
                line = {**base, "returns": [{"id": "source", "status": status, "issued_cents": amount}]}
                current = calculate(batch(line, evidence={"total_cents": 4000}, ledger=ledger))
                update = current["return_updates"][0]
                self.assertEqual(update["difference_cents"], difference)
                self.assertEqual(sum(update["difference_shares"].values()), difference)
                self.assertEqual(current["items"]["line"]["net_cents"], 4000 - (amount or 0))

    def test_amazon_transaction_and_aggregate_are_one_credit(self):
        evidence = {"total_cents": 1001, "refund_total_cents": 1001,
                    "transactions": [{"is_refund": True, "amount_cents": 1001, "order_ids": ["order"]}]}
        result = calculate(batch(item(), evidence=evidence))
        self.assertEqual(result["items"]["line"]["net_cents"], 0)
        self.assertEqual(result["items"]["line"]["refund_state"], "full")
        self.assertFalse(result["review"])

    def test_single_posted_refund_closes_existing_event_and_uses_prior_people(self):
        line = item(source_cents=4000, assignments=[{"person_id": "a", "cents": 3000}, {"person_id": "b", "cents": 1000}],
                    returns=[{"id": "custom", "expected_cents": 3000, "status": "initiated"}])
        original = calculate(batch(line, evidence={"total_cents": 4000}))["return_updates"][0]
        self.assertEqual(original["shares"], {"a": 2250, "b": 750})
        reopened = {**line, "assignments": []}
        evidence = {"total_cents": 4000,
                    "transactions": [{"is_refund": True, "amount_cents": 2600, "order_ids": ["order"]}]}
        result = calculate(batch(reopened, evidence=evidence, ledger={original["key"]: original}))
        update = result["return_updates"][0]
        self.assertEqual(update["key"], original["key"])
        self.assertEqual(update["actual_cents"], 2600)
        self.assertEqual(update["difference_shares"], {"a": -300, "b": -100})
        self.assertEqual(update["unassigned_cents"], 0)

    def test_disagreeing_aggregate_does_not_replace_manual_refund(self):
        line = item(returns=[{"id": "manual", "issued_cents": 150}])
        evidence = {"total_cents": 1001, "refund_total_cents": 300,
                    "transactions": [{"is_refund": True, "amount_cents": 200, "order_ids": ["order"]}]}
        result = calculate(batch(line, evidence=evidence))
        self.assertEqual(result["return_updates"][0]["actual_cents"], 150)
        self.assertIn("conflicting_refund_totals", [entry["code"] for entry in result["review"]])

    def test_multiple_existing_returns_require_manual_match(self):
        line = item(returns=[{"id": "one", "expected_cents": 150}, {"id": "two", "expected_cents": 150}])
        evidence = {"total_cents": 1001,
                    "transactions": [{"is_refund": True, "amount_cents": 250, "order_ids": ["order"]}]}
        result = calculate(batch(line, evidence=evidence))
        self.assertEqual([update["actual_cents"] for update in result["return_updates"]], [None, None])
        self.assertIn("unmatched_order_refund", [entry["code"] for entry in result["review"]])

    def test_combined_refund_transaction_is_left_for_review(self):
        evidence = {"total_cents": 1001,
                    "transactions": [{"is_refund": True, "amount_cents": 111, "order_ids": ["order", "other"]}]}
        result = calculate(batch(item(), evidence=evidence))
        self.assertEqual(result["items"]["line"]["credit_cents"], 0)
        self.assertIn("grouped_refund", [entry["code"] for entry in result["review"]])

    def test_confirmed_order_share_clears_grouped_refund_after_item_allocation(self):
        evidence = {"total_cents": 2002,
                    "transactions": [{"is_refund": True, "amount_cents": 400, "order_ids": ["order", "other"]}]}
        lines = [item("one", returns=[{"id": "pending", "expected_cents": 150}]), item("two")]
        unresolved = calculate(batch(*lines, evidence=evidence, manual={"refund_total_cents": 175}))
        self.assertEqual(unresolved["items"]["one"]["credit_status"], "expected")
        self.assertEqual([entry["code"] for entry in unresolved["review"]], ["unmatched_order_refund"])
        lines[0]["returns"][0]["issued_cents"] = 175
        resolved = calculate(batch(*lines, evidence=evidence, manual={"refund_total_cents": 175}))
        self.assertEqual(resolved["orders"]["order"]["credit_cents"], 175)
        self.assertEqual(resolved["items"]["one"]["credit_status"], "issued")
        self.assertFalse(resolved["review"])


if __name__ == "__main__":
    unittest.main()
