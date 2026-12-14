async function openOrFocusDashboard() {
  const url = chrome.runtime.getURL("dashboard.html");
  const tabs = await chrome.tabs.query({ url });
  if (tabs && tabs.length > 0) {
    const tab = tabs[0];
    await chrome.tabs.update(tab.id, { active: true });
    if (tab.windowId !== undefined) {
      await chrome.windows.update(tab.windowId, { focused: true });
    }
  } else {
    await chrome.tabs.create({ url });
  }
}

async function updateBadgeCount() {
  try {
    const res = await chrome.storage.local.get(["ac_coach_ext_logs"]);
    const logs = Array.isArray(res.ac_coach_ext_logs) ? res.ac_coach_ext_logs : [];
    const unsynced = logs.filter(x => x && !x.syncedToServer).length;
    await chrome.action.setBadgeText({ text: unsynced > 0 ? String(unsynced) : "" });
    await chrome.action.setBadgeBackgroundColor({ color: "#10b981" });
    return unsynced;
  } catch (_) {
    return 0;
  }
}

function setupExtensionHooks() {
  try {
    if (chrome.alarms) {
      chrome.alarms.create("ac_coach_auto_flush", { periodInMinutes: 5 });
    }
    if (chrome.contextMenus) {
      chrome.contextMenus.removeAll(() => {
        chrome.contextMenus.create({
          id: "ac_coach_open_dojo",
          title: "🥋 自作問題道場 (Dojo) を開く",
          contexts: ["action"],
        });
      });
    }
  } catch (_) {}
}

async function openOrFocusDojo() {
  const base = (await detectLocalServerBase()) || "http://127.0.0.1:8000";
  const url = base + "/dojo.html";
  const tabs = await chrome.tabs.query({ url: base + "/dojo.html*" });
  if (tabs && tabs.length > 0) {
    const tab = tabs[0];
    await chrome.tabs.update(tab.id, { active: true });
    if (tab.windowId !== undefined) {
      await chrome.windows.update(tab.windowId, { focused: true });
    }
  } else {
    await chrome.tabs.create({ url });
  }
}

chrome.runtime.onInstalled.addListener(() => { updateBadgeCount(); setupExtensionHooks(); });
chrome.runtime.onStartup.addListener(() => { updateBadgeCount(); setupExtensionHooks(); });
if (chrome.alarms && chrome.alarms.onAlarm) {
  chrome.alarms.onAlarm.addListener(async alarm => {
    if (alarm && alarm.name === "ac_coach_auto_flush") {
      const base = await detectLocalServerBase();
      if (base) await flushUnsyncedLogs(base);
    }
  });
}
if (chrome.contextMenus && chrome.contextMenus.onClicked) {
  chrome.contextMenus.onClicked.addListener(info => {
    if (info && info.menuItemId === "ac_coach_open_dojo") {
      openOrFocusDojo();
    }
  });
}
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.ac_coach_ext_logs) {
    updateBadgeCount();
  }
});

chrome.action.onClicked.addListener(() => {
  openOrFocusDashboard();
});

async function probeServer(base) {
  const ctrl = new AbortController();
  const tid = setTimeout(() => ctrl.abort(), 750);
  try {
    const r = await fetch(base + "/api/health", { cache: "no-store", signal: ctrl.signal });
    if (!r.ok) return "";
    const j = await r.json().catch(() => ({}));
    return j && j.ok ? base : "";
  } catch (_) {
    return "";
  } finally {
    clearTimeout(tid);
  }
}

async function detectLocalServerBase() {
  const b8000 = await probeServer("http://127.0.0.1:8000");
  if (b8000) return b8000;
  const b8001 = await probeServer("http://127.0.0.1:8001");
  return b8001 || "";
}

async function postToLocalServer(base, path, payload, timeoutMs) {
  const limit = Number(timeoutMs) || (path.indexOf("/api/ai/") >= 0 ? 90000 : 25000);
  const ctrl = new AbortController();
  const tid = setTimeout(() => ctrl.abort(), limit);
  try {
    const res = await fetch(base + path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Coach-Request": "1",
      },
      body: JSON.stringify(payload),
      signal: ctrl.signal,
    });
    return res;
  } finally {
    clearTimeout(tid);
  }
}

