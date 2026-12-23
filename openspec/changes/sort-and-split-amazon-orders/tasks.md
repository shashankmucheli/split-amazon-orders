# Tasks

## 1. Local pilot

- [x] 1.1 Set up an isolated, locked Python environment and document the local launch and sign-in paths. Verify the documented environment starts on this Mac.
- [ ] 1.2 With the user signing in on Amazon's own page, compare a small sample of CSV orders with the library and Amazon's order, payment, and return pages. Record redacted field coverage and discrepancies for multiple quantities, split shipments, full and partial refunds, an initiated return, and mixed funding where available.
- [ ] 1.3 Document which fields can be imported, fetched, or require manual confirmation. Verify that every missing field identified in the pilot has a source link or manual review path.

## 2. Local workspace and import

- [x] 2.1 Create the loopback app and local storage for batches, people, orders, item rows, and corrections. Verify reopening the app resumes the active batch.
- [x] 2.2 Implement the CSV preview and inclusive order-date selection. Verify the existing export preserves valid row occurrences, reports its incomplete row, and repeated import of the same file preserves assignments.
- [x] 2.3 Implement Order and Category views with order links and Uncategorized. Verify that item counts, selections, and totals stay consistent when switching views.

## 3. Amazon details and review

- [ ] 3.1 Add interactive Amazon sign-in and local session reuse. Verify the CSV workspace remains usable if sign-in is canceled or expires.
- [x] 3.2 Add a scoped fetch queue with durable progress, timeouts, bounded retries, and pause and resume. Verify an interrupted, throttled, or expired session retains completed work and resumes pending orders only.
- [x] 3.3 Match available item and transaction records, accounting for repeated ASINs and transactions that reference multiple orders. Verify that uncertain matches go to manual review and refresh preserves reviewed edits.
- [x] 3.4 Add card filtering and show the known amount charged to the selected card. Verify a card-plus-gift-balance order shows the complete order separately from its card contribution and an unresolved card appears under Unknown card.

## 4. Assignment and reconciliation

- [x] 4.1 Add the manual person picker, quantity assignment, shared amounts, Select everyone, and bulk assignment with undo. Verify even and custom splits reconcile to the cent and default bulk assignment preserves existing shares.
- [x] 4.2 Calculate adjusted item costs and suggest allocations for known order-level tax, shipping, and discounts. Verify rounding preserves the source total and ambiguous quantities or unmatched amounts remain in review.
- [x] 4.3 Count initiated returns on the original orders with issued or expected credits and editable estimates. Verify full and partial credits, shared allocations, and missing return details in the net and filtered views.
- [x] 4.4 Persist credits already counted and apply later refund evidence against them. Verify a matching refund adds no new credit and a partial, reduced, or canceled refund shows only the difference on the original order.

## 5. CSV reports and first batch

- [x] 5.1 Export a new itemized allocations CSV and a separate totals-by-person CSV. Verify their totals agree, shared items contribute only their assigned amounts, and unresolved reports show the draft status and refund cutoff.
- [ ] 5.2 Run the documented workflow end to end on a representative subset of the first batch. Confirm the exported totals trace back to the selected orders, manual assignments, and return credits, and that reopening the app preserves work.

## 6. Workspace usability changes

- [x] 6.1 Add a preview and confirmation for replacing the active CSV. Verify that downloading current reports, canceling, and uploading an invalid replacement preserve the active batch, and that confirmed replacement retains the roster and recorded return credits.
- [x] 6.2 Add Assign and Review & export views with reachable navigation, item search, an Unassigned filter, and separate counts for unassigned work and unresolved amounts. Verify both views are reachable above a long list at desktop and narrow window widths.
- [x] 6.3 Add an inline person picker with immediate save and undo, keep the split editor, and show the exact bulk selection and affected counts. Verify single-person assignment, Select everyone, and custom splits preserve cent totals, and that Undo restores any previous allocation.
- [x] 6.4 Persist the Order or Category grouping and browsing filters for the active batch. Verify reopening restores the view and that a keyboard user keeps focus after saves, editor dismissal, and fetch updates, including when an assigned row leaves the Unassigned view.
- [x] 6.5 Add the explicit whole date range or current card and return filter choice in Review & export. Verify the preview, draft label, finalization, and both CSVs use the selected dates, card and return settings, amount basis, and refund cutoff. Verify browsing search and Unassigned do not narrow the report.
- [x] 6.6 Implement compact Order headers in the original disclosure layout. See task 13.1 for the revised layout.
- [x] 6.7 Apply the calm ledger palette and consolidate dates, Amazon details, and payment filters into labeled disclosures. Verify Category is the initial view, a saved grouping is restored, and the disclosure summaries show the active settings.
- [x] 6.8 Add Amazon sync badges and a browsing filter. Verify completed lookups appear as Synced, partial and failed lookups remain distinguishable, and the filter does not change report scope.

