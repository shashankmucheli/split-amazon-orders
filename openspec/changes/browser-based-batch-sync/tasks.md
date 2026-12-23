# Tasks

## 1. Hosted data boundary

- [x] 1.1 Define the versioned batch schema with stable IDs. Verify round trips preserve business and review records and reject credential, connector, raw file, and unknown fields.
- [x] 1.2 Add the hosted entry point and document its deployable files. Verify sending a test batch transfers only approved business fields.

## 2. Identity and storage

- [x] 2.1 Integrate Login with Amazon and private workspace creation. Verify first-time sign-in, callbacks, sign-out, private route access, and absence of customer tokens in persistent storage and logs.
- [ ] 2.2 Add PostgreSQL migrations and owner-scoped batch reads and writes with date and order metadata for browser filtering. Verify migrations on fresh and populated databases and isolation for two accounts with overlapping order IDs.
- [ ] 2.3 Add conditional revisions, idempotent writes, schema compatibility checks, and transactional changes to related batches. Verify lost acknowledgements, concurrent edits, stale deletes and schema writes, and related credits.

## 3. Browser workspace

- [x] 3.1 Parse both source formats and preview date selection in the browser. Verify each format, selected-date payloads, and overlap previews when importing additional dates. Check that new imports preserve earlier assignments and that corrections and refunds can still update existing orders.
- [x] 3.2 Run purchase and refund arithmetic, allocations, and report scoping in the browser. Compare exact totals and problem indicators for split funding, partial returns, planned returns, linked credits, and repeated or ambiguous imported credits.
- [x] 3.3 Run category summaries and CSV exports in the browser. Verify report scope, cents, headers, and spreadsheet-safe escaping against the existing outputs.
- [ ] 3.4 Wire the desktop and mobile workbench to session-bound autosave. Disconnect and reconnect with an open tab to verify retries, test account switching with pending work, and verify saved edits reopen in an independent browser.

## 4. Docker deployment and rollout

- [ ] 4.1 Build the hosted app image and a local Docker setup with a separate PostgreSQL service and named volume. Verify the image excludes private files and runtime secrets and that replacing the app container preserves saved batches.
- [ ] 4.2 Document runtime secrets, database migrations, independent deletion markers, and daily encrypted backups with 14-day retention. Restore into isolation and verify that post-backup deletions and owner boundaries survive recovery.
- [ ] 4.3 Exercise the full workflow with isolated browser contexts and two identities on the hosted build. Verify new file import, save, second-device restore, reconciliation, and export without data or credentials crossing the wrong boundary.
