"use strict";

const $ = (id) => document.getElementById(id);
const editor = $("editor");
const dialogBody = $("dialog-body");
const hosted = window.hostedWorkspace;
const dollars = new Intl.NumberFormat("en-US", {style: "currency", currency: "USD"});
const compactDollars = new Intl.NumberFormat("en-US", {style: "currency", currency: "USD", notation: "compact"});
const defaultFilters = {card: "all", returns: "all", basis: "net", sync: "all", view: "category", search: "", unassigned: false};
const filters = {...defaultFilters};
const selection = new Set();
const groupOpen = new Map();
const workspaceScroll = new Map();
const itemThumbnails = new Map();
const orderPageSize = 40;
const orderLimits = new Map();
const orderObservers = new Set();
let orderScope = "";
let data = {};
let visibleItems = [];
let preferenceBatch = null;
let batchPage = "saved";
let savedListKey = "";
let workspaceView = "assign";
let reportScope = "";
let reportGeneration = 0;
let categoryReport = {batchId: null, query: "", report: null};
let reviewLimit = 10;
let submitEditor = null;
let editorFocus = null;
let mutation = false;
let polling = false;
let noticeTimeout = null;
let discoveryView = null;
let discoveryPolling = false;
let duplicateScan = {scope: "", pending: false, result: null};
let inspectorContext = null;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function button(text, run, className) {
  const node = element("button", text, className);
  node.type = "button";
  node.addEventListener("click", run);
  return node;
}

function checkbox(checked = false) {
  const input = element("input");
  input.type = "checkbox";
  input.checked = checked;
  return input;
}

function field(label, control, className = "field") {
  const node = element("label", null, className);
  node.append(document.createTextNode(label), control);
  return node;
}

function selectOf(options, value) {
  const node = element("select");
  for (const [key, label] of options) node.add(new Option(label, key));
  node.value = value;
  return node;
}

function inputOf(value = "", type = "text") {
  const node = element("input");
  node.type = type;
  node.value = value;
  return node;
}

function money(cents) { return Number.isInteger(cents) ? dollars.format(cents / 100) : "—"; }
function editMoney(cents) { return Number.isInteger(cents) ? (cents / 100).toFixed(2) : ""; }
function parseMoney(input, name) {
  const value = input.value.trim();
  if (!value) return null;
  if (!/^-?(?:\d+(?:\.\d{0,2})?|\.\d{1,2})$/.test(value)) throw new Error(name + " must be an amount with up to two decimal places.");
  const [whole, decimal = ""] = value.replace(/^-/, "").split(".");
  const cents = (Number(whole) * 100 + Number(decimal.padEnd(2, "0"))) * (value[0] === "-" ? -1 : 1);
  if (!Number.isSafeInteger(cents)) throw new Error(name + " is too large.");
  return cents;
}

function batch() { return data.batch || {}; }
function savedBatches() { return Array.isArray(data.batches) ? data.batches : []; }
function isFinalized() { return batch().finalized || String(batch().status || "").toLowerCase() === "finalized"; }
function finance() { return data.calculation || {}; }
function people() { return batch().people || []; }
function assignmentGroups() { return batch().groups || []; }
function orders() { return batch().orders || {}; }
function sourceItems() { return batch().items || []; }
function calc(item) { return finance().items?.[item.id] || {}; }
function isPlannedReturn(item) { return calc(item).planned_return === true; }
function cards(orderId) { return finance().orders?.[orderId]?.cards || []; }
function syncStatus(orderId) {
  const order = orders()[orderId];
  return order?.latest_evidence?.status ?? order?.evidence?.status;
}
function personName(id) { return people().find((person) => person.id === id)?.name || "Unknown person"; }

function assignmentPicker(placeholder, selectedPerson = "") {
  const picker = selectOf([["", placeholder]], "");
  for (const [label, prefix, entries] of [["People", "person", people()], ["Groups", "group", assignmentGroups()]]) {
    if (!entries.length) continue;
    const choices = element("optgroup");
    choices.label = label;
    for (const {id, name} of entries) choices.append(new Option(name, prefix + ":" + id));
    picker.append(choices);
  }
  if (selectedPerson) picker.value = "person:" + selectedPerson;
  return picker;
}

function assignmentTarget(value) {
  if (!value) throw new Error("Choose a person or group.");
  const separator = value.indexOf(":");
  const id = value.slice(separator + 1);
  return value.startsWith("group:") ? {group_id: id} : {assignments: [{person_id: id}]};
}

function inRange(item) {
  return (!batch().start_date || item.date >= batch().start_date) && (!batch().end_date || item.date <= batch().end_date);
}
function affected(item) {
  const status = calc(item).refund_state;
  return calc(item).return_affected ?? Boolean((status && status !== "none") || item.return_hint || item.returns?.length);
}

function groupLabel(item) {
  return filters.view === "order" ? item.order_id : (item.category || "").split("›")[0].trim() || "Uncategorized";
}

function useBatchPreferences() {
  const id = batch().id || null;
  if (id === preferenceBatch) return;
  preferenceBatch = id;
  Object.assign(filters, defaultFilters);
  workspaceView = "assign";
  reportScope = "";
  reviewLimit = 10;
  selection.clear();
  groupOpen.clear();
  workspaceScroll.clear();
  itemThumbnails.clear();
  if (!id || hosted) return;
  try {
    const saved = JSON.parse(localStorage.getItem("amazon-splitter:" + id));
    if (!saved) return;
    if (typeof saved.card === "string") filters.card = saved.card;
    if (["all", "no-full", "unaffected", "full", "partial"].includes(saved.returns)) filters.returns = saved.returns;
    if (["gross", "net"].includes(saved.basis)) filters.basis = saved.basis;
    if (["all", "synced", "pending"].includes(saved.sync)) filters.sync = saved.sync;
    if (["order", "category"].includes(saved.view)) filters.view = saved.view;
    if (typeof saved.search === "string") filters.search = saved.search.slice(0, 200);
    filters.unassigned = saved.unassigned === true;
    if (["assign", "review"].includes(saved.workspaceView)) workspaceView = saved.workspaceView;
  } catch {
    // Browsers may disable local storage. The current session remains usable.
  }
}

function saveBatchPreferences() {
  if (!preferenceBatch || hosted) return;
  try {
    localStorage.setItem("amazon-splitter:" + preferenceBatch, JSON.stringify({...filters, workspaceView}));
  } catch {
    // The saved batch does not depend on these browser preferences.
  }
}

function filterItems({card, returns}, browsing = false) {
  const search = browsing ? filters.search.trim().toLowerCase() : "";
  return sourceItems().filter((item) => {
    if (!inRange(item)) return false;
    if (browsing && filters.sync !== "all") {
      const synced = syncStatus(item.order_id) === "ok";
      if ((filters.sync === "synced") !== synced) return false;
    }
    const orderCards = cards(item.order_id);
    if (card === "unknown" && orderCards.length) return false;
    if (!["all", "unknown"].includes(card) && !orderCards.some((entry) => entry.label === card)) return false;
    const status = calc(item).refund_state || "none";
    if (returns === "unaffected" && affected(item)) return false;
    if (returns === "no-full" && status === "full") return false;
    if (["full", "partial"].includes(returns) && status !== returns) return false;
    if (browsing && filters.unassigned && !needsAssignment(item)) return false;
    return !search || (item.title + " " + item.order_id).toLowerCase().includes(search);
  });
}

function needsAssignment(item) {
  if (item.canceled || isPlannedReturn(item)) return false;
  const assignments = item.assignments || [];
  if (!assignments.length) return true;
  return assignments.some((entry) => Number.isInteger(entry.quantity)) &&
    assignments.reduce((total, entry) => total + (entry.quantity || 0), 0) < item.quantity;
}

function assignmentQueue(item) {
  if (item.canceled) return "canceled";
  if (isPlannedReturn(item)) return "planned-return";
  return needsAssignment(item) ? "pending" : "assigned";
}

function captureFocus() {
  const active = document.activeElement;
  if (!active || active === document.body) return null;
  const row = active.closest("[data-item-id]");
  if (!row) return {active, key: active.dataset.focusKey, id: active.id};
  const id = row.dataset.itemId;
  const queue = row.closest("[data-assignment-queue]")?.dataset.assignmentQueue;
  const memberIds = visibleItems.filter((item) => groupLabel(item) === row.dataset.groupLabel).map((item) => item.id);
  const nearby = (ids) => {
    const index = ids.indexOf(id);
    return [...ids.slice(index + 1), ...ids.slice(0, index).reverse()];
  };
  const neighbors = nearby(memberIds);
  if (queue === "pending") {
    const queuedIds = [...$("groups").querySelectorAll('[data-assignment-queue="pending"] [data-item-id]')]
      .map((item) => item.dataset.itemId);
    neighbors.push(...nearby(queuedIds).filter((itemId) => !memberIds.includes(itemId)));
  }
  const group = queue ? queue + ":" + row.dataset.groupLabel : row.dataset.groupLabel;
  return {active, id, action: active.dataset.itemAction, group, queue, neighbors};
}

function restoreFocus(context) {
  if (!context || editor.open) return;
  if (context.active.isConnected && !context.active.disabled && !context.active.closest("[hidden]") &&
      (context.active.matches("summary") || !context.active.closest("details:not([open])"))) {
    context.active.focus({preventScroll: true});
    return;
  }
  if (context.action) {
    const selector = context.queue ? `[data-assignment-queue="${context.queue}"] [data-item-id]` : "[data-item-id]";
    const rows = new Map([...$("groups").querySelectorAll(selector)]
      .filter((row) => !row.closest("details:not([open])") && !row.closest("[hidden]"))
      .map((row) => [row.dataset.itemId, row]));
    for (const id of [context.id, ...context.neighbors]) {
      const row = rows.get(id);
      const target = row?.querySelector('[data-item-action="' + context.action + '"]:not(:disabled)') ||
        row?.querySelector("[data-item-action]:enabled");
      if (target) {
        target.focus();
        return;
      }
    }
  }
  const key = context.key || (context.group ? "group:" + context.group : "");
  const target = context.id ? $(context.id) : null;
  const focusKeys = [...document.querySelectorAll("[data-focus-key]")];
  const replacement = key ? focusKeys.find((node) => node.dataset.focusKey === key && !node.closest("[hidden]") &&
    (node.matches("summary") || !node.closest("details:not([open])"))) : null;
  const nextStep = context.queue === "pending" || context.id === "bulk-button" ? $("queue-next-step") : null;
  const fallback = batchPage === "saved" ? $("saved-batches-heading") :
    workspaceView === "assign" ? $("item-search") : $("report-scope");
  (replacement || (nextStep && !nextStep.closest("[hidden]") ? nextStep : null) ||
    (target && !target.disabled && !target.closest("[hidden]") ? target : null) || fallback)?.focus();
}

function showNotice(message, error = false, undo = false) {
  clearTimeout(noticeTimeout);
  $("notice").textContent = message;
  if (undo) $("notice").append(button("Undo", undoLastEdit, "notice-undo"));
  $("notice").classList.toggle("error", error);
  $("notice").hidden = !message;
  if (message && !error) noticeTimeout = setTimeout(() => { $("notice").hidden = true; }, 4500);
}

async function request(path, body) {
  if (hosted) return hosted.request(path, body);
  const response = await fetch(path, body === undefined ? {cache: "no-store"} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  let payload;
  try { payload = await response.json(); }
  catch { throw new Error("The local app returned an unreadable response."); }
  if (!response.ok) throw new Error(typeof payload.error === "string" ? payload.error : "The app could not complete this action.");
  return payload;
}

async function apply(path, payload, {openWorkspace = false} = {}) {
  if (mutation) throw new Error("Wait for the current change to finish.");
  mutation = true;
  try {
    data = await request(path, payload);
    if (openWorkspace) batchPage = "workspace";
    render();
    if (openWorkspace && batchPage === "workspace") {
      const heading = $("batch-heading");
      if (editor.open) editorFocus = {active: heading, id: heading.id};
      else heading.focus();
    }
  } finally {
    mutation = false;
  }
}

function act(action, payload = {}, options) {
  return apply("/api/action", {action, batch_id: batch().id || undefined, ...payload}, options);
}

async function run(action, payload, success) {
  try {
    await act(action, payload);
    if (success) showNotice(success);
  } catch (error) {
    showNotice(error.message, true);
  }
}

function undoLastEdit() {
  const message = {
    planned_return: "Return plan change undone.", clear_assignments: "Assignments restored.",
  }[batch().undo_type] || "Assignment undone.";
  return run("undo", {}, message);
}

function safeAmazonLink(value, label = "Open on Amazon", className) {
  if (typeof value !== "string" || !value) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== "https:" || !/^(?:[a-z0-9-]+\.)*amazon\.com$/i.test(url.hostname) ||
        url.username || url.password) return null;
    const link = element("a", label, className);
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  } catch {
    return null;
  }
}

function chip(text, kind) { return element("span", text, "chip" + (kind ? " " + kind : "")); }
function syncBadge(orderId) {
  switch (syncStatus(orderId)) {
    case "ok": return chip("Synced", "sync-chip sync-ok");
    case "partial": return chip("Partial sync", "sync-chip sync-partial warning");
    case "error": return chip("Sync issue", "sync-chip sync-error warning");
    default: return null;
  }
}
function namesOf(item) { return (item.assignments || []).map((assignment) => personName(assignment.person_id)); }

function duplicateScope(id, start, end) {
  return JSON.stringify([id, start, end]);
}

function currentDuplicateScan() {
  const scope = duplicateScope(batch().id, batch().start_date, batch().end_date);
  if (duplicateScan.scope !== scope) duplicateScan = {scope, pending: false, result: null};
  return duplicateScan;
}

function renderDuplicateStatus() {
  const {pending, result} = currentDuplicateScan();
  const control = $("find-duplicates");
  control.disabled = pending || !batch().id || !batch().start_date || !batch().end_date;
  control.setAttribute("aria-busy", String(pending));
  const status = $("duplicate-status");
  if (pending || !result) {
    status.textContent = pending ? "Checking saved batches…" : "";
    return;
  }
  const orders = Object.keys(result.orders).length;
  const matched = Object.values(result.items);
  const counted = matched.filter((matches) => matches.some((match) => match.counted)).length;
  const assigned = matched.length - counted;
  const parts = [countLabel(orders, "overlapping order")];
  if (counted) parts.push(countLabel(counted, "item") + " already counted");
  if (assigned) parts.push(countLabel(assigned, "item") + " assigned elsewhere");
  status.textContent = result.compared_batch_count ? parts.join(" · ") : "No other batches overlap the selected dates.";
}

async function findDuplicates() {
  const scan = currentDuplicateScan();
  const control = $("find-duplicates");
  if (control.disabled || scan.pending) return;
  const hadFocus = document.activeElement === control;
  scan.pending = true;
  renderDuplicateStatus();
  try {
    const result = await request("/api/batch/duplicates", {batch_id: batch().id});
    if (currentDuplicateScan() !== scan) return;
    if (duplicateScope(result.batch_id, result.start_date, result.end_date) !== scan.scope) {
      throw new Error("The selected dates changed. Run the duplicate check again.");
    }
    scan.result = result;
    if (batchPage === "workspace" && workspaceView === "assign") {
      const focus = captureFocus();
      renderGroups();
      renderSelection();
      refreshItemInspector();
      restoreFocus(focus);
    } else if (batchPage === "workspace" && categoryReport.report) {
      renderReviewOverlaps(categoryReport.report);
    }
  } catch (error) {
    if (currentDuplicateScan() === scan) showNotice(error.message, true);
  } finally {
    if (currentDuplicateScan() === scan) {
      scan.pending = false;
      renderDuplicateStatus();
      if (hadFocus && document.activeElement === document.body) control.focus({preventScroll: true});
    }
  }
}

