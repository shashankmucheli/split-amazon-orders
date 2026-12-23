# Amazon Order Splitter

Use this app on your Mac to assign Amazon purchases to people and download the results. Start from a CSV or pull a date range directly from the signed-in Amazon order history.

## Hosted workspace with Docker

The hosted workspace requires **Sign in with Amazon** to open your private batches on any device. Import an order CSV or Amazon order export. The browser handles splits, reconciliation, and downloads. PostgreSQL stores normalized records and assignments. Amazon shopping sessions, source files, and the local SQLite database stay outside the hosted deployment.

Start Docker Desktop and run the local stack:

```sh
docker compose up --build -d app
```

Open [the hosted test workspace](http://127.0.0.1:8785) and choose a synthetic sign-in. Use a sample CSV or select an Amazon order export ZIP. The Compose setup binds to loopback and enables synthetic accounts for local testing. PostgreSQL and deletion records each have their own volume.

Run the PostgreSQL and browser tests in Docker:

```sh
docker compose --profile test run --build --rm database-tests
docker compose --profile test run --build --rm browser-tests
```

The browser test simulates a lost save response, checks a second browser's access to the saved batch, verifies account isolation, and downloads an itemized report. Use `docker compose stop` to stop services and keep the test volumes.

### Production deployment

Build the `app` target and deploy it behind HTTPS with a separate PostgreSQL service. Forward the public `Host` header to the app. Open the public site through the HTTPS proxy and configure that origin and `/auth/callback` in the Amazon Login with Amazon security profile.

| Runtime setting | Value |
| --- | --- |
| `HOSTED_ORIGIN` | The public HTTPS origin, such as `https://orders.example.com` |
| `PORT` | Internal HTTP port, default `8080` |
| `DATABASE_URL` | Production PostgreSQL connection URL for the app role |
| `LWA_CLIENT_ID`, `LWA_CLIENT_SECRET` | Login with Amazon app credentials |
| `HOSTED_DELETION_DIRECTORY` | Encrypted durable mount kept independently of database restores |

Use the deployment's runtime secret mechanism. The app accepts file-backed configuration through the corresponding `_FILE` settings. Start a production deployment with `HOSTED_TEST_MODE` disabled. Configure encrypted PostgreSQL storage and daily encrypted backups with 14-day retention. Use a TLS-verified database connection for a remote database. The app initializes and checks its schema at startup.

Before launch, restore a backup into an isolated database. With that isolated database as `DATABASE_URL` and the current deletion marker storage mounted, run `python -m amazon_splitter.hosted --recover-only` in the app image. It reapplies confirmed deletions made after the restore point and clears restored app sessions. Check saved batches under two synthetic accounts before pointing the running app at a restored database.

### GitHub Actions and private images

Pull requests to `main` run **Lint and unit tests** and **Docker database and browser tests**. Configure a GitHub branch rule for `main` that requires both checks before merging.

After a merge to `main`, GitHub Actions runs the checks on the resulting commit. It builds a Linux `amd64` image, runs the PostgreSQL and browser tests against it, then publishes that same image to `ghcr.io/shashankmucheli/split-amazon-orders`. GitHub Actions records the immutable `ghcr.io/shashankmucheli/split-amazon-orders@sha256:…` reference in the run summary. Pin production deployments to that digest. The workflow also publishes a `sha-<full-commit-sha>` tag and updates `latest` for the current `main` commit.

The publish job uses the repository's GitHub Actions token. New GHCR packages start private. Keep the package visibility set to **Private** in GitHub. If the package already exists, grant this repository write access under **Manage Actions access**. The production host needs its own package read access to pull the image.

## Start on this Mac

From this folder in Terminal, run:

```sh
./start
```

The launcher opens [the local workspace](http://127.0.0.1:8765). Leave Terminal open while you work and press **Control-C** when you're done. If the port is in use, run `./start --port 8766`.

The base app runs on Python 3.10 or newer and uses `uv` to create its locked environment without downloads. Your current batch and review history are stored under `~/Library/Application Support/Amazon Order Splitter`. To use a different local directory, run `./start --data-dir /path/to/folder`.

## Work through a batch

1. Open a batch by name from **Saved batches**, or choose **New batch** and select **Upload CSV** or **Import from Amazon**. Choose the purchase dates and check the orders in the preview.
2. Open **People & groups** to add people. Use **Add group** to name a group and choose at least two members. **Assign** starts in **Category** and also offers **Order**. Search by item or order, or filter by assignment, card, returns, or Amazon sync status.
3. Choose a person or group on the item row. A group divides the cost evenly among its members. Groups also work in **Split** and bulk assignment. Use **Undo** to revert the last assignment. The split editor also supports quantities, custom amounts, and **Select everyone**.
4. Open **Review & export** to check missing amounts and assignments. Use the original order link to confirm costs, card details, refunds, and any difference between a return credit already counted and a later refund.
5. Choose **Whole selected date range** or **Current card and return filters**. Review the scope, then download the **itemized CSV** and **totals CSV**. Draft exports show unresolved entries.

In **Order** and **Category**, items that still need assignment appear first. An item with unassigned units stays there until all units are assigned. Open **Already assigned** below to review or change completed splits. Search expands groups and sections with matching items. Canceled items are available in a separate section. In **Category**, expand a category to see its items. In **Order**, scroll to load more rows or choose **Load more**. Click an item title to open its Amazon product page in a new tab when a link is available. Use the order controls to review the full purchase.

Use the selection control in each assignment section to select its matching items, including later rows. Bulk actions appear with the selection count. **Details** opens related evidence without leaving Assign. **Person totals** shows amounts for items matching the current view. Once all items in the selected dates are assigned, the app offers **Review & export**. If filters are hiding the remaining work, clear them to see it.

Choose **Plan return** in the item’s assignment picker before you start a return. The item moves to **Planned returns** and its adjusted cost is held outside people’s totals. The app keeps any existing split. Clear the plan if you keep the item, or record the return once it starts. Reports that include a planned return are available as draft CSVs.

In **Review & export**, check the dates, card, returns, and amount basis before exporting. Open a category in **Spend by category** to see its contributing items. The chart person picker affects the chart and detail rows. Both CSVs use the selected report scope across all people.

**Saved batches** is the landing page. Open any batch to restore its assignments, reviewed edits, and previously fetched Amazon details. You can give a batch a name during creation or use **Rename** later. Leave the name blank to use the selected dates. You can reuse people and groups when creating another batch. If dates or orders overlap an earlier batch, review the matches before creating one. Use **Delete batch** on the list to remove a batch and its saved work after confirming.

For a file import, **Rename** shows the original **File name** separately. Use **Clear assignments** in a draft batch to start the splits over. Confirm the batch and item count first. This clears assignments across all saved dates and preserves the purchases and return records. **Undo** restores the splits.

Use **Find duplicates** on an open batch to check its selected dates against saved batches with overlapping date ranges. The scan runs locally and marks matching orders with **In another batch**. **Already counted** identifies an exact item included in a finalized report. Open a badge to review the other batch and its assignments. Run the scan again after changing dates or assignments in another batch.

The selected dates appear below the batch name. **Trim to selected dates** appears when there are rows outside that range. It previews what will be removed from the draft batch. Adjusting the dates alone keeps those rows available. To change a finalized assignment or date range, use **Reopen as draft**.

## Direct Amazon order sync on your Mac

This connector adds signed-in order fetching to the Mac app. The Mac CSV workflow works independently. The hosted workspace uses Login with Amazon for identity and imports order files through the browser.

Install this once from your Terminal with access to PyPI:

```sh
uv venv .amazon-venv
uv pip install --python .amazon-venv/bin/python 'amazon-orders[browser]==6.0.4'
./start
```

Choose **Sign in to Amazon** on **Saved batches** and finish signing in on Amazon's own page. Check the connection status when you return. You can then start an Amazon import or open a batch and click **Fetch missing details**. Use **Refresh details** to check for newer payments and refunds on previously fetched orders. Both fetch actions stagger requests for up to two orders at once and save each order's details as they arrive. Fetch time depends on Amazon's response times and rate limits.

If you pause the fetch, Amazon requests a wait, or Amazon needs a new sign-in, the app saves completed work. Once the connection is ready, resume to fetch pending orders.

**Synced** means the signed-in lookup completed. Use **Needs sync** to find orders without a completed lookup. Use **Review & export** to resolve missing amounts or refunds.

Item thumbnails load as their rows approach the visible area, including identified items whose quantities still need review. In **Category**, open a group to reveal its rows. The app saves image links with the order evidence and retains matching links when refreshed details omit them. Use **Refresh details** on older synced batches to pick up links Amazon provides.

**Import from Amazon** offers the last 7, 30, or 90 days, or a custom range, and displays the exact dates before searching. It saves each history page locally as it arrives. Close the preview to come back later, or choose **Discard preview** to clear the unfinished work. When the preview is complete and contains orders, **Create batch** appears beside the preview controls and uses the saved results. Use **Fetch missing details** if the history only supplied order summaries.

Categories for direct Amazon imports come from saved CSV matches or manual edits. When creating an Amazon batch, the app can reuse an agreed category from a saved CSV batch for the same product ASIN and marketplace. Items with no match or conflicting categories appear under **Uncategorized**. Use the **Category** field in **Review item** to set or edit a category for the current batch. The saved category appears in Category view, Review, and the itemized CSV.

### First signed-in pilot

Start with a narrow date range and compare a handful of fetched orders against Amazon's order, payment, and return pages. Include multiple quantities, split shipments, full and partial refunds, a return in progress, and a card-plus-gift-balance purchase when available. Verify the purchase total separately from the amount on a particular card. Check the review panel before expanding to the full batch.

To see a shortlist of candidate cases without logging in or fetching anything, run:

```sh
.amazon-venv/bin/python -m amazon_splitter.pilot /path/to/orders.csv --limit 6
```

After signing in through the app, the optional `--live` switch fetches the shortlist and reports which fields were populated. Use the same `--data-dir` if you launched the app with a custom location. The helper leaves the input CSV alone.

| Field | Where to confirm it |
| --- | --- |
| Item names, order date, quantity, category | Uploaded CSV |
| Line price and order total | Order details or printable summary. Confirm the amount for all units when the source price basis is unclear. |
| Card and amount charged | Amazon's **Your Transactions** or the card statement. Combined charges may require manual reconciliation. |
| Initiated return, quantity, and refund amount | **Your Returns** or the return confirmation. Verify the line before splitting an order-level credit. |

The connector uses fields available on Amazon's consumer site. Live coverage depends on the account and Amazon's current pages. The local workflow can record verified source amounts when a field is unavailable.