async function sendEntryToServer(base, entry) {
  if (entry.kind === "hint") {
    const r = await postToLocalServer(base, "/api/requests", {
      id: entry.id,
      request_type: "hint",
      problem_id: entry.problem_id,
      problem_url: entry.problem_url,
      hint_level: entry.hint_level || "lv1",
      symptom: entry.symptom || "stuck",
      user_note: entry.memo || ("問題ページからのAI相談 (" + entry.problem_id + ")"),
      code_snippet: entry.code_snippet || "",
      elapsed_sec: entry.elapsed_sec || 0,
    });
    return r.ok;
  }
  const wlBody = {
    id: entry.id,
    problem_id: entry.problem_id,
    title: entry.title || entry.problem_id,
    url: entry.problem_url,
    status: entry.status || "AC済",
    tags: Array.isArray(entry.tags) ? entry.tags : [],
    memo: entry.memo || (entry.kind === "solved" ? "拡張機能から記録" : (entry.status || "問題ページ記録")),
    prevention: entry.prevention || "",
    elapsed_sec: entry.elapsed_sec || 0,
  };
  if (entry.felt_delta !== undefined && entry.felt_delta !== null && entry.felt_delta !== "") {
    wlBody.felt_delta = Number(entry.felt_delta);
  }
  if (entry.felt_diff !== undefined && entry.felt_diff !== null && entry.felt_diff !== "") {
    wlBody.felt_diff = Number(entry.felt_diff);
  }
  if (entry.ai_review) wlBody.ai_review = String(entry.ai_review);
  const rWl = await postToLocalServer(base, "/api/weakness", wlBody);
  const wlJson = rWl.ok ? await rWl.json().catch(() => ({})) : {};
  if (rWl.ok) {
    entry._updated_daily = Boolean(wlJson.updated_daily);
    entry._felt_saved = Boolean(wlJson.felt_saved);
    entry._merged = Boolean(wlJson.merged);
    entry._retry_scheduled = Boolean(wlJson.retry_scheduled);
    entry._retry_due_date = wlJson.retry_due_date ? String(wlJson.retry_due_date) : "";
    if (wlJson.entry && wlJson.entry.id) {
      entry._server_id = String(wlJson.entry.id);
    }
  }
  if (rWl.ok && entry.send_ai) {
    await postToLocalServer(base, "/api/requests", {
      id: "req-" + entry.id,
      request_type: entry.status === "解説AC" ? "similar" : "review",
      problem_id: entry.problem_id,
      problem_url: entry.problem_url,
      user_note: entry.memo || "",
      code_snippet: entry.code_snippet || "",
      elapsed_sec: entry.elapsed_sec || 0,
    }).catch(() => {});
  }
  return rWl.ok;
}

let _flushInFlight = null;
async function flushUnsyncedLogs(base) {
  if (!base) return 0;
  if (_flushInFlight) return _flushInFlight;
  _flushInFlight = (async () => {
    const res = await chrome.storage.local.get(["ac_coach_ext_logs"]);
    const logs = Array.isArray(res.ac_coach_ext_logs) ? res.ac_coach_ext_logs : [];
    let flushed = 0;
    for (const item of logs) {
      if (!item || item.syncedToServer) continue;
      try {
        const ok = await sendEntryToServer(base, item);
        if (ok) {
          item.syncedToServer = true;
          flushed++;
        }
      } catch (_) {}
    }
    if (flushed > 0) {
      await chrome.storage.local.set({ ac_coach_ext_logs: logs });
      await updateBadgeCount();
    }
    return flushed;
  })();
  try {
    return await _flushInFlight;
  } finally {
    _flushInFlight = null;
  }
}

