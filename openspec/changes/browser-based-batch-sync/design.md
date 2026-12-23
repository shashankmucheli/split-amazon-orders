# Design

## Context

The existing browser UI sends CSV text and workbench actions to the loopback Python service. Python owns import normalization, exact-cent reconciliation, return attribution, and report generation. `BatchStore` keeps batch JSON by ID and a single active-batch setting in SQLite. The [local design](../sort-and-split-amazon-orders/design.md) defines the financial behavior the hosted workspace needs to preserve.

## Goals / Non-Goals

**Goals**

- Use the same public workspace on desktop and mobile and restore saved work after signing in on another device.
- Run order-specific processing and report generation in the browser. Keep server responsibilities to web delivery, identity, access control, validation, and persistence.
- Keep normalized records portable while preserving exact totals, stable row identity, and original refund links.

**Non-Goals**

- Automated Amazon.com retail sync and an on-device helper for normal use of the hosted site.
- Hosting Amazon shopping sessions or enabling the existing signed-in connector in the hosted deployment.
- Migration of the temporary local test batches for the first hosted deployment.

## Decisions

### Browser processing

The browser reads and previews the existing CSV format and Amazon's official order data export before sending any records. Recognize the relevant order and return files in an export when present. On batch creation, project only orders placed within the selected dates and the approved evidence that belongs to those orders. Move the business behavior behind `batch.py`, `finance.py`, `report.py`, and relevant `Splitter` actions into browser execution. Keep integer cents exact through intermediate calculations and verify against the current Python behavior with the same input fixtures. The existing server-produced import and report endpoints stay with the local entry point.

Preserve row occurrence identities, inclusive date ranges, confirmed prices, manual corrections, card and return filters, and report provenance. Import additional purchase dates into a new batch. Show overlapping orders in the preview using only the signed-in owner's eligible batches. Apply corrections and refunds for existing orders through the current review and return rules. Supported supplemental evidence and manual review cover values missing from an order file. Keep the batch selector and transient browsing controls per browser. Persist the batch's saved dates and review or finalization state in the batch itself.

### Hosted identity and batch ownership

Redirect sign-in to Amazon and request the `profile:user_id` scope. Verify the authorization response and map the provider identifier to an internal owner ID, creating a private workspace on the first successful sign-in. Issue a secure app session and discard Amazon identity tokens after the exchange. Keep authorization codes, tokens, callback parameters, and batch payloads out of logs. Derive the owner from the app session on every batch operation. Existing local connection identifiers establish neither hosted identity nor ownership. [Amazon profile scopes](https://developer.amazon.com/docs/login-with-amazon/customer-profile.html), [Amazon authorization code grant](https://developer.amazon.com/docs/login-with-amazon/authorization-code-grant.html)

### Data synchronized between browsers

Persist schema-versioned records with an allowlist for source and selected dates, batch names, items and order references, quantities, cents, card display labels, category paths, purchase and refund evidence, manual overrides, rosters and groups, allocations, return ledgers, and saved review and finalization state. The schema includes stable IDs and references needed to restore business state. Use safe product and thumbnail links when available. Keep raw CSV, local database files, HTML, request details, full payment credentials, token fields, fetch state, and local connection IDs outside the storage API.

Use authenticated, owner-scoped storage over HTTPS with encryption at rest for the database and backups. The hosted service can read normalized records to validate, store, and return them to the owner. For duplicate checks and linked refunds, the browser uses the owner's batch date bounds and order references to load only potentially related records. It evaluates overlaps and financial consequences locally.

### PostgreSQL and Docker deployment

Use PostgreSQL for the hosted service. Index owner, batch ID, date bounds, and revision. Keep the versioned batch payload in JSONB so the initial schema can reuse the current batch model without redesigning every business record as a table. PostgreSQL supports concurrent clients and transactions across related batches while allowing app containers to be replaced independently. SQLite remains suitable for a single service on one persistent host volume and serves the local app. Its single-writer model and host-local file make it a less flexible fit for separately deployed app replicas. [PostgreSQL concurrency](https://www.postgresql.org/docs/current/mvcc-intro.html), [SQLite deployment guidance](https://www.sqlite.org/whentouse.html)

Package the hosted frontend and API in one stateless Docker image. Use a separate PostgreSQL service, with managed PostgreSQL preferred for production and a separate database container with a named volume for local Docker testing. Supply database and app sign-in configuration at runtime. Limit the build context to application inputs and exclude private files. Use versioned schema migrations and verify both fresh setup and upgrades. Schedule daily encrypted database backups separately from the app image, expire them after 14 days, and prove recovery to a fresh database before launch. Confirmed deletions take effect immediately in live storage. Earlier backups can contain deleted batches until they expire. [Docker build context](https://docs.docker.com/build/concepts/context/#dockerignore-files), [Docker volumes](https://docs.docker.com/engine/storage/volumes/), [PostgreSQL backup and restore](https://www.postgresql.org/docs/current/backup.html)

### Concurrent saves and recovery

Autosave each completed edit. Bind pending operations and responses to the signed-in session and clear them when the identity changes. Give every write a stable operation ID and retain its committed result so an uncertain acknowledgement can be retried. Updates and deletes check the expected revision. Reject incompatible schema writes with a reload prompt. The open tab retries pending work on reconnect and displays saved only after confirmation. On conflict, show current saved work and preserve the pending draft for review. Commit related refund edits together and reconcile supplemental evidence against uniquely matched existing credits.

Keep confirmed batch deletion markers in independent durable storage. Restore backups into isolation and apply those markers before returning the restored database to service.

## Risks / Trade-offs

- Hosted batch records contain private spending data. Treat them as private application data with scoped access and restricted logging and backups, independent of the Amazon credential boundary.
- Browser arithmetic or parsing can shift rounding, duplicate IDs, or finalization behavior. Use parity fixtures for repeated rows, split funding, partial returns, linked credits, and exact-cent remainder allocations.
- Order history files can omit quantities, categories, cards, and refunds. Surface missing fields for review and preserve previous verified values where appropriate.
- Two devices can edit the same batch before either sees the other's work. Revision checks protect confirmed changes and a recoverable pending draft protects the later device's input.

## Migration Plan

Initialize a fresh PostgreSQL database with versioned schema migrations. Use synthetic records to verify the Docker build, replace the app container, and restore a backup into a separate database before production use. Production rollout starts with empty user workspaces.