function showDuplicateMatches(label, description, matches) {
  openEditor(label, description, null);
  $("dialog-cancel").textContent = "Close";
  dialogBody.append(duplicateMatchList(matches));
}

function duplicateMatchList(matches) {
  const list = element("div", null, "duplicate-matches");
  for (const match of matches) {
    const card = element("section", null, "editor-card");
    const name = match.name || "Saved batch";
    const status = String(match.status).toLowerCase() === "finalized" ? "Finalized" : "Draft";
    const period = match.start_date && match.end_date ? " · " + describePeriod(match.start_date, match.end_date) : "";
    card.append(element("h3", name), element("p", status + period, "muted"));
    if (match.assigned?.length) {
      const assignments = element("ul", null, "duplicate-assignments");
      for (const item of match.assigned) {
        assignments.append(element("li", item.title + " · " + item.people.join(", ")));
      }
      card.append(assignments);
    } else if (match.people?.length) {
      card.append(element("p", (match.counted ? "Counted for " : "Assigned to ") + match.people.join(", ")));
    } else {
      card.append(element("p", "Unassigned in this batch.", "muted"));
    }
    const open = button("Open batch", () => openSavedBatch(match.batch_id), "link-button");
    open.dataset.focusKey = "duplicate-batch:" + match.batch_id;
    open.setAttribute("aria-label", "Open " + name);
    card.append(open);
    list.append(card);
  }
  return list;
}

function orderDuplicateBadge(orderId) {
  const matches = currentDuplicateScan().result?.orders[orderId];
  if (!matches?.length) return null;
  const badge = button("Possible duplicate", () => showOrderInspector(orderId), "chip warning duplicate-badge");
  badge.setAttribute("aria-haspopup", "dialog");
  return badge;
}

function itemDuplicateBadge(item) {
  const matches = currentDuplicateScan().result?.items[item.id];
  if (!matches?.length) return null;
  const label = matches.some((match) => match.counted) ? "Already counted" : "Assigned in another batch";
  const badge = button(label, () => showItemInspector(item.id), "chip warning duplicate-badge");
  badge.setAttribute("aria-haspopup", "dialog");
  return badge;
}

function itemStatus(item, result) {
  if (item.canceled) return ["Canceled", "neutral"];
  if (isPlannedReturn(item)) return ["Planned return", "warning"];
  if (result.credit_status === "issued") return ["Refund recorded", "sync-ok"];
  if (result.credit_status === "expected") return ["Expected credit", "warning"];
  if (result.credit_status === "mixed") return ["Issued and expected credits", "warning"];
  if (affected(item)) return ["Return to review", "warning"];
  return null;
}

function inspectorAction(text, key, run) {
  const action = button(text, run);
  action.dataset.focusKey = "inspector:" + key;
  return action;
}

function inspectorSection(heading, content) {
  const section = element("section", null, "inspector-section");
  section.append(element("h3", heading), content);
  return section;
}

function inspectorAmounts(entries) {
  const list = element("dl", null, "inspector-amounts");
  for (const [label, cents] of entries) {
    if (!Number.isInteger(cents)) continue;
    const line = element("div");
    line.append(element("dt", label), element("dd", money(cents)));
    list.append(line);
  }
  return list;
}

function itemReceipt(item, orderId, result, orderResult) {
  const receipt = element("div", null, "inspector-receipt");
  const entries = item ? [
    ["CSV price", item.source_cents], ["Amazon item evidence", result.evidence_cents],
    ["Cost after order adjustments", result.gross_cents], ["Credit", result.credit_cents || null],
    ["Amount on hold", result.planned_return_cents],
  ] : [
    ["Order purchase cost", orderResult.gross_cents], ["Credit", orderResult.credit_cents || null],
    ["Order after credits", orderResult.net_cents],
  ];
  const amounts = inspectorAmounts(entries);
  if (amounts.childElementCount) receipt.append(amounts);
  const funding = cards(orderId);
  if (funding.length) {
    const labels = funding.map((card) => card.label + (Number.isInteger(card.charge_cents) ? " · " + money(card.charge_cents) : ""));
    receipt.append(element("p", labels.join(" / "), "muted"));
  }
  const links = element("div", null, "inspector-actions");
  const product = safeAmazonLink(item?.product_url, "Open product on Amazon");
  const source = safeAmazonLink(item?.order_url || sourceItems().find((row) => row.order_id === orderId)?.order_url, "Open order on Amazon");
  if (product) {
    product.dataset.focusKey = "inspector:product-source";
    links.append(product);
  }
  if (source) {
    source.dataset.focusKey = "inspector:order-source";
    links.append(source);
  }
  const status = syncBadge(orderId);
  if (status) links.append(status);
  if (links.childElementCount) receipt.append(links);
  const sourceError = orderResult.source_error || orders()[orderId]?.evidence?.error;
  if (sourceError) receipt.append(element("p", sourceError, "muted"));
  return receipt;
}

function renderInspectorBody(context, item, orderId) {
  const result = item ? calc(item) : {};
  const orderResult = finance().orders?.[orderId] || {};
  const body = element("div", null, "inspector-content");
  const contextLine = item ? [item.date, "Qty " + item.quantity, item.category].filter(Boolean) : [];
  contextLine.push("Order " + orderId);
  body.append(element("p", contextLine.join(" · "), "muted"));

  const review = element("div", null, "inspector-actions");
  if (item) review.append(inspectorAction("Review item or return", "review-item", () => editItem(item)));
  review.append(inspectorAction("Review order", "review-order", () => editOrder(orderId)));
  body.append(review);
  const receipt = itemReceipt(item, orderId, result, orderResult);
  if (receipt.childElementCount) body.append(inspectorSection("Order evidence", receipt));

  const issues = (finance().review || []).filter((issue) => issue.order_id === orderId &&
    (!item || !issue.item_id || issue.item_id === item.id) && !["unassigned", "unassigned_quantity"].includes(issue.code));
  const status = item && itemStatus(item, result);
  if (issues.length || status || item?.return_hint) {
    const notes = element("div", null, "inspector-notes");
    if (status) notes.append(chip(status[0], status[1]));
    if (item?.return_hint) notes.append(element("p", "CSV return status: " + item.return_hint));
    for (const issue of issues) {
      const row = element("div");
      row.append(element("p", issue.message));
      for (const linked of issue.linked_batches || []) {
        row.append(inspectorAction("Open " + (linked.batch_name || "batch"), "linked:" + linked.batch_id,
          () => openSavedBatch(linked.batch_id)));
      }
      notes.append(row);
    }
    body.append(inspectorSection("Status and review", notes));
  }

  const scan = currentDuplicateScan().result;
  const exact = scan?.items[item?.id] || [];
  if (exact.length) body.append(inspectorSection("Item matches", duplicateMatchList(exact)));
  const exactIds = new Set(exact.map(({batch_id}) => batch_id));
  const overlaps = (scan?.orders[orderId] || []).filter(({batch_id}) => !exactIds.has(batch_id));
  if (overlaps.length) body.append(inspectorSection("Orders in other batches", duplicateMatchList(overlaps)));

  if (context.kind === "order") {
    const list = element("ul", null, "inspector-order-items");
    for (const row of sourceItems().filter((item) => item.order_id === orderId)) {
      const line = element("li");
      line.append(inspectorAction(row.title, "item:" + row.id, () => showItemInspector(row.id)));
      list.append(line);
    }
    if (list.childElementCount) body.append(inspectorSection("Items in this order", list));
  }
  return body;
}

function refreshItemInspector() {
  const panel = $("item-inspector");
  const context = inspectorContext;
  if (!context) return;
  const item = context.kind === "item" ? sourceItems().find(({id}) => id === context.id) : null;
  const orderId = context.kind === "order" ? context.id : item?.order_id;
  if (context.batchId !== batch().id || !orderId || !orders()[orderId]) {
    closeItemInspector();
    return;
  }
  const state = [data, currentDuplicateScan().result];
  if (context.state?.every((value, index) => value === state[index])) return;
  context.state = state;
  const focus = panel.contains(document.activeElement) ? captureFocus() : null;
  $("inspector-title").textContent = item?.title || "Order details";
  $("inspector-body").replaceChildren(renderInspectorBody(context, item, orderId));
  if (focus?.key) restoreFocus(focus);
}

function openItemInspector(kind, id) {
  const panel = $("item-inspector");
  const activeInside = panel.contains(document.activeElement);
  const focus = activeInside ? inspectorContext?.focus : captureFocus();
  inspectorContext = {kind, id, batchId: batch().id, focus};
  refreshItemInspector();
  if (!inspectorContext) return;
  if (!panel.open) {
    const narrow = window.matchMedia("(max-width: 72rem)").matches;
    panel.dataset.mode = narrow ? "sheet" : "side";
    if (narrow) panel.showModal();
    else panel.show();
  }
  $("inspector-close").focus({preventScroll: true});
}

function showItemInspector(id) { openItemInspector("item", id); }
function showOrderInspector(id) { openItemInspector("order", id); }

function closeItemInspector() {
  inspectorContext = null;
  if ($("item-inspector").open) $("item-inspector").close();
}

function wireItemInspector() {
  const panel = $("item-inspector");
  $("inspector-close").addEventListener("click", () => panel.close());
  panel.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && panel.dataset.mode === "side" && !editor.open) {
      event.preventDefault();
      panel.close();
    }
  });
  panel.addEventListener("close", () => {
    if (panel.open) return;
    const focus = inspectorContext?.focus;
    inspectorContext = null;
    if (focus) restoreFocus(focus);
  });
  const narrow = window.matchMedia("(max-width: 72rem)");
  const adapt = () => {
    const mode = narrow.matches ? "sheet" : "side";
    if (!panel.open || editor.open || panel.dataset.mode === mode) return;
    const active = panel.contains(document.activeElement) ? document.activeElement : $("inspector-close");
    panel.close();
    panel.dataset.mode = mode;
    if (narrow.matches) panel.showModal();
    else panel.show();
    active.focus({preventScroll: true});
  };
  narrow.addEventListener("change", adapt);
  editor.addEventListener("close", adapt);
}

function renderHomeAmazon() {
  const status = data.amazon || {};
  const retryAt = status.retry_at ? new Date(status.retry_at) : null;
  const waiting = retryAt && retryAt.getTime() > Date.now();
  const signingIn = status.phase === "signing_in";
  const login = $("home-amazon-login");
  login.disabled = !status.available || !!status.busy || signingIn || Boolean(waiting);
  login.textContent = signingIn ? "Signing in…" : status.connected ? "Sign in to Amazon again" : "Sign in to Amazon";
  const message = status.connected && !status.busy && !waiting ? "Amazon session saved." : status.message || "";
  const text = message + (waiting ? " Retry after " + retryAt.toLocaleTimeString([], {hour: "numeric", minute: "2-digit", second: "2-digit"}) + "." : "");
  const detail = $("home-amazon-status");
  if (detail.textContent !== text) detail.textContent = text;
}

function renderConnection() {
  const status = data.amazon || {};
  const phase = status.phase || "disconnected";
  const busy = !!status.busy || ["fetching", "signing_in"].includes(phase);
  const retryAt = status.retry_at ? new Date(status.retry_at) : null;
  const waiting = retryAt && retryAt.getTime() > Date.now();
  const labels = {unavailable: "Unavailable", disconnected: "Sign in needed", ready: "Connected",
    signing_in: "Signing in", fetching: "Fetching orders", paused: "Fetch paused",
    complete: "Fetch complete", error: "Needs attention"};
  const checked = (status.completed || 0) + (status.failed || 0);
  const summary = $("amazon-connection-summary");
  const phaseLabel = labels[phase] || labels.disconnected;
  const activity = ["fetching", "paused"].includes(phase) && status.total > 0
    ? " · " + checked + " of " + status.total + " checked" : "";
  $("amazon-label").textContent = summary ? "Amazon" : "Amazon · " + phaseLabel;
  if (summary) summary.textContent = phaseLabel + activity;
  const message = status.message || "Sign in to retrieve order, payment, and refund details.";
  $("amazon-status").textContent = message + (waiting ? " Retry after " + retryAt.toLocaleTimeString([], {hour: "numeric", minute: "2-digit", second: "2-digit"}) + "." : "");
  $("connection-dot").className = "status-dot" + (busy || phase === "paused" ? " busy" : phase === "error" ? " error" : status.connected ? " connected" : "");
  $("amazon-login").disabled = busy || waiting || status.available === false;
  $("amazon-login").textContent = status.connected ? "Sign in again" : "Sign in to Amazon";
  const orderCount = new Set(sourceItems().filter(inRange).map((item) => item.order_id)).size;
  $("amazon-fetch").disabled = busy || waiting || !status.connected || !orderCount;
  $("amazon-fetch").textContent = phase === "paused" ? "Resume fetch" : "Fetch missing details";
  $("amazon-refresh").disabled = busy || waiting || !status.connected || !orderCount;
  $("amazon-stop").hidden = phase !== "fetching" && !(phase === "paused" && busy);
  const progress = $("amazon-progress");
  progress.hidden = !(status.total > 0 && (busy || phase === "paused"));
  if (!progress.hidden) {
    progress.max = status.total;
    progress.value = checked;
    progress.setAttribute("aria-label", "Orders checked");
  }
}

function renderBatch() {
  const finalized = isFinalized();
  const name = savedBatchName(batch());
  $("reopen-draft").hidden = !finalized;
  $("people-button").disabled = finalized;
  $("batch-date-summary").textContent = describePeriod(batch().start_date, batch().end_date);
  $("batch-heading").textContent = name;
  $("rename-batch").setAttribute("aria-label", "Rename " + name);
  $("file-label").textContent = [batch().source === "amazon" ? "Amazon order history" : batch().filename,
    finalized ? "Finalized" : "Draft"].filter(Boolean).join(" · ");
  const dateForm = $("dates-form");
  for (const fieldName of ["start_date", "end_date"]) {
    const input = dateForm.elements.namedItem(fieldName);
    input.min = batch().available_start || "";
    input.max = batch().available_end || "";
    input.value = batch()[fieldName] || "";
    input.disabled = finalized;
  }
  dateForm.querySelector('button[type="submit"]').disabled = finalized;
  const outsideRange = sourceItems().filter((item) => !inRange(item)).length;
  $("trim-control").hidden = !outsideRange;
  $("trim-batch").disabled = finalized || !outsideRange;
  $("trim-batch").textContent = outsideRange ? "Review trim · " + countLabel(outsideRange, "item") : "Trim to selected dates";
  $("trim-explanation").hidden = !finalized;
  const hasAssignments = Boolean(batchAssignmentCount());
  $("clear-assignments").disabled = finalized || !hasAssignments;
  $("clear-assignments-explanation").hidden = !finalized || !hasAssignments;
  const errors = Array.isArray(batch().errors) ? batch().errors : [];
  $("import-errors").hidden = !errors.length;
  $("import-error-count").textContent = errors.length + (errors.length === 1 ? " skipped row" : " skipped rows");
  $("import-error-list").replaceChildren(...errors.map((error) => element("li", (error.line ? "Row " + error.line + " · " : "") + (error.message || error))));
}