async function appendAndSyncExtLog(entry) {
  const base = await detectLocalServerBase();
  if (base) {
    try {
      entry.syncedToServer = await sendEntryToServer(base, entry);
      await flushUnsyncedLogs(base);
    } catch (_) {}
  }
  const res = await chrome.storage.local.get(["ac_coach_ext_logs"]);
  const logs = Array.isArray(res.ac_coach_ext_logs) ? res.ac_coach_ext_logs : [];
  logs.unshift(entry);
  const sliced = logs.slice(0, 150);
  await chrome.storage.local.set({ ac_coach_ext_logs: sliced });
  const unsyncedCount = await updateBadgeCount();
  return { entry, unsyncedCount };
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || !msg.type) return false;

  if (msg.type === "OPEN_DASHBOARD") {
    openOrFocusDashboard().then(() => sendResponse({ ok: true }));
    return true;
  }

  if (msg.type === "FLUSH_EXT_LOGS") {
    (async () => {
      const base = await detectLocalServerBase();
      const count = await flushUnsyncedLogs(base);
      const unsyncedCount = await updateBadgeCount();
      sendResponse({ ok: true, flushed: count, unsyncedCount, connected: Boolean(base) });
    })();
    return true;
  }

  if (msg.type === "SAVE_SOLVED_QUICK") {
    (async () => {
      const p = msg.payload || {};
      const sec = Number(p.elapsed_sec || 0);
      const minStr = sec > 0 ? (" [所要" + Math.max(1, Math.round(sec / 60)) + "分]") : "";
      const rawMemo = String(p.memo || "").trim();
      const entry = {
        id: p.id || ("ext-solved-" + Date.now() + "-" + Math.floor(Math.random() * 1000)),
        kind: "solved",
        created_at: new Date().toLocaleString("ja-JP"),
        problem_id: p.problem_id || "",
        title: p.title || p.problem_id || "",
        problem_url: p.problem_url || "",
        status: "AC済",
        tags: Array.isArray(p.tags) ? p.tags : [],
        memo: rawMemo ? ("✓ " + rawMemo + minStr) : ("✓ 解いた！" + minStr),
        prevention: "",
        elapsed_sec: sec,
        felt_delta: p.felt_delta !== undefined ? p.felt_delta : null,
        felt_diff: p.felt_diff !== undefined ? p.felt_diff : null,
        ai_review: p.ai_review || "",
        send_ai: false,
        syncedToServer: false,
      };
      const { entry: saved, unsyncedCount } = await appendAndSyncExtLog(entry);
      sendResponse({
        ok: true,
        syncedToServer: saved.syncedToServer,
        updated_daily: Boolean(saved._updated_daily),
        felt_saved: Boolean(saved._felt_saved),
        merged: Boolean(saved._merged),
        retry_scheduled: Boolean(saved._retry_scheduled),
        retry_due_date: saved._retry_due_date || "",
        server_id: saved._server_id || saved.id,
        unsyncedCount,
        entry: saved,
      });
    })();
    return true;
  }

  if (msg.type === "SAVE_QUICK_REVIEW") {
    (async () => {
      const p = msg.payload || {};
      const entry = {
        id: p.id || ("ext-qr-" + Date.now() + "-" + Math.floor(Math.random() * 1000)),
        kind: "quick_review",
        created_at: new Date().toLocaleString("ja-JP"),
        problem_id: p.problem_id || "",
        title: p.title || p.problem_id || "",
        problem_url: p.problem_url || "",
        status: p.status || "AC済",
        tags: Array.isArray(p.tags) ? p.tags : [],
        memo: p.memo || "",
        prevention: p.prevention || "",
        elapsed_sec: Number(p.elapsed_sec || 0),
        felt_delta: p.felt_delta !== undefined ? p.felt_delta : null,
        felt_diff: p.felt_diff !== undefined ? p.felt_diff : null,
        ai_review: p.ai_review || "",
        code_snippet: p.code_snippet || "",
        send_ai: Boolean(p.send_ai),
        syncedToServer: false,
      };
      const { entry: saved, unsyncedCount } = await appendAndSyncExtLog(entry);
      sendResponse({
        ok: true,
        syncedToServer: saved.syncedToServer,
        updated_daily: Boolean(saved._updated_daily),
        felt_saved: Boolean(saved._felt_saved),
        merged: Boolean(saved._merged),
        retry_scheduled: Boolean(saved._retry_scheduled),
        retry_due_date: saved._retry_due_date || "",
        server_id: saved._server_id || saved.id,
        unsyncedCount,
        entry: saved,
      });
    })();
    return true;
  }

  if (msg.type === "AI_FEEDBACK_REQUEST") {
    (async () => {
      const p = msg.payload || {};
      const base = await detectLocalServerBase();
      if (base) {
        try {
          const res = await postToLocalServer(base, "/api/ai/feedback", p);
          const json = await res.json().catch(() => ({}));
          if (res.ok) {
            sendResponse({ ok: true, ...json });
            return;
          }
          sendResponse({ ok: false, mode: "server_error", error: json.error || ("HTTP " + res.status) });
          return;
        } catch (err) {
          sendResponse({ ok: false, mode: "server_error", error: String(err) });
          return;
        }
      }
      const entry = {
        id: "ext-hint-" + Date.now() + "-" + Math.floor(Math.random() * 1000),
        kind: "hint",
        created_at: new Date().toLocaleString("ja-JP"),
        problem_id: p.problem_id || "",
        title: p.title || p.problem_id || "",
        problem_url: p.problem_url || "",
        hint_level: p.hint_level || "lv1",
        symptom: p.symptom || "stuck",
        memo: p.user_note || "",
        code_snippet: p.code_snippet || "",
        elapsed_sec: Number(p.elapsed_sec || 0),
        syncedToServer: false,
      };
      const { entry: saved, unsyncedCount } = await appendAndSyncExtLog(entry);
      sendResponse({ ok: true, mode: "offline_queued", unsyncedCount, entry: saved });
    })();
    return true;
  }

  if (msg.type === "IMPORT_CONTEST_SUBMISSIONS") {
    (async () => {
      const base = await detectLocalServerBase();
      if (!base) {
        sendResponse({ ok: false, error: "ローカルサーバー(127.0.0.1:8000)が起動していません" });
        return;
      }
      try {
        const res = await postToLocalServer(base, "/api/contest_review/import_submissions", msg.payload || {});
        const json = await res.json().catch(() => ({}));
        sendResponse({ ok: res.ok, ...json });
      } catch (e) {
        sendResponse({ ok: false, error: String(e) });
      }
    })();
    return true;
  }

  if (msg.type === "OPEN_VSCODE") {
    (async () => {
      const base = await detectLocalServerBase();
      if (!base) {
        sendResponse({ ok: false, error: "ローカルサーバー未起動" });
        return;
      }
      try {
        const res = await postToLocalServer(base, "/api/system/open_vscode", msg.payload || {});
        const json = await res.json().catch(() => ({}));
        sendResponse({ ok: res.ok, ...json });
      } catch (e) {
        sendResponse({ ok: false, error: String(e) });
      }
    })();
    return true;
  }

  return false;
});
