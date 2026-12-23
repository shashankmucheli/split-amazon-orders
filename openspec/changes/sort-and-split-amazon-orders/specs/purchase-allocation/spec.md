# Purchase allocation

## Purpose

Let people split purchases manually and see how each assigned purchase, adjustment, and refund contributes to the amount they owe.

## ADDED Requirements

### Requirement: Select the people for a new batch

The app SHALL let the user opt in to reusing the people and groups from a saved batch when creating a new one or enter a different roster. A person MAY be included in multiple batches. Each batch SHALL keep its own membership and allocations.

#### Scenario: Reuse the same people
- **WHEN** the user checks the option to reuse a saved batch's people
- **THEN** the app adds those people and groups to the new batch and lets the user edit their membership
- **AND** the saved batch's roster and allocations remain intact

#### Scenario: Enter a different roster
- **WHEN** the user leaves the reuse option unchecked
- **THEN** the new batch accepts its own set of people

### Requirement: Save and assign named groups

The app SHALL let users manage named groups alongside people. A group SHALL include at least two distinct batch members. Selecting a group on an item row, in the split editor, or in bulk assignment SHALL split each item evenly among its members to the cent. Group edits SHALL preserve previously saved per-person allocations.

#### Scenario: Create a group while adding people
- **WHEN** the user adds people and chooses at least two of them for a named group in the same edit
- **THEN** the app saves the people and the group together and makes the group available for assignment
- **AND** a person can be a member of more than one group

#### Scenario: Split an item among group members
- **WHEN** the user assigns a $10 item to a group of three people
- **THEN** the members receive shares of $3.34, $3.33, and $3.33 in the per-person totals and CSVs
- **AND** Undo restores the preceding allocation

#### Scenario: Change membership after assigning a purchase
- **WHEN** the user edits or removes a group with a previously assigned item
- **THEN** the saved item keeps its existing per-person split

### Requirement: Reopen a finalized batch before editing

A finalized batch SHALL remain available to inspect or export. Changing its assignments, roster, or purchase dates SHALL require the user to reopen it as a draft. A refund difference SHALL remain tied to its recorded credit and available for review.

#### Scenario: Correct an assignment after finalizing
- **WHEN** the user explicitly reopens a finalized batch
- **THEN** the app changes it to draft and permits corrections
- **AND** the previously counted credits remain available for comparison

### Requirement: Keep assignment and review directly reachable

The app SHALL provide Assign and Review & export as directly reachable views of the same batch. It SHALL show person totals beside the item list when space permits. The Assign view SHALL offer item search and an Unassigned filter.

#### Scenario: Open review from a long item list
- **WHEN** the user is assigning a batch in a narrow window and opens Review & export
- **THEN** they can open it without scrolling past the list
- **AND** they can see separate counts for unassigned items and amounts needing review
- **AND** returning to Assign preserves their grouping and filters

### Requirement: Show work that needs assignment first

Order and Category views SHALL show matching items that need assignment first, including items with unassigned units. Both views SHALL place matching fully assigned items in an Already assigned section below that is collapsed by default. Both views SHALL keep canceled items accessible in a separate section. Opening Already assigned SHALL provide the normal row controls.

#### Scenario: Finish assigning an item
- **WHEN** a saved allocation covers the remaining units in an item row
- **THEN** the item moves to Already assigned and can be reviewed or reassigned there
- **AND** focus moves to another visible item that still needs assignment where available

#### Scenario: Leave part of a quantity unassigned
- **WHEN** a user assigns fewer than all units on an item row
- **THEN** the item stays in the list of work that needs assignment

#### Scenario: Find an already assigned item by search
- **WHEN** the current search matches an already assigned item
- **THEN** the app opens Already assigned in the current view and expands the matching category if applicable

### Requirement: Distinguish completed assignments from hidden work

The app SHALL determine assignment completion using every assignable item in the selected date range. It SHALL keep the current view open and offer Review & export when all those items are assigned. If the current browsing filters leave no unfinished items visible while assignments remain, the app SHALL identify the hidden work and offer to clear the browsing filters.

#### Scenario: Save the final assignment
- **WHEN** a saved assignment leaves no items needing assignment in the selected date range
- **THEN** the app shows the completion cue and offers Review & export without navigating automatically

