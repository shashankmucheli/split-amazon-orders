"use strict";

(() => {
  const schemaVersion = 1;
  const calls = new Map();
  const records = new Map();
  let currentSession = null;
  let worker = null;
  let sequence = 0;
  let activeId = null;
  let summaries = [];
  let tail = Promise.resolve();
  let draft = null;
  let invalidated = false;

  function status(message, conflict = false) {
    window.dispatchEvent(new CustomEvent("hosted-save-status", {detail: {message, conflict}}));
  }

  function clearWorkspace() {
    invalidated = true;
    activeId = null;
    draft = null;
    summaries = [];
    records.clear();
    worker?.terminate();
    worker = null;
    for (const {reject} of calls.values()) reject(new Error("Your workspace session changed."));
    calls.clear();
    // Hide the entire account view immediately, including open dialogs.
    document.body.hidden = true;
    window.location.replace("/");
  }

  async function read(path, payload, fingerprint, method) {
    const headers = {};
    if (fingerprint) headers["X-Workspace-Session"] = fingerprint;
    if (payload !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch(path, {
      cache: "no-store", credentials: "same-origin", headers, method: method || (payload === undefined ? "GET" : "POST"),
      body: payload === undefined ? undefined : JSON.stringify(payload),
    });
    let body;
    try { body = await response.json(); }
    catch { body = {}; }
    if (!response.ok) {
      if (response.status === 401 && !invalidated) clearWorkspace();
      const error = new Error(typeof body.error === "string" ? body.error : "The hosted workspace could not complete this request.");
      error.status = response.status;
      throw error;
    }
    return body;
  }

  async function session() {
    if (invalidated) throw new Error("Your workspace session changed.");
    const info = await read("/api/hosted/session");
    if (!info.authenticated || typeof info.session !== "string" || !info.session ||
        (currentSession && info.session !== currentSession)) {
      clearWorkspace();
      throw new Error("Your workspace session changed.");
    }
    if (info.schema_version !== schemaVersion) throw new Error("A new workspace version is available. Reload the page to continue.");
    currentSession = info.session;
    return currentSession;
  }

  function runEngine(...args) {
    if (!worker) {
      worker = new Worker("/static/browser-worker.js");
      worker.onmessage = ({data}) => {
        const pending = calls.get(data.id);
        if (!pending) return;
        calls.delete(data.id);
        if (data.error) pending.reject(new Error(data.error));
        else pending.resolve(data.value);
      };
      worker.onerror = () => {
        for (const {reject} of calls.values()) reject(new Error("The browser workspace could not start."));
        calls.clear();
        worker?.terminate();
        worker = null;
      };
    }
    return new Promise((resolve, reject) => {
      const id = ++sequence;
      calls.set(id, {resolve, reject});
      worker.postMessage({id, args});
    });
  }

  async function refreshIndex(fingerprint) {
    const response = await read("/api/hosted/batches", undefined, fingerprint);
    if (invalidated) throw new Error("Your workspace session changed.");
    summaries = response.batches;
    // A fresh index invalidates cached records from another device.
    const live = new Map(summaries.map((entry) => [entry.id, entry.revision]));
    for (const [id, record] of records) {
      if (live.get(id) !== record.revision) records.delete(id);
    }
    if (activeId && !live.has(activeId)) activeId = null;
  }

  async function loadRecords(ids, fingerprint) {
    await Promise.all([...new Set(ids)].filter((id) => id && !records.has(id)).map(async (id) => {
      const {record} = await read("/api/hosted/batches/" + encodeURIComponent(id), undefined, fingerprint);
      if (invalidated) throw new Error("Your workspace session changed.");
      records.set(id, record);
    }));
  }

  function overlaps(entry, start, end) {
    const batch = entry.batch;
    return !start || !end || (batch.start_date <= end && batch.end_date >= start);
  }

  async function workspaceBatches(path, payload, fingerprint) {
    const query = new URL(path, location.origin).searchParams;
    const selectedId = payload?.batch_id || query.get("batch_id") || activeId;
    const selected = summaries.find((entry) => entry.id === selectedId);
    const needsImport = path.startsWith("/api/import");
    const ids = [activeId, selectedId, payload?.reuse_people_from];
    if (needsImport || selected) {
      const start = needsImport ? payload?.start_date : selected.batch.start_date;
      const end = needsImport ? payload?.end_date : selected.batch.end_date;
      // Linked refunds can land in an earlier batch that still contains the original order.
      const orderIds = new Set([...Object.keys(records.get(selectedId)?.batch?.orders || {}), ...(payload?.hosted_order_ids || [])]);
      for (const entry of summaries) {
        if (overlaps(entry, start, end) || entry.batch.order_ids?.some((id) => orderIds.has(id))) ids.push(entry.id);
      }
    }
    await loadRecords(ids, fingerprint);
    // Resolve retained credits even when the original batch lies outside the active dates.
    const orderIds = new Set(Object.keys(records.get(selectedId)?.batch?.orders || {}));
    await loadRecords(summaries.filter((entry) => entry.batch.order_ids?.some((id) => orderIds.has(id)))
      .map((entry) => entry.id), fingerprint);
    return [...records.values()].map((record) => record.batch);
  }

  function mergeSummaries(result) {
    if (!result || !Array.isArray(result.batches)) return result;
    const merged = new Map(summaries.map(({id, batch}) => [id, {...batch, id}]));
    for (const batch of result.batches) merged.set(batch.id, batch);
    return {...result, batches: [...merged.values()].sort((a, b) =>
      (b.saved_at || "").localeCompare(a.saved_at || ""))};
  }

  function waitToRetry() {
    return new Promise((resolve) => {
      const timer = setTimeout(again, 2500);
      function again() {
        clearTimeout(timer);
        window.removeEventListener("online", again);
        resolve();
      }
      window.addEventListener("online", again, {once: true});
    });
  }

  async function save(changes, fingerprint) {
    const submitted = new Map(changes.map((entry) => [entry.id, entry.batch]));
    const payload = {
      schema_version: schemaVersion,
      operation_id: crypto.randomUUID().replaceAll("-", ""),
      changes: changes.map((entry) => ({...entry, expected_revision: records.get(entry.id)?.revision ?? null})),
    };
    status("Saving…");
    for (;;) {
      if (invalidated || currentSession !== fingerprint) throw new Error("Your workspace session changed.");
      try {
        const outcome = await read("/api/hosted/commit", payload, fingerprint);
        if (invalidated || currentSession !== fingerprint) throw new Error("Your workspace session changed.");
        for (const entry of outcome.records) {
          if (entry.deleted) {
            records.delete(entry.id);
            summaries = summaries.filter((record) => record.id !== entry.id);
          } else records.set(entry.id, {...entry, batch: submitted.get(entry.id)});
        }
        status("Saved");
        return;
      } catch (error) {
        if (invalidated || currentSession !== fingerprint) throw error;
        if (error.status && error.status < 500) {
          const message = error.status === 426 ? "Reload to use the new workspace version." :
            error.status === 409 ? "Edit pending" : "Could not save";
          status(message, error.status === 409);
          throw error;
        }
        status("Waiting to reconnect · edit pending");
        await waitToRetry();
      }
    }
  }

  async function execute(path, payload, reapplying = false) {
    const writes = path === "/api/import" || path === "/api/hosted/refunds/apply" ||
      (path === "/api/action" && payload.action !== "open_batch");
    if (draft && writes && !reapplying) throw new Error("Review or discard the pending edit first.");
    const fingerprint = await session();
    if (path === "/api/state" || path === "/api/batch/duplicates" || path === "/api/import/preview" ||
        (path === "/api/action" && payload.action === "open_batch")) await refreshIndex(fingerprint);
    if (path === "/api/state" && !activeId) return mergeSummaries({batch: {}, batches: [], calculation: {}, amazon: {}});
    let scope = payload;
    if (path === "/api/import/preview") {
      const preliminary = await runEngine(path, payload, [], null);
      if (!summaries.length) return preliminary.result;
      scope = {...payload, start_date: preliminary.result.start_date, end_date: preliminary.result.end_date,
        hosted_order_ids: preliminary.result.order_ids};
    }
    const batches = await workspaceBatches(path, scope, fingerprint);
    const outcome = await runEngine(path, payload ?? null, batches, activeId);
    if (invalidated || currentSession !== fingerprint) throw new Error("Your workspace session changed.");
    if (outcome.changes.length) {
      try {
        await save(outcome.changes, fingerprint);
        if (Array.isArray(outcome.result.batches)) {
          const latest = new Map(outcome.result.batches.map((batch) => [batch.id, batch]));
          for (const change of outcome.changes) {
            const record = records.get(change.id);
            if (!record || !latest.has(change.id)) continue;
            summaries = summaries.filter(({id}) => id !== change.id);
            summaries.push({id: change.id, revision: record.revision, batch: {
              ...latest.get(change.id), order_ids: Object.keys(record.batch.orders || {}),
            }});
          }
        }
        draft = null;
      } catch (error) {
        if (error.status === 409 && !invalidated) {
          draft = {path, payload, fingerprint, activeId, changes: outcome.changes};
          throw new Error("This batch changed on another device. Your edit is pending. Review the latest batch before reapplying it.");
        }
        throw error;
      }
    }
    activeId = outcome.active_id;
    return mergeSummaries(outcome.result);
  }

  function enqueue(callback) {
    const pending = tail.then(callback, callback);
    tail = pending.catch(() => {});
    return pending;
  }

  window.hostedWorkspace = {
    request(path, payload) { return enqueue(() => execute(path, payload)); },
    reloadLatest() {
      return enqueue(async () => execute("/api/state"));
    },
    draftDescription() {
      if (!draft) return "There is no pending edit.";
      const action = draft.payload?.action?.replaceAll("_", " ") || (draft.path.includes("refunds") ? "import refund evidence" : "create batch");
      const destination = draft.changes.find((entry) => entry.id === draft.activeId)?.batch;
      const item = destination?.items?.find(({id}) => id === draft.payload?.item_id);
      return [action.charAt(0).toUpperCase() + action.slice(1), destination?.name, item?.title].filter(Boolean).join(" · ");
    },
    reapply() {
      return enqueue(async () => {
        const pending = draft;
        const fingerprint = await session();
        if (!pending || fingerprint !== pending.fingerprint) throw new Error("There is no pending edit for this workspace.");
        await refreshIndex(fingerprint);
        if (pending.activeId && !summaries.some((entry) => entry.id === pending.activeId)) {
          throw new Error("The batch for this edit has been deleted or is unavailable.");
        }
        activeId = pending.activeId;
        return execute(pending.path, pending.payload, true);
      });
    },
    discardDraft() {
      draft = null;
      status("Pending edit discarded.");
    },
    async signOut() {
      await read("/auth/logout", {}, currentSession);
      if (!invalidated) clearWorkspace();
    },
  };

  const checkIdentity = () => { if (currentSession && !invalidated) session().catch(() => {}); };
  window.addEventListener("pageshow", checkIdentity);
  window.addEventListener("focus", checkIdentity);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) checkIdentity(); });
})();
