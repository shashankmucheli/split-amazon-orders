"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {webcrypto} = require("node:crypto");
const {test} = require("node:test");
const vm = require("node:vm");

const source = readFileSync(require.resolve("../amazon_splitter/static/hosted-client.js"), "utf8");
const batchId = "a".repeat(32);
const initial = {authenticated: true, schema_version: 1, owner: "owner-a", session: "session-a"};
const batch = {id: batchId, name: "Normalized only", start_date: "2025-11-01", end_date: "2025-11-01", orders: {}};

function frontend(services) {
  const window = new EventTarget();
  const document = new EventTarget();
  const status = [];
  document.body = {hidden: false};
  const replacements = [];
  window.location = {replace(path) { replacements.push(path); }};
  window.addEventListener("hosted-save-status", ({detail}) => { status.push(detail); });
  class Worker {
    postMessage({id, args}) {
      queueMicrotask(() => this.onmessage({data: {id, value: services.calculate(args)}}));
    }
    terminate() {}
  }
  const fetch = async (url, options) => {
    const {body = {}, code = 200} = await services.request(url, options);
    return new Response(JSON.stringify(body), {status: code});
  };
  vm.runInNewContext(source, {
    window, document, location: {origin: "https://orders.test"}, URL, fetch, Worker,
    CustomEvent, crypto: webcrypto, clearTimeout, setTimeout: (fn) => setTimeout(fn, 0),
  });
  return {client: window.hostedWorkspace, document, status, replacements};
}

test("lost response retries the same session-bound normalized operation", async () => {
  const commits = [];
  const file = "raw CSV is processed in worker memory";
  const services = frontend({
    calculate([path, input]) {
      assert.equal(path, "/api/import");
      assert.equal(input.csv, file);
      return {result: {batch, batches: [batch]}, active_id: batchId, changes: [{id: batchId, batch}]};
    },
    request(url, options) {
      if (url.endsWith("/session")) return {body: initial};
      assert.equal(url, "/api/hosted/commit");
      assert.equal(options.headers["X-Workspace-Session"], initial.session);
      assert.ok(!options.body.includes(file));
      const request = JSON.parse(options.body);
      commits.push(request);
      if (commits.length === 1) throw new TypeError("Connection closed before acknowledgement");
      return {body: {records: [{id: batchId, revision: 1}], schema_version: 1}};
    },
  });
  const saved = await services.client.request("/api/import", {csv: file, start_date: "2025-11-01", end_date: "2025-11-01"});
  assert.equal(saved.batch.id, batchId);
  assert.deepEqual(commits[0], commits[1]);
  assert.equal(commits.length, 2);
  assert.match(services.status[1].message, /pending/);
  assert.equal(services.status.at(-1).message, "Saved");
});

test("an account switch cannot replay a queued edit under a new session", async () => {
  let calls = 0;
  const services = frontend({
    calculate() { return {result: {batch}, active_id: batchId, changes: [{id: batchId, batch}]}; },
    request(url, options) {
      if (url.endsWith("/session")) return {body: initial};
      assert.equal(options.headers["X-Workspace-Session"], "session-a");
      calls += 1;
      return {code: 401, body: {error: "Session changed"}};
    },
  });
  await assert.rejects(services.client.request("/api/import", {csv: "synthetic"}), /Session changed/);
  await assert.rejects(services.client.request("/api/state"), /session changed/i);
  assert.equal(calls, 1);
  assert.equal(services.document.body.hidden, true);
  assert.deepEqual(services.replacements, ["/"]);
});
