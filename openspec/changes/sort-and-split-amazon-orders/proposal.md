# Proposal

## Why

The Amazon order CSV lists individual items, but it can lack the charges, cards, and refund amounts needed to split purchases accurately. A repeatable local workflow lets the user start from a file or collect a batch directly from signed-in Amazon order history.

## What Changes

- On first load and from New batch, offer Upload CSV or Import from Amazon. For Amazon history, offer Last 7 days, Last 30 days, Last 90 days, and Custom range, then retrieve matching orders through the signed-in connector.
- Preview the source, purchase dates, and available item and order counts. Suggest reopening an exact matching saved batch and flag orders already present in another batch. Let the user explicitly remove rows outside the selected dates from the current batch.
- Fetch order and payment details through the user's Amazon session. Show sync badges and a browse filter. Save successful lookups, pause when Amazon limits requests or requires sign-in, and let the user enter missing information.
- Use a calm ledger with dates, connection controls, and secondary filters behind labeled disclosures. Start each new batch in Category and restore saved groupings and filters when reopening a batch. In Order, show items that need assignment directly under compact order headers, with completed and canceled items in separate sections below.
- Let the user pick a person or a named group directly on the row and undo the change. Manage groups alongside people and split group purchases evenly among their members. Keep a split editor for quantities, shared costs, and Select everyone. Show the exact scope of a bulk action before applying it.
- Count initiated returns in the original order's batch. Compare later refunds with the credit already counted and show any difference in the batch that counted the credit.
- Save each batch in local SQLite. Let the user opt in to reusing people and groups from a prior batch. Reuse available Amazon evidence for matching orders with its fetch date. Require an explicit reopen before changing a finalized batch's assignments or scope.
- Before exporting itemized allocations and per-person totals as CSVs, let the user choose the whole date range or the current card and return filters and show the selected report scope.

## Capabilities

### New Capabilities

- `amazon-order-batches` handles local import, date selection, Amazon sign-in and data collection, and views by order, category, and payment card.
- `purchase-allocation` handles manual assignment, financial reconciliation, return credits, and CSV reports.

### Modified Capabilities

## Impact

- Adds a local app, persisted batch data, and an optional Amazon connection based on `amazon-orders`.
- The first implementation task is a small signed-in pilot to establish which prices, charges, and refunds Amazon actually supplies for this account.
- Migrate the current active batch into the saved batch list with its assignments, corrections, and return credits intact. Web hosting remains deferred.
