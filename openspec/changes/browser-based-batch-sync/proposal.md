# Proposal

## Why

Users want to open the order splitter on a phone, tablet, or computer and resume the same work. The current workspace uses one local SQLite database and a local Amazon shopping session.

## What Changes

- Add a public web entry point where any verified Login with Amazon user can open a private workspace.
- Read the current CSV format and Amazon's official order data export, preview imports, reconcile orders and returns, assign purchases, and generate reports in the browser. Save only the selected date range and show overlaps with existing batches before creating a batch for additional purchase dates.
- Automatically save normalized order and batch records plus user edits to the signed-in user's hosted workspace. Preserve assignments, people and groups, corrections, and saved review state across devices. Keep pending edits in the open browser tab during a brief connection loss and retry when the connection returns.
- Keep the Amazon shopping connector and its credentials outside the hosted workflow. The hosted import begins with a file selected on the device.
- Package the hosted web app as a Docker image backed by a separate PostgreSQL service. Start with an empty database, keep daily encrypted backups for 14 days, and verify recovery before launch.

## Capabilities

### New Capabilities

- `hosted-batch-workspace` governs account-scoped access, browser-side processing, and cross-device persistence of normalized batches.

### Modified Capabilities

The existing Amazon order batches and purchase allocation proposals describe the current local deployment and its financial behavior. The hosted workflow adds a deployment path under its own capability.

## Impact

- Move the hosted import, allocation, refund, duplicate review, and export logic into the browser while verifying parity with existing financial fixtures.
- Add hosted identity, tenant-scoped batch persistence, input validation, and revision-aware writes.
- Document deployment, schema upgrades, and database backup and restore for the hosted service.