## 7. Save and reopen batches

This section supersedes the active batch replacement flow delivered in 6.1.

- [x] 7.1 Extend the SQLite store to save multiple batches and retain the active selection. Verify migration preserves the current batch, assignments, corrections, fetch progress, and return credits across restarts.
- [x] 7.2 Replace the replacement flow with New batch and Open batch. Verify that two date ranges from the same CSV have independent assignments and report settings, an exact file and date range suggests Open existing batch, and fetch results stay with their originating batch after a switch.
- [x] 7.3 Warn about overlapping orders in the chosen date range before creating a batch. Verify the warning links the order to each matching saved batch and that the user's decision leaves those saved batches intact.
- [x] 7.4 Link recorded return credits to the originating batch. Verify a late refund found during a later batch appears as a difference on the original order in the original batch and is not credited again in the later batch.
- [x] 7.5 Add Trim to selected dates with an explicit preview and confirmation. Verify applying dates and canceling are reversible, confirmed trim affects only the current batch, and stored return credit references remain available.
- [x] 7.6 Add the optional roster reuse checkbox to New batch. Verify reusable people can appear in multiple batches, leaving the option unchecked allows a different roster, and editing one batch does not rewrite earlier memberships or allocations.
- [x] 7.7 Require Reopen as draft before changing a finalized batch's scope, roster, or assignments. Verify the previously counted return credits remain available after reopening.
- [x] 7.8 Reuse timestamped Amazon source evidence for matching orders. Verify the refreshed fields stay scoped to their batch and copied evidence does not carry forward another batch's manual corrections or counted credits.

## 8. Start a batch from Amazon order history

- [x] 8.1 Offer Upload CSV and Import from Amazon on first load and in New batch. Verify a valid saved session continues to date selection and canceled sign-in leaves file import available.
- [x] 8.2 Implement Last 7 days, Last 30 days, Last 90 days, and custom inclusive date ranges in signed-in order discovery. Verify the displayed dates match the request, dates at both boundaries are included, and history spanning calendar years returns only matching orders.
- [x] 8.3 Preview discovered orders and checkpoint incomplete discovery. Verify canceled previews preserve saved batches, a throttled or interrupted lookup resumes without duplicates, and incomplete preview coverage is visible.
- [x] 8.4 Normalize Amazon history into the shared batch model and reuse the existing detail lookup, overlap checks, sync status, and reports. Verify a batch created with no CSV supports item assignment, missing-field review, and both CSV exports.

## 9. Named groups

- [x] 9.1 Save and validate named groups alongside people in each batch. Include groups when copying a roster and verify changes stay within the current batch.
- [x] 9.2 Manage groups in the roster editor and offer them in row, split editor, and bulk assignment controls.
- [x] 9.3 Use equal per-person shares for a selected group. Verify cent totals, CSV output, Undo, and existing splits after group edits.

## 10. Thumbnails in item views

- [x] 10.1 Retain approved image URLs from Amazon order evidence and match them to items. Verify older batches, finalized totals, and exports through offline tests.
- [x] 10.2 Add lazy thumbnails to Order rows. Verify missing or failed thumbnails leave each row usable.
- [x] 10.3 Show lazy thumbnails in expanded Category groups. Verify the default open group shows available thumbnails and collapsed groups start no image requests.

## 11. Concurrent Amazon details

- [x] 11.1 Stagger up to two concurrent order lookups for fetch and refresh. Verify per-order checkpoints, shared pause and retry state, and resuming pending work.

## 12. Product links in item views

- [x] 12.1 Link displayed Category and Order item titles to the respective Amazon product pages in a new tab. Verify order navigation and the plain text fallback for unsupported product links.

## 13. Direct assignment in Order view