#### Scenario: Clear filters to continue
- **WHEN** browsing filters hide all items that still need assignment in the selected date range
- **THEN** the app offers to clear the browsing filters and keeps the selected date range

### Requirement: Assign purchases manually

The app SHALL save a whole item assignment when the user picks a person on its row, show the result, and offer undo. It SHALL provide a split editor for separate units and shared costs, with equal shares, custom dollar amounts, and Select everyone.

#### Scenario: Assign and undo from an item row
- **WHEN** the user selects one person on an item row
- **THEN** the app saves and shows the assignment without requiring a second Save action
- **AND** undo restores the prior allocation

#### Scenario: Keep keyboard context during assignment
- **WHEN** a save changes the focused row or removes it from the Unassigned filter
- **THEN** the app keeps focus on the row when it remains visible or moves it to the next eligible item in the same group when available
- **AND** an Amazon fetch update preserves focus on a row that is still available

#### Scenario: Share one item with everyone
- **WHEN** the user selects everyone for a shared item
- **THEN** the app selects the current list of people and proposes equal shares that add up to the cent
- **AND** the user can replace those shares with amounts that add up to the same total

#### Scenario: Assign separate units
- **WHEN** a line has multiple units and those units belong to different people
- **THEN** the user can assign each quantity separately and see any units left unassigned

### Requirement: Keep row actions and report scope distinct

Assign SHALL display a count for matching items and a count of unfinished assignments in the selected dates. A person totals disclosure SHALL use the labeled matching view. Assign SHALL offer inline owner and split controls and expose item or order evidence in an inspector. Bulk actions SHALL become visible when rows are selected and show their exact count.

#### Scenario: Search without changing the report scope
- **WHEN** a user searches or narrows the assignment queue
- **THEN** the matching count and view totals update within Assign
- **AND** the chosen report dates and filters still define the exports

#### Scenario: Trace category spending to items
- **WHEN** the user opens a category in Review & export
- **THEN** contributing items and exact amounts use the report scope and the chart person selection
- **AND** the chart person selection leaves both CSV exports unchanged

### Requirement: Apply bulk assignment with undo

The app SHALL offer a select-all control scoped to the matching items in each assignment section. It SHALL show how many rows a bulk selection includes and how many a bulk assignment will change. It SHALL apply the action to selected rows without existing assignments by default and allow undo. Replacing existing full or partial assignments SHALL require an explicit action.

#### Scenario: Select all matching items in one section
- **WHEN** the user selects all in a section whose matching items include collapsed groups or order rows beyond the current scroll position
- **THEN** the selection includes those matching items in the same section
- **AND** the control shows the section count before the user applies an assignment

#### Scenario: Bulk assign a section containing partial allocations
- **WHEN** the user bulk assigns selected items that include a row with an existing partial or full allocation
- **THEN** the app preserves that allocation unless the user explicitly chooses Replace
- **AND** undo restores the affected rows

### Requirement: Clear assignments from an entire draft batch

The app SHALL offer Clear assignments for a draft batch with saved assignments. It SHALL request confirmation with the batch name and affected item count before removing assignments from every saved row in that batch, including rows outside the selected date range. It SHALL preserve purchases, source evidence, roster, planned returns, and recorded return history. Undo SHALL restore the previous assignments.

#### Scenario: Restart a partially assigned batch
- **WHEN** the user confirms Clear assignments
- **THEN** saved allocations are cleared throughout the draft batch, and the user can assign the items again or undo the clear
- **AND** recorded returns and the contents of other batches are preserved

### Requirement: Reconcile item costs with source evidence

The app SHALL prefer confirmed line amounts and show how each cost is derived. For known order-level tax, shipping, or discounts, it SHALL suggest price-proportional allocations across the relevant items and let the user override them. Unexplained differences SHALL remain available for manual review.

#### Scenario: Allocate a documented order discount
- **WHEN** a discount is known for the order and eligible item prices are available
- **THEN** the proposed allocation adds up to the discount to the cent
- **AND** the user can review and adjust it before settling

#### Scenario: Review an ambiguous multi-unit price
- **WHEN** the imported price could be a unit price or a line total and the source does not resolve it
- **THEN** the app flags the line and permits a user-confirmed amount

### Requirement: Set aside items planned for return