function renderCardsFilter() {
  const labels = new Set(sourceItems().filter(inRange).flatMap((item) => cards(item.order_id).map((card) => card.label)));
  if (!["all", "unknown"].includes(filters.card) && !labels.has(filters.card)) filters.card = "all";
  const select = $("card-filter");
  select.replaceChildren(new Option("All cards", "all"), new Option("Unknown card", "unknown"));
  for (const label of Array.from(labels).filter(Boolean).sort()) select.add(new Option(label, label));
  select.value = filters.card;
}

function renderSelection() {
  const selected = visibleItems.filter((item) => selection.has(item.id) && !isPlannedReturn(item)).length;
  for (const input of $("groups").querySelectorAll("[data-select-queue]")) {
    const rows = visibleItems.filter((item) => assignmentQueue(item) === input.dataset.selectQueue);
    const count = rows.filter((item) => selection.has(item.id)).length;
    input.checked = count === rows.length;
    input.indeterminate = count > 0 && count < rows.length;
  }
  $("selection-bar").hidden = !selected;
  $("selected-count").textContent = selected ? selected + " selected · " + countLabel(visibleItems.length, "matching item") : "";
  $("bulk-button").disabled = isFinalized() || !selected || !people().length;
  $("undo-button").disabled = isFinalized() || !Object.keys(batch().undo || {}).length;
  $("undo-button").hidden = $("undo-button").disabled;
  $("undo-button").textContent = {
    bulk: "Undo bulk assignment", planned_return: "Undo return plan change",
    clear_assignments: "Undo clear assignments",
  }[batch().undo_type] || "Undo assignment";
  for (const input of $("groups").querySelectorAll("[data-select-item]")) input.checked = selection.has(input.dataset.selectItem);
}

function itemThumbnail(item) {
  const url = item.image_url;
  if (typeof url !== "string" || !url.startsWith("https://")) return null;
  const cached = itemThumbnails.get(item.id);
  if (cached?.url === url) return cached.image;

  const image = element("img", null, "item-thumbnail");
  image.alt = "";
  image.width = 44;
  image.height = 44;
  image.loading = "lazy";
  image.decoding = "async";
  image.referrerPolicy = "no-referrer";
  const entry = {url, image};
  itemThumbnails.set(item.id, entry);
  image.addEventListener("error", () => {
    entry.image = null;
    image.remove();
  }, {once: true});
  image.src = url;
  return image;
}

function itemRow(item, view) {
  const result = calc(item);
  const planned = isPlannedReturn(item);
  const assignable = !isFinalized() && !item.canceled && !item.placeholder;
  const canPlan = assignable && !planned && !affected(item);
  const row = element("article", null, "item-row");
  row.dataset.itemId = item.id;
  row.dataset.groupLabel = groupLabel(item);
  const choose = checkbox(!planned && selection.has(item.id));
  choose.dataset.selectItem = item.id;
  choose.dataset.itemAction = "select";
  choose.disabled = item.canceled || planned;
  choose.setAttribute("aria-label", "Select " + item.title);
  choose.addEventListener("change", () => {
    if (choose.checked) selection.add(item.id);
    else selection.delete(item.id);
    renderSelection();
  });
  const detail = element("div", null, "item-detail");
  const copy = element("div", null, "item-copy");
  const thumbnail = itemThumbnail(item);
  if (thumbnail) detail.append(thumbnail);
  detail.append(copy);
  const meta = element("div", null, "item-meta");
  const product = safeAmazonLink(item.product_url, item.title, "item-title");
  if (product) {
    product.dataset.itemAction = "product";
    product.setAttribute("aria-label", item.title + " (opens in a new tab)");
  }
  copy.append(product || element("span", item.title, "item-title"), meta);
  meta.append(element("span", "Qty " + item.quantity));
  const duplicate = itemDuplicateBadge(item);
  const status = itemStatus(item, result);
  if (duplicate) {
    duplicate.dataset.itemAction = "item-overlap";
    meta.append(duplicate);
  } else if (view === "category") {
    const overlap = orderDuplicateBadge(item.order_id);
    if (overlap) {
      overlap.dataset.itemAction = "order-overlap";
      meta.append(overlap);
    }
  }
  if (status) meta.append(chip(status[0], status[1]));
  const amount = element("div", null, "amount");
  const measure = planned ? result.planned_return_cents : filters.basis === "gross" ? result.gross_cents : result.net_cents;
  amount.append(element("strong", money(measure)));
  if (planned) amount.append(element("small", "On hold"));
  if (filters.basis === "net" && result.credit_cents > 0) amount.append(element("small", "Credit " + money(result.credit_cents)));
  if (result.price_source === "csv" && !Number.isInteger(measure)) amount.append(element("small", money(item.source_cents) + " source"));
  const actions = element("div", null, "item-actions");
  const assignees = namesOf(item);
  const previous = item.assignments || [];
  const single = previous.length === 1 && previous[0].quantity == null && previous[0].cents == null ? previous[0].person_id : "";
  const owner = planned
    ? selectOf([["planned-return", "Planned return"], ["clear-return-plan", "Clear planned return"]], "planned-return")
    : assignmentPicker(assignees.length ? "Split assigned" : "Assign to…", single);
  if (canPlan) owner.add(new Option("Plan return", "plan-return"));
  const previousValue = owner.value;
  owner.options[0].disabled = true;
  owner.className = "owner-picker";
  owner.dataset.itemAction = "owner";
  owner.setAttribute("aria-label", "Assignment or return plan for " + item.title);
  owner.disabled = !assignable || (!planned && !canPlan && !people().length);
  owner.addEventListener("change", async () => {
    try {
      owner.setAttribute("aria-busy", "true");
      if (["plan-return", "clear-return-plan"].includes(owner.value)) {
        const planned = owner.value === "plan-return";
        await act("plan_return", {item_id: item.id, planned});
        showNotice(planned ? "Item moved to Planned returns." : "Planned return cleared.", false, true);
        return;
      }
      const target = assignmentTarget(owner.value);
      const label = owner.selectedOptions[0].textContent;
      await act("assign", {item_id: item.id, ...target});
      showNotice(target.group_id ? "Split evenly among members of " + label + "." : "Assigned to " + label + ".", false, true);
    } catch (error) {
      owner.value = previousValue;
      showNotice(error.message, true);
    } finally {
      owner.removeAttribute("aria-busy");
    }
  });
  const split = button("Split…", () => editAssignment(item));
  split.dataset.itemAction = "split";
  split.disabled = !assignable || planned || !people().length;
  const details = button("Details", () => showItemInspector(item.id));
  details.dataset.itemAction = "details";
  details.setAttribute("aria-label", "Details for " + item.title);
  details.setAttribute("aria-haspopup", "dialog");
  actions.append(owner, split, details);
  if (!planned && !single && assignees.length) actions.append(element("span", assignees.join(", "), "assignees"));
  row.append(choose, detail, amount, actions);
  return row;
}

function orderGroup(orderId, items, queue) {
  const group = element("section", null, "group group-order");
  const header = element("header", null, "order-header");
  const title = element("h3", items[0].date);
  const focusKey = queue + ":" + orderId;
  title.dataset.focusKey = "group:" + focusKey;
  title.tabIndex = -1;
  const info = element("div", null, "order-info");
  info.append(title, element("span", countLabel(items.length, "item")));
  const badge = syncBadge(orderId);
  if (badge) info.append(badge);
  const overlap = orderDuplicateBadge(orderId);
  if (overlap) {
    overlap.dataset.focusKey = "order-overlap:" + focusKey;
    info.append(overlap);
  }

  const tools = element("div", null, "order-tools");
  const orderCards = cards(orderId);
  tools.append(element("span", "Order " + orderId, "order-reference"));
  tools.append(element("span", orderCards.length ? orderCards.map((card) => card.label + (Number.isInteger(card.charge_cents) ? " · " + money(card.charge_cents) : "")).join(" / ") : "Unknown card"));
  const review = button("Order details", () => showOrderInspector(orderId), "link-button");
  review.dataset.focusKey = "order-review:" + focusKey;
  review.setAttribute("aria-label", "Details for order " + orderId);
  review.setAttribute("aria-haspopup", "dialog");
  tools.append(review);
  header.append(info, tools);
  group.append(header);
  return group;
}

function groupItems(items, key) {
  const groups = new Map();
  for (const item of items) {
    const label = key(item);
    if (!groups.has(label)) groups.set(label, []);
    groups.get(label).push(item);
  }
  return [...groups];
}

function disconnectOrderObservers() {
  for (const observer of orderObservers) observer.disconnect();
  orderObservers.clear();
}

function orderList(items, queue) {
  const orders = groupItems(items, (item) => item.order_id)
    .sort(([, a], [, b]) => b[0].date.localeCompare(a[0].date));
  const list = element("div");
  const more = button("Load more items", () => appendPage(mounted + orderPageSize), "load-more");
  more.dataset.focusKey = "load-more:" + queue;
  list.append(more);
  let mounted = 0;
  let orderIndex = 0;
  let itemIndex = 0;
  let section;
  let observer;

  function appendPage(limit) {
    const moveFocus = document.activeElement === more;
    let firstNewRow;
    while (mounted < limit && orderIndex < orders.length) {
      const [orderId, rows] = orders[orderIndex];
      if (!itemIndex) {
        section = orderGroup(orderId, rows, queue);
        list.insertBefore(section, more);
      }
      const end = Math.min(rows.length, itemIndex + limit - mounted);
      const page = rows.slice(itemIndex, end).map((item) => itemRow(item, "order"));
      section.append(...page);
      firstNewRow ||= page[0];
      mounted += page.length;
      itemIndex = end;
      if (itemIndex === rows.length) {
        orderIndex += 1;
        itemIndex = 0;
      }
    }
    more.hidden = mounted === items.length;
    if (more.hidden && observer) {
      observer.disconnect();
      orderObservers.delete(observer);
    }
    orderLimits.set(queue, Math.max(limit, orderLimits.get(queue) || 0));
    if (moveFocus && firstNewRow) {
      (firstNewRow.querySelector('[data-item-action="owner"]:not(:disabled)') ||
        firstNewRow.querySelector('[data-item-action="details"]'))?.focus();
    }
  }

  appendPage(orderLimits.get(queue) || orderPageSize);
  if (!more.hidden && typeof IntersectionObserver === "function") {
    observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting) && more.isConnected && !more.hidden &&
          !more.closest("details:not([open])") && !more.closest("[hidden]")) {
        appendPage(mounted + orderPageSize);
      }
    });
    orderObservers.add(observer);
    observer.observe(more);
  }
  return list;
}

function itemDisclosure(key, title, count, initial, renderRows) {
  const group = element("details", null, "group");
  const summary = element("summary");
  summary.dataset.focusKey = key;
  summary.append(element("span", title, "group-name"), element("span", count, "group-meta"));
  group.append(summary);
  group.open = Boolean(filters.search.trim()) || (groupOpen.get(key) ?? initial);
  let mounted = false;
  const mount = () => {
    if (mounted) return;
    mounted = true;
    group.append(...renderRows());
  };
  if (group.open) mount();
  group.addEventListener("toggle", () => {
    if (!group.isConnected) return;
    if (!filters.search.trim()) groupOpen.set(key, group.open);
    if (group.open) {
      mount();
      renderSelection();
    }
  });
  return group;
}

function assignmentSection(items, queue) {
  const section = element("div", null, "assignment-queue");
  section.dataset.assignmentQueue = queue;
  if (queue === "pending" || queue === "assigned") {
    const choose = checkbox();
    choose.dataset.selectQueue = queue;
    choose.dataset.focusKey = "select-queue:" + queue;
    choose.addEventListener("change", () => {
      for (const {id} of items) {
        if (choose.checked) selection.add(id);
        else selection.delete(id);
      }
      renderSelection();
    });
    const label = queue === "pending" ? "unassigned item" : "assigned item";
    const toolbar = element("div", null, "queue-toolbar");
    const control = element("label", null, "checkline");
    control.append(choose, document.createTextNode("Select all " + countLabel(items.length, label)));
    toolbar.append(control);
    section.append(toolbar);
  }
  if (filters.view === "order") {
    section.append(orderList(items, queue));
  } else {
    const entries = groupItems(items, groupLabel)
      .sort(([a], [b]) => a === "Uncategorized" ? 1 : b === "Uncategorized" ? -1 : a.localeCompare(b));
    entries.forEach(([label, rows], index) => {
      section.append(itemDisclosure("group:" + queue + ":" + label, label, countLabel(rows.length, "item"), index === 0,
        () => rows.map((item) => itemRow(item, "category"))));
    });
  }
  return section;
}

function assignmentComplete() {
  const inScope = sourceItems().filter((item) => inRange(item) && !item.canceled);
  if (!inScope.length) return element("p", "No items to assign in the selected dates.", "empty");
  const missing = inScope.filter(needsAssignment).length;
  const cue = element("div", null, "queue-cue");
  const action = missing ? button("Clear filters", () => {
    Object.assign(filters, {card: "all", returns: "all", sync: "all", search: "", unassigned: false});
    saveBatchPreferences();
    renderWorkspace();
    $("item-search").focus();
  }) : button("Review & export", () => {
    changeWorkspaceView("review");
    $("report-scope").focus();
  });
  action.id = "queue-next-step";
  const message = missing ? countLabel(missing, "item") + (missing === 1 ? " still needs" : " still need") +
    " assignment outside these filters." : inScope.some(isPlannedReturn) ? "Review planned returns before finalizing." :
    "All items in the selected dates are assigned.";
  const status = element("p", message);
  status.setAttribute("role", "status");
  cue.append(status, action);
  return cue;
}

function renderGroups() {
  disconnectOrderObservers();
  const scope = JSON.stringify([batch().id, batch().start_date, batch().end_date,
    filters.card, filters.returns, filters.sync, filters.search.trim().toLowerCase(), filters.unassigned]);
  if (orderScope !== scope) {
    orderScope = scope;
    orderLimits.clear();
  }
  const container = $("groups");
  const queues = {pending: [], canceled: [], "planned-return": [], assigned: []};
  for (const item of visibleItems) queues[assignmentQueue(item)].push(item);
  $("assigned-shortcut").hidden = !queues.assigned.length;
  const fragment = document.createDocumentFragment();
  fragment.append(queues.pending.length ? assignmentSection(queues.pending, "pending") : assignmentComplete());
  for (const [queue, title] of [["canceled", "Canceled"], ["planned-return", "Planned returns"], ["assigned", "Already assigned"]]) {
    const items = queues[queue];
    if (!items.length) continue;
    const parts = [countLabel(items.length, "item")];
    if (queue === "planned-return") {
      const amounts = items.map((item) => calc(item).planned_return_cents).filter(Number.isInteger);
      if (amounts.length) parts.push(money(amounts.reduce((total, cents) => total + cents, 0)) + " on hold");
      if (amounts.length < items.length) parts.push((items.length - amounts.length) + " unpriced");
    }
    const disclosure = itemDisclosure("disclosure:" + queue, title, parts.join(" · "), false,
      () => [assignmentSection(items, queue)]);
    if (queue === "assigned") disclosure.id = "already-assigned";
    fragment.append(disclosure);
  }
  container.replaceChildren(fragment);
}

