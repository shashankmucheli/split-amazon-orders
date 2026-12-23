"use strict";

const assert = require("node:assert/strict");
const {randomUUID} = require("node:crypto");
const {chromium, devices, webkit} = require("playwright");

const base = process.env.HOSTED_TEST_URL || "http://127.0.0.1:8785";
const unique = randomUUID().replaceAll("-", "").slice(0, 10);
const order = "111-1111111-1111111";
const otherOrder = "111-2222222-2222222";
const csv = "Order ID,Order Date,Description,Quantity,Price,Category\n" +
  `${order},2025-11-01,Desk lamp,1,12.50,Home\n` +
  `${otherOrder},2025-12-12,Private out-of-range item,1,9.00,Home\n`;

async function signIn(context, name) {
  const authenticated = await context.request.post(`${base}/api/hosted/test-login`, {
    data: {user: name}, headers: {Origin: base},
  });
  assert.equal(authenticated.status(), 200, await authenticated.text());
  return authenticated.json();
}

async function openPage(context) {
  const page = await context.newPage();
  page.setDefaultTimeout(90000);
  await page.goto(base);
  await page.getByRole("heading", {name: "Saved batches"}).waitFor();
  return page;
}

async function readStream(stream) {
  const chunks = [];
  for await (const chunk of stream) chunks.push(chunk);
  return Buffer.concat(chunks).toString("utf8");
}

async function run() {
  const desktop = await chromium.launch();
  const mobile = await webkit.launch();
  try {
    const primary = await desktop.newContext({acceptDownloads: true});
    const owner = `tester-${unique}`;
    const first = await signIn(primary, owner);
    const page = await openPage(primary);
    const savedBodies = [];
    let lostResponse = false;
    await page.route("**/api/hosted/commit", async (route) => {
      savedBodies.push(route.request().postDataJSON());
      if (!lostResponse) {
        lostResponse = true;
        const result = await route.fetch();
        assert.equal(result.status(), 200, await result.text());
        await route.abort();
        return;
      }
      await route.continue();
    });

    await page.locator("#csv-file").setInputFiles({name: "test-orders.csv", mimeType: "text/csv", buffer: Buffer.from(csv)});
    const dialog = page.locator("#editor");
    await dialog.getByRole("button", {name: "Create batch"}).waitFor();
    await dialog.getByLabel("Through", {exact: true}).fill("2025-11-01");
    await dialog.getByText("1 item across 1 order.", {exact: true}).waitFor();
    await dialog.getByLabel("Batch name (optional)").fill(`Hosted test ${unique}`);
    await dialog.getByRole("button", {name: "Create batch"}).click();
    await page.getByRole("heading", {name: `Hosted test ${unique}`}).waitFor();
    assert.equal(savedBodies[0].operation_id, savedBodies[1].operation_id);
    assert.equal(savedBodies[0].changes[0].batch.items.length, 1);
    assert.equal(savedBodies[0].changes[0].batch.items[0].order_id, order);
    assert.ok(!JSON.stringify(savedBodies[0]).includes(otherOrder));
    assert.ok(!JSON.stringify(savedBodies[0]).includes("Description,Quantity"));
    const batchId = savedBodies[0].changes[0].id;

    await page.getByRole("button", {name: "People & groups"}).click();
    await dialog.getByLabel("Person name").first().fill("Alice");
    await dialog.getByRole("button", {name: "Save", exact: true}).click();
    await dialog.waitFor({state: "hidden"});
    const item = page.locator(".item-row").filter({hasText: "Desk lamp"});
    const picker = item.locator("select.owner-picker");
    await picker.selectOption({label: "Alice"});
    await page.getByRole("status").filter({hasText: "Assigned to Alice."}).waitFor();

    const secondary = await mobile.newContext({...devices["iPhone 13"], acceptDownloads: true});
    const restored = await signIn(secondary, owner);
    assert.equal(restored.owner, first.owner);
    assert.notEqual(restored.session, first.session);
    const result = await secondary.request.get(`${base}/api/hosted/batches/${batchId}`, {
      headers: {"X-Workspace-Session": restored.session},
    });
    assert.equal(result.status(), 200, await result.text());
    const {record} = await result.json();
    assert.equal(record.batch.items[0].assignments[0].person_id, record.batch.people[0].id);
    assert.equal(record.batch.people[0].name, "Alice");
    assert.equal(record.batch.items[0].source_cents, 1250);
    const phone = await openPage(secondary);
    await phone.getByRole("button", {name: new RegExp(`Hosted test ${unique}`)}).click();
    await phone.getByRole("heading", {name: `Hosted test ${unique}`}).waitFor();

    const outsider = await desktop.newContext();
    const second = await signIn(outsider, `other-${unique}`);
    const empty = await outsider.request.get(`${base}/api/hosted/batches`, {headers: {"X-Workspace-Session": second.session}});
    assert.deepEqual((await empty.json()).batches, []);
    const forbidden = await outsider.request.get(`${base}/api/hosted/batches/${batchId}`, {headers: {"X-Workspace-Session": second.session}});
    assert.equal(forbidden.status(), 404);
    const oldTab = await outsider.request.get(`${base}/api/hosted/batches`, {headers: {"X-Workspace-Session": first.session}});
    assert.equal(oldTab.status(), 401);

    const batchViews = page.getByRole("navigation", {name: "Batch views"});
    await batchViews.getByRole("button", {name: "Review & export", exact: true}).click();
    await page.locator("#report-scope").selectOption("whole");
    const link = page.locator("#export-items");
    await page.waitForFunction(() => document.getElementById("export-items").dataset.browserExport);
    const [download] = await Promise.all([page.waitForEvent("download"), link.click()]);
    const exported = await readStream(await download.createReadStream());
    assert.match(exported, /Alice/);
    assert.match(exported, /12\.50/);
    assert.doesNotMatch(exported, /Private out-of-range/);

    await page.unroute("**/api/hosted/commit");
    await page.route("**/api/hosted/commit", async (route) => {
      await signIn(primary, `switched-${unique}`);
      await route.continue();
    });
    await page.getByRole("button", {name: "Assign", exact: true}).click();
    await page.locator("#already-assigned").evaluate((section) => { section.open = true; });
    await page.locator(".item-row").filter({hasText: "Desk lamp"}).locator("select.owner-picker")
      .selectOption({label: "Plan return"});
    await page.getByText("Create a batch from an order CSV or Amazon export.").waitFor();
    assert.equal(await page.getByRole("heading", {name: `Hosted test ${unique}`}).count(), 0);
    console.log("Docker browser workflow passed in Chromium and mobile WebKit.");
  } finally {
    await mobile.close();
    await desktop.close();
  }
}

run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
