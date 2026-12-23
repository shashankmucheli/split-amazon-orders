# Amazon order batches

## Purpose

Import a date range of itemized Amazon orders and collect the evidence needed to review purchases and payments on this Mac.

## ADDED Requirements

### Requirement: Choose a batch source at first load

When no batch is open and when starting a new batch, the app SHALL offer Upload CSV and Import from Amazon. Import from Amazon SHALL use the saved signed-in session when available or open Amazon sign-in if needed. The CSV workflow SHALL remain available when Amazon sign-in is canceled or unavailable.

#### Scenario: Sign in from Saved batches
- **WHEN** the user selects Sign in to Amazon on Saved batches
- **THEN** the app starts sign-in on Amazon's own page with no batch required
- **AND** Saved batches shows the connection status so the user can continue to import or open a batch

#### Scenario: Start a batch without a CSV
- **WHEN** the user opens the app for the first time and selects Import from Amazon
- **THEN** the app guides the user to sign in if needed and then offers date choices for their order history

#### Scenario: Start without the Amazon connection installed
- **WHEN** the user selects Import from Amazon and the connector is unavailable
- **THEN** the app shows how to enable the connector and leaves Upload CSV available

### Requirement: Discover Amazon orders for the selected dates

The app SHALL fetch order history through the signed-in Amazon connector and include orders placed within the selected inclusive date range. It SHALL offer Last 7 days, Last 30 days, Last 90 days, and Custom range, display the actual dates before fetching, and distinguish complete discovery from interrupted or partial discovery.

#### Scenario: Preview a recent period
- **WHEN** the user chooses Last 7 days
- **THEN** the app shows today and the six preceding local calendar dates as the inclusive range
- **AND** the import preview lists the matching orders and available counts without requiring a CSV

#### Scenario: Resume interrupted discovery
- **WHEN** Amazon limits requests, requires sign-in again, or a connection fails during discovery
- **THEN** the app preserves the orders already found and shows how to resume
- **AND** it labels the preview incomplete until the remaining history is checked

#### Scenario: Save an already completed preview
- **WHEN** the selected dates have a complete saved preview with orders
- **THEN** the app shows Create batch beside the preview controls and can save the batch from local data even while another Amazon action is busy

#### Scenario: Review missing fields on a direct import
- **WHEN** an Amazon order is discovered but a card, category, or item detail is unavailable
- **THEN** the batch keeps the order available for enrichment or manual review
- **AND** items with no resolved category appear under Uncategorized

### Requirement: Create a batch from the orders CSV

The app SHALL accept the existing Amazon item CSV format, preview the available date span, and let the user select an inclusive date range by order date. It SHALL show the resulting item and order counts and report malformed rows.

#### Scenario: Select a subset of an export
- **WHEN** the user imports a file covering several months and chooses one month's dates
- **THEN** the app shows only the orders and items placed within those dates in the active batch
- **AND** associated return and payment dates can fall outside the selected purchase dates

#### Scenario: Preserve repeated items
- **WHEN** two valid source rows in an order share the same ASIN or shipment ID
- **THEN** both remain available for assignment

#### Scenario: Handle an incomplete export row
- **WHEN** a row lacks the item data needed to import it
- **THEN** the app reports the skipped row and imports the valid rows

### Requirement: Create a separate batch from an import preview

The app SHALL preview the selected source, dates, orders, and available item counts before creating a new saved batch. It SHALL preserve existing batches and offer the same assignment, review, and export workflow for either source. Different date ranges can create separate batches from the same CSV or Amazon account.

#### Scenario: Cancel a new batch
- **WHEN** the user previews a file and cancels
- **THEN** the app keeps the current batch open with its saved assignments intact

#### Scenario: Use one export for two date ranges
- **WHEN** the user creates another batch from the same export with a different date range
- **THEN** the app saves a separate batch with its own assignments and dates

#### Scenario: Suggest the existing batch for an identical input
- **WHEN** the same CSV or Amazon account and marketplace, along with the selected date range, match a saved batch
- **THEN** the app suggests opening that batch before creating another

### Requirement: Trim a batch to its selected dates

The app SHALL offer an explicit trim action after selecting a date range. Before confirmation, it SHALL show which dates and how many rows would be removed, including rows with assignments. After confirmation, it SHALL remove those rows and assignments from the current batch only and retain recorded return credits for reconciliation.

#### Scenario: Keep a date filter reversible until trim is confirmed
- **WHEN** the user applies a date range or cancels a trim preview
- **THEN** the excluded rows remain available by changing the date range

#### Scenario: Trim one of two overlapping batches
- **WHEN** the user confirms trim and a removed order also appears in another batch
- **THEN** the other batch retains its order and assignments
- **AND** the source CSV remains unchanged

### Requirement: Warn about orders already saved elsewhere

The app SHALL identify orders in the selected date range that also appear in another saved batch and identify those batches. The user SHALL be able to inspect the matches and decide whether to continue.

#### Scenario: Overlap appears in a new preview
- **WHEN** an order in the selected date range appears in an earlier batch
- **THEN** the app identifies the order and earlier batch before the user confirms the new batch