function reportParams(scope = reportScope) {
  return {scope, batch_id: batch().id, card: filters.card, returns: filters.returns, basis: filters.basis};
}

function reportQuery(scope) {
  return new URLSearchParams(reportParams(scope)).toString();
}

function renderSummary() {
  const totals = new Map(people().map(({id}) => [id, 0]));
  const assigning = workspaceView === "assign";
  const scope = workspaceView === "review" && reportScope !== "filtered" ? {card: "all", returns: "all"} : filters;
  const totalItems = assigning ? visibleItems : filterItems(scope);
  const basisLabel = filters.basis === "gross" ? "Before credits" : "After credits";
  for (const item of totalItems) {
    for (const entry of calc(item).allocations || []) {
      if (!totals.has(entry.person_id)) continue;
      const cents = filters.basis === "gross" ? entry.gross_cents : entry.net_cents;
      if (Number.isInteger(cents)) totals.set(entry.person_id, totals.get(entry.person_id) + cents);
    }
  }
  if (assigning) {
    const pending = sourceItems().filter((item) => inRange(item) && needsAssignment(item)).length;
    const matching = countLabel(visibleItems.length, "matching item");
    const progress = pending + " left to assign in selected dates · " + matching;
    if ($("records-description").textContent !== progress) $("records-description").textContent = progress;
    $("assign-totals-scope").textContent = matching + " · " + basisLabel;
    renderPersonTotals(totals);
    return;
  }
  const orderIds = new Set(totalItems.map((item) => item.order_id));
  const itemIds = new Set(totalItems.map((item) => item.id));
  const amountIssues = (finance().review || []).filter((issue) => issue.code !== "unassigned" && issue.code !== "unassigned_quantity" &&
    (issue.item_id ? itemIds.has(issue.item_id) : orderIds.has(issue.order_id)));
  $("item-count-label").textContent = "Report items";
  $("item-count").textContent = String(totalItems.length);
  $("order-count").textContent = countLabel(orderIds.size, "order");
  $("basis-label").textContent = filters.basis === "gross" ? "Assigned before credits" : "Assigned net";
  const waiting = totalItems.filter(needsAssignment).length;
  $("unassigned-count").textContent = waiting ? waiting + " unassigned" : "Across selected people";
  $("review-count").textContent = String(amountIssues.length);
  $("cutoff-label").textContent = batch().cutoff ? "Refund cutoff " + String(batch().cutoff).slice(0, 10) : "CSV and manual return evidence";
  const holds = totalItems.filter(isPlannedReturn).map((item) => calc(item).planned_return_cents);
  const pricedHolds = holds.filter(Number.isInteger);
  const heldCents = pricedHolds.length || !holds.length ? pricedHolds.reduce((sum, cents) => sum + cents, 0) : null;
  renderPlannedReturnSummary(holds.length, heldCents, holds.length - pricedHolds.length);
  renderPersonTotals(totals);
}

function renderPlannedReturnSummary(count, cents, unpriced) {
  $("planned-return-total").textContent = money(cents);
  $("planned-return-details").textContent = countLabel(count, "item") + (unpriced ? " · " + unpriced + " unpriced" : "");
}

function renderPersonTotals(totals) {
  const total = [...totals.values()].reduce((sum, amount) => sum + amount, 0);
  if (workspaceView === "review") $("net-total").textContent = money(total);
  const totalsNode = $(workspaceView === "assign" ? "assign-person-totals" : "person-totals");
  totalsNode.replaceChildren();
  if (!people().length) totalsNode.append(element("p", "Add people before assigning items.", "empty-mini"));
  for (const person of people()) {
    const line = element("div", null, "person-line");
    line.append(element("span", person.name), element("strong", money(totals.get(person.id))));
    totalsNode.append(line);
  }
  if (workspaceView === "assign" && people().length) {
    const line = element("div", null, "person-line assigned-total");
    line.append(element("strong", "Assigned total"), element("strong", money(total)));
    totalsNode.append(line);
  }
}

function setDownloads(report = null, query = "") {
  const ready = Boolean(reportScope && report?.item_count);
  const draft = report?.status === "Draft";
  for (const [id, path, title] of [["export-items", "items.csv", "Itemized CSV"], ["export-totals", "totals.csv", "Person totals CSV"]]) {
    const link = $(id);
    link.textContent = draft ? "Draft " + title.toLowerCase().replace("csv", "CSV") : title;
    if (ready) {
      const url = "/api/export/" + path + "?" + query;
      link.href = hosted ? "#" : url;
      if (hosted) link.dataset.browserExport = url;
      link.removeAttribute("aria-disabled");
    } else {
      delete link.dataset.browserExport;
      link.removeAttribute("href");
      link.setAttribute("aria-disabled", "true");
    }
  }
  $("finalize-button").disabled = !ready || draft || isFinalized();
}

function prepareCategorySpend(query) {
  const {id, start_date, end_date} = batch();
  const scope = [id, start_date, end_date, query].join("|");
  const select = $("category-spend-person");
  const previous = categoryReport.batchId === id ? select.value : "";
  const roster = people();
  if (select.options.length !== roster.length + 1 || roster.some((person, index) =>
    select.options[index + 1]?.value !== person.id || select.options[index + 1]?.textContent !== person.name)) {
    select.replaceChildren(new Option("All people", ""), ...roster.map(({id, name}) => new Option(name, id)));
  }
  select.value = roster.some(({id}) => id === previous) ? previous : "";
  select.disabled = !roster.length;
  if (categoryReport.query === scope && categoryReport.report) return;
  categoryReport = {batchId: id, query: scope, report: null};
  $("category-spend-status").classList.remove("visually-hidden");
  $("category-spend-status").textContent = "Loading category totals…";
  $("category-spend-basis").textContent = "";
  $("category-spend-table").hidden = true;
  $("review-overlaps").hidden = true;
  for (const id of ["report-date-range", "report-card-scope", "report-return-scope", "report-amount-basis"]) {
    $(id).textContent = "—";
  }
}

function renderCategorySpend() {
  const report = categoryReport.report;
  if (!report) return;
  const person = $("category-spend-person").value;
  const entries = (report.category_spend || []).map((entry) => ({
    category: entry.category,
    cents: person ? entry.person_cents?.[person] : entry.cents,
    items: entry.items || [],
  })).filter(({cents}) => Number.isInteger(cents))
    .sort((a, b) => b.cents - a.cents || a.category.localeCompare(b.category));
  const status = $("category-spend-status");
  const table = $("category-spend-table");
  const body = $("category-spend-rows");
  $("category-spend-basis").textContent = report.basis === "gross" ? "Assigned spend before credits" : "Assigned spend after credits";
  table.hidden = !entries.length;
  status.classList.toggle("visually-hidden", Boolean(entries.length));
  status.textContent = entries.length ? countLabel(entries.length, "category", "categories") + " with assigned spending." :
    person ? "No assigned spending for this person in the report scope." :
    "No assigned spending in the report scope.";
  if (!entries.length) {
    body.replaceChildren();
    return;
  }

  const low = Math.min(0, entries[entries.length - 1].cents);
  const high = Math.max(0, entries[0].cents);
  const range = high - low || 1;
  const zero = -low / range * 100;
  $("category-spend-min").textContent = compactDollars.format(low / 100);
  $("category-spend-max").textContent = high === low ? "" : compactDollars.format(high / 100);
  const savedItems = new Map(sourceItems().map((item) => [item.id, item]));
  const itemCents = (item) => person ? item.person_cents?.[person] : item.cents;
  body.replaceChildren(...entries.flatMap(({category, cents, items}, index) => {
    const row = element("tr");
    const title = element("th");
    title.scope = "row";
    const expanded = categoryReport.openCategory === category;
    const detailId = "category-drilldown-" + index;
    const hasItems = items.some((item) => Number.isInteger(itemCents(item)));
    if (hasItems) {
      const toggle = button(category, () => {
        const focus = captureFocus();
        categoryReport.openCategory = expanded ? null : category;
        renderCategorySpend();
        restoreFocus(focus);
      }, "link-button category-spend-toggle");
      toggle.dataset.focusKey = "spend-category:" + category;
      toggle.setAttribute("aria-expanded", String(expanded));
      toggle.setAttribute("aria-controls", detailId);
      title.append(toggle);
    } else {
      title.textContent = category;
    }
    const visual = element("td", null, "category-spend-visual");
    visual.setAttribute("aria-hidden", "true");
    const track = element("div", null, "category-spend-track");
    track.style.setProperty("--spend-zero", `${zero}%`);
    const bar = element("div", null, cents < 0 ? "category-spend-bar credit" : "category-spend-bar");
    bar.style.setProperty("--spend-start", `${(Math.min(0, cents) - low) / range * 100}%`);
    bar.style.setProperty("--spend-length", `${Math.abs(cents) / range * 100}%`);
    track.append(bar);
    visual.append(track);
    row.append(title, visual, element("td", money(cents), "category-spend-amount"));
    if (!hasItems) return [row];
    const detail = element("tr", null, "category-spend-detail");
    detail.id = detailId;
    detail.hidden = !expanded;
    const cell = element("td");
    cell.colSpan = 3;
    detail.append(cell);
    if (expanded) {
      const list = element("ul", null, "category-items");
      let count = 0;
      for (const entry of items) {
        const itemAmount = itemCents(entry);
        if (!Number.isInteger(itemAmount)) continue;
        const line = element("li");
        const meta = element("div");
        const item = savedItems.get(entry.item_id);
        if (item) {
          const action = button(entry.title, () => editItem(item), "link-button");
          action.dataset.focusKey = "spend-item:" + entry.item_id;
          meta.append(action);
        } else {
          meta.append(element("span", entry.title));
        }
        meta.append(element("small", entry.order_date));
        line.append(meta, element("strong", money(itemAmount)));
        list.append(line);
        count += 1;
      }
      cell.append(element("p", countLabel(count, "contributing item"), "muted"), list);
    }
    return [row, detail];
  }));
}

function scopedReportItems(report) {
  if (!report.item_ids) return filterItems(report);
  const ids = new Set(report.item_ids);
  return sourceItems().filter((item) => ids.has(item.id));
}

function renderReviewOverlaps(report) {
  const panel = $("review-overlaps");
  const scan = currentDuplicateScan().result;
  const rows = [];
  if (scan) {
    const orders = new Map();
    for (const item of scopedReportItems(report)) {
      const exact = scan.items[item.id] || [];
      if (exact.length) {
        const label = exact.some((match) => match.counted) ? "Already counted" : "Assigned in another batch";
        rows.push([label, item.title, item.id, exact]);
      }
      const matched = new Set(exact.map(({batch_id}) => batch_id));
      const possible = (scan.orders[item.order_id] || []).filter(({batch_id}) => !matched.has(batch_id));
      if (!possible.length) continue;
      if (!orders.has(item.order_id)) orders.set(item.order_id, new Map());
      for (const match of possible) orders.get(item.order_id).set(match.batch_id, match);
    }
    for (const [id, matches] of orders) rows.push(["Possible duplicate", "Order " + id, id, [...matches.values()]]);
  }
  panel.hidden = !rows.length;
  if (!rows.length) {
    panel.replaceChildren();
    return;
  }
  const disclosure = element("details");
  disclosure.open = panel.firstElementChild?.open ?? false;
  const summary = element("summary", countLabel(rows.length, "cross-batch match", "cross-batch matches"));
  summary.dataset.focusKey = "review-overlaps";
  disclosure.append(summary);
  const mountMatches = () => {
    if (!disclosure.open || summary.nextElementSibling) return;
    for (const [label, title, key, matches] of rows) {
      const row = element("div", null, "review-entry");
      const trigger = button(title, () => showDuplicateMatches(label, title, matches), "link-button");
      trigger.dataset.focusKey = "review-overlap:" + key;
      row.append(element("p", label), trigger);
      disclosure.append(row);
    }
  };
  disclosure.addEventListener("toggle", mountMatches);
  mountMatches();
  panel.replaceChildren(disclosure);
}

