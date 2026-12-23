# Design

## Context

See [proposal.md](proposal.md) for the workflow and motivation. The first local app is implemented and the signed-in Amazon pilot is pending. The source CSV contains 573 item rows across 366 orders, with an extra malformed row. More than one row can share an order ID, ASIN, and shipment ID. Some quantities exceed one, the older price field can be ambiguous, and the transaction column is blank. There are 23 top-level product categories and nine uncategorized item rows.

## Goals / Non-Goals

**Goals**

- Support a repeatable local launch and preserve work when the browser, the app, or the Amazon connection is interrupted.
- Make each person's cost traceable to purchase amounts, allocations, and return credits.

**Non-Goals**

- Cloud deployment, shared logins, or cross-account settlement.
- Tracking transfers between people and automatically merging overlapping exports.

## Decisions

### Local app and active state

Run a Python web app bound to the loopback interface with a single documented local launch command and a locked environment. Extend the existing local SQLite database with a record for each saved batch and a setting for the active batch ID. Give each batch its own stable ID, name, date range, status, items, people references, assignments, fetched evidence, manual corrections, and report settings. Keep the Amazon session in the user's private local configuration directory.

Use shared local person IDs with membership recorded per batch. Store named groups with the batch roster. Each group has at least two distinct roster members, and a person may join several groups. New batch includes an unchecked option to copy the people and groups from a saved batch. Each batch can edit its roster independently.

### CSV rows and Amazon evidence

Use the selected source and purchase dates to define the batch. Retain CSV row occurrences using an import fingerprint and row identity. Preserve repeats and link by marketplace and order ID. Use ASIN, quantity, and shipment as supporting evidence when matching item details. If those fields identify multiple possible rows, show the source evidence in Needs review.

Start on Saved batches, listing batch names, dates, counts, and status. New batch offers Upload CSV and Import from Amazon. Show the Amazon connection status and let the user sign in on Amazon's own page directly from the list. Opening a batch enters its workspace, where the user can return to the list. A confirmed deletion removes only the selected batch and its local evidence, assignments, and counted return records. Checkpoints for a deleted batch stop saving to that batch. Preview and validate the source and selected dates before creating a record. File fingerprints and signed-in account and marketplace references identify the input source. Compare marketplace and order IDs within the selected range to find overlaps and show the earlier batches before the user confirms.

Find duplicates runs on demand against a saved batch's selected date range. Store date bounds alongside each batch so SQLite can filter candidate batches before loading their contents. Compare marketplace and order IDs within the date overlap. Compare exact CSV row identities only within matched orders and use the prior finalized report scope to identify counted items. Show results as review badges and leave the batch data intact.

For an exact input fingerprint and date range match, offer Open existing batch. Accept an optional name at creation and allow metadata-only renames from the saved list or the workspace. Display the original filename separately from the editable name for file imports. Display the selected dates immediately beneath the name. Treat applying a date range as a reversible filter. Surface Trim to selected dates whenever out-of-range rows remain, with a preview of the excluded dates, rows, and assignments before committing removal. Scope the removal to the selected batch and keep counted return references for reconciliation.

Store order totals, item prices, charge events, and return or refund events separately. Card labels come from known funding records. A transaction linked to multiple orders stays one transaction, with any unknown per-order share visible for review. Keep user corrections separate from fetched values so refreshes preserve them.

### Amazon connection and the pilot

Use a small adapter around `amazon-orders` so CSV import, review, and exports remain available independently. Sign in interactively on Amazon's own page. Begin with a pilot that compares a small set of signed-in results with the source pages and receipts. Include multiple quantities, split shipments, repeated ASINs, full and partial refunds, an initiated return, and mixed card and gift balance when available. Use the results to choose which fields can be filled automatically and which require review.

Direct import begins with order discovery using the same signed-in adapter. Convert each preset into concrete local calendar dates including today. For arbitrary ranges, fetch the history pages needed to cover both boundaries, then filter by exact purchase dates before adding an order to the preview. Reuse matching cached evidence and the existing detail fetch queue for items and payments. Preserve the discovery checkpoint if the job pauses. Label partial coverage and keep preview data separate from saved batches until the user creates one.

Normalize directly discovered orders and item occurrences into the same batch model used for CSV input. Retain source references and attach later charges and refunds by their matching order. At batch creation, fill a blank category only when previous nonblank CSV categories agree for an exact validated ASIN in the same marketplace. Keep unmatched items under Uncategorized. Save category edits from Review item in the current batch and use them in grouping, Review, and itemized CSV exports. Keep unknown prices, cards, or refund matches available for manual review and mark sync status from the same evidence used for CSV enrichment.

Fetch only selected order IDs with one active fetch at a time. Both fetch and refresh use up to two workers with staggered order starts. Each worker fetches order details and payment transactions scoped to that order. Tag the fetch with its batch ID so lookups land in the right batch after switching views or opening another batch. Checkpoint each order as its details arrive.

Share pause and retry state across workers. Stop new requests on a user pause, a rate limit, or required sign-in. Honor Amazon's retry delay and use bounded retries for transient failures. Resume from the orders still pending. Prefer a user-requested refresh for newer payments and returns.

Seed a new batch with timestamped source evidence already fetched for matching orders on the same account and marketplace. Keep derived allocations and manual overrides in their own batches. Display Synced, Partial sync, or Sync issue according to the saved retrieval result. Use the sync filter for browsing. Report scope continues to use the selected date range and the explicit card and return options.

### Assignment and review workspace

Use the same batch in Assign and Review & export. Keep both views reachable above long item lists at every width. Assign shows unfinished work in the selected dates alongside a separate count for matches to the current view. Person totals in Assign can be opened from the workbench and use its matching items. Review reports use their own explicit scope. Keep Order and Category groupings, using the first category segment as the group and retaining the full path.