### Requirement: Scan saved batches for duplicates on demand

The app SHALL offer a local duplicate scan for an open batch. It SHALL select other batches by overlapping saved date ranges in SQLite before reading their items. The scan SHALL identify matching marketplace and order references, show saved assignments, and flag confirmed purchase rows covered by a finalized report. The scan SHALL preserve all saved batch data.

#### Scenario: Skip batches outside the selected dates
- **WHEN** the user starts a scan
- **THEN** the app reads other batch contents only when their date ranges intersect the selected range, including a shared endpoint
- **AND** it checks order references before comparing item rows

#### Scenario: Inspect overlapping orders and counted items
- **WHEN** an order appears in another saved batch
- **THEN** the app shows the other batch and any saved assignments in Order and Category views
- **AND** it labels an exact same-file item Already counted only when that item was part of the other batch's finalized report

### Requirement: Save and reopen local batches

The app SHALL save each batch, its assignments, reviewed edits, successful lookups, and report settings locally as work progresses. The landing page SHALL list saved batches by name, date range, and status. A user SHALL be able to open a batch from the list or create one from CSV or Amazon history.

#### Scenario: Return to the saved batch list
- **WHEN** the user opens the app or leaves an open batch
- **THEN** the app shows the saved batch list and allows opening another batch directly

#### Scenario: Reopen after an interruption
- **WHEN** the user closes the app partway through an assignment or fetch
- **THEN** reopening restores completed work and shows which orders still need fetching or review

#### Scenario: Reuse saved Amazon results without a network request
- **WHEN** the user reopens a saved batch containing Amazon evidence
- **THEN** the app loads the fetched order, item, and payment details from local storage
- **AND** it makes no Amazon requests until the user asks to fetch pending details or refresh existing results

#### Scenario: Switch between saved batches
- **WHEN** the user opens an earlier batch from the saved list
- **THEN** the app restores that batch's items, assignments, corrections, and report settings
- **AND** the previously active batch remains saved

#### Scenario: Return to the same browsing context
- **WHEN** the user reopens the active batch after choosing a grouping and filters
- **THEN** the app restores the Order or Category grouping and the applicable filters

### Requirement: Name saved batches and show their selected dates

The app SHALL accept an optional batch name at creation and let the user rename a saved batch. A blank name SHALL use the selected dates as the display name. The selected purchase dates SHALL appear directly below the name on the saved batch list and in the workspace. The rename dialog SHALL display the original filename for file imports. When saved rows fall outside the selected dates, the workspace SHALL expose Trim to selected dates with the existing preview and confirmation.

#### Scenario: Rename a finalized batch
- **WHEN** the user saves a different name for a finalized batch
- **THEN** the new display name appears while the selected dates, finalized status, and allocations are preserved

#### Scenario: Inspect data outside the selected dates
- **WHEN** a batch contains rows outside the current date range
- **THEN** the workspace shows the trim action and the user can see the affected data before confirming a draft trim

### Requirement: Delete a saved batch

The saved batch list SHALL offer deletion of the selected batch after confirmation of its identity and the records being removed. Deleting a batch SHALL remove its local records, clear its active selection when applicable, and preserve all other batches.

#### Scenario: Delete a faulty batch
- **WHEN** the user confirms deletion of a saved batch
- **THEN** the batch disappears from the landing page and its records are removed from local storage
- **AND** a late fetch checkpoint cannot recreate it

### Requirement: Display items by order or category

The app SHALL offer an order view and a category view of the selected items. Order view SHALL show matching rows that need assignment directly below compact order headers. Category groups SHALL be collapsible, use the first segment of the source category path, and retain the full path and order reference for each item.

#### Scenario: Start with the category view
- **WHEN** a new batch has no saved grouping preference
- **THEN** the app opens it in Category view
- **AND** the user can switch to Order and restore that choice when reopening the batch

#### Scenario: Sort an order's items into different categories
- **WHEN** items of one order appear in different categories
- **THEN** each item appears in its own category and can open the complete order for review
- **AND** switching views preserves assignments and totals

#### Scenario: Show items missing categories
- **WHEN** a category value is blank
- **THEN** its item appears under Uncategorized

#### Scenario: Reuse a category from CSV evidence
- **WHEN** the user creates a direct Amazon batch and a blank category has a validated ASIN with one agreed category in saved CSV evidence from the same marketplace
- **THEN** the app saves that category in the new batch
- **AND** unmatched items and conflicting categories remain Uncategorized

#### Scenario: Set or correct an item's category
- **WHEN** the user saves a category in Review item
- **THEN** the app stores the category in the batch and uses it in Category view, Review, and itemized CSV exports

#### Scenario: Assign an item from Order view
- **WHEN** the user opens Order view for a batch with matching items that need assignment
- **THEN** the displayed orders with items to assign show the purchase date, item count, and order reference above those rows
- **AND** each row shows the full item title, price, and available assignment, split, and review controls

### Requirement: Render long order lists progressively