function renderReport(report, query) {
  const focus = captureFocus();
  categoryReport.report = report;
  renderCategorySpend();
  renderPlannedReturnSummary(report.planned_return_count ?? 0,
    report.planned_return_count ? report.planned_return_cents : 0, report.planned_return_unpriced_count ?? 0);
  $("review-unassigned-count").textContent = String(report.unassigned_count);
  $("review-continue-assignment").hidden = !report.unassigned_count;
  $("review-amount-count").textContent = String(report.review_count);
  $("item-count").textContent = String(report.item_count);
  $("order-count").textContent = report.order_count + (report.order_count === 1 ? " order" : " orders");
  $("unassigned-count").textContent = report.unassigned_count ? report.unassigned_count + " unassigned" : "Across selected people";
  $("review-count").textContent = String(report.review_count);
  if (report.person_totals) {
    renderPersonTotals(new Map(people().map(({id}) => [id, report.person_totals[id] || 0])));
  }
  const review = $("review-list");
  review.replaceChildren();
  const issues = report.review || [];
  if (!issues.length && !report.unassigned_count) review.append(element("p", "No unresolved items in this report scope.", "empty-mini"));
  const adjustmentItems = new Set(scopedReportItems(report).map((item) => item.id));
  for (const issue of issues.slice(0, reviewLimit)) {
    const row = element("div", null, "review-entry");
    if (issue.code === "planned_return") row.append(chip("Planned return", "warning"));
    if (issue.code === "refund_recorded_elsewhere") row.append(chip("Refund recorded"));
    row.append(element("p", issue.message), element("small", issue.order_id));
    const item = sourceItems().find(({id}) => id === issue.item_id);
    if (issue.linked_batches?.length) {
      for (const linked of issue.linked_batches) {
        const action = button("Open " + (linked.batch_name || "saved batch"), () => openSavedBatch(linked.batch_id), "link-button");
        action.dataset.focusKey = "issue:" + [issue.order_id, issue.code, linked.batch_id].join(":");
        row.append(action);
      }
    } else {
      const action = item ? button("Review item", () => editItem(item), "link-button") : button("Review order", () => editOrder(issue.order_id), "link-button");
      action.dataset.focusKey = "issue:" + [issue.order_id, issue.item_id, issue.code].join(":");
      row.append(action);
    }
    review.append(row);
  }
  if (issues.length > reviewLimit) {
    const more = button("Show more", () => { reviewLimit += 20; renderReport(report, query); });
    more.dataset.focusKey = "more-review";
    review.append(more);
  }
  for (const adjustment of finance().return_updates || []) {
    const shareChanges = Object.entries(adjustment.difference_shares || {});
    if (report.basis === "gross" || (!adjustment.difference_cents && !shareChanges.length) || !adjustmentItems.has(adjustment.item_id)) continue;
    const row = element("div", null, "review-entry");
    const difference = adjustment.difference_cents || 0;
    row.append(element("p", difference ? money(Math.abs(difference)) + (difference > 0 ? " additional credit" : " credit reduction") : "Refund allocation changed"),
      element("small", adjustment.order_id));
    if (shareChanges.length) row.append(element("small", shareChanges.map(([id, amount]) => personName(id) + ": " +
      (amount > 0 ? "+" : "") + money(amount)).join(" · ")));
    const acknowledge = button("Acknowledge adjustment", () => run("acknowledge_return", {key: adjustment.key}, "Return adjustment acknowledged."), "link-button");
    acknowledge.dataset.focusKey = "adjustment:" + adjustment.key;
    row.append(acknowledge);
    review.append(row);
  }
  if (report.basis !== "gross" && finance().retained_returns?.length) {
    const retained = element("details");
    retained.append(element("summary", "Return credits retained after trimming"));
    for (const entry of finance().retained_returns) {
      const row = element("div", null, "review-entry");
      row.append(element("p", "Order " + entry.order_id + " · " + money(entry.applied_cents) + " credit recorded"));
      if (entry.difference_cents) {
        row.append(element("p", money(Math.abs(entry.difference_cents)) +
          (entry.difference_cents > 0 ? " additional credit" : " credit reduction")));
      }
      const link = safeAmazonLink("https://www.amazon.com/your-orders/order-details?orderID=" + encodeURIComponent(entry.order_id));
      if (link) row.append(link);
      retained.append(row);
    }
    review.append(retained);
  }
  const status = $("report-status");
  const draft = report.status === "Draft";
  status.textContent = reportScope ? draft ? "Draft" : report.finalized ? "Finalized" : "Ready" : "Choose scope";
  status.className = "chip" + (draft && reportScope ? " warning" : "");
  const notes = ["Select a scope before downloading.", "Resolve missing amounts or assignments before finalizing."];
  $("report-note").textContent = !reportScope ? notes[0] : !report.item_count ? "No purchases match this scope." :
    isFinalized() && !report.finalized ? "Reopen as draft to finalize a different scope." : draft ? notes[1] : "";
  const returnLabel = [...$("return-filter").options].find((option) => option.value === report.returns)?.text || report.returns;
  const cardLabel = report.card === "all" ? "All cards" : report.card === "unknown" ? "Unknown card" : report.card;
  const amountLabel = report.basis === "gross" ? "Before credits" : "After credits";
  $("report-date-range").textContent = describePeriod(report.start_date, report.end_date);
  $("report-card-scope").textContent = cardLabel;
  $("report-return-scope").textContent = returnLabel;
  $("report-amount-basis").textContent = amountLabel;
  $("report-details").textContent = (!reportScope ? "Reviewing the whole date range · " : "") +
    [countLabel(report.item_count, "item"), report.cutoff ? "Refund evidence through " + String(report.cutoff).slice(0, 10) : "Refund evidence from CSV and manual entries"].join(" · ");
  renderReviewOverlaps(report);
  setDownloads(report, query);
  restoreFocus(focus);
}

async function refreshReport() {
  const generation = ++reportGeneration;
  if (workspaceView !== "review" || !batch().id) return;
  setDownloads();
  const query = reportQuery(reportScope || "whole");
  prepareCategorySpend(query);
  try {
    const report = await request("/api/report?" + query);
    if (generation !== reportGeneration) return;
    renderReport(report, query);
  } catch (error) {
    if (generation !== reportGeneration) return;
    categoryReport.report = null;
    $("category-spend-status").classList.remove("visually-hidden");
    $("category-spend-status").textContent = "Category totals are unavailable.";
    $("category-spend-basis").textContent = "";
    $("category-spend-table").hidden = true;
    $("review-overlaps").hidden = true;
    $("report-details").textContent = "";
    $("report-status").textContent = "Unavailable";
    $("report-note").textContent = error.message;
  }
}

function changeWorkspaceView(view) {
  if (workspaceView === view) return;
  workspaceScroll.set(workspaceView, window.scrollY);
  closeItemInspector();
  workspaceView = view;
  saveBatchPreferences();
  renderWorkspace();
  window.scrollTo(0, workspaceScroll.get(view) || 0);
}

function renderWorkspace() {
  if (!batch().id || batchPage !== "workspace") return;
  const focus = captureFocus();
  renderDuplicateStatus();
  $("workspace-view-assign").hidden = workspaceView !== "assign";
  $("workspace-view-review").hidden = workspaceView !== "review";
  $("report-summary").hidden = workspaceView !== "review";
  $("report-person-panel").hidden = workspaceView !== "review";
  for (const control of document.querySelectorAll("[data-workspace-view]")) {
    control.setAttribute("aria-pressed", String(control.dataset.workspaceView === workspaceView));
  }
  renderCardsFilter();
  $("return-filter").value = filters.returns;
  $("basis-filter").value = filters.basis;
  const syncFilter = $("sync-filter");
  if (syncFilter) syncFilter.value = filters.sync;
  const filterSummary = $("filters-summary");
  if (filterSummary) {
    const selectedLabel = (id) => [...$(id).options].find((option) => option.value === $(id).value)?.text;
    filterSummary.textContent = [
      filters.card !== "all" ? selectedLabel("card-filter") : "",
      filters.returns !== "all" ? selectedLabel("return-filter") : "",
      filters.basis !== "net" ? selectedLabel("basis-filter") : "",
      syncFilter && filters.sync !== "all" ? selectedLabel("sync-filter") : "",
    ].filter(Boolean).join(" · ");
  }
  $("item-search").value = filters.search;
  $("unassigned-filter").checked = filters.unassigned;
  $("report-scope").value = reportScope;
  const selectedQueues = new Map(visibleItems.filter((item) => selection.has(item.id))
    .map((item) => [item.id, assignmentQueue(item)]));
  visibleItems = filterItems(filters, true);
  const queues = new Map(visibleItems.map((item) => [item.id, assignmentQueue(item)]));
  for (const id of selection) {
    if (queues.get(id) === "planned-return" || queues.get(id) !== selectedQueues.get(id)) selection.delete(id);
  }
  for (const control of document.querySelectorAll("[data-view]")) control.setAttribute("aria-pressed", String(control.dataset.view === filters.view));
  if (workspaceView === "assign") {
    renderGroups();
    renderSelection();
  } else {
    disconnectOrderObservers();
  }
  renderSummary();
  refreshItemInspector();
  refreshReport();
  restoreFocus(focus);
}

function render() {
  if (!batch().id) batchPage = "saved";
  const landing = batchPage === "saved";
  $("saved-batches").hidden = !landing;
  for (const id of ["batch-setup", "workspace"]) $(id).hidden = landing;
  $("batch-connection").hidden = landing || Boolean(hosted);
  if (landing) {
    closeItemInspector();
    reportGeneration += 1;
    disconnectOrderObservers();
    if (!hosted) renderHomeAmazon();
    renderSavedBatches();
    return;
  }
  useBatchPreferences();
  renderBatch();
  if (!hosted) renderConnection();
  renderWorkspace();
}

function openEditor(title, description, save) {
  $("dialog-title").textContent = title;
  $("dialog-description").textContent = description;
  $("dialog-error").hidden = true;
  $("dialog-save").classList.remove("delete-batch-confirm");
  $("dialog-save").textContent = "Save";
  $("dialog-save").hidden = !save;
  $("dialog-save").disabled = false;
  $("dialog-cancel").textContent = "Cancel";
  dialogBody.replaceChildren();
  submitEditor = save;
  if (!editor.open) {
    editorFocus = captureFocus();
    editor.showModal();
  }
}

function editPeople() {
  const lines = [];
  const groups = [];
  const list = element("div", null, "editor-list");
  const groupList = element("div", null, "editor-list");

  function updateGroupSummary(group) {
    const named = lines.filter(({input}) => input.value.trim());
    const count = named.filter(({key}) => group.members.has(key)).length;
    group.summary.textContent = (group.name.value.trim() || "New group") + " · " + count + (count === 1 ? " member" : " members");
    group.memberHint.hidden = named.length >= 2;
  }

  function updateMember(group, person) {
    const {label, input, name} = group.controls.get(person.key);
    name.textContent = person.input.value.trim();
    label.hidden = !name.textContent;
    input.disabled = label.hidden;
  }

  function addMemberControl(group, person) {
    const input = checkbox(group.members.has(person.key));
    const label = element("label", null, "checkline");
    const name = element("span");
    label.append(input, name);
    input.addEventListener("change", () => {
      if (input.checked) group.members.add(person.key);
      else group.members.delete(person.key);
      updateGroupSummary(group);
    });
    group.controls.set(person.key, {label, input, name});
    group.memberList.append(label);
    updateMember(group, person);
  }

  function addPerson(person = {}) {
    const line = element("div", null, "editor-entry");
    const input = inputOf(person.name || "");
    input.placeholder = "Person name";
    input.maxLength = 100;
    input.setAttribute("aria-label", "Person name");
    const entry = {id: person.id, key: person.id || crypto.randomUUID(), input};
    lines.push(entry);
    for (const group of groups) {
      addMemberControl(group, entry);
      updateGroupSummary(group);
    }
    input.addEventListener("input", () => {
      for (const group of groups) {
        updateMember(group, entry);
        updateGroupSummary(group);
      }
    });
    line.append(input, button("Remove", () => {
      lines.splice(lines.indexOf(entry), 1);
      line.remove();
      for (const group of groups) {
        group.members.delete(entry.key);
        group.controls.get(entry.key).label.remove();
        group.controls.delete(entry.key);
        updateGroupSummary(group);
      }
    }));
    list.append(line);
    return input;
  }

  const addGroupButton = button("Add group", () => addGroup().focus());
  function addGroup(saved = {}) {
    const card = element("details", null, "people-group");
    const summary = element("summary");
    const details = element("div", null, "editor-list people-group-fields");
    const name = inputOf(saved.name || "");
    name.maxLength = 100;
    const memberList = element("fieldset", null, "editor-list group-members");
    const memberHint = element("p", "Enter at least two people above to add group members.", "muted");
    const group = {id: saved.id, name, members: new Set(saved.member_ids), controls: new Map(), summary, memberList, memberHint};
    groups.push(group);
    memberList.append(element("legend", "Members"), memberHint);
    for (const person of lines) addMemberControl(group, person);
    updateGroupSummary(group);
    details.append(field("Group name", name), memberList, button("Remove group", () => {
      groups.splice(groups.indexOf(group), 1);
      card.remove();
      addGroupButton.focus();
    }));
    name.addEventListener("input", () => updateGroupSummary(group));
    card.append(summary, details);
    groupList.append(card);
    card.open = !saved.id;
    return name;
  }

  openEditor("People & groups", "Groups split items equally among their members. Edits apply to future assignments.", () => {
    const roster = lines.map(({id, key, input}) => ({...(id ? {id} : {client_id: key}), name: input.value.trim()})).filter(({name}) => name);
    const active = new Set(roster.map(({id, client_id}) => id || client_id));
    const groupNames = new Set();
    const grouped = groups.map(({id, name, members}) => {
      const label = name.value.trim();
      const member_ids = [...members].filter((key) => active.has(key));
      if (!label) throw new Error("Enter a name for each group.");
      if (groupNames.has(label.toLowerCase())) throw new Error("Give each group a unique name.");
      if (member_ids.length < 2) throw new Error(label + " needs at least two members.");
      groupNames.add(label.toLowerCase());
      return {...(id ? {id} : {}), name: label, member_ids};
    });
    return act("set_people", {people: roster, groups: grouped});
  });
  for (const person of people()) addPerson(person);
  if (!lines.length) addPerson();
  for (const group of assignmentGroups()) addGroup(group);
  const peopleSection = element("section", null, "roster-section");
  peopleSection.append(element("h3", "People"), list, button("Add person", () => addPerson().focus()));
  const groupsSection = element("section", null, "roster-section");
  groupsSection.append(element("h3", "Groups"), groupList, addGroupButton);
  dialogBody.append(peopleSection, groupsSection);
  lines[0]?.input.focus();
}