Start new batches in Category and honor a saved grouping when reopening. Use a compact batch header with date and sync controls. Saved batches open by name, with a separate action menu for Rename and Delete. New batch offers CSV and Amazon. Use warm paper and walnut for primary actions, quiet dividers, and labeled states for issues and warnings.

In both views, show matching items that need assignment first and keep items with unassigned units there. Move fully assigned rows to an **Already assigned** section below that starts collapsed and can be opened to review or change an allocation. Show canceled items in a separate section and open the groups and sections that contain search matches. Keep amount, assignee, and Split on the row. Details opens an item or order inspector with source links, returns, and duplicate evidence, using a side panel on wide screens and a sheet on narrow screens. Show bulk actions after selection with the number of selected rows.

In both views, use the item title as a link to its validated Amazon product page in a new tab. Render a plain text title when no supported product link is available. Keep order navigation available through the order controls.

Keep Category groups collapsible and open the first category by default. In Order, initially render a portion of each open list and append more rows as scrolling reaches the end of that portion. Provide a **Load more** control so users can reach the rest of the list without relying on scrolling. Use the in-memory batch for filtering, totals, and selection across displayed and later rows. Lazy-load matching image URLs for identified items near the visible area, including rows with unresolved quantity. Keep matching links when a detail refresh omits them. Store the URL with the evidence and let the browser download the image from an allowed Amazon image host. Omit missing, conflicting, or broken thumbnails from the row.

Save a person or group choice immediately from the row. Offer groups in the split editor and bulk assignment. Resolve a group into equal per-person shares at save time using the existing cent rounding rules. Future group edits leave saved allocations intact. Record the previous allocation so Undo also works when the user changes an existing split. Keep quantities, custom allocations, and Select everyone in the split editor. Give each assignment section its own select-all control with the count of all its matching rows. Show how many assignments will change before applying a bulk edit. Preserve existing shares, including partial allocations, unless the user chooses Replace.

Use an explicit confirmation before clearing assignments throughout a draft batch. Show the batch name and full count of affected items, independent of the selected dates and browsing filters. Use the existing undo record to restore the previously saved splits. Retain the source data and recorded return evidence.

Persist the last valid grouping and browsing filters per active batch. Update affected row controls in place or restore focus by item and action after a save, cancel, or background refresh. When a completed assignment moves below unfinished work, move focus to the next visible item that needs assignment, with a stable fallback when the list is empty. When the selected dates contain no unfinished assignments, offer **Review & export** within Assign. When the browse filters hide all unfinished rows, offer to clear those filters and show the remaining work. Use visible labels, inline validation, and a visible focus indicator across both views.

Use the [workspace proposal](../../../design-system/amazon-order-splitter/pages/workspace.md) as the reference for the Assign and Review & export views. Use the saved-batch flow in this design for import. The [design system](../../../design-system/amazon-order-splitter/MASTER.md) records the proposed palette, typography, and spacing for review.

### Explicit report scope

Put report scope and unresolved work first in Review & export. Display dates, card, returns, and amount basis together. Follow with Spend by category using exact signed amounts, a common zero baseline, and an All people picker that narrows the chart and its contributing item details. Derive the details and chart from the same cent allocations as the report. The chart person picker leaves the CSV scope and exported people unchanged.

Use one report scope for preview, finalization, and both CSV downloads. Whole date range includes all cards and return states within the active start and end dates. Current card and return filters applies those two working filters to the same dates. Present the amount basis and refund evidence cutoff before each download. Item search, group expansion, row selection, and Unassigned only control browsing. Preserve unresolved rows in the draft item report and show the reason for draft status within the chosen scope.

Treat finalized assignments, roster, and dates as settled until the user explicitly reopens the batch as a draft. Retain the already-counted credits through that transition so subsequent refunds can be reconciled against the original amounts.

### Costs and refunds

A planned return is a reversible hold before there is return evidence. Keep the amount in order reconciliation so removing the line cannot change shared tax, shipping, or discounts. Pause per-person allocations, preserve the saved split, and show the held purchase amount separately. An attributable return takes over normal credit handling. A report containing a planned return remains a downloadable draft.

Use integer cents. Distinguish item purchase cost from how that cost was funded. Apply verified line-level adjustments to their known items. Suggest allocations for documented order-level amounts by eligible item price, using a stable remainder rule so the allocated cents equal the source amount. An unmatched difference stays in review. Avoid treating gift balance funding as a price discount.

Keep return initiation, expected refunds, issued refunds, and reversals distinct. A return can be entered from the source status or confirmed manually. Apply its issued or expected amount, or a user-editable estimate from the adjusted cost of identified units, to its original order. Use the item's allocation shares unless the user overrides them. Retain the originating batch ID, order reference, amount, and allocation when the credit is counted. Match later evidence against that record and link to the original batch for the difference. Use the original credit when checking for duplicates across batches. A draft can reflect the latest evidence with the cutoff shown.

## Risks / Trade-offs

- Amazon can change its pages or return incomplete data → The pilot sets coverage expectations, and missing details remain reviewable with source links and editable amounts.
- Older CSVs mix price bases → Preserve the original value and require evidence before using an ambiguous multi-unit amount as final.
- A return can be canceled or paid for less than expected → Keep the original allocation and show the remaining adjustment on that order.
- Different import files can have different row ordering and shapes → Use stable identity for the same file. Surface ambiguous matches instead of merging overlapping exports automatically.

## Migration Plan

Convert the existing single active record into the first saved batch and keep it selected. Preserve its roster, assignments, corrections, fetch checkpoints, and browsing preferences. Keep existing return entries attached to their known source batch. If an older return entry references a replaced batch, preserve the entry and order reference for review. Run the migration transactionally so it can be safely retried.