The app SHALL let the user plan or clear a return from an item row in a draft batch. It SHALL hold the full purchase line outside person totals, preserve any saved split, and show its adjusted purchase amount separately. Planned lines included in a report SHALL keep that report in draft until the plan is cleared or an actual return is recorded.

#### Scenario: Plan a return before starting it with Amazon
- **WHEN** the user chooses Plan return on a purchased item
- **THEN** the item appears in Planned returns with its known amount or missing price status
- **AND** it contributes no person allocation or refund credit and appears separately in the itemized draft CSV

#### Scenario: Clear a plan or record the return
- **WHEN** the user clears the plan or the batch receives attributable evidence of an initiated or issued return
- **THEN** the original assignment can contribute through the normal purchase and refund calculation

### Requirement: Count initiated returns in their original batch

The app SHALL count a return as soon as it is initiated and attribute the credit to the original order. The credit SHALL use an issued or expected amount when known. Otherwise, the app SHALL propose an editable estimate using the adjusted cost of the identified returned units.

#### Scenario: Use an expected refund across batches
- **WHEN** a return is initiated for an order in the selected batch and the credit is expected after the purchase date range
- **THEN** the app includes the expected credit in the original batch and shows that it is expected
- **AND** the credit defaults to the item's existing shares with a manual override

#### Scenario: Review a return with an unknown item or quantity
- **WHEN** the returned item or number of returned units cannot be established
- **THEN** the app shows the return in review and requests a manual allocation or amount

### Requirement: Reconcile an issued refund against counted credit

The app SHALL retain the batch and order reference where each return credit was counted. It SHALL reconcile later evidence with that credit, including a reduced or canceled refund, and show only the difference against the original batch.

#### Scenario: Close a matching refund
- **WHEN** a later refund is confirmed and it matches the already counted credit
- **THEN** the app changes the credit status to issued and applies no additional credit

#### Scenario: Surface a reduced or canceled refund
- **WHEN** an already counted return credit is later reduced or canceled
- **THEN** the app shows the difference against the original order and makes it available for manual review

#### Scenario: Find a later refund while using a different batch
- **WHEN** evidence for a previously counted refund becomes available while a later batch is active
- **THEN** the app links the refund to its original batch and shows any difference there
- **AND** the previously counted credit does not reduce the later batch's totals

### Requirement: Control how returns appear in the batch

The app SHALL show a net view that reflects counted return credits, a before-refunds view, and filters for fully and partially refunded or expected-to-be-refunded items. The user SHALL be able to exclude items affected by a return.

#### Scenario: Keep a partial refund in the net view
- **WHEN** the user includes a returned item with a partial credit
- **THEN** its contribution is the adjusted item cost less the counted credit
- **AND** a fully credited item contributes zero

### Requirement: Review spend by category and person

Review & export SHALL show spend by category for all people or the selected person. The category totals SHALL use the same report scope and gross or net basis as the exports. Category grouping SHALL use the first category path segment, with missing categories under Uncategorized. The chart SHALL display exact signed amounts and use only allocations attributed to people.

#### Scenario: Compare category spending for one person
- **WHEN** the user selects a person in Spend by category
- **THEN** the chart shows that person's category amounts within the current report scope
- **AND** report filters, export scope, and exported people remain as selected for the batch

### Requirement: Export itemized allocations and person totals

The app SHALL produce a new itemized CSV and a separate CSV of per-person totals. It SHALL show the report scope and refund cutoff, distinguish expected and issued credits, and visibly mark drafts with unresolved amounts or incomplete assignments.

#### Scenario: Choose which items go into the report
- **WHEN** the user prepares a download after browsing with filters
- **THEN** the app offers the whole selected date range or the current card and return filters
- **AND** it shows the chosen dates, card and return settings, amount basis, and refund cutoff before download
- **AND** item search and the Unassigned filter do not restrict either CSV

#### Scenario: Export a shared item
- **WHEN** a shared item is exported
- **THEN** each person's share is a separate row with its order ID, item, category, person, allocated purchase cost, allocated refund credit, and net amount
- **AND** the totals CSV sums each person's allocation amounts once

#### Scenario: Export while review is pending
- **WHEN** the user exports a batch with unknown amounts or unassigned items in the report scope
- **THEN** the export is identified as a draft and the unresolved entries remain visible