function editAssignment(item) {
  if (!people().length) return editPeople();
  const current = item.assignments || [];
  const gross = calc(item).gross_cents;
  const savedMode = current.some((entry) => "cents" in entry) ? "custom" : current.some((entry) => "quantity" in entry) ? "units" : current.length > 1 ? "equal" : "whole";
  const methods = [["whole", "One person"], ["equal", "Share equally"]];
  if (assignmentGroups().length) methods.push(["group", "Saved group"]);
  methods.push(["units", "Split quantities"], ["custom", "Enter dollar shares"]);
  const mode = selectOf(methods, savedMode);
  const details = element("div", null, "editor-list");
  const controls = new Map();
  const drafts = new Map(people().map(({id}) => [id, {quantity: "", cents: "", selected: false}]));
  for (const entry of current) {
    drafts.set(entry.person_id, {quantity: entry.quantity ?? "", cents: editMoney(entry.cents), selected: true});
  }
  const onePerson = selectOf([["", "Choose a person"], ...people().map(({id, name}) => [id, name])], current[0]?.person_id || "");
  const groupPicker = selectOf([["", "Choose a group"], ...assignmentGroups().map(({id, name}) => [id, name])], "");
  const hint = element("p", null, "muted");
  hint.setAttribute("aria-live", "polite");
  const shareLabels = new Map();

  function updateHint() {
    if (mode.value === "equal") {
      const checked = [...controls].filter(([, input]) => input.checked);
      const count = checked.length;
      const each = count && Number.isInteger(gross) ? Math.floor(gross / count) : null;
      for (const label of shareLabels.values()) label.textContent = "";
      checked.forEach(([id], index) => {
        if (each !== null) shareLabels.get(id).textContent = money(each + (index < gross % count ? 1 : 0));
      });
      hint.textContent = count ? count + " selected for an equal split." : "Select the people sharing this item.";
    } else if (mode.value === "units") {
      const entered = [...controls.values()].reduce((sum, input) => sum + (Number(input.value) || 0), 0);
      const remaining = item.quantity - entered;
      hint.textContent = remaining >= 0 ? remaining + " of " + item.quantity + " units unassigned." :
        "Reduce the assigned quantity by " + -remaining + " units.";
    } else if (mode.value === "custom" && Number.isInteger(gross)) {
      try {
        const remaining = gross - [...controls.values()].reduce((sum, input) => sum + (parseMoney(input, "Share") || 0), 0);
        hint.textContent = remaining >= 0 ? money(remaining) + " remaining to assign." :
          "Reduce the shares by " + money(-remaining) + ".";
      } catch { hint.textContent = "Shares must add up to " + money(gross) + "."; }
    } else if (mode.value === "custom") {
      hint.textContent = "Review the item cost before entering dollar shares.";
    } else if (mode.value === "group") {
      const group = assignmentGroups().find(({id}) => id === groupPicker.value);
      hint.textContent = group ? "Split equally among " + group.member_ids.map(personName).join(", ") + "." : "Choose the group sharing this item.";
    }
  }

  function readDraft(nextMode) {
    for (const [id, input] of controls) {
      const draft = drafts.get(id);
      if (nextMode === "equal") draft.selected = input.checked;
      if (nextMode === "units") draft.quantity = input.value;
      if (nextMode === "custom") draft.cents = input.value;
    }
  }

  function showMode() {
    details.replaceChildren();
    controls.clear();
    shareLabels.clear();
    if (mode.value === "whole") {
      details.append(field("Person", onePerson));
      hint.textContent = "Assign the entire line.";
      return;
    }
    if (mode.value === "group") {
      details.append(field("Group", groupPicker));
      updateHint();
      return;
    }
    if (mode.value === "equal") {
      details.append(button("Select everyone", () => {
        for (const input of controls.values()) input.checked = true;
        updateHint();
      }));
    }
    for (const person of people()) {
      const draft = drafts.get(person.id);
      let input;
      if (mode.value === "equal") {
        input = checkbox(draft.selected);
        const label = field(person.name, input, "checkline");
        const amount = element("span", null, "split-preview");
        shareLabels.set(person.id, amount);
        label.append(amount);
        details.append(label);
      } else {
        const units = mode.value === "units";
        input = inputOf(units ? draft.quantity : draft.cents, units ? "number" : "text");
        input.min = "0";
        if (units) {
          input.max = String(item.quantity);
          input.step = "1";
        } else {
          input.inputMode = "decimal";
          input.placeholder = "0.00";
        }
        input.setAttribute("aria-label", (units ? "Quantity for " : "Dollars for ") + person.name);
        input.className = "share-value";
        const row = element("label", null, "editor-entry");
        row.append(element("span", person.name), input);
        details.append(row);
      }
      controls.set(person.id, input);
      input.addEventListener(mode.value === "equal" ? "change" : "input", updateHint);
    }
    updateHint();
  }

  openEditor("Assign item", item.title + " · Qty " + item.quantity + " · " + money(gross), () => {
    if (mode.value === "group") {
      if (!groupPicker.value) throw new Error("Choose a group.");
      return act("assign", {item_id: item.id, group_id: groupPicker.value});
    }
    let assignments;
    if (mode.value === "whole") {
      if (!onePerson.value) throw new Error("Choose a person.");
      assignments = [{person_id: onePerson.value}];
    } else if (mode.value === "equal") {
      assignments = [...controls].filter(([, input]) => input.checked).map(([person_id]) => ({person_id}));
      if (!assignments.length) throw new Error("Select at least one person.");
    } else if (mode.value === "units") {
      assignments = [...controls].map(([person_id, input]) => ({person_id, quantity: Number(input.value)})).filter(({quantity}) => quantity);
      if (assignments.some(({quantity}) => !Number.isInteger(quantity) || quantity < 1) ||
          assignments.reduce((sum, {quantity}) => sum + quantity, 0) > item.quantity) throw new Error("Enter whole quantities within the number of units purchased.");
      if (!assignments.length) throw new Error("Enter at least one assigned unit.");
    } else {
      if (!Number.isInteger(gross)) throw new Error("Review the item cost before entering dollar shares.");
      assignments = [...controls].map(([person_id, input]) => ({person_id, cents: parseMoney(input, "Share")})).filter(({cents}) => cents != null);
      if (!assignments.length || assignments.some(({cents}) => cents < 0) ||
          assignments.reduce((sum, {cents}) => sum + cents, 0) !== gross) throw new Error("Shares must add up to " + money(gross) + ".");
    }
    return act("assign", {item_id: item.id, assignments});
  });
  let previousMode = mode.value;
  mode.addEventListener("change", () => {
    readDraft(previousMode);
    previousMode = mode.value;
    showMode();
  });
  groupPicker.addEventListener("change", updateHint);
  dialogBody.append(field("Split method", mode), details, hint);
  if (current.length) dialogBody.append(button("Clear assignment", async () => {
    try {
      await act("assign", {item_id: item.id, assignments: []});
      editor.close();
    } catch (error) { editorError(error); }
  }));
  showMode();
  mode.focus();
}

function editBulk() {
  const selected = visibleItems.filter((item) => selection.has(item.id) && !isPlannedReturn(item));
  const target = assignmentPicker("Choose a person or group");
  const replace = checkbox();
  const count = element("p");
  const targeted = () => selected.filter((item) => !item.canceled && (replace.checked || !item.assignments?.length));
  const refresh = () => {
    const affectedCount = targeted().length;
    const kept = replace.checked ? 0 : selected.filter((item) => !item.canceled && item.assignments?.length).length;
    const canceled = selected.filter((item) => item.canceled).length;
    count.textContent = affectedCount + " of " + selected.length + " selected rows will change." +
      (kept ? " " + kept + " existing " + (kept === 1 ? "assignment stays." : "assignments stay.") : "") +
      (canceled ? " " + canceled + " canceled " + (canceled === 1 ? "item is skipped." : "items are skipped.") : "");
    $("dialog-save").disabled = !affectedCount;
  };
  openEditor("Assign selected items", "A group splits each selected item equally among its members.", async () => {
    const assignment = assignmentTarget(target.value);
    if (!targeted().length) throw new Error("There are no selected rows to assign.");
    await act("bulk_assign", {item_ids: selected.map(({id}) => id), ...assignment, replace: replace.checked});
    selection.clear();
    renderSelection();
  });
  dialogBody.append(field("Person or group", target), field("Replace existing assignments", replace, "checkline"), count);
  replace.addEventListener("change", refresh);
  refresh();
  target.focus();
}

function editItem(item) {
  const category = hosted || batch().source === "amazon" ? inputOf(item.category || "") : null;
  if (category) category.placeholder = "Uncategorized";
  const purchasedUnits = hosted && item.placeholder ? inputOf("", "number") : null;
  if (purchasedUnits) {
    purchasedUnits.min = "1";
    purchasedUnits.max = "99999999";
    purchasedUnits.step = "1";
    purchasedUnits.placeholder = "Unknown";
  }
  const lineTotal = inputOf(editMoney(item.manual_cents));
  lineTotal.inputMode = "decimal";
  lineTotal.placeholder = "Use available source";
  const canceled = checkbox(!!item.canceled);
  const existing = item.returns || [];
  const returnControls = [];
  const list = element("div", null, "editor-list");
  const addReturn = (record = {}) => {
    const section = element("section", null, "editor-card");
    const id = record.id || crypto.randomUUID();
    const status = selectOf([["initiated", "Initiated"], ["received", "Received"], ["expected", "Expected"],
      ["issued", "Issued"], ["canceled", "Canceled"]], record.status === "cancelled" ? "canceled" : record.status || "initiated");
    if (!status.value) status.value = "initiated";
    const quantity = inputOf(record.quantity ?? "", "number");
    quantity.min = "1";
    if (!purchasedUnits) quantity.max = String(item.quantity);
    quantity.step = "1";
    const expected = inputOf(editMoney(record.expected_cents));
    const issued = inputOf(editMoney(record.issued_cents));
    expected.inputMode = issued.inputMode = "decimal";
    const control = {id, status, quantity, expected, issued, shares: new Map(), record};
    returnControls.push(control);
    const foot = element("div", null, "field-row");
    foot.append(field("Expected credit", expected), field("Issued credit", issued));
    const first = element("div", null, "field-row");
    first.append(field("Status", status), field("Returned units", quantity));
    section.append(first, foot);
    if (people().length) {
      const override = element("details");
      override.open = Boolean(Object.keys(record.shares || {}).length);
      override.append(element("summary", "Set specific refund shares"));
      for (const person of people()) {
        const share = inputOf(editMoney(record.shares?.[person.id]));
        share.inputMode = "decimal";
        control.shares.set(person.id, share);
        override.append(field(person.name, share));
      }
      section.append(override);
    }
    section.append(button("Remove return entry", () => {
      returnControls.splice(returnControls.indexOf(control), 1);
      section.remove();
    }));
    list.append(section);
  };

  openEditor("Review item", item.title + " · " + item.order_id, () => {
    const manual_cents = parseMoney(lineTotal, "Line total");
    if (manual_cents < 0) throw new Error("Line total must be zero or greater.");
    const confirmedQuantity = purchasedUnits?.value ? Number(purchasedUnits.value) : null;
    if (confirmedQuantity !== null && (!Number.isInteger(confirmedQuantity) || confirmedQuantity < 1 || confirmedQuantity > 99999999)) {
      throw new Error("Enter a positive whole quantity.");
    }
    const returns = returnControls.map((control) => {
      const {id, status, quantity, expected, issued, shares, record} = control;
      const units = quantity.value === "" ? null : Number(quantity.value);
      if (units != null && (!Number.isInteger(units) || units < 1 || units > (confirmedQuantity ?? item.quantity))) throw new Error("Returned units must fit the purchased quantity.");
      const expected_cents = parseMoney(expected, "Expected credit");
      const issued_cents = parseMoney(issued, "Issued credit");
      if (expected_cents < 0 || issued_cents < 0) throw new Error("Credits must be zero or greater.");
      const parts = Object.fromEntries([...shares].map(([person, input]) => [person, parseMoney(input, "Refund share")]).filter(([, amount]) => amount !== null));
      if (Object.values(parts).some((amount) => amount < 0)) throw new Error("Refund shares must be zero or greater.");
      const referenceAmount = status.value === "issued" ? issued_cents : expected_cents;
      if (Object.keys(parts).length && referenceAmount !== null && Object.values(parts).reduce((a, b) => a + b, 0) !== referenceAmount) throw new Error("Refund shares must add up to the entered credit.");
      return {...record, id, status: status.value, quantity: units, expected_cents, issued_cents, shares: parts};
    });
    const details = {item_id: item.id, manual_cents, returns, canceled: canceled.checked};
    if (category) details.category = category.value;
    if (confirmedQuantity !== null) details.quantity = confirmedQuantity;
    return act("item_review", details);
  });
  const result = calc(item);
  const evidence = [
    "CSV price " + money(item.source_cents),
    Number.isInteger(result.evidence_cents) ? "Amazon line evidence " + money(result.evidence_cents) : null,
    Number.isInteger(result.gross_cents) ? "Adjusted cost " + money(result.gross_cents) : null,
  ].filter(Boolean).join(" · ");
  dialogBody.append(element("p", evidence, "muted"));
  if (category) dialogBody.append(field("Category", category));
  if (purchasedUnits) dialogBody.append(field("Confirmed purchased quantity", purchasedUnits));
  dialogBody.append(field("Confirmed line cost before order adjustments", lineTotal), field("Canceled purchase", canceled, "checkline"));
  if (item.return_hint) dialogBody.append(element("p", "CSV return status: " + item.return_hint, "muted"));
  const source = safeAmazonLink(item.order_url);
  if (source) dialogBody.append(source);
  for (const record of existing) addReturn(record);
  const add = button("Add return", () => addReturn({
    id: (!returnControls.length && (item.return_hint || result.credit_status === "issued")) ? "source" : undefined,
    quantity: !purchasedUnits && item.quantity === 1 ? 1 : "",
  }));
  dialogBody.append(element("h3", "Returns"), list, add);
  lineTotal.focus();
}

function editOrder(orderId) {
  const order = orders()[orderId] || {};
  const manual = order.manual || {};
  const evidence = order.evidence || {};
  const items = sourceItems().filter((item) => item.order_id === orderId);
  const total = inputOf(editMoney(manual.total_cents));
  const adjustments = inputOf(editMoney(manual.adjustments_cents));
  const refundTotal = inputOf(editMoney(manual.refund_total_cents));
  total.inputMode = adjustments.inputMode = refundTotal.inputMode = "decimal";
  total.placeholder = editMoney(evidence.total_cents) || "Use available source";
  adjustments.placeholder = editMoney(evidence.adjustments_cents) || "Use available source";
  refundTotal.placeholder = editMoney(evidence.refund_total_cents) || "Use available source";
  const orderItems = element("ul", null, "sub-list");
  const cardRows = element("div", null, "editor-list");
  const paymentEntries = [];
  const addCard = ({label = "", charge_cents = null} = {}) => {
    const name = inputOf(label);
    name.placeholder = "e.g. Visa ending in 1234";
    const charge = inputOf(editMoney(charge_cents));
    charge.inputMode = "decimal";
    charge.placeholder = "Optional amount";
    const entry = {name, charge};
    paymentEntries.push(entry);
    const line = element("div", null, "field-row");
    line.append(field("Card label", name), field("Card charge", charge), button("Remove", () => {
      paymentEntries.splice(paymentEntries.indexOf(entry), 1);
      line.remove();
    }));
    cardRows.append(line);
  };
  for (const card of manual.cards || []) addCard(card);
  const useCards = checkbox(Array.isArray(manual.cards));
  const manualCards = element("div", null, "editor-card");
  manualCards.hidden = !useCards.checked;
  useCards.addEventListener("change", () => {
    manualCards.hidden = !useCards.checked;
    if (useCards.checked && !paymentEntries.length) addCard();
  });
  manualCards.append(cardRows, button("Add card", () => addCard()));

  const adjustFields = new Map();
  const adjustAll = checkbox(!!Object.keys(manual.adjustment_allocations || {}).length);
  const perItem = element("div", null, "editor-card");
  perItem.hidden = !adjustAll.checked;
  adjustAll.addEventListener("change", () => { perItem.hidden = !adjustAll.checked; });
  for (const item of items) {
    if (!item.canceled) {
      const input = inputOf(editMoney(manual.adjustment_allocations?.[item.id] ?? calc(item).adjustment_cents));
      input.inputMode = "decimal";
      adjustFields.set(item.id, input);
      perItem.append(field(item.title, input));
    }
    const row = element("li");
    row.append(element("span", item.title + " · Qty " + item.quantity), button("Review item", () => editItem(item)));
    orderItems.append(row);
  }
  openEditor("Review order", orderId, () => {
    const total_cents = parseMoney(total, "Purchase total");
    if (total_cents < 0) throw new Error("The purchase total must be zero or greater.");
    const adjustments_cents = parseMoney(adjustments, "Net order adjustments");
    const refund_total_cents = parseMoney(refundTotal, "Verified order refund total");
    if (refund_total_cents < 0) throw new Error("The refund total must be zero or greater.");
    const updated = {};
    for (const [key, amount] of Object.entries({total_cents, adjustments_cents, refund_total_cents})) {
      if (amount !== null) updated[key] = amount;
    }
    if (useCards.checked) {
      updated.cards = paymentEntries.map(({name, charge}) => ({label: name.value.trim(), charge_cents: parseMoney(charge, "Card charge")}))
        .filter(({label, charge_cents}) => label || charge_cents !== null);
      if (updated.cards.some(({label, charge_cents}) => !label || charge_cents < 0 || /\b\d{5,}\b/.test(label))) throw new Error("Enter a masked card label and a nonnegative charge if known.");
    }
    if (adjustAll.checked) updated.adjustment_allocations = Object.fromEntries([...adjustFields].map(([id, input]) => [id, parseMoney(input, "Item adjustment")]).filter(([, amount]) => amount !== null));
    if (adjustAll.checked && adjustments_cents !== null && Object.values(updated.adjustment_allocations).reduce((a, b) => a + b, 0) !== adjustments_cents) {
      throw new Error("Item adjustments must add up to the net order adjustments.");
    }
    return act("order_review", {order_id: orderId, manual: updated});
  });
  const source = safeAmazonLink(items[0]?.order_url);
  if (source) dialogBody.append(source);
  const sourceStatus = finance().orders?.[orderId]?.source_status;
  const sourceError = finance().orders?.[orderId]?.source_error || evidence.error;
  if (sourceStatus || sourceError) {
    dialogBody.append(element("p", [sourceStatus && "Amazon " + sourceStatus, sourceError].filter(Boolean).join(" · "), "muted"));
  }
  const knownCards = cards(orderId);
  if (knownCards.length) dialogBody.append(element("p", knownCards.map(({label, charge_cents}) => label + (Number.isInteger(charge_cents) ? " · " + money(charge_cents) : "")).join(" / "), "muted"));
  dialogBody.append(field("Verified purchase total before refunds", total), field("Verified order refund total", refundTotal),
    field("Net order adjustments (tax + shipping − discounts)", adjustments),
    field("Set manual adjustments by item", adjustAll, "checkline"), perItem, field("Set manual card details", useCards, "checkline"), manualCards,
    element("h3", "All items in this order"), orderItems);
  total.focus();
}