- [x] 13.1 Show items that need assignment under compact order headers. Verify that each row exposes its assignment, split, and review controls, thumbnails still lazy-load, and Category groups still open and close.
- [x] 13.2 Move fully assigned items to a collapsed Already assigned section and keep canceled items separately accessible. Verify that partial assignments stay visible, completed assignments retain their controls, and focus moves to a remaining item when available.

## 14. Sections and long order lists

- [x] 14.1 Use the assignment sections in both views. Verify incomplete quantity splits stay above completed items, Category group disclosures remain usable, and search opens a section containing a match.
- [x] 14.2 Scope select-all to matching items in its section, including rows beyond the currently rendered page. Verify accurate counts before bulk assignment, source filters, and protection of existing full and partial shares unless the user chooses Replace.
- [x] 14.3 Add the assignment completion and filter-reset cues. Verify only a completed selected date range produces the Review & export cue, while browsing filters that hide unfinished rows can be cleared without changing the selected dates.
- [x] 14.4 Render long Order lists progressively on scroll with a Load more fallback. Verify the rest of the list remains reachable, selections and filters apply across rendered and later rows, and image loading stays lazy.

## 15. On-demand duplicate scan

- [x] 15.1 Index saved date ranges and read overlapping batches in a single snapshot. Verify inclusive boundaries and migration from older databases.
- [x] 15.2 Compare orders and exact item rows on demand. Verify finalized scope is respected and scanning leaves assignments and totals untouched.
- [x] 15.3 Show batch and item badges with match details in both views. Verify explicit scan, retained results when scrolling, and stale date-range handling.

## 16. Planned returns

- [x] 16.1 Place and clear a planned return in Assign and show its amount separately. Verify undo, retained assignments, and bulk behavior.
- [x] 16.2 Keep planned lines outside person totals and actual refund credits. Verify draft reports, CSV hold amounts, and transition to regular return handling.

## 17. Category spending in Review & export

- [x] 17.1 Aggregate category totals from scoped allocations. Verify gross and net basis, signed shares, and person totals.
- [x] 17.2 Show a responsive labeled bar chart and person filter. Verify filtering the chart preserves the export scope and report controls.

## 18. Saved batches landing page and visual refresh

- [x] 18.1 Make Saved batches the landing page. Verify opening an existing batch, returning to the list, and creating a batch from either source.
- [x] 18.2 Add confirmed deletion of an individual batch. Verify active selection, preservation of other batches, and late fetch checkpoints.
- [x] 18.3 Apply a cool neutral palette and simplify button hierarchy and layout. Verify focus and status contrast, and inspect narrow-width control rules.

## 19. Batch naming and date actions

- [x] 19.1 Accept an optional name at creation and support renaming from Saved batches and the workspace. Verify an empty name resets to the date-based name and finalized data remains intact.
- [x] 19.2 Show the selected dates directly under the batch name and make Trim to selected dates visible when excess rows exist. Verify the existing preview and draft rules.

## 20. Assignment reset and source filename

- [x] 20.1 Add a confirmed Clear assignments action for an entire draft batch. Verify undo, out-of-range rows, and preservation of source data and return records.
- [x] 20.2 Show the original File name in Rename for uploaded files. Verify renaming a batch keeps its source name and the field is shown only for file imports.

## 21. Warm ledger workbench

- [x] 21.1 Apply warm ledger styling and simplify Saved batches and the batch header. Verify opening, creating, renaming and deleting batches and access to sync and trim.
- [x] 21.2 Bring unfinished items forward, show view counts separately from report scope, and reveal bulk actions on selection. Verify inline assignment, split, focus, and undo.
- [x] 21.3 Add an optional item and order inspector for return, source and duplicate evidence. Verify desktop and narrow controls and focus restoration.
- [x] 21.4 Lead Review with report scope and blockers and add category item drill-down. Verify signed allocations, person selection, and unchanged CSV scope.
- [x] 21.5 Keep Create batch visible and available for completed Amazon previews. Verify a saved preview remains usable without another Amazon lookup.

## 22. Sign in from Saved batches

- [x] 22.1 Add Sign in to Amazon and connection status to Saved batches. Verify sign-in can start before a batch is opened or created and that import can reuse the resulting session.

## 23. Direct import thumbnails and categories

- [x] 23.1 Display valid thumbnails for identified items with unknown quantities and retain matching links when a refresh omits them.
- [x] 23.2 Reuse agreed CSV categories on direct batch creation by validated ASIN and marketplace. Let users edit categories from Review item and verify grouping, Review, and itemized CSV output.
