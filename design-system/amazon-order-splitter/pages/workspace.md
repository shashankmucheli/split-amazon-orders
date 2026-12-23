# Workspace redesign

Use the [design system](../MASTER.md) as the visual baseline. The findings below come from a source review of the current app and a check of the proposed color pairs.

## What to improve first

| Current behavior | Proposed change |
| --- | --- |
| Finding a saved batch requires opening a separate picker. | Start with the saved batch list and offer **Upload CSV** and **Import from Amazon** alongside it. Open a saved batch by name. Confirm a deletion from its own row and identify the saved work being removed. |
| Each simple assignment opens a dialog, and the first three groups open by default. | Put a person picker on each row. Keep **Split…** for shared amounts and quantities. Add item search, an **Unassigned** filter, and assignment progress on group headers. |
| The label **Select visible** includes items inside collapsed groups. | Say **Select all N matching items**. Before applying a bulk action, show the selected count, how many assignments will change, and how many existing splits will be kept. Keep Undo close to the action. |
| Review and export sit after the item list on narrow windows. | Give **Assign** and **Review & export** top level controls. Keep person totals next to the ledger on wide screens and reachable from the top controls at every width. |
| Saving or fetch progress can rebuild the item list while someone is using it. | Keep row controls stable. After saving or canceling a split, restore focus to its trigger. If the item leaves the Unassigned view, focus the next eligible item in the same group. |

See the [import flow](../../../amazon_splitter/static/app.js#L770), [batch replacement](../../../amazon_splitter/app.py#L66), [assignment editor](../../../amazon_splitter/static/app.js#L459), [bulk selection](../../../amazon_splitter/static/app.js#L800), and [responsive layout](../../../amazon_splitter/static/styles.css#L194).

## Proposed workspace

```text
Amazon Order Splitter                         Amazon details: Not connected
November orders · Nov 1–30 · 82 items                          Change dates

Assign             Review & export (4)                         Edit people
Search items       Unassigned       Group by Category       Card: All cards

Home & Kitchen · 8 of 12 assigned                         Assigned net
  Item                  Qty        Net        Assigned to  Alex       $84.10
  Glass storage set       1     $40.00        [Alex      ▾] Priya      $62.50
  Expected credit $8.00                       Split…      Total     $146.60
  Dish towels             2     $16.00        [Unassigned]
```

The amounts and item labels above are illustrative.

### 1. Import and set the scope

Show saved batches by name, date range, item count, and status. A batch name opens its workspace. Placement and tone distinguish the primary import from the secondary import and batch deletion. In the workspace, show one compact strip with the file name, available dates, selected dates, and item count. Make **Add people** easy to find if the roster is empty. Keep Amazon sign-in and fetch details behind a compact status control. If a fetch pauses, show its reason and the relevant retry or sign-in action there.

### 2. Assign

Keep Order and Category groupings. Show a short category label on the row and its complete path in item details. Keep the order reference available in Category view. Search by item name or order number and show the number of matching items.

Each row offers a named owner picker that saves one person on selection. **Split…** opens the editor with the current assignment and immediate totals. In the shared mode, put **Select everyone** beside the people list and show the resulting dollar shares. In custom or quantity mode, show what remains so the user can finish the split without mental arithmetic.

### 3. Review and export

Lead with a category-spend chart that displays signed dollar values for all people or one person. Show separate counts for **Unassigned items** and **Amounts to review**. The second queue groups related issues by order and shows the amount and the next available action. Display expected and issued amounts alongside each other when a settled credit changes, with the resulting difference on the original order.

Show the exact date range, card filter, return filter, amount basis, and refund cutoff beside the download controls. Let the user explicitly choose the whole date range or the current card and return filters. Searches and assignment filters help navigate the ledger. Display unresolved work in the chosen report scope and label downloads **Draft** while material entries remain.

## Implementation order

1. Protect batch replacement, make bulk scope explicit, and keep keyboard focus stable during saves and polling.
2. Add inline assignment and search, make Review & export directly reachable, and consolidate setup into a compact header.
3. Apply the visual tokens and inspect the finished flow at 375, 768, and 1280 CSS px, at 200% zoom, and with keyboard navigation and reduced motion.