function editorError(error) {
  const message = $("dialog-error");
  message.textContent = error.message;
  message.hidden = false;
  message.tabIndex = -1;
  message.focus();
}

function describePeriod(start, end) {
  return start && end ? start + " to " + end : "Dates unavailable";
}

function countLabel(count, one, many = one + "s") {
  return count + " " + (count === 1 ? one : many);
}

async function openSavedBatch(id) {
  try {
    await act("open_batch", {batch_id: id}, {openWorkspace: true});
    if (editor.open) editor.close();
    showNotice("Batch opened.");
  } catch (error) {
    (editor.open ? editorError : (problem) => showNotice(problem.message, true))(error);
  }
}

function savedBatchName(entry) {
  return entry.name || entry.filename || "Order batch";
}

function savedBatchStatus(entry) {
  return String(entry.status || "").toLowerCase() === "finalized" ? "Finalized" : "Draft";
}

function renderSavedBatches() {
  const entries = savedBatches();
  const key = JSON.stringify(entries.map((entry) => [entry.id, savedBatchName(entry), entry.start_date,
    entry.end_date, entry.source, entry.filename, entry.status, entry.item_count, entry.order_count, entry.unassigned_count]));
  if (key === savedListKey) return;
  savedListKey = key;
  const focus = captureFocus();
  const list = $("saved-batch-list");
  const openMenus = new Set([...list.querySelectorAll("details[open]")].map((menu) => menu.dataset.batchActions));
  $("saved-batches-empty").hidden = entries.length > 0;
  $("saved-batches-empty").textContent = hosted ? "Create a batch from an order CSV or Amazon export." :
    "Create your first batch from a CSV or from Amazon order history.";
  const rows = entries.map((entry) => {
    const name = savedBatchName(entry);
    const row = element("li", null, "saved-batch-row");
    const stamp = savedBatchStatus(entry);
    const details = [stamp];
    if (Number.isInteger(entry.item_count)) details.push(countLabel(entry.item_count, "item"));
    if (stamp === "Draft" && Number.isInteger(entry.unassigned_count) && entry.unassigned_count > 0) {
      details.push(entry.unassigned_count + " left to assign");
    }
    const open = button(null, () => openSavedBatch(entry.id), "saved-batch-open");
    open.dataset.focusKey = "open-saved:" + entry.id;
    open.append(element("strong", name), element("span", describePeriod(entry.start_date, entry.end_date), "batch-date-range"),
      element("small", details.join(" · "), "muted"));
    const menu = element("details", null, "batch-menu");
    menu.dataset.batchActions = entry.id;
    menu.open = openMenus.has(entry.id);
    const summary = element("summary", "Actions");
    summary.setAttribute("aria-label", "Actions for " + name);
    summary.dataset.focusKey = "actions-saved:" + entry.id;
    const actions = element("div", null, "batch-menu-options");
    const rename = button("Rename", () => renameSavedBatch(entry));
    rename.setAttribute("aria-label", "Rename " + name);
    rename.dataset.focusKey = "rename-saved:" + entry.id;
    const remove = button("Delete", () => confirmDeleteBatch(entry));
    remove.setAttribute("aria-label", "Delete " + name);
    remove.dataset.focusKey = "delete-saved:" + entry.id;
    actions.append(rename, remove);
    menu.append(summary, actions);
    row.append(open, menu);
    return row;
  });
  list.replaceChildren(...rows);
  restoreFocus(focus);
}

function showSavedBatches() {
  batchPage = "saved";
  render();
  $("saved-batches-heading").focus();
}

function renameSavedBatch(entry) {
  const name = inputOf(entry.name || "");
  name.maxLength = 120;
  name.placeholder = describePeriod(entry.start_date, entry.end_date);
  openEditor("Rename batch", "Leave the name blank to use the selected dates.", async () => {
    await act("rename_batch", {batch_id: entry.id, name: name.value.trim()});
    showNotice("Batch name saved.");
  });
  dialogBody.append(field("Batch name (optional)", name));
  if (entry.source !== "amazon" && entry.filename) {
    const filename = inputOf(entry.filename);
    filename.readOnly = true;
    dialogBody.append(field("File name", filename));
  }
  name.focus();
  name.select();
}

function batchAssignmentCount() {
  return sourceItems().filter((item) => item.assignments?.length).length;
}

function confirmClearAssignments() {
  const count = batchAssignmentCount();
  if (!count || isFinalized()) return;
  const id = batch().id;
  const name = savedBatchName(batch());
  openEditor("Clear all assignments?", name, async () => {
    await act("clear_assignments", {batch_id: id, confirmed: true, assignment_count: count});
    const heading = $("batch-heading");
    editorFocus = {active: heading, id: heading.id};
    showNotice("Assignments cleared.", false, true);
  });
  dialogBody.append(element("p", "This clears assignments from " + countLabel(count, "item") +
    " across all dates in the batch. You can undo this reset from the workspace."));
  $("dialog-save").textContent = "Clear assignments";
  $("dialog-save").classList.add("delete-batch-confirm");
  $("dialog-cancel").focus();
}

function confirmDeleteBatch(entry) {
  const name = savedBatchName(entry);
  openEditor("Delete batch?", name + " · " + describePeriod(entry.start_date, entry.end_date) + " · " + savedBatchStatus(entry), async () => {
    await act("delete_batch", {batch_id: entry.id, confirmed: true});
    try {
      localStorage.removeItem("amazon-splitter:" + entry.id);
    } catch {
      // Batch removal is already saved locally.
    }
    const heading = $("saved-batches-heading");
    if (editor.open) editorFocus = {active: heading, id: heading.id};
    else heading.focus();
    showNotice("Batch deleted.");
  });
  $("dialog-save").textContent = "Delete batch";
  $("dialog-save").classList.add("delete-batch-confirm");
  dialogBody.append(element("p", hosted
    ? "This removes the batch and its assignments from your workspace on every device. Backups expire after 14 days."
    : "This permanently removes the local batch, including its assignments, downloaded order details, and return records."));
  $("dialog-cancel").focus();
}

function showNewBatch() {
  if (hosted) {
    $("csv-file").click();
    return;
  }
  openEditor("New batch", "Choose where to get your orders.", null);
  const options = element("div", null, "batch-options");
  options.append(
    button("Upload CSV", () => $("csv-file").click(), "button-primary"),
    button("Import from Amazon", showAmazonImport),
  );
  dialogBody.append(options);
  options.querySelector("button").focus();
}

function newBatchFields() {
  const node = element("div", null, "editor-list");
  const name = inputOf();
  name.maxLength = 120;
  name.placeholder = "Use the selected dates";
  node.append(field("Batch name (optional)", name));
  const options = savedBatches();
  const reuse = checkbox(false);
  const prior = selectOf(options.map((entry) => [entry.id, (entry.name || entry.filename || "Batch") + " · " +
    describePeriod(entry.start_date, entry.end_date)]), batch().id || options[0]?.id);
  if (options.length) {
    const source = field("Roster source", prior);
    source.hidden = true;
    reuse.addEventListener("change", () => { source.hidden = !reuse.checked; });
    node.append(field("Reuse people and groups from a saved batch", reuse, "checkline"), source);
  }
  return {
    node,
    values: () => ({
      ...(name.value.trim() ? {batch_name: name.value.trim()} : {}),
      ...(reuse.checked && prior.value ? {reuse_people_from: prior.value} : {}),
    }),
  };
}

function appendMatches(container, preview) {
  const match = preview?.match;
  const matchId = typeof match === "string" ? match : match?.id;
  if (matchId) {
    const row = element("div", null, "batch-candidate");
    row.append(element("span", "A saved batch matches this source and date range."), button("Open existing batch", () => openSavedBatch(matchId)));
    container.append(row);
  }
  const overlaps = preview?.overlaps || [];
  if (!overlaps.length) return;
  const review = element("details", null, "import-overlaps");
  review.append(element("summary", countLabel(overlaps.length, "order") + " also in saved batches"));
  for (const {order_id, batches} of overlaps) {
    const row = element("div", null, "batch-candidate");
    row.append(element("span", "Order " + order_id));
    for (const entry of batches || []) {
      row.append(button("Open " + (entry.name || describePeriod(entry.start_date, entry.end_date)), () => openSavedBatch(entry.id), "link-button"));
    }
    review.append(row);
  }
  container.append(review);
}

function previewCsv(upload, initial) {
  let preview = initial;
  let requestNumber = 0;
  const details = element("div", null, "import-preview");
  const choices = newBatchFields();
  const dates = element("div", null, "discovery-dates");
  const start = inputOf(initial.start_date || "", "date");
  const end = inputOf(initial.end_date || "", "date");
  for (const input of [start, end]) {
    input.min = initial.available_start || initial.start_date || "";
    input.max = initial.available_end || initial.end_date || "";
  }
  dates.append(field("From", start), field("Through", end));
  const range = () => ({start_date: start.value, end_date: end.value});
  const showPreview = () => {
    details.replaceChildren(element("p", countLabel(preview.item_count, "item") + " across " + countLabel(preview.order_count, "order") + "."));
    if (preview.errors?.length) {
      const skipped = element("details", null, "import-errors");
      skipped.append(element("summary", countLabel(preview.errors.length, "row") + " skipped"));
      const list = element("ul");
      for (const error of preview.errors) {
        list.append(element("li", (error.line ? "Row " + error.line + " · " : "") + (error.message || error)));
      }
      skipped.append(list);
      details.append(skipped);
    }
    appendMatches(details, preview);
    $("dialog-save").disabled = !preview.order_count;
  };
  openEditor(hosted ? "New order batch" : "New CSV batch", initial.filename || upload.name, async () => {
    if (start.value !== preview.start_date || end.value !== preview.end_date) throw new Error("Review the selected dates before creating this batch.");
    const browserScope = hosted ? {hosted_order_ids: preview.order_ids} : {};
    await apply("/api/import", {...upload, ...range(), ...choices.values(), ...browserScope, new_batch: true}, {openWorkspace: true});
    showNotice("New batch created.");
  });
  $("dialog-save").textContent = "Create batch";
  const changeDates = async () => {
    const generation = ++requestNumber;
    $("dialog-save").disabled = true;
    if (!start.value || !end.value || start.value > end.value) {
      details.textContent = "Choose a valid start and end date.";
      return;
    }
    details.textContent = "Checking selected dates…";
    try {
      const result = await request("/api/import/preview", {...upload, ...range()});
      if (generation !== requestNumber || !details.isConnected) return;
      preview = result;
      showPreview();
    } catch (error) {
      if (generation === requestNumber && details.isConnected) details.textContent = error.message;
    }
  };
  start.addEventListener("change", changeDates);
  end.addEventListener("change", changeDates);
  dialogBody.append(dates, details, choices.node);
  showPreview();
  start.focus();
}

async function previewTrim() {
  try {
    const current = batch();
    const preview = await request("/api/batch/trim-preview");
    if (batchPage !== "workspace" || current.id !== batch().id) return;
    if (preview.batch_id !== current.id || preview.start_date !== current.start_date || preview.end_date !== current.end_date) {
      throw new Error("The selected dates changed. Review the batch before trimming.");
    }
    openEditor("Trim to selected dates", describePeriod(current.start_date, current.end_date), async () => {
      await act("trim_batch", {confirmed: true, batch_id: current.id, start_date: current.start_date, end_date: current.end_date});
      showNotice("Items outside the selected dates were removed.");
    });
    $("dialog-save").textContent = "Trim this batch";
    $("dialog-save").disabled = !preview.item_count;
    dialogBody.append(element("p", countLabel(preview.item_count, "item") + " across " + countLabel(preview.order_count, "order") +
      " will be removed, including " + countLabel(preview.assignment_count, "item with an assignment", "items with assignments") + "."));
    if (preview.excluded_start && preview.excluded_end) {
      dialogBody.append(element("p", "Affected purchases span " + describePeriod(preview.excluded_start, preview.excluded_end) + ".", "muted"));
    }
    dialogBody.append(element("p", "The source file and other saved batches stay intact.", "muted"));
    $("dialog-cancel").focus();
  } catch (error) {
    showNotice(error.message, true);
  }
}

function localDateString(day) {
  return [day.getFullYear(), day.getMonth() + 1, day.getDate()].map((value) => String(value).padStart(2, "0")).join("-");
}

function recentDates(days, today = new Date()) {
  const start = new Date(today.getFullYear(), today.getMonth(), today.getDate() - (days - 1), 12);
  return {start_date: localDateString(start), end_date: localDateString(today)};
}

function renderDiscovery(view) {
  if (view !== discoveryView || !editor.open) return;
  const state = view.state;
  const matching = state.start_date === view.start.value && state.end_date === view.end.value;
  const validRange = view.start.value && view.end.value && view.start.value <= view.end.value;
  const connected = state.connected ?? data.amazon?.connected;
  const available = state.available ?? data.amazon?.available;
  const locallyBusy = Boolean(view.running || view.creating);
  const busy = state.busy || locallyBusy;
  const retryAt = state.retry_at ? new Date(state.retry_at) : null;
  const waiting = retryAt && retryAt.getTime() > Date.now();
  const complete = matching && Boolean(state.complete);
  const runningSignIn = data.amazon?.phase === "signing_in";
  const count = state.order_count ?? state.orders?.length ?? 0;
  const ready = complete && count > 0;
  view.signIn.hidden = Boolean(connected) || available === false;
  view.signIn.disabled = busy || waiting || runningSignIn;
  view.startButton.disabled = !connected || busy || waiting || !validRange || (complete && !state.connection_changed);
  view.startButton.hidden = ready && !state.connection_changed;
  view.startButton.textContent = matching && state.start_date && !complete && !state.connection_changed ? "Resume lookup" : "Find orders";
  view.preset.disabled = view.start.disabled = view.end.disabled = busy;
  view.customDates.hidden = view.preset.value !== "custom";
  view.discard.hidden = !state.start_date;
  view.discard.disabled = locallyBusy;
  view.range.textContent = validRange ? describePeriod(view.start.value, view.end.value) : "Choose a valid start and end date.";
  let message = matching || !connected || busy ? state.message : "";
  if (state.connection_changed) message = complete ?
    "This completed preview came from the previous Amazon sign-in. You can save it or find orders again with the current sign-in." :
    "Amazon sign-in changed. Find orders again to use the current connection.";
  const coverage = matching && state.start_date ? complete ? "Complete" : "Incomplete" : "";
  const heading = coverage ? coverage + " · " + countLabel(count, "order") + " found" +
    (Number.isInteger(state.item_count) ? " · " + countLabel(state.item_count, "known item") : "") + "." : "";
  const retry = waiting ? "Retry after " + retryAt.toLocaleTimeString([], {hour: "numeric", minute: "2-digit"}) + "." : "";
  const text = [heading, message, retry].filter(Boolean).join(" ") || (connected ? "Choose dates to find orders." : "Sign in to Amazon to continue.");
  if (view.status.textContent !== text) view.status.textContent = text;
  view.create.hidden = !ready;
  view.create.disabled = !ready || locallyBusy;
  view.create.textContent = view.creating ? "Creating batch…" : "Create batch";
  view.choices.node.hidden = !ready;
  const resultKey = JSON.stringify([matching, state.complete, state.orders, state.preview]);
  if (view.resultKey === resultKey) return;
  view.resultKey = resultKey;
  view.results.replaceChildren();
  if (!matching) return;
  if (state.orders?.length) {
    const disclosure = element("details", null, "discovery-results");
    disclosure.append(element("summary", "Preview found orders"));
    const list = element("ul");
    for (const entry of state.orders) {
      list.append(element("li", [entry.date, entry.title || "Order " + entry.order_id,
        Number.isInteger(entry.item_count) ? countLabel(entry.item_count, "item") : null].filter(Boolean).join(" · ")));
    }
    disclosure.append(list);
    view.results.append(disclosure);
  }
  appendMatches(view.results, state.preview);
}

