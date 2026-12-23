# Hosted Batch Workspace

## Purpose

Let users reopen and continue order reconciliation and assignment on another device while their Amazon shopping credentials remain outside the hosted workspace.

## ADDED Requirements

### Requirement: Sign in to a private hosted workspace

The hosted workspace SHALL let any verified Login with Amazon user open a private workspace. It SHALL scope every batch and related lookup to the authenticated owner and manage its own session after verifying the Amazon user identifier.

#### Scenario: First sign-in on a new device
- **WHEN** the user signs in with Amazon on another browser
- **THEN** the app lists only the saved batches owned by that verified identity
- **AND** a user with no prior batches sees an empty workspace

#### Scenario: Two users work with overlapping order identifiers
- **WHEN** users with different verified identities have batches containing the same order identifier
- **THEN** batch access, duplicate checks, refund links, and report data are restricted to the signed-in owner's records

#### Scenario: Switch accounts during a pending save
- **WHEN** a browser signs out or switches identities while a request or pending draft belongs to the earlier session
- **THEN** the browser clears the previous account's displayed and queued data and prevents old responses from changing the new workspace

### Requirement: Process orders and reports in the browser

The hosted workspace SHALL parse the existing order CSV format and Amazon's official order data export in the browser. It SHALL preview selected dates, apply allocations and adjustments, and generate reports and exports in the browser. It SHALL preserve exact-cent totals and the existing behavior for incomplete purchase and return evidence.

#### Scenario: Import through a phone or computer browser
- **WHEN** the user selects a supported order history file and previews a new batch
- **THEN** the browser reads and filters the file on the device and displays a preview before saving
- **AND** creating the batch sends only approved data for the selected order dates, with the raw file and out-of-range orders remaining on the device

#### Scenario: Reconcile incomplete order history
- **WHEN** imported files lack category, quantity, funding, or refund evidence needed for the current view
- **THEN** the workspace keeps missing values visible for manual review or supported supplemental input
- **AND** it preserves the rules for unresolved amounts, finalization, and report totals

#### Scenario: Import additional purchase dates
- **WHEN** the user previews a file to import additional purchase dates
- **THEN** the workspace shows any overlap with the owner's saved batches before confirmation
- **AND** confirmation creates a new batch for the selected dates and preserves the previously saved orders and assignments

#### Scenario: Correct or record a refund for an existing order
- **WHEN** the user confirms a correction or refund against an order already in a saved batch
- **THEN** the workspace applies the change to the existing order through the normal review and return rules

### Requirement: Keep Amazon shopping credentials outside hosted sync

The hosted batch API SHALL accept only approved, versioned business records. It SHALL exclude Amazon credentials, tokens, cookies, connector state, raw files, and raw responses from batch requests, saved records, and logs. The hosted app SHALL discard the customer's Login with Amazon access and refresh tokens after identity verification.

#### Scenario: Save a batch with Amazon-derived item evidence
- **WHEN** a browser saves normalized order evidence, relationships, and edits
- **THEN** only the approved business fields enter cloud storage
- **AND** attempts to include shopping session material or unsupported fields are rejected without recording the request contents

### Requirement: Restore saved work on another device

The hosted workspace SHALL automatically save completed edits to normalized orders and item evidence, named batches, selected dates, people, groups, assignments, corrections, returns, counted credits, and reconciliation state. It SHALL show pending, confirmed, and conflicting saves and protect hosted records with encryption in transit and at rest.

#### Scenario: Continue a saved reconciliation elsewhere
- **WHEN** a user saves an assignment, category correction, or return record and later opens the batch on a different device
- **THEN** that device displays the confirmed changes and calculates the same itemized and per-person totals

#### Scenario: Lose the connection while editing
- **WHEN** the network drops during an edit and the user keeps the workspace tab open
- **THEN** the tab retains the pending edit, marks it as pending, and retries it when the connection returns
- **AND** the tab shows the edit as saved only after the hosted service confirms it

### Requirement: Protect against concurrent and retried changes

Hosted persistence SHALL reject stale changes, prevent retried requests from creating duplicate work, and commit changes to related batch records together. A rejected save SHALL keep the user's pending changes available for review.

#### Scenario: Two devices edit the same batch
- **WHEN** two devices start from the same revision and one saves first
- **THEN** the other device reports a conflict and keeps its pending changes available
- **AND** the newer saved revision remains intact

#### Scenario: Retry after a batch is deleted
- **WHEN** a device retries a stale write to a batch that has been deleted
- **THEN** the retry leaves the deleted batch absent and leaves other saved batches intact

#### Scenario: Lose confirmation of a committed edit
- **WHEN** the server commits a save and the browser retries that operation after losing the response
- **THEN** the server returns the original result without applying the save again

#### Scenario: Save from a browser opened before deployment
- **WHEN** an older browser tries to save data in an incompatible schema version
- **THEN** the app preserves newer stored fields and asks the user to reload before saving again

#### Scenario: Reconcile a refund that affects multiple batches
- **WHEN** an edit changes both a refund's originating batch and a later related batch
- **THEN** both changes are saved together only if all involved revisions remain current

#### Scenario: Import evidence for an already recorded refund
- **WHEN** supplemental evidence describes a previously recorded return
- **THEN** the workspace links a uniquely matched credit to the existing return and presents uncertain matches for manual review before applying another credit

### Requirement: Retain saved batches through deployment

The hosted workspace SHALL retain committed batches when the app container is replaced or redeployed. It SHALL take daily encrypted database backups independent of the app image, retain those backups for 14 days, and verify a backup restore before production launch.

#### Scenario: Replace an application container
- **WHEN** a user has saved a batch and the service replaces the app container
- **THEN** the user can sign in again and recover that batch with its confirmed assignments and reconciliation state

#### Scenario: Restore a hosted database backup
- **WHEN** an operator restores a backup to a fresh database
- **THEN** the app can recover the backed-up batches and retain their owner boundaries
- **AND** production recovery reapplies confirmed deletions made after that backup before the restored workspace accepts traffic

#### Scenario: Delete a saved batch
- **WHEN** the owner confirms deletion of a saved batch
- **THEN** the batch is immediately unavailable in the live workspace
- **AND** older encrypted backups containing the batch expire on the normal 14-day schedule