Order view SHALL initially render a portion of a long matching list and append more rows as the user scrolls. It SHALL offer a Load more control to reach later rows. Search, filters, section totals, and selection SHALL operate on the full matching data for the applicable section. Scrolling SHALL reuse the batch data already loaded by the app.

#### Scenario: Browse a large batch
- **WHEN** the user opens Order view with more matching orders than are rendered initially
- **THEN** scrolling near the end of the rendered rows or choosing Load more appends the next rows in order
- **AND** the app retains existing rows, preserves their selection, and uses the saved batch evidence without another signed-in lookup

#### Scenario: Find an order beyond the initial rows
- **WHEN** the user searches or filters for matching items farther down the list
- **THEN** the results include those matches and display the counts for the filtered scope

### Requirement: Open the product page from an item title

The app SHALL link each displayed item title in Category and Order views to the corresponding Amazon product page when a supported link is available. The product page SHALL open in a new tab. The order controls SHALL continue to access the corresponding order.

#### Scenario: Open a product while browsing a batch
- **WHEN** the user activates an item title with a supported product link
- **THEN** the corresponding Amazon product page opens in a new tab and the batch stays open

#### Scenario: A product link is unavailable
- **WHEN** an item has no supported product link
- **THEN** its title appears as plain text and the row remains available for viewing and assignment

### Requirement: Lazy-load item thumbnails

The app SHALL lazy-load available product thumbnails as item rows approach the visible area in Category and Order views. It SHALL reuse validated URLs from synchronized order evidence and SHALL keep image files out of the batch database. Collapsed sections SHALL start no thumbnail requests.

#### Scenario: Recognize an item by its thumbnail
- **WHEN** a displayed item row has a matched thumbnail URL and approaches the visible area
- **THEN** the browser can load the thumbnail from Amazon's image host without another signed-in order lookup

#### Scenario: Show an identified item while quantity is unresolved
- **WHEN** the direct import identifies an item with a validated thumbnail but the quantity still needs review
- **THEN** the app displays the thumbnail on the item row
- **AND** a later refresh that omits the thumbnail retains the link for the matched item

#### Scenario: A thumbnail is unavailable
- **WHEN** the order evidence has no matching thumbnail URL or the image fails to load
- **THEN** the item row remains available for viewing and assignment

### Requirement: Connect to Amazon from the local app

The app SHALL let the user open sign-in on Amazon's own page and reuse the saved local session while it is valid. CSV import, assignments, and manual review SHALL remain available when Amazon is disconnected.

#### Scenario: Continue after session expiry
- **WHEN** Amazon requires the user to sign in again
- **THEN** the app pauses the fetch and shows that sign-in is needed
- **AND** after the user reconnects, they can resume from pending work

### Requirement: Fetch selected orders with recovery

The app SHALL fetch details for orders in the selected date range with bounded request concurrency, timeouts, and retries. It SHALL checkpoint successful results, honor any available retry delay, and surface remaining work or unavailable fields.

#### Scenario: Fetch or refresh several orders
- **WHEN** the user fetches or refreshes details for several orders
- **THEN** the app staggers order starts and processes at most two orders concurrently
- **AND** it keeps payment lookups scoped to individual orders and checkpoints results as they arrive

#### Scenario: Amazon limits a fetch
- **WHEN** Amazon signals a retry delay during a fetch
- **THEN** all workers pause new requests for at least that interval
- **AND** completed work stays saved and remaining orders can be resumed
- **AND** the user can continue assigning items during the pause

#### Scenario: Some details cannot be retrieved
- **WHEN** an order cannot be fetched or a field cannot be verified
- **THEN** the app shows it in review and lets the user inspect the source and enter the missing information

#### Scenario: Reuse evidence for an overlapping order
- **WHEN** a new batch contains an order with previously fetched item or payment evidence
- **THEN** the app can fill the same source fields with that evidence and shows when it was fetched
- **AND** the user can refresh it while the batches retain separate assignments, manual corrections, and counted credits

### Requirement: Show and filter Amazon sync status

The app SHALL identify orders with evidence from the signed-in Amazon connection and offer a browsing filter for synced orders and orders that still need sync. The app SHALL distinguish completed, partial, and failed lookups in Order and Category views. Sync status indicates retrieval progress and SHALL be separate from financial review.

#### Scenario: Open a batch with mixed sync status
- **WHEN** the batch contains completed, partial, and unattempted lookups
- **THEN** completed lookups show Synced, partial lookups show Partial sync, and the Needs sync filter includes the partial and unattempted orders
- **AND** the sync filter leaves the explicit report scope intact

### Requirement: Filter orders by evidence of card use

The app SHALL allow the user to filter for orders that used a selected card. It SHALL show the known amount charged to that card separately from the order and allocation totals and offer an Unknown card filter.

#### Scenario: Show an order funded by a card and gift balance
- **WHEN** the user filters for a card that funded part of an order
- **THEN** all items in that order are available for assignment
- **AND** the app shows the card's contribution separately from the full purchase cost

#### Scenario: Handle unresolved payment information
- **WHEN** an order's card cannot be established
- **THEN** the order is available under Unknown card and does not match a specific card filter