async function pollDiscovery(view = discoveryView) {
  if (!view || discoveryPolling || view.running || !editor.open) return;
  discoveryPolling = true;
  const revision = view.revision || 0;
  try {
    const state = await request("/api/discovery");
    if (view !== discoveryView || view.running || revision !== (view.revision || 0)) return;
    if (view.initialize && state.start_date && state.end_date && !view.changed) {
      view.preset.value = "custom";
      view.start.value = state.start_date;
      view.end.value = state.end_date;
    }
    view.initialize = false;
    view.state = state;
    renderDiscovery(view);
  } catch (error) {
    if (view === discoveryView) view.status.textContent = error.message;
  } finally {
    discoveryPolling = false;
  }
}

async function discoveryAction(view, endpoint, payload) {
  if (view.running) return;
  view.revision = (view.revision || 0) + 1;
  view.running = true;
  renderDiscovery(view);
  try {
    const state = await request(endpoint, payload);
    if (view === discoveryView) view.state = state || {};
  } catch (error) {
    if (view === discoveryView) editorError(error);
  } finally {
    view.running = false;
    renderDiscovery(view);
  }
}

function showAmazonImport() {
  const choices = newBatchFields();
  const preset = selectOf([["7", "Last 7 days"], ["30", "Last 30 days"], ["90", "Last 90 days"], ["custom", "Custom range"]], "7");
  const dates = recentDates(7);
  const start = inputOf(dates.start_date, "date");
  const end = inputOf(dates.end_date, "date");
  const view = {
    state: {}, initialize: true, changed: false, running: false,
    choices, preset, start, end,
    customDates: element("div", null, "discovery-dates"),
    range: element("p", "", "muted"),
    status: element("p", "", "discovery-status"),
    results: element("div", null, "import-preview"),
  };
  view.status.setAttribute("role", "status");
  view.signIn = button("Sign in to Amazon", async () => {
    view.signIn.disabled = true;
    try {
      await act("amazon_login");
    } catch (error) {
      editorError(error);
    }
    pollDiscovery(view);
  });
  view.startButton = button("Find orders", () => {
    view.changed = true;
    discoveryAction(view, "/api/discovery/start", {start_date: start.value, end_date: end.value});
  }, "button-primary");
  view.discard = button("Discard preview", () => discoveryAction(view, "/api/discovery/cancel", {}));
  view.create = element("button", "Create batch", "button-primary");
  view.create.type = "submit";
  discoveryView = view;
  openEditor("Import from Amazon", "Choose the purchase dates for this batch.", async () => {
    if (!view.state.complete || view.state.start_date !== start.value || view.state.end_date !== end.value) {
      throw new Error("Finish finding orders for the chosen dates before creating a batch.");
    }
    view.creating = true;
    renderDiscovery(view);
    try {
      await apply("/api/discovery/commit", {
        start_date: start.value, end_date: end.value, discovery_id: view.state.discovery_id, ...choices.values(),
      }, {openWorkspace: true});
      showNotice("Amazon batch created.");
    } finally {
      view.creating = false;
      renderDiscovery(view);
    }
  });
  $("dialog-save").hidden = true;
  $("dialog-cancel").textContent = "Close";
  view.customDates.append(field("From", start), field("Through", end));
  const refreshDates = () => {
    if (preset.value !== "custom") {
      const period = recentDates(Number(preset.value));
      start.value = period.start_date;
      end.value = period.end_date;
    }
    renderDiscovery(view);
  };
  preset.addEventListener("change", () => { view.changed = true; refreshDates(); });
  for (const input of [start, end]) input.addEventListener("change", () => { view.changed = true; refreshDates(); });
  const actions = element("div", null, "batch-options");
  actions.append(view.signIn, view.startButton, view.create, view.discard);
  dialogBody.append(field("Purchase date range", preset), view.customDates, view.range, view.status, choices.node, actions, view.results);
  renderDiscovery(view);
  pollDiscovery(view);
  preset.focus();
}

async function orderFilePayload(file) {
  if (hosted && file.size > 32 * 1024 * 1024) throw new Error("Choose an order or refund file no larger than 32 MB.");
  if (!hosted || !file.name.toLowerCase().endsWith(".zip")) return {name: file.name, csv: await file.text()};
  const contents = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener("load", () => resolve(reader.result), {once: true});
    reader.addEventListener("error", () => reject(new Error("The file could not be opened.")), {once: true});
    reader.readAsDataURL(file);
  });
  return {name: file.name, archive: contents.slice(contents.indexOf(",") + 1)};
}

function wireHostedWorkspace() {
  $("home-amazon-login").hidden = true;
  $("home-amazon-status").hidden = true;
  $("sync-filter").closest("label").hidden = true;
  $("csv-file").accept = ".csv,.zip,text/csv,application/zip";
  const controls = element("div", null, "hosted-controls");
  const pendingLabel = element("span", "", "muted");
  pendingLabel.setAttribute("role", "status");
  const reapply = button("Reapply edit", () => {
    openEditor("Reapply pending edit", hosted.draftDescription(), async () => {
      data = await hosted.reapply();
      render();
    });
  }, "link-button");
  const discard = button("Discard edit", () => hosted.discardDraft(), "link-button");
  const latest = button("Review latest", async () => {
    try {
      data = await hosted.reloadLatest();
      render();
    } catch (error) { showNotice(error.message, true); }
  }, "link-button");
  reapply.hidden = discard.hidden = latest.hidden = true;
  const signOut = button("Sign out", async () => {
    try { await hosted.signOut(); }
    catch (error) { showNotice(error.message, true); }
  }, "link-button");
  controls.append(pendingLabel, latest, reapply, discard, signOut);
  document.querySelector(".header-inner").append(controls);
  window.addEventListener("hosted-save-status", ({detail}) => {
    pendingLabel.textContent = detail.message;
    reapply.hidden = discard.hidden = latest.hidden = !detail.conflict;
  });

  const refundsFile = element("input");
  refundsFile.type = "file";
  refundsFile.accept = $("csv-file").accept;
  refundsFile.hidden = true;
  $("batch-setup").append(refundsFile);
  const importRefunds = button("Import refund evidence", () => refundsFile.click());
  importRefunds.id = "import-refunds";
  $("batch-actions").querySelector(".batch-menu-options").append(importRefunds);
  refundsFile.addEventListener("change", async () => {
    const file = refundsFile.files[0];
    if (!file) return;
    try {
      const input = {...await orderFilePayload(file), batch_id: batch().id};
      const preview = await request("/api/hosted/refunds/preview", input);
      openEditor("Import refund evidence", file.name, (preview.matched || preview.needs_review) ? async () => {
        await apply("/api/hosted/refunds/apply", input);
        showNotice("Refund evidence saved.");
      } : null);
      const summary = [
        countLabel(preview.matched, "refund") + " to apply",
        countLabel(preview.already_recorded, "refund") + " already recorded",
        countLabel(preview.needs_review, "refund") + " to review manually",
      ];
      dialogBody.append(element("p", summary.join(" · ")));
      for (const warning of preview.warnings || []) dialogBody.append(element("p", warning, "muted"));
    } catch (error) { showNotice(error.message, true); }
    finally { refundsFile.value = ""; }
  });

  for (const [id, filename] of [["export-items", "items.csv"], ["export-totals", "totals.csv"]]) {
    $(id).addEventListener("click", async (event) => {
      event.preventDefault();
      const path = event.currentTarget.dataset.browserExport;
      if (!path) return;
      try {
        const csv = await request(path);
        const url = URL.createObjectURL(new Blob([csv], {type: "text/csv;charset=utf-8"}));
        const download = element("a");
        download.href = url;
        download.download = filename;
        document.body.append(download);
        download.click();
        download.remove();
        setTimeout(() => URL.revokeObjectURL(url), 30000);
      } catch (error) { showNotice(error.message, true); }
    });
  }
}

function wire() {
  wireItemInspector();
  if (hosted) wireHostedWorkspace();
  $("new-batch").addEventListener("click", showNewBatch);
  $("home-amazon-login").addEventListener("click", () => run("amazon_login"));
  $("open-batch").addEventListener("click", showSavedBatches);
  $("rename-batch").addEventListener("click", () => renameSavedBatch(batch()));
  $("trim-batch").addEventListener("click", previewTrim);
  $("clear-assignments").addEventListener("click", confirmClearAssignments);
  document.addEventListener("click", (event) => {
    if (editor.open) return;
    for (const menu of document.querySelectorAll("[data-batch-actions][open]")) {
      if (!menu.contains(event.target)) menu.open = false;
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || editor.open) return;
    const menu = event.target.closest?.("[data-batch-actions][open]");
    if (!menu) return;
    menu.open = false;
    menu.querySelector("summary").focus();
    event.preventDefault();
  });
  $("reopen-draft").addEventListener("click", () => run("reopen_draft", {}, "Batch reopened as draft."));
  $("csv-file").addEventListener("change", async (event) => {
    const file = event.target.files[0];
    if (!file) return;
    try {
      const upload = await orderFilePayload(file);
      const preview = await request("/api/import/preview", upload);
      previewCsv(upload, preview);
    } catch (error) {
      if (editor.open) editorError(error);
      else showNotice(error.message, true);
    } finally {
      event.target.value = "";
    }
  });
  $("dates-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const {start_date, end_date} = Object.fromEntries(new FormData(event.target));
    if (start_date > end_date) return showNotice("Start date must be on or before the end date.", true);
    run("set_dates", {start_date, end_date});
  });
  for (const [id, key] of [["card-filter", "card"], ["return-filter", "returns"], ["basis-filter", "basis"]]) {
    $(id).addEventListener("change", (event) => {
      filters[key] = event.target.value;
      reviewLimit = 10;
      saveBatchPreferences();
      renderWorkspace();
    });
  }
  $("sync-filter")?.addEventListener("change", (event) => {
    filters.sync = event.target.value;
    saveBatchPreferences();
    renderWorkspace();
  });
  for (const control of document.querySelectorAll("[data-view]")) control.addEventListener("click", () => {
    filters.view = control.dataset.view;
    saveBatchPreferences();
    renderWorkspace();
  });
  for (const control of document.querySelectorAll("[data-workspace-view]")) control.addEventListener("click", () => {
    changeWorkspaceView(control.dataset.workspaceView);
  });
  let searchUpdate;
  $("item-search").addEventListener("input", (event) => {
    filters.search = event.target.value;
    saveBatchPreferences();
    clearTimeout(searchUpdate);
    searchUpdate = setTimeout(renderWorkspace, 100);
  });
  $("unassigned-filter").addEventListener("change", (event) => {
    filters.unassigned = event.target.checked;
    saveBatchPreferences();
    renderWorkspace();
  });
  $("report-scope").addEventListener("change", (event) => {
    reportScope = event.target.value;
    reviewLimit = 10;
    renderSummary();
    refreshReport();
  });
  $("category-spend-person").addEventListener("change", renderCategorySpend);
  $("review-continue-assignment").addEventListener("click", () => {
    changeWorkspaceView("assign");
    $("items-heading").focus();
  });
  $("assigned-shortcut").addEventListener("click", (event) => {
    const history = $("already-assigned");
    if (!history) return;
    event.preventDefault();
    history.open = true;
    history.querySelector("summary").focus();
  });
  $("people-button").addEventListener("click", editPeople);
  $("find-duplicates").addEventListener("click", findDuplicates);
  $("bulk-button").addEventListener("click", editBulk);
  $("clear-selection").addEventListener("click", () => {
    selection.clear();
    renderSelection();
    $("item-search").focus();
  });
  $("undo-button").addEventListener("click", undoLastEdit);
  $("amazon-login").addEventListener("click", () => run("amazon_login"));
  $("amazon-fetch").addEventListener("click", () => run("amazon_fetch"));
  $("amazon-refresh").addEventListener("click", () => run("amazon_fetch", {refresh: true}));
  $("amazon-stop").addEventListener("click", () => run("amazon_stop"));
  $("finalize-button").addEventListener("click", () => run("finalize", reportParams(), "Batch finalized."));
  $("dialog-close").addEventListener("click", () => editor.close());
  $("dialog-cancel").addEventListener("click", () => editor.close());
  editor.addEventListener("close", () => {
    const focus = editorFocus;
    editorFocus = null;
    submitEditor = null;
    discoveryView = null;
    restoreFocus(focus);
  });
  $("editor-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!submitEditor || mutation) return;
    $("dialog-error").hidden = true;
    $("dialog-save").disabled = true;
    try {
      await submitEditor();
      editor.close();
    } catch (error) {
      editorError(error);
    } finally {
      $("dialog-save").disabled = false;
    }
  });
}

async function poll() {
  if (polling || mutation || !(data.amazon?.busy || data.amazon?.retry_at)) return;
  polling = true;
  const start = data;
  try {
    const status = await request("/api/status");
    if (mutation || start !== data) return;
    if (status.completed !== data.amazon.completed || status.failed !== data.amazon.failed || (data.amazon.busy && !status.busy)) {
      const state = await request("/api/state");
      if (!mutation && start === data) {
        data = state;
        if (batchPage === "workspace" && batch().id) {
          renderConnection();
          renderWorkspace();
        } else {
          render();
        }
      }
    } else {
      data.amazon = status;
      if (batchPage === "workspace") renderConnection();
      else renderHomeAmazon();
    }
  } catch (error) {
    showNotice(error.message, true);
  } finally {
    polling = false;
  }
}

wire();
request("/api/state").then((state) => {
  data = state;
  render();
  setInterval(poll, 1800);
  setInterval(() => pollDiscovery(), 1400);
}).catch((error) => {
  $("saved-batches-empty").textContent = "Saved batches are unavailable.";
  showNotice(error.message, true);
});
