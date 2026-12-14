(function () {
  if (document.getElementById("ac-coach-ext-host")) return;

  async function fetchWithTimeout(url, opts, timeoutMs = 12000) {
    const ctrl = new AbortController();
    const tid = setTimeout(() => ctrl.abort(), timeoutMs);
    try {
      return await fetch(url, Object.assign({}, opts || {}, { signal: ctrl.signal }));
    } finally {
      clearTimeout(tid);
    }
  }

  function pruneTimerMap(map) {
    if (!map || typeof map !== "object") return {};
    const now = Date.now();
    const maxAgeMs = 30 * 24 * 60 * 60 * 1000;
    const entries = Object.entries(map).filter(([_, v]) => {
      if (!v || typeof v !== "object") return false;
      if (v.running) return true;
      const ts = Number(v.updatedAt || v.startEpochMs || 0);
      return !ts || (now - ts) <= maxAgeMs;
    });
    if (entries.length > 250) {
      entries.sort((a, b) => Number((b[1] && (b[1].updatedAt || b[1].startEpochMs)) || 0) - Number((a[1] && (a[1].updatedAt || a[1].startEpochMs)) || 0));
      entries.length = 250;
    }
    return Object.fromEntries(entries);
  }

  const editorialMatch = location.pathname.match(/^\/contests\/([^/]+)\/tasks\/([^/]+)\/editorial(?:\/|$)/);
  const taskMatch = editorialMatch ? null : location.pathname.match(/^\/contests\/([^/]+)\/tasks\/([^/]+)\/?$/);
  const subMatch = location.pathname.match(/^\/contests\/([^/]+)\/submissions(?:\/(\d+))?/);
  if (!editorialMatch && !taskMatch && !subMatch) return;

  if (editorialMatch) {
    const edCid = editorialMatch[1].toLowerCase();
    const edPid = editorialMatch[2].toLowerCase();
    if (location.hash === "#coach-giveup") {
      try { history.replaceState(null, "", location.pathname + location.search); } catch (_) {}
      return;
    }
    (async () => {
      try {
        const res = await chrome.storage.local.get(["ac_coach_timers", "ac_coach_spoiler_guard"]);
        const guardOn = (res && typeof res.ac_coach_spoiler_guard === "boolean") ? res.ac_coach_spoiler_guard : true;
        if (!guardOn) return;
        const map = (res && res.ac_coach_timers) || {};
        const st = map[edPid];
        if (!st || !st.running) return;
        const elapsed = (st.accumSec || 0) + Math.max(0, Math.floor((Date.now() - (st.startEpochMs || Date.now())) / 1000));
        const mm = String(Math.floor(elapsed / 60)).padStart(2, "0");
        const ss = String(elapsed % 60).padStart(2, "0");
        const ovHost = document.createElement("div");
        ovHost.id = "ac-coach-ext-host";
        ovHost.style.cssText = "position:fixed;inset:0;z-index:2147483640;";
        const sh = ovHost.attachShadow({ mode: "open" });
        sh.innerHTML = `
          <style>
            .bg{position:fixed;inset:0;background:rgba(2,6,23,0.92);backdrop-filter:blur(8px);display:flex;align-items:center;justify-content:center;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Hiragino Sans",sans-serif;color:#e2e8f0;}
            .box{max-width:420px;width:92%;background:#0f172a;border:1px solid rgba(56,189,248,0.45);border-radius:14px;padding:20px;box-shadow:0 20px 50px rgba(0,0,0,0.65);text-align:center;}
            h2{margin:0 0 8px;font-size:17px;color:#fde047;}
            p{margin:0 0 16px;font-size:13px;line-height:1.6;color:#cbd5e1;}
            .row{display:flex;gap:8px;justify-content:center;flex-wrap:wrap;}
            button{border-radius:8px;padding:8px 14px;font-size:13px;font-weight:700;cursor:pointer;border:1px solid rgba(148,163,184,0.35);background:#1e293b;color:#f8fafc;}
            button:hover{background:#334155;}
            .giveup{background:linear-gradient(135deg,#f59e0b,#d97706);border-color:transparent;color:#0f172a;}
          </style>
          <div class="bg">
            <div class="box">
              <h2>🔒 計測中の解説ページ（ネタバレ防止）</h2>
              <p><strong>${edPid}</strong> を現在計測中（${mm}:${ss}）です。<br>まだ考察中なら問題へ戻れます。解説を見る場合は自動でギブアップとして記録します。</p>
              <div class="row">
                <button type="button" id="ov-back">← 問題に戻る</button>
                <button type="button" class="giveup" id="ov-giveup">🏳 ギブアップして解説を見る</button>
              </div>
            </div>
          </div>
        `;
        document.body.appendChild(ovHost);
        sh.getElementById("ov-back").addEventListener("click", () => {
          location.href = location.origin + "/contests/" + edCid + "/tasks/" + edPid;
        });
        sh.getElementById("ov-giveup").addEventListener("click", async () => {
          map[edPid] = { running: false, accumSec: 0, startEpochMs: 0 };
          try { await chrome.storage.local.set({ ac_coach_timers: map }); } catch (_) {}
          try {
            chrome.runtime.sendMessage({
              type: "SAVE_QUICK_REVIEW",
              payload: {
                problem_id: edPid,
                title: edPid,
                problem_url: location.origin + "/contests/" + edCid + "/tasks/" + edPid,
                status: "ギブアップ",
                tags: [],
                memo: "[所要" + Math.max(1, Math.round(elapsed / 60)) + "分] 解説ページを開いてギブアップ",
                prevention: "",
                elapsed_sec: elapsed,
                send_ai: false,
              },
            });
          } catch (_) {}
          ovHost.remove();
        });
      } catch (_) {}
    })();
    return;
  }

  let problemId = "";
  let problemUrl = "";
  let rawTitle = "";
  let prefilledCode = "";
  let detectedAcOnSub = false;

  if (taskMatch) {
    problemId = taskMatch[2].toLowerCase();
    problemUrl = location.origin + location.pathname;
    const titleEl = document.querySelector(".h2") || document.querySelector("h2");
    rawTitle = titleEl ? titleEl.textContent.replace(/\s+/g, " ").replace(/Editorial.*$/i, "").trim() : problemId;
  } else if (subMatch && subMatch[2]) {
    const taskLink = document.querySelector('a[href*="/tasks/"]');
    if (!taskLink) return;
    const hrefMatch = (taskLink.getAttribute("href") || "").match(/\/contests\/([^/]+)\/tasks\/([^/?#]+)/);
    if (!hrefMatch) return;
    problemId = hrefMatch[2].toLowerCase();
    problemUrl = location.origin + "/contests/" + hrefMatch[1] + "/tasks/" + hrefMatch[2];
    rawTitle = (taskLink.textContent || problemId).trim();
    const codeEl = document.getElementById("submission-code");
    if (codeEl) prefilledCode = (codeEl.textContent || "").slice(0, 24000);
    const judgeEl = document.getElementById("judge-status");
    const judgeTxt = judgeEl ? (judgeEl.textContent || "").trim() : "";
    if (judgeTxt === "AC") detectedAcOnSub = true;
  } else if (subMatch && !subMatch[2]) {
    // Submissions list page (/contests/<cid>/submissions or /submissions/me): instant retrospective import
    const cid = subMatch[1].toLowerCase();

    function parseSubmissionsTable() {
      const rows = Array.from(document.querySelectorAll("table tbody tr"));
      const subs = [];
      const probMap = {};
      for (const tr of rows) {
        const timeEl = tr.querySelector("time.fixtime, time");
        const timeTxt = timeEl ? (timeEl.textContent || "").trim() : "";
        let epochSec = 0;
        if (timeTxt) {
          const iso = timeTxt.replace(" ", "T").replace(/([+-]\d{2})(\d{2})$/, "$1:$2");
          const ms = Date.parse(iso);
          if (!Number.isNaN(ms)) epochSec = Math.floor(ms / 1000);
        }
        const taskA = tr.querySelector('a[href*="/tasks/"]');
        if (!taskA || epochSec <= 0) continue;
        const hrefM = (taskA.getAttribute("href") || "").match(/\/tasks\/([^/?#]+)/);
        if (!hrefM) continue;
        const pid = hrefM[1].toLowerCase();
        const titleTxt = (taskA.textContent || pid).trim();
        const pIdx = titleTxt.includes(" - ") ? titleTxt.split(" - ")[0].trim() : pid.split("_").pop().toUpperCase();
        probMap[pid] = { id: pid, problem_index: pIdx, title: titleTxt };

        let subId = null;
        for (const a of Array.from(tr.querySelectorAll('a[href*="/submissions/"]'))) {
          const m = (a.getAttribute("href") || "").match(/\/submissions\/(\d+)(?:$|[?#])/);
          if (m) { subId = Number(m[1]); break; }
        }

        const labelEls = Array.from(tr.querySelectorAll("span.label"));
        let resTxt = labelEls.map(el => (el.textContent || "").trim()).find(t => /^(AC|WA|TLE|MLE|RE|CE|OLE|QLE|IE)$/.test(t)) || "";
        if (!resTxt) {
          const tds = Array.from(tr.querySelectorAll("td"));
          for (const td of tds) {
            const t = (td.textContent || "").trim();
            if (/^(AC|WA|TLE|MLE|RE|CE|OLE|QLE|IE)$/.test(t)) { resTxt = t; break; }
          }
        }
        if (!resTxt || resTxt === "WJ" || /^\d+\/\d+/.test(resTxt)) continue;
        subs.push({ id: subId, epoch_second: epochSec, problem_id: pid, result: resTxt });
      }
      const cTitleEl = document.querySelector(".contest-title");
      return {
        contest_id: cid,
        contest_title: cTitleEl ? (cTitleEl.textContent || cid.toUpperCase()).trim() : cid.toUpperCase(),
        submissions: subs,
        problems: Object.values(probMap),
      };
    }

    const parsed = parseSubmissionsTable();
    const hostSub = document.createElement("div");
    hostSub.id = "ac-coach-ext-host";
    // Anchor on bottom-right so it never covers AtCoder's left-side submission timestamp column
    hostSub.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:2147483000;";
    const sh = hostSub.attachShadow({ mode: "open" });
    sh.innerHTML = `
      <style>
        .bar{background:rgba(15,23,42,.96);border:1px solid rgba(56,189,248,.45);border-radius:12px;padding:7px 11px;display:flex;align-items:center;gap:8px;color:#e2e8f0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;font-size:12.5px;box-shadow:0 12px 28px rgba(0,0,0,.45);}
        .bar.mini{padding:5px 9px;gap:6px;}
        .bar.mini .hide-mini{display:none !important;}
        .cid{font-family:ui-monospace,monospace;font-weight:700;color:#67e8f9;}
        .tmr{font-family:ui-monospace,monospace;font-weight:700;color:#fde047;font-size:12px;display:none;}
        .btn{background:linear-gradient(135deg,#0284c7,#0ea5e9);border:none;color:#fff;border-radius:8px;padding:5px 10px;font-weight:700;font-size:12px;cursor:pointer;}
        .btn-min{background:rgba(30,41,59,.9);border:1px solid rgba(148,163,184,.35);color:#cbd5e1;border-radius:7px;padding:3px 7px;font-weight:700;font-size:11.5px;cursor:pointer;}
        .btn:disabled{opacity:.6;cursor:wait;}
        .msg{font-size:11.5px;color:#94a3b8;}
      </style>
      <div class="bar" id="sub-bar">
        <span class="cid">${cid.toUpperCase()}</span>
        <span class="tmr" id="sub-tmr"></span>
        <button class="btn hide-mini" id="imp-btn">🏆 振り返りに取込 (${parsed.submissions.length}件)</button>
        <span class="msg hide-mini" id="imp-msg">${parsed.submissions.length ? "AtCoder Problems待ち不要" : "提出行が見つかりません"}</span>
        <button class="btn-min" id="sub-min-btn" title="折りたたむ / 展開">_</button>
      </div>
    `;
    document.body.appendChild(hostSub);
    const subBar = sh.getElementById("sub-bar");
    const subTmr = sh.getElementById("sub-tmr");
    const subMinBtn = sh.getElementById("sub-min-btn");
    const impBtn = sh.getElementById("imp-btn");
    const impMsg = sh.getElementById("imp-msg");
    subMinBtn.addEventListener("click", () => {
      const mini = subBar.classList.toggle("mini");
      subMinBtn.textContent = mini ? "↗" : "_";
    });
    async function refreshSubActiveTimer() {
      try {
        const res = await chrome.storage.local.get(["ac_coach_timers"]);
        const tMap = (res && res.ac_coach_timers) || {};
        const active = Object.entries(tMap)
          .filter(([k, v]) => v && (v.running || (v.accumSec || 0) > 0))
          .sort((a, b) => (b[1].startEpochMs || 0) - (a[1].startEpochMs || 0));
        if (!active.length) {
          subTmr.style.display = "none";
          return;
        }
        const [apid, st] = active[0];
        const sec = st.running
          ? ((st.accumSec || 0) + Math.max(0, Math.floor((Date.now() - (st.startEpochMs || Date.now())) / 1000)))
          : (st.accumSec || 0);
        const mm = String(Math.floor(sec / 60)).padStart(2, "0");
        const ss = String(sec % 60).padStart(2, "0");
        subTmr.textContent = (st.running ? "⏱ " : "⏸ ") + apid + " " + mm + ":" + ss;
        subTmr.style.display = "inline";
      } catch (_) {}
    }
    refreshSubActiveTimer();
    setInterval(refreshSubActiveTimer, 1000);
    async function fetchAllContestTasks() {
      try {
        const res = await fetchWithTimeout(location.origin + "/contests/" + cid + "/tasks", { credentials: "same-origin" });
        if (!res.ok) return [];
        const html = await res.text();
        const doc = new DOMParser().parseFromString(html, "text/html");
        const taskRows = Array.from(doc.querySelectorAll("table tbody tr"));
        const out = [];
        const seen = new Set();
        for (const tr of taskRows) {
          const aIdx = tr.querySelector('td:first-child a[href*="/tasks/"]');
          const aTitle = tr.querySelector('td:nth-child(2) a[href*="/tasks/"]') || tr.querySelector('a[href*="/tasks/"]');
          const link = aTitle || aIdx;
          if (!link) continue;
          const m = (link.getAttribute("href") || "").match(/\/tasks\/([^/?#]+)/);
          if (!m) continue;
          const pid = m[1].toLowerCase();
          if (seen.has(pid)) continue;
          seen.add(pid);
          const idxTxt = aIdx ? (aIdx.textContent || "").trim().toUpperCase() : pid.split("_").pop().toUpperCase();
          const tTxt = (link.textContent || pid).trim();
          out.push({ id: pid, problem_index: idxTxt, title: idxTxt + ". " + tTxt });
        }
        return out;
      } catch (_) {
        return [];
      }
    }

    impBtn.addEventListener("click", async () => {
      const latestPayload = parseSubmissionsTable();
      impBtn.disabled = true;
      impMsg.textContent = "全問題取得・Diff推定中 (数秒)...";
      const allTasks = await fetchAllContestTasks();
      if (allTasks.length > 0) {
        const byId = {};
        for (const t of allTasks) byId[t.id] = t;
        for (const p of (latestPayload.problems || [])) {
          if (!byId[p.id]) byId[p.id] = p;
        }
        latestPayload.problems = Object.values(byId);
      }
      if (!latestPayload.submissions.length && !latestPayload.problems.length) {
        impBtn.disabled = false;
        impMsg.textContent = "取り込める提出・問題が見つかりません";
        impMsg.style.color = "#f87171";
        return;
      }
      chrome.runtime.sendMessage({ type: "IMPORT_CONTEST_SUBMISSIONS", payload: latestPayload }, resp => {
        impBtn.disabled = false;
        if (chrome.runtime.lastError || !resp || !resp.ok) {
          impMsg.textContent = (resp && resp.error) || "送信失敗";
          impMsg.style.color = "#f87171";
          return;
        }
        const estN = resp.estimated_count || 0;
        impMsg.textContent = `✓ 取込完了 (+${resp.added_submissions || 0}提出 / 全${resp.total_problems || latestPayload.problems.length}問 / 推定Diff ${estN}問)`;
        impMsg.style.color = "#4ade80";
      });
    });

    // Live WJ -> AC auto-detection on /submissions/me (auto-stop timer + auto-record AC + Today's Mission!)
    if (/^\/contests\/[^/]+\/submissions\/me\/?$/.test(location.pathname)) {
      const autoSeenAc = new Set();
      const observedWjSubs = new Set();
      let autoScanBusy = false;

      function parseAtCoderTimeMs(txt) {
        const s = String(txt || "").trim();
        const m1 = s.match(/^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})\s*([+-]\d{2}):?(\d{2})?$/);
        if (m1) return Date.parse(m1[1] + "T" + m1[2] + m1[3] + ":" + (m1[4] || "00"));
        const m2 = s.match(/^(\d{4})[-/](\d{2})[-/](\d{2})[ T](\d{2}:\d{2}:\d{2})$/);
        if (m2) return Date.parse(m2[1] + "-" + m2[2] + "-" + m2[3] + "T" + m2[4]);
        return NaN;
      }

      async function scanLiveAcRows() {
        if (autoScanBusy) return;
        autoScanBusy = true;
        try {
          const latestCount = parseSubmissionsTable().submissions.length;
          if (!impBtn.disabled) {
            impBtn.textContent = "🏆 振り返りに取込 (" + latestCount + "件)";
          }
          const res = await chrome.storage.local.get(["ac_coach_timers", "ac_coach_recent_ac"]);
          const tMap = (res && res.ac_coach_timers) || {};
          const recentAcMap = (res && res.ac_coach_recent_ac) || {};
          const activePids = Object.keys(tMap).filter(k => tMap[k] && (tMap[k].running || (tMap[k].accumSec || 0) > 0));
          if (!activePids.length) return;

          const rows = Array.from(document.querySelectorAll("table tbody tr"));
          const seenTopRowForPid = new Set();
          for (const tr of rows) {
            const taskA = tr.querySelector('a[href*="/tasks/"]');
            const tm = taskA ? (taskA.getAttribute("href") || "").match(/\/tasks\/([^/?#]+)/) : null;
            if (!tm) continue;
            const pid = tm[1].toLowerCase();
            // Only ever inspect the newest (topmost) submission row for each problem so old AC rows never wipe an active timer!
            if (seenTopRowForPid.has(pid)) continue;
            seenTopRowForPid.add(pid);

            if (!tMap[pid] || (!tMap[pid].running && !(tMap[pid].accumSec || 0))) continue;
            const subA = Array.from(tr.querySelectorAll('a[href*="/submissions/"]')).find(a => /\/submissions\/\d+(?:$|[?#])/.test(a.getAttribute("href") || ""));
            const subHref = subA ? (subA.getAttribute("href") || "") : "";
            const subId = (subHref.match(/\/submissions\/(\d+)/) || [])[1] || "";
            const labelTxts = Array.from(tr.querySelectorAll(".label")).map(l => (l.textContent || "").trim());
            const isWj = labelTxts.some(t => t === "WJ" || /^\d+\/\d+$/.test(t));
            if (isWj && subId) {
              observedWjSubs.add(subId);
              continue;
            }
            const isAc = labelTxts.some(t => t === "AC");
            if (!isAc) continue;

            const seenKey = pid + ":" + (subId || "ac");
            if (autoSeenAc.has(seenKey)) continue;
            if (subId && recentAcMap[pid] && String(recentAcMap[pid].subId || "") === subId) continue;

            const st = tMap[pid];
            const subMs = parseAtCoderTimeMs(tr.querySelector("time")?.textContent || "");
            const baseStartMs = st.firstStartEpochMs || st.startEpochMs || ((st.accumSec || 0) > 0 ? (Date.now() - (st.accumSec * 1000)) : 0);
            const watchedLiveTransition = Boolean(subId && observedWjSubs.has(subId));
            const validRecentTimestamp = !Number.isNaN(subMs) && baseStartMs > 0 && subMs >= (baseStartMs - 5000);
            if (!watchedLiveTransition && !validRecentTimestamp) continue;

            autoSeenAc.add(seenKey);
            const elapsedSec = st.running
              ? ((st.accumSec || 0) + Math.max(0, Math.floor((Date.now() - (st.startEpochMs || Date.now())) / 1000)))
              : (st.accumSec || 0);
            tMap[pid] = { running: false, accumSec: 0, startEpochMs: 0, firstStartEpochMs: 0 };
            try { await chrome.storage.local.set({ ac_coach_timers: tMap }); } catch (_) {}

            const mm = String(Math.floor(elapsedSec / 60)).padStart(2, "0");
            const ss = String(elapsedSec % 60).padStart(2, "0");
            const probTitle = (taskA.textContent || pid).trim();
            const probUrl = location.origin + "/contests/" + cid + "/tasks/" + pid;
            const autoLogId = "ext-solved-" + Date.now() + "-" + Math.floor(Math.random() * 1000);
            chrome.runtime.sendMessage(
              {
                type: "SAVE_SOLVED_QUICK",
                payload: {
                  id: autoLogId,
                  problem_id: pid,
                  title: probTitle,
                  problem_url: probUrl,
                  elapsed_sec: elapsedSec,
                },
              },
              async saveRes => {
                const canonId = (saveRes && saveRes.server_id) || autoLogId;
                const nowTs = Date.now();
                for (const k of Object.keys(recentAcMap)) {
                  if (!recentAcMap[k] || (nowTs - (recentAcMap[k].atMs || 0)) > 7200000) delete recentAcMap[k];
                }
                recentAcMap[pid] = { logId: canonId, elapsedSec, subId, atMs: nowTs };
                try { await chrome.storage.local.set({ ac_coach_recent_ac: recentAcMap }); } catch (_) {}

                const missionTxt = (saveRes && saveRes.updated_daily) ? " · 🎯 Today's Mission達成！" : "";
                impMsg.innerHTML = "";
                const txtNode = document.createTextNode("🎉 " + pid + " AC自動記録（" + mm + ":" + ss + "）" + missionTxt + " ");
                impMsg.appendChild(txtNode);
                if (subHref) {
                  const revA = document.createElement("a");
                  revA.href = (subHref.startsWith("http") ? subHref : (location.origin + subHref)) + "#coach-review";
                  revA.textContent = "🤖 AI講評を開く →";
                  revA.style.cssText = "display:inline-block;background:linear-gradient(135deg,#0284c7,#10b981);color:#fff;font-weight:700;text-decoration:none;padding:3px 9px;border-radius:6px;margin-left:4px;font-size:11.5px;";
                  impMsg.appendChild(revA);
                }
                const dashA = document.createElement("button");
                dashA.type = "button";
                dashA.textContent = "🏠 ダッシュボード";
                dashA.style.cssText = "background:rgba(30,41,59,0.95);border:1px solid rgba(148,163,184,0.35);color:#e2e8f0;border-radius:6px;padding:3px 8px;margin-left:5px;font-size:11.5px;font-weight:600;cursor:pointer;";
                dashA.addEventListener("click", () => {
                  try { chrome.runtime.sendMessage({ type: "OPEN_DASHBOARD" }); } catch (_) {}
                });
                impMsg.appendChild(dashA);
                impMsg.style.color = "#4ade80";
              }
            );
          }
        } catch (_) {
        } finally {
          autoScanBusy = false;
        }
      }

      scanLiveAcRows();
      const tbodyEl = document.querySelector("table tbody") || document.body;
      new MutationObserver(() => scanLiveAcRows()).observe(tbodyEl, { subtree: true, childList: true, characterData: true });
    }
    return;
  } else {
    return;
  }

  function detectLiveContest() {
    const timerEl = document.getElementById("fixed-server-timer");
    const timerTxt = timerEl ? (timerEl.textContent || "") : "";
    if (/残り|Remaining/i.test(timerTxt)) return true;
    const durationEl = document.querySelector(".contest-duration");
    if (durationEl && /開催中|Running/i.test(document.body.innerText.slice(0, 1200))) return true;
    return false;
  }
  const isLiveContest = detectLiveContest();

  const TIMER_KEY = "ac_coach_timers";
  const RECENT_AC_KEY = "ac_coach_recent_ac";
  const AUTO_TIMER_KEY = "ac_coach_auto_timer";
  const COLLAPSED_KEY = "ac_coach_bar_collapsed";
  let timerState = { running: false, accumSec: 0, startEpochMs: 0, firstStartEpochMs: 0 };
  let tickId = null;

  const host = document.createElement("div");
  host.id = "ac-coach-ext-host";
  host.style.cssText = "position:fixed;left:16px;bottom:16px;z-index:2147483000;";
  const shadow = host.attachShadow({ mode: "open" });

  const styleEl = document.createElement("style");
  styleEl.textContent = `
    * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Hiragino Sans", sans-serif; }
    .wrap { color: #e2e8f0; font-size: 13px; line-height: 1.45; }
    .bar {
      background: rgba(15, 23, 42, 0.96);
      border: 1px solid rgba(56, 189, 248, 0.45);
      border-radius: 12px;
      padding: 7px 10px;
      box-shadow: 0 12px 28px rgba(0, 0, 0, 0.45);
      display: flex;
      align-items: center;
      gap: 7px;
      backdrop-filter: blur(8px);
      transition: border-color 0.2s, background 0.2s;
    }
    .bar.flash-ok { border-color: #22c55e; background: rgba(6, 78, 59, 0.95); }
    .bar.hidden { display: none; }
    .pill-min {
      background: rgba(15, 23, 42, 0.72);
      border: 1px solid rgba(148, 163, 184, 0.32);
      color: #94a3b8;
      border-radius: 999px;
      padding: 5px 11px;
      font-size: 11.5px;
      font-weight: 600;
      cursor: pointer;
      box-shadow: 0 4px 12px rgba(0, 0, 0, 0.22);
      display: none;
      align-items: center;
      gap: 5px;
      opacity: 0.55;
      transition: opacity 0.2s, border-color 0.2s, color 0.2s, background 0.2s;
    }
    .pill-min:hover {
      opacity: 1;
      background: rgba(15, 23, 42, 0.94);
      border-color: rgba(56, 189, 248, 0.55);
      color: #e2e8f0;
    }
    .pill-min.show { display: inline-flex; }
    .pill-min.running {
      opacity: 0.92;
      background: rgba(15, 23, 42, 0.92);
      border-color: rgba(56, 189, 248, 0.65);
      color: #67e8f9;
      font-family: ui-monospace, SFMono-Regular, monospace;
    }
    .pill-min.paused {
      opacity: 0.85;
      background: rgba(15, 23, 42, 0.88);
      border-color: rgba(250, 204, 21, 0.45);
      color: #fde047;
      font-family: ui-monospace, SFMono-Regular, monospace;
    }
    .pid { font-family: ui-monospace, SFMono-Regular, monospace; font-weight: 700; color: #67e8f9; font-size: 12px; }
    .clock { font-family: ui-monospace, SFMono-Regular, monospace; font-weight: 700; font-size: 14px; color: #e2e8f0; min-width: 44px; text-align: center; }
    .btn {
      border: 1px solid rgba(148, 163, 184, 0.28);
      background: rgba(30, 41, 59, 0.9);
      color: #e2e8f0;
      border-radius: 8px;
      padding: 5px 9px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
    }
    .btn:hover { background: rgba(51, 65, 85, 0.95); }
    .btn:disabled { opacity: 0.55; cursor: not-allowed; }
    .btn-solved {
      background: linear-gradient(135deg, #10b981, #059669);
      border-color: transparent;
      color: #ecfdf5;
    }
    .btn-solved:hover { filter: brightness(1.08); }
    .btn-hint { border-color: rgba(250, 204, 21, 0.45); color: #fde047; }
    .btn-ghost { background: transparent; border-color: transparent; color: #94a3b8; padding: 4px 6px; }
    .btn-ghost:hover { color: #e2e8f0; background: rgba(148, 163, 184, 0.14); }
    .panel {
      position: absolute;
      left: 0;
      bottom: 52px;
      width: 390px;
      max-width: calc(100vw - 32px);
      background: #0f172a;
      border: 1px solid rgba(56, 189, 248, 0.45);
      border-radius: 12px;
      padding: 13px;
      box-shadow: 0 16px 36px rgba(0, 0, 0, 0.58);
      display: none;
    }
    .panel.open { display: block; }
    .panel-sm { width: 250px; padding: 10px; }
    .panel-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
    .panel-title { font-size: 13.5px; font-weight: 700; color: #f8fafc; }
    .chip-row { display: flex; flex-wrap: wrap; gap: 5px; margin-bottom: 9px; }
    .chip {
      border: 1px solid rgba(148, 163, 184, 0.3);
      background: rgba(30, 41, 59, 0.8);
      color: #cbd5e1;
      border-radius: 999px;
      padding: 4px 9px;
      font-size: 11.5px;
      cursor: pointer;
    }
    .chip.active { background: rgba(6, 182, 212, 0.25); border-color: #22d3ee; color: #cffafe; font-weight: 600; }
    .input, .textarea {
      width: 100%;
      background: #020617;
      border: 1px solid rgba(148, 163, 184, 0.35);
      border-radius: 8px;
      padding: 7px 9px;
      color: #f8fafc;
      font-size: 12.5px;
      margin-bottom: 8px;
    }
    .textarea { min-height: 76px; font-family: ui-monospace, SFMono-Regular, monospace; font-size: 11.5px; resize: vertical; }
    .sub { font-size: 11px; color: #94a3b8; margin-bottom: 6px; }
    .ai-box {
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid rgba(56, 189, 248, 0.35);
      border-radius: 8px;
      padding: 9px;
      font-size: 12px;
      color: #e2e8f0;
      white-space: pre-wrap;
      max-height: 210px;
      overflow-y: auto;
      margin-top: 8px;
      display: none;
    }
    .ai-box.show { display: block; }
    .toast {
      position: absolute;
      left: 0;
      bottom: 52px;
      background: rgba(16, 185, 129, 0.96);
      color: #fff;
      padding: 7px 12px;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 600;
      box-shadow: 0 8px 20px rgba(0,0,0,0.35);
      display: none;
      white-space: nowrap;
    }
    .toast.show { display: block; }
  `;

  const wrap = document.createElement("div");
  wrap.className = "wrap";
  const toastEl = document.createElement("div");
  toastEl.className = "toast";

  function showExtToast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(showExtToast._t);
    showExtToast._t = setTimeout(() => toastEl.classList.remove("show"), 3200);
  }

  function safeSendMessage(msg, cb) {
    try {
      if (typeof chrome === "undefined" || !chrome.runtime || !chrome.runtime.sendMessage) {
        showExtToast("⚠ 拡張機能が更新されました。ページを F5 で再読み込みしてください");
        if (cb) cb(null);
        return;
      }
      chrome.runtime.sendMessage(msg, res => {
        if (chrome.runtime.lastError) {
          showExtToast("⚠ 拡張機能が更新されました。ページを F5 で再読み込みしてください");
          if (cb) cb(null);
          return;
        }
        if (cb) cb(res);
      });
    } catch (_) {
      showExtToast("⚠ 拡張機能が更新されました。ページを F5 で再読み込みしてください");
      if (cb) cb(null);
    }
  }

  function getElapsedSec() {
    if (!timerState.running) return timerState.accumSec || 0;
    return (timerState.accumSec || 0) + Math.max(0, Math.floor((Date.now() - (timerState.startEpochMs || Date.now())) / 1000));
  }

  async function saveTimerState() {
    try {
      const res = await chrome.storage.local.get([TIMER_KEY]);
      const map = pruneTimerMap((res && res[TIMER_KEY]) || {});
      timerState.updatedAt = Date.now();
      map[problemId] = timerState;
      await chrome.storage.local.set({ [TIMER_KEY]: map });
    } catch (_) {}
  }

  const bar = document.createElement("div");
  bar.className = "bar";
  const pillBtn = document.createElement("button");
  pillBtn.type = "button";
  pillBtn.className = "pill-min";
  pillBtn.textContent = "Coach";
  pillBtn.title = "AtCoder Coach を開く";

  const pidSpan = document.createElement("span");
  pidSpan.className = "pid";
  pidSpan.textContent = detectedAcOnSub ? ("🎉 " + problemId) : problemId;

  const clockSpan = document.createElement("span");
  clockSpan.className = "clock";
  clockSpan.style.fontSize = "12px";
  clockSpan.style.color = "#94a3b8";
  clockSpan.textContent = "";

  const btnTimer = document.createElement("button");
  btnTimer.type = "button";
  btnTimer.className = "btn";
  btnTimer.textContent = "▶";
  btnTimer.title = "計測開始 / 一時停止";

  const btnReset = document.createElement("button");
  btnReset.type = "button";
  btnReset.className = "btn btn-ghost";
  btnReset.textContent = "↺";
  btnReset.title = "計測時間をリセット";

  const btnAcReview = document.createElement("button");
  btnAcReview.type = "button";
  btnAcReview.className = "btn btn-solved";
  btnAcReview.textContent = "✓ AC・講評";
  btnAcReview.title = "ACを記録してローカルコードをAI講評してもらう";

  const btnHint = document.createElement("button");
  btnHint.type = "button";
  btnHint.className = "btn btn-hint";
  btnHint.textContent = "💡 ヒント";
  btnHint.title = "詰まったときにAIヒントをもらう";
  if (isLiveContest) btnHint.style.display = "none";

  const btnLater = document.createElement("button");
  btnLater.type = "button";
  btnLater.className = "btn";
  btnLater.textContent = "⏭ また今度";
  btnLater.title = "今は解けない／解説ACとして復習リストへマーク";

  const btnGear = document.createElement("button");
  btnGear.type = "button";
  btnGear.className = "btn btn-ghost";
  btnGear.textContent = "⚙";
  btnGear.title = "設定・ダッシュボード";

  function formatElapsedMmSs(sec) {
    const s = Math.max(0, Math.floor(sec));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const r = s % 60;
    const mm = String(m).padStart(2, "0");
    const ss = String(r).padStart(2, "0");
    return h > 0 ? (h + ":" + mm + ":" + ss) : (mm + ":" + ss);
  }

  function renderClock() {
    const sec = getElapsedSec();
    const mmss = formatElapsedMmSs(sec);
    clockSpan.textContent = (timerState.running || sec > 0) ? mmss : "00:00";
    clockSpan.title = timerState.running ? ("計測中: " + mmss) : "計測タイマー（▶で開始）";
    btnTimer.textContent = timerState.running ? "⏸" : "▶";
    if (pillBtn.classList.contains("show")) {
      if (timerState.running) {
        pillBtn.textContent = "⏱ " + mmss;
        pillBtn.classList.add("running");
        pillBtn.classList.remove("paused");
        pillBtn.title = "計測中（クリックで AtCoder Coach を開く）";
      } else if (sec > 0) {
        pillBtn.textContent = "⏸ " + mmss;
        pillBtn.classList.remove("running");
        pillBtn.classList.add("paused");
        pillBtn.title = "一時停止中（クリックで AtCoder Coach を開く）";
      } else {
        pillBtn.textContent = "Coach";
        pillBtn.classList.remove("running", "paused");
        pillBtn.title = "AtCoder Coach を開く";
      }
    }
  }

  function startTick() {
    if (tickId) clearInterval(tickId);
    tickId = setInterval(renderClock, 1000);
    renderClock();
  }

  btnTimer.addEventListener("click", async () => {
    if (timerState.running) {
      timerState.accumSec = getElapsedSec();
      timerState.running = false;
    } else {
      const nowMs = Date.now();
      if (!timerState.firstStartEpochMs || (timerState.accumSec || 0) === 0) {
        timerState.firstStartEpochMs = nowMs;
      }
      timerState.startEpochMs = nowMs;
      timerState.running = true;
      startTick();
    }
    renderClock();
    await saveTimerState();
  });

  let resetArmed = false;
  let resetArmTimer = null;
  btnReset.addEventListener("click", async () => {
    if (getElapsedSec() >= 30 && !resetArmed) {
      resetArmed = true;
      btnReset.textContent = "リセット？";
      btnReset.style.color = "#fde047";
      clearTimeout(resetArmTimer);
      resetArmTimer = setTimeout(() => {
        resetArmed = false;
        btnReset.textContent = "↺";
        btnReset.style.color = "";
      }, 3000);
      return;
    }
    resetArmed = false;
    clearTimeout(resetArmTimer);
    btnReset.textContent = "↺";
    btnReset.style.color = "";
    if (tickId) { clearInterval(tickId); tickId = null; }
    timerState = { running: false, accumSec: 0, startEpochMs: 0, firstStartEpochMs: 0 };
    renderClock();
    await saveTimerState();
    showExtToast("↺ 計測時間をリセットしました");
  });

  // Settings Popover
  const gearPanel = document.createElement("div");
  gearPanel.className = "panel panel-sm";
  const SPOILER_KEY = "ac_coach_spoiler_guard";
  const autoLbl = document.createElement("label");
  autoLbl.style.cssText = "display:flex;align-items:center;gap:6px;font-size:12px;color:#cbd5e1;cursor:pointer;margin-bottom:6px;";
  const autoChk = document.createElement("input");
  autoChk.type = "checkbox";
  autoLbl.append(autoChk, document.createTextNode("ページを開いたら自動計測"));

  const spoilerLbl = document.createElement("label");
  spoilerLbl.style.cssText = "display:flex;align-items:center;gap:6px;font-size:12px;color:#cbd5e1;cursor:pointer;margin-bottom:8px;";
  const spoilerChk = document.createElement("input");
  spoilerChk.type = "checkbox";
  spoilerChk.checked = true;
  spoilerLbl.append(spoilerChk, document.createTextNode("計測中の解説ネタバレ防止"));
  spoilerChk.addEventListener("change", async () => {
    try { await chrome.storage.local.set({ [SPOILER_KEY]: spoilerChk.checked }); } catch (_) {}
    showExtToast(spoilerChk.checked ? "🔒 計測中の解説ネタバレ防止をONにしました" : "🔓 解説ネタバレ防止をOFFにしました");
  });

  const btnVscode = document.createElement("button");
  btnVscode.type = "button";
  btnVscode.className = "btn";
  btnVscode.style.cssText = "width:100%;margin-bottom:6px;text-align:left;";
  btnVscode.textContent = "💻 VS Code でこの問題を開く";
  btnVscode.addEventListener("click", () => {
    safeSendMessage({ type: "OPEN_VSCODE", payload: { problem_id: problemId } }, res => {
      if (res && res.ok) showExtToast("💻 VS Code を起動しました");
      else showExtToast((res && res.error) ? ("⚠ " + res.error) : "ローカルサーバー起動時のみ利用できます");
    });
  });

  const btnDash = document.createElement("button");
  btnDash.type = "button";
  btnDash.className = "btn";
  btnDash.style.cssText = "width:100%;margin-bottom:6px;text-align:left;";
  btnDash.textContent = "🏠 ダッシュボードを開く";
  btnDash.addEventListener("click", () => safeSendMessage({ type: "OPEN_DASHBOARD" }));

  const btnMin = document.createElement("button");
  btnMin.type = "button";
  btnMin.className = "btn btn-ghost";
  btnMin.style.cssText = "width:100%;text-align:left;";
  btnMin.textContent = "＿ バーを小さく折りたたむ";

  gearPanel.append(autoLbl, spoilerLbl, btnVscode, btnDash, btnMin);

  async function setCollapsed(collapsed, persist = true) {
    bar.classList.toggle("hidden", collapsed);
    pillBtn.classList.toggle("show", collapsed);
    if (collapsed) closeAllPanels();
    renderClock();
    if (persist) {
      try { await chrome.storage.local.set({ [COLLAPSED_KEY]: collapsed }); } catch (_) {}
    }
  }

  btnMin.addEventListener("click", () => setCollapsed(true, true));
  pillBtn.addEventListener("click", () => setCollapsed(false, true));

  autoChk.addEventListener("change", async () => {
    try { await chrome.storage.local.set({ [AUTO_TIMER_KEY]: autoChk.checked }); } catch (_) {}
    if (autoChk.checked && !timerState.running && taskMatch) {
      const nowMs = Date.now();
      if (!timerState.firstStartEpochMs || (timerState.accumSec || 0) === 0) {
        timerState.firstStartEpochMs = nowMs;
      }
      timerState.startEpochMs = nowMs;
      timerState.running = true;
      startTick();
      await saveTimerState();
    }
  });

  async function initBarState() {
    try {
      const res = await chrome.storage.local.get([TIMER_KEY, RECENT_AC_KEY, AUTO_TIMER_KEY, COLLAPSED_KEY, SPOILER_KEY]);
      const map = (res && res[TIMER_KEY]) || {};
      if (map[problemId]) timerState = map[problemId];
      const recentAcMap = (res && res[RECENT_AC_KEY]) || {};
      const recAc = recentAcMap[problemId];
      if (recAc && (Date.now() - (recAc.atMs || 0)) < 3600000) {
        autoRecordedAcInfo = recAc;
        if (recAc.logId) lastAcLogId = recAc.logId;
        if (recAc.elapsedSec > 0) lastAcElapsedSec = recAc.elapsedSec;
        if (!isLiveContest) {
          acConfirmReviewBtn.textContent = "🤖 AI講評して追記保存";
          acConfirmOnlyBtn.textContent = "💾 メモ・体感Diffを追記";
        }
        if (detectedAcOnSub) {
          const mmssRec = recAc.elapsedSec > 0 ? ("（所要 " + formatElapsedMmSs(recAc.elapsedSec) + "）") : "";
          updateAcGateUi(true, "✅ AC自動記録済" + mmssRec + " · 体感Diff・メモ・AI講評を追記統合できます");
        }
      }
      const autoOn = Boolean(res && res[AUTO_TIMER_KEY]);
      autoChk.checked = autoOn;
      spoilerChk.checked = (res && typeof res[SPOILER_KEY] === "boolean") ? res[SPOILER_KEY] : true;
      if (autoOn && taskMatch && !timerState.running && (timerState.accumSec || 0) === 0 && !autoRecordedAcInfo) {
        const nowMs = Date.now();
        timerState.firstStartEpochMs = nowMs;
        timerState.startEpochMs = nowMs;
        timerState.running = true;
        await saveTimerState();
      }
      const defaultCollapsed = (res && typeof res[COLLAPSED_KEY] === "boolean") ? res[COLLAPSED_KEY] : true;
      await setCollapsed(defaultCollapsed, false);
    } catch (_) {
      await setCollapsed(true, false);
    }
    if (timerState.running) startTick();
    else renderClock();
    if (subMatch && subMatch[2] && !detectedAcOnSub) {
      const jEl = document.getElementById("judge-status");
      if (jEl) {
        const obsSub = new MutationObserver(() => {
          if ((jEl.textContent || "").trim() === "AC") {
            detectedAcOnSub = true;
            pidSpan.textContent = "🎉 " + problemId;
            updateAcGateUi(true, "✅ この提出ページでACを確認済み");
            obsSub.disconnect();
          }
        });
        obsSub.observe(jEl, { subtree: true, childList: true, characterData: true });
      }
    }
    if (location.hash === "#coach-review") {
      await setCollapsed(false, false);
      closeAllPanels();
      acPanel.classList.add("open");
      if (!acVerifiedOnAtCoder) checkAtCoderAcStatus(true);
      try { history.replaceState(null, "", location.pathname + location.search); } catch (_) {}
    }
  }

  // 1. AC & Code Review Panel (one-cushion: paste code + felt-diff + memo -> record & save AI review to dashboard)
  const acPanel = document.createElement("div");
  acPanel.className = "panel";
  let acReviewBusy = false;
  let lastAcElapsedSec = 0;
  let lastAcLogId = "";
  let autoRecordedAcInfo = null;
  let acSelectedDelta = null;
  const acTags = new Set();
  let acVerifiedOnAtCoder = Boolean(detectedAcOnSub);
  let acCheckBusy = false;

  const acHead = document.createElement("div");
  acHead.className = "panel-head";
  const acTitle = document.createElement("div");
  acTitle.className = "panel-title";
  acTitle.textContent = "🎉 AC記録 & AIコード講評";
  const acX = document.createElement("button");
  acX.type = "button";
  acX.className = "btn btn-ghost";
  acX.textContent = "✕";
  acX.addEventListener("click", () => acPanel.classList.remove("open"));
  acHead.append(acTitle, acX);

  const acGateBox = document.createElement("div");
  acGateBox.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:6px;padding:6px 8px;border-radius:8px;margin-bottom:8px;font-size:11.5px;border:1px solid rgba(250,204,21,0.35);background:rgba(250,204,21,0.08);color:#fde047;";
  const acGateMsg = document.createElement("span");
  acGateMsg.textContent = acVerifiedOnAtCoder ? "✅ AtCoder上でAC提出を確認済み" : "🔒 AtCoder上でAC提出を確認中...";
  const acRecheckBtn = document.createElement("button");
  acRecheckBtn.type = "button";
  acRecheckBtn.className = "btn btn-ghost";
  acRecheckBtn.style.cssText = "font-size:11px;padding:2px 6px;";
  acRecheckBtn.textContent = "↻ AC再確認";
  acGateBox.append(acGateMsg, acRecheckBtn);

  const acLead = document.createElement("div");
  acLead.className = "sub";
  acLead.textContent = "AC確認後に実行すると、AC記録・Today's Mission達成・AI講評がまとめてダッシュボードへ保存されます。";

  const acMemoLabel = document.createElement("div");
  acMemoLabel.className = "sub";
  acMemoLabel.style.cssText = "margin-top:4px;margin-bottom:4px;font-weight:700;color:#e2e8f0;";
  acMemoLabel.textContent = "💬 考察・振り返りコメント（解法メモやAIに見てほしい点・複数行OK）";

  const acMemoIn = document.createElement("textarea");
  acMemoIn.className = "textarea";
  acMemoIn.style.cssText = "min-height:76px;font-family:system-ui,-apple-system,'Segoe UI',sans-serif;line-height:1.5;margin-bottom:8px;";
  acMemoIn.placeholder = "例：ヒント1を見てやったこと・実装で詰まった点・別解で気になる点など（複数行OK・任意）";
  acMemoIn.addEventListener("keydown", e => {
    if (e.key === "Enter" && (e.isComposing || e.keyCode === 229)) e.stopPropagation();
  });

  const acCodeLabel = document.createElement("div");
  acCodeLabel.className = "sub";
  acCodeLabel.style.cssText = "margin-top:2px;margin-bottom:4px;font-weight:700;color:#cbd5e1;";
  acCodeLabel.textContent = "💻 提出コード（任意・空欄ならローカル .cpp を自動参照）";
  const acCodeIn = document.createElement("textarea");
  acCodeIn.className = "textarea";
  acCodeIn.style.minHeight = "60px";
  acCodeIn.placeholder = "ここにACコードを貼り付け（提出ページなら自動入力・空欄ならローカル main.cpp 等を参照）";
  if (prefilledCode) acCodeIn.value = prefilledCode;

  const acTagLabel = document.createElement("div");
  acTagLabel.className = "sub";
  acTagLabel.textContent = "AC時の状況カテゴリ（任意・複数選択可）";
  const acTagRow = document.createElement("div");
  acTagRow.className = "chip-row";
  ["一発AC", "WAあり", "TLE/REあり", "時間が掛かった", "ヒント使用", "実装で詰まった", "考察で詰まった"].forEach(tg => {
    const c = document.createElement("button");
    c.type = "button";
    c.className = "chip";
    c.textContent = tg;
    c.addEventListener("click", () => {
      if (acTags.has(tg)) acTags.delete(tg);
      else acTags.add(tg);
      c.classList.toggle("active", acTags.has(tg));
    });
    acTagRow.appendChild(c);
  });

  const acDiffLabel = document.createElement("div");
  acDiffLabel.className = "sub";
  acDiffLabel.textContent = "体感Diff（任意・モデル校正に自動反映）";
  const acDiffRow = document.createElement("div");
  acDiffRow.className = "chip-row";
  [[-300, "かなり易 -300"], [-150, "やや易 -150"], [0, "妥当"], [150, "やや難 +150"], [300, "かなり難 +300"]].forEach(([dv, lbl]) => {
    const c = document.createElement("button");
    c.type = "button";
    c.className = "chip";
    c.textContent = lbl;
    c.addEventListener("click", () => {
      if (acSelectedDelta === dv) {
        acSelectedDelta = null;
        c.classList.remove("active");
      } else {
        acSelectedDelta = dv;
        acDiffRow.querySelectorAll(".chip").forEach(b => b.classList.remove("active"));
        c.classList.add("active");
      }
    });
    acDiffRow.appendChild(c);
  });

  const acActionRow = document.createElement("div");
  acActionRow.style.cssText = "display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px;";
  const acConfirmReviewBtn = document.createElement("button");
  acConfirmReviewBtn.type = "button";
  acConfirmReviewBtn.className = "btn btn-solved";
  acConfirmReviewBtn.style.flex = "1";
  acConfirmReviewBtn.textContent = isLiveContest ? "✓ ACを確定する" : "✓ AC記録 + AI講評";

  const acConfirmOnlyBtn = document.createElement("button");
  acConfirmOnlyBtn.type = "button";
  acConfirmOnlyBtn.className = "btn";
  acConfirmOnlyBtn.textContent = "✓ ACだけ記録";
  if (isLiveContest) acConfirmOnlyBtn.style.display = "none";

  const acCancelBtn = document.createElement("button");
  acCancelBtn.type = "button";
  acCancelBtn.className = "btn btn-ghost";
  acCancelBtn.textContent = "キャンセル";
  acCancelBtn.addEventListener("click", () => acPanel.classList.remove("open"));

  const acCopyPackBtn = document.createElement("button");
  acCopyPackBtn.type = "button";
  acCopyPackBtn.className = "btn";
  acCopyPackBtn.textContent = "📋 相談セットをコピー";
  acCopyPackBtn.title = "問題ID・URL・コード・メモを外部AIチャット用に整形コピー";
  acCopyPackBtn.addEventListener("click", async () => {
    const codeTxt = (acCodeIn.value.trim() || prefilledCode || "").trim();
    const memoTxt = acMemoIn.value.trim();
    const edCid = taskMatch ? taskMatch[1] : (subMatch ? subMatch[1] : problemId.split("_")[0]);
    const edUrl = location.origin + "/contests/" + edCid + "/tasks/" + problemId + "/editorial";
    const lines = [
      "以下のAtCoder AC済みコードを精密に講評してください（①良い点・計算量 ②潜在バグ・改善点 ③公式解説ベースのより簡潔な別解・1行教訓）。",
      "",
      "問題ID: " + problemId + (rawTitle ? (" (" + rawTitle + ")") : ""),
      "問題URL: " + problemUrl,
      "解説URL: " + edUrl,
    ];
    if (acTags.size) lines.push("AC時の状況カテゴリ: " + Array.from(acTags).join(", "));
    if (memoTxt) lines.push("", "【考察・振り返りコメント】", memoTxt);
    if (codeTxt) {
      lines.push("", "【ACコード】", "```cpp", codeTxt, "```");
    } else {
      lines.push("", "※コード未貼付（必要ならローカルの " + problemId + ".cpp を貼り付けてください）");
    }
    try {
      await navigator.clipboard.writeText(lines.join("\n"));
      showExtToast("📋 外部AI用の相談セットをコピーしました");
    } catch (_) {
      showExtToast("⚠ クリップボードへのコピーに失敗しました");
    }
  });
  acActionRow.append(acConfirmReviewBtn, acConfirmOnlyBtn, acCopyPackBtn, acCancelBtn);

  const acStatusEl = document.createElement("div");
  acStatusEl.style.cssText = "font-size:11.5px;color:#86efac;margin-bottom:6px;display:none;";

  const acMetaEl = document.createElement("div");
  acMetaEl.style.cssText = "font-size:11px;color:#94a3b8;margin-bottom:4px;line-height:1.45;display:none;";

  function formatAiResultMeta(prefix, res) {
    const parts = [prefix];
    const modelStr = (res && res.model) ? String(res.model) : "";
    const isLite = /lite/i.test(modelStr);
    if (modelStr) {
      parts.push(modelStr + (isLite ? " ※軽量モデル（無料枠切替）" : ""));
    }
    if (res && typeof res.used_editorial === "boolean") {
      parts.push(res.used_editorial ? "📖 解説参照済" : "⚠ 解説なし");
    }
    if (res && res.auto_loaded_file) parts.push("📂 " + res.auto_loaded_file);
    if (res && res.saved_to_log) parts.push("💾 保存済");
    return {
      text: parts.join(" · "),
      warn: isLite || (res && res.used_editorial === false),
    };
  }

  const acOutEl = document.createElement("div");
  acOutEl.className = "ai-box";

  const acFooterRow = document.createElement("div");
  acFooterRow.style.cssText = "display:none;gap:6px;margin-top:8px;";
  const acReRunBtn = document.createElement("button");
  acReRunBtn.type = "button";
  acReRunBtn.className = "btn";
  acReRunBtn.style.cssText = "flex:1;";
  acReRunBtn.textContent = "🔍 再講評・上書き";
  const acBackDashBtn = document.createElement("button");
  acBackDashBtn.type = "button";
  acBackDashBtn.className = "btn btn-solved";
  acBackDashBtn.textContent = "🏠 ダッシュボードへ →";
  acBackDashBtn.addEventListener("click", () => safeSendMessage({ type: "OPEN_DASHBOARD" }));
  acFooterRow.append(acReRunBtn, acBackDashBtn);

  function runAcCodeReview(elapsedSec, logId) {
    if (acReviewBusy) return;
    acReviewBusy = true;
    acConfirmReviewBtn.disabled = true;
    acReRunBtn.disabled = true;
    acMetaEl.style.color = "#94a3b8";
    acMetaEl.textContent = "🤖 ACコードを講評中（公式解説を確認しつつ分析しています）...";
    acMetaEl.style.display = "block";
    acOutEl.textContent = "⏳ 良かった点・反省点・公式解説との比較を分析しています...";
    acOutEl.classList.add("show");
    safeSendMessage(
      {
        type: "AI_FEEDBACK_REQUEST",
        payload: {
          problem_id: problemId,
          title: rawTitle,
          problem_url: problemUrl,
          hint_level: "review",
          symptom: "review",
          user_note: acMemoIn.value.trim() || "AC済みコードの良かった点・反省点・潜在バグ・より良い別解を講評してください",
          context_tags: Array.from(acTags),
          code_snippet: acCodeIn.value.trim() || prefilledCode,
          elapsed_sec: elapsedSec,
          save_to_log: true,
          log_id: logId || "",
        },
      },
      res => {
        acReviewBusy = false;
        acConfirmReviewBtn.disabled = false;
        acReRunBtn.disabled = false;
        acFooterRow.style.display = "flex";
        acReRunBtn.style.display = "inline-block";
        if (res && res.log_id) lastAcLogId = res.log_id;
        if (res && res.mode === "live" && res.feedback) {
          const metaInfo = formatAiResultMeta("🤖 AC講評", res);
          acMetaEl.textContent = metaInfo.text;
          acMetaEl.style.color = metaInfo.warn ? "#fde047" : "#7dd3fc";
          acOutEl.textContent = res.feedback;
          acOutEl.classList.add("show");
          showExtToast(res.saved_to_log ? "🤖 AI講評をダッシュボードへ保存しました" : "🤖 ACコード講評を表示しました");
        } else if (res && res.mode === "server_error") {
          acMetaEl.textContent = "⚠ 講評エラー";
          acOutEl.textContent = "⚠ サーバーエラー: " + (res.error || "応答に失敗しました");
        } else if (res && res.mode === "queued") {
          acMetaEl.textContent = "⚠ APIキー未設定";
          acOutEl.textContent = res.message || "GEMINI_API_KEY を設定するとその場で講評できます";
        } else {
          acMetaEl.textContent = "⚠ 講評エラー";
          acOutEl.textContent = "⚠ 講評を取得できませんでした（ローカルサーバーが起動しているか確認してください）";
        }
      }
    );
  }

  async function submitAcFlow(withAiReview) {
    if (acConfirmReviewBtn.disabled || acConfirmOnlyBtn.disabled) return;
    acConfirmReviewBtn.disabled = true;
    acConfirmOnlyBtn.disabled = true;

    const sec = getElapsedSec();
    if (sec > 0) lastAcElapsedSec = sec;
    else if (lastAcElapsedSec === 0 && autoRecordedAcInfo && autoRecordedAcInfo.elapsedSec > 0) {
      lastAcElapsedSec = autoRecordedAcInfo.elapsedSec;
    }
    if (tickId) { clearInterval(tickId); tickId = null; }
    timerState = { running: false, accumSec: 0, startEpochMs: 0, firstStartEpochMs: 0 };
    renderClock();
    await saveTimerState();

    const logId = lastAcLogId || ("ext-solved-" + Date.now() + "-" + Math.floor(Math.random() * 1000));
    lastAcLogId = logId;
    const mmss = lastAcElapsedSec > 0 ? ("（所要 " + formatElapsedMmSs(lastAcElapsedSec) + "）") : "";
    acStatusEl.textContent = autoRecordedAcInfo
      ? ("⏳ ACログへ追記統合しています" + mmss + "...")
      : ("⏳ ACを記録しています" + mmss + "...");
    acStatusEl.style.display = "block";

    safeSendMessage(
      {
        type: "SAVE_SOLVED_QUICK",
        payload: {
          id: logId,
          problem_id: problemId,
          title: rawTitle,
          problem_url: problemUrl,
          elapsed_sec: lastAcElapsedSec,
          tags: Array.from(acTags),
          memo: acMemoIn.value.trim(),
          felt_delta: acSelectedDelta,
        },
      },
      res => {
        acConfirmReviewBtn.disabled = false;
        acConfirmOnlyBtn.disabled = false;
        if (!res) return;
        const actualLogId = res.server_id || logId;
        lastAcLogId = actualLogId;
        bar.classList.add("flash-ok");
        setTimeout(() => bar.classList.remove("flash-ok"), 1800);
        const missionTag = res.updated_daily ? " · 🎯 Today's Mission達成！" : "";
        const feltTag = res.felt_saved ? " · 体感Diff反映" : "";
        if (res.syncedToServer) {
          acStatusEl.textContent = (res.merged ? "✓ 既存ACログへ統合更新しました" : "✓ ACを記録しました") + mmss + missionTag + feltTag;
          if (res.updated_daily) showExtToast("🎯 Today's Mission 達成を自動反映しました！");
        } else {
          const n = res.unsyncedCount || 1;
          acStatusEl.textContent = "✓ ACを蓄えました" + mmss + "（未反映 " + n + "件）";
        }
        if (withAiReview && !isLiveContest) {
          runAcCodeReview(lastAcElapsedSec, actualLogId);
        } else {
          acFooterRow.style.display = "flex";
          acReRunBtn.style.display = "none";
          if (isLiveContest) {
            acMetaEl.textContent = "🏁 本番コンテスト中はAI講評を無効化しています";
            acMetaEl.style.display = "block";
          }
        }
      }
    );
  }

  acConfirmReviewBtn.addEventListener("click", () => submitAcFlow(true));
  acConfirmOnlyBtn.addEventListener("click", () => submitAcFlow(false));
  acReRunBtn.addEventListener("click", () => runAcCodeReview(lastAcElapsedSec, lastAcLogId));
  function updateAcGateUi(verified, msg) {
    acVerifiedOnAtCoder = Boolean(verified);
    acConfirmReviewBtn.disabled = !acVerifiedOnAtCoder;
    acConfirmOnlyBtn.disabled = !acVerifiedOnAtCoder;
    if (acVerifiedOnAtCoder) {
      acGateBox.style.borderColor = "rgba(34,197,94,0.45)";
      acGateBox.style.background = "rgba(34,197,94,0.10)";
      acGateBox.style.color = "#86efac";
      acGateMsg.textContent = msg || "✅ AtCoder上でAC提出を確認済み（実行できます）";
    } else {
      acGateBox.style.borderColor = "rgba(250,204,21,0.38)";
      acGateBox.style.background = "rgba(250,204,21,0.08)";
      acGateBox.style.color = "#fde047";
      acGateMsg.textContent = msg || "🔒 AtCoder上でAC提出が未確認のためロック中（誤爆防止）。AC後に「↻ AC再確認」を押してください。";
    }
  }

  async function checkAtCoderAcStatus(fetchCodeIfEmpty = true) {
    if (detectedAcOnSub) {
      updateAcGateUi(true, "✅ この提出ページでACを確認済み");
      return true;
    }
    if (acCheckBusy) return acVerifiedOnAtCoder;
    const cidForCheck = taskMatch ? taskMatch[1] : (subMatch ? subMatch[1] : "");
    if (!cidForCheck || !problemId) {
      updateAcGateUi(false, "🔒 問題IDを判定できませんでした");
      return false;
    }
    acCheckBusy = true;
    acRecheckBtn.disabled = true;
    acGateMsg.textContent = "⏳ AtCoder上のAC提出を確認中...";
    try {
      const checkUrl = location.origin + "/contests/" + cidForCheck + "/submissions/me?f.Task=" + encodeURIComponent(problemId) + "&f.Status=AC";
      const r = await fetchWithTimeout(checkUrl, { credentials: "same-origin" });
      if (!r.ok || (r.url && r.url.includes("/login"))) {
        updateAcGateUi(false, "🔒 AtCoder にログインしてください（ログイン後に「↻ AC再確認」）");
        return false;
      }
      const html = await r.text();
      const doc = new DOMParser().parseFromString(html, "text/html");
      const subLinks = Array.from(doc.querySelectorAll('table tbody tr a[href*="/submissions/"]'));
      const acSubLink = subLinks.find(a => /\/submissions\/\d+(?:$|[?#])/.test(a.getAttribute("href") || ""));
      if (!acSubLink) {
        updateAcGateUi(false, "🔒 AtCoder上でこの問題のAC提出がまだありません（AC後に「↻ AC再確認」を押してください）");
        return false;
      }
      let extraMsg = "✅ AtCoder上でAC提出を確認済み";
      if (fetchCodeIfEmpty && !acCodeIn.value.trim()) {
        try {
          const subHref = acSubLink.getAttribute("href") || "";
          const subUrl = subHref.startsWith("http") ? subHref : (location.origin + subHref);
          const sr = await fetchWithTimeout(subUrl, { credentials: "same-origin" });
          if (sr.ok) {
            const sDoc = new DOMParser().parseFromString(await sr.text(), "text/html");
            const sCodeEl = sDoc.getElementById("submission-code");
            if (sCodeEl && (sCodeEl.textContent || "").trim()) {
              acCodeIn.value = (sCodeEl.textContent || "").slice(0, 24000);
              extraMsg = "✅ AC確認済・最新のACコードを自動読込しました";
            }
          }
        } catch (_) {}
      }
      updateAcGateUi(true, extraMsg);
      return true;
    } catch (_) {
      updateAcGateUi(false, "🔒 AC確認中にエラーが発生しました（「↻ AC再確認」を試してください）");
      return false;
    } finally {
      acCheckBusy = false;
      acRecheckBtn.disabled = false;
    }
  }

  acRecheckBtn.addEventListener("click", () => checkAtCoderAcStatus(true));
  updateAcGateUi(acVerifiedOnAtCoder);
  acPanel.append(acHead, acGateBox, acLead, acTagLabel, acTagRow, acDiffLabel, acDiffRow, acMemoLabel, acMemoIn, acCodeLabel, acCodeIn, acActionRow, acStatusEl, acMetaEl, acOutEl, acFooterRow);

  btnAcReview.addEventListener("click", () => {
    const open = !acPanel.classList.contains("open");
    closeAllPanels();
    if (open) {
      acPanel.classList.add("open");
      if (!acVerifiedOnAtCoder) checkAtCoderAcStatus(true);
    }
  });

  // 2. Hint Panel (for when stuck: stuck / wa / tle)
  const hintPanel = document.createElement("div");
  hintPanel.className = "panel";
  if (!isLiveContest) {
    const head = document.createElement("div");
    head.className = "panel-head";
    const t = document.createElement("div");
    t.className = "panel-title";
    t.textContent = "💡 AIヒント（詰まったとき）";
    const xBtn = document.createElement("button");
    xBtn.type = "button";
    xBtn.className = "btn btn-ghost";
    xBtn.textContent = "✕";
    xBtn.addEventListener("click", () => hintPanel.classList.remove("open"));
    head.append(t, xBtn);

    let sit = prefilledCode ? "wa" : "stuck";
    let currentLv = "lv1";

    const sitRow = document.createElement("div");
    sitRow.className = "chip-row";
    sitRow.style.marginBottom = "8px";
    [["stuck", "方針が立たない"], ["wa", "WAが取れない"], ["tle", "TLEする"]].forEach(([val, lbl]) => {
      const c = document.createElement("button");
      c.type = "button";
      c.className = "chip" + (val === sit ? " active" : "");
      c.textContent = lbl;
      c.addEventListener("click", () => {
        sit = val;
        sitRow.querySelectorAll(".chip").forEach(b => b.classList.remove("active"));
        c.classList.add("active");
      });
      sitRow.appendChild(c);
    });

    const noteIn = document.createElement("input");
    noteIn.className = "input";
    noteIn.placeholder = "聞きたいこと（空欄OK・ローカル.cpp自動読込）";

    const optDetails = document.createElement("details");
    optDetails.style.cssText = "margin-bottom:8px;font-size:11.5px;color:#94a3b8;";
    const optSummary = document.createElement("summary");
    optSummary.style.cssText = "cursor:pointer;user-select:none;margin-bottom:6px;";
    optSummary.textContent = "⚙ コードを手動貼付（省略時はローカル.cppを自動参照）";
    optDetails.appendChild(optSummary);

    const codeIn = document.createElement("textarea");
    codeIn.className = "textarea";
    codeIn.placeholder = "書いたコード（空欄ならローカルの " + problemId + ".cpp を自動読込）";
    if (prefilledCode) codeIn.value = prefilledCode;
    optDetails.append(codeIn);

    const aiMeta = document.createElement("div");
    aiMeta.style.cssText = "font-size:11px;color:#94a3b8;margin-top:6px;display:none;";

    const aiOut = document.createElement("div");
    aiOut.className = "ai-box";

    const stepRow = document.createElement("div");
    stepRow.style.cssText = "display:none;gap:6px;margin-top:8px;flex-wrap:wrap;";

    const btnRow = document.createElement("div");
    btnRow.style.cssText = "display:flex;gap:6px;";

    const sendBtn = document.createElement("button");
    sendBtn.type = "button";
    sendBtn.className = "btn btn-solved";
    sendBtn.style.flex = "1";
    sendBtn.textContent = "💡 まず最小ヒントをもらう（Lv1）";

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "btn";
    copyBtn.textContent = "📋";
    copyBtn.title = "質問文をコピー";

    copyBtn.addEventListener("click", async () => {
      const promptTxt = "問題: " + problemId + " (" + problemUrl + ")\n状況: " + sit + " / " + currentLv + "\nメモ: " + (noteIn.value || "(なし)") + (codeIn.value ? ("\n\nコード:\n" + codeIn.value) : "");
      try { await navigator.clipboard.writeText(promptTxt); showExtToast("📋 相談文をコピーしました"); } catch (_) {}
    });

    let aiBusy = false;
    let lv1GuardTimer = null;
    function requestHint(targetLv) {
      if (aiBusy) return;
      aiBusy = true;
      currentLv = targetLv;
      sendBtn.disabled = true;
      sendBtn.textContent = targetLv === "lv1" ? "最小ヒント取得中..." : (targetLv === "lv2" ? "Lv2ヒント取得中..." : "Lv3解説取得中...");
      stepRow.querySelectorAll("button").forEach(b => { b.disabled = true; });
      const sec = getElapsedSec();
      safeSendMessage(
        {
          type: "AI_FEEDBACK_REQUEST",
          payload: {
            problem_id: problemId,
            title: rawTitle,
            problem_url: problemUrl,
            hint_level: targetLv,
            symptom: sit,
            user_note: noteIn.value.trim() || ("[" + sit + "/" + targetLv + "] AIヒント依頼"),
            code_snippet: codeIn.value.trim(),
            elapsed_sec: sec,
          },
        },
        res => {
          aiBusy = false;
          sendBtn.disabled = false;
          sendBtn.textContent = "💡 まず最小ヒントをもらう（Lv1）";
          stepRow.querySelectorAll("button").forEach(b => { b.disabled = false; });
          if (res && res.mode === "live" && res.feedback) {
            if (lv1GuardTimer) { clearInterval(lv1GuardTimer); lv1GuardTimer = null; }
            aiOut.textContent = res.feedback;
            aiOut.classList.add("show");
            const lvTag = targetLv === "lv1" ? "Lv1 きっかけ" : (targetLv === "lv2" ? "Lv2 着眼点・反例" : "Lv3 原因特定・解法");
            const metaInfo = formatAiResultMeta("🤖 " + lvTag, res);
            aiMeta.textContent = metaInfo.text;
            aiMeta.style.color = metaInfo.warn ? "#fde047" : "#7dd3fc";
            aiMeta.style.display = "block";
            stepRow.innerHTML = "";
            if (targetLv === "lv1") {
              const shownAt = Date.now();
              const b2 = document.createElement("button");
              b2.type = "button";
              b2.className = "btn";
              b2.style.flex = "1";
              const updateGuardLabel = () => {
                const remMin = Math.ceil((180000 - (Date.now() - shownAt)) / 60000);
                if (remMin > 0) {
                  b2.textContent = "▶ もう少し具体的に（Lv2・あと" + remMin + "分推奨）";
                } else {
                  b2.textContent = "▶ もう少し具体的に（Lv2）";
                  if (lv1GuardTimer) { clearInterval(lv1GuardTimer); lv1GuardTimer = null; }
                }
              };
              updateGuardLabel();
              lv1GuardTimer = setInterval(updateGuardLabel, 15000);
              b2.addEventListener("click", () => requestHint("lv2"));
              const b3 = document.createElement("button");
              b3.type = "button";
              b3.className = "btn btn-ghost";
              b3.textContent = "Lv3 原因・解法";
              b3.addEventListener("click", () => requestHint("lv3"));
              stepRow.append(b2, b3);
              stepRow.style.display = "flex";
            } else if (targetLv === "lv2") {
              const b3 = document.createElement("button");
              b3.type = "button";
              b3.className = "btn";
              b3.style.flex = "1";
              b3.textContent = "▶ 原因・解法を見る（Lv3）";
              b3.addEventListener("click", () => requestHint("lv3"));
              stepRow.append(b3);
              stepRow.style.display = "flex";
            } else {
              stepRow.style.display = "none";
            }
            showExtToast("🤖 " + lvTag + " を表示しました");
          } else if (res && res.mode === "queued") {
            aiOut.textContent = res.message || "GEMINI_API_KEY を設定するとその場で即時返答できます";
            aiOut.classList.add("show");
          } else if (res && res.mode === "server_error") {
            aiOut.textContent = "⚠ サーバーエラー: " + (res.error || "応答に失敗しました");
            aiOut.classList.add("show");
            showExtToast("⚠ AI応答エラー（詳細はパネル参照）");
          } else {
            aiOut.textContent = "⚠ エラー: " + ((res && res.error) || "応答を取得できませんでした");
            aiOut.classList.add("show");
            showExtToast("⚠ AI応答エラー（詳細はパネル参照）");
          }
        }
      );
    }

    sendBtn.addEventListener("click", () => requestHint("lv1"));

    btnRow.append(sendBtn, copyBtn);
    hintPanel.append(head, sitRow, noteIn, optDetails, btnRow, aiMeta, aiOut, stepRow);
  }

  // 3. Later / Give-Up Panel (auto give-up + AI diagnosis of what was missing + save to retrospective)
  const laterPanel = document.createElement("div");
  laterPanel.className = "panel";
  (function buildLater() {
    const head = document.createElement("div");
    head.className = "panel-head";
    const t = document.createElement("div");
    t.className = "panel-title";
    t.textContent = "🏳 ギブアップ / 不足点診断（振り返りに蓄積）";
    const xBtn = document.createElement("button");
    xBtn.type = "button";
    xBtn.className = "btn btn-ghost";
    xBtn.textContent = "✕";
    xBtn.addEventListener("click", () => laterPanel.classList.remove("open"));
    head.append(t, xBtn);

    const lead = document.createElement("div");
    lead.className = "sub";
    lead.textContent = "ギブアップを確定すると「何が足りなかったか」をAI診断し、振り返りログへ自動蓄積します。";

    let laterStatus = "ギブアップ";
    const laterTags = new Set();

    const stRow = document.createElement("div");
    stRow.className = "chip-row";
    [["ギブアップ", "🏳 ギブアップ（未AC）"], ["解説AC", "📖 解説ACした"]].forEach(([val, lbl]) => {
      const c = document.createElement("button");
      c.type = "button";
      c.className = "chip" + (val === laterStatus ? " active" : "");
      c.textContent = lbl;
      c.addEventListener("click", () => {
        laterStatus = val;
        stRow.querySelectorAll(".chip").forEach(b => b.classList.remove("active"));
        c.classList.add("active");
      });
      stRow.appendChild(c);
    });

    const tagHint = document.createElement("div");
    tagHint.className = "sub";
    tagHint.textContent = "詰まり・状況カテゴリ（任意・複数選択可）";
    const tagRow = document.createElement("div");
    tagRow.className = "chip-row";
    ["考察漏れ", "考察が浮かばず", "実装で詰まった", "WAが取れない", "TLE/計算量", "コーナーケース", "時間切れ", "ヒント使用"].forEach(tg => {
      const c = document.createElement("button");
      c.type = "button";
      c.className = "chip";
      c.textContent = tg;
      c.addEventListener("click", () => {
        if (laterTags.has(tg)) laterTags.delete(tg);
        else laterTags.add(tg);
        c.classList.toggle("active", laterTags.has(tg));
      });
      tagRow.appendChild(c);
    });

    let laterSelectedDelta = null;
    const laterDiffHint = document.createElement("div");
    laterDiffHint.className = "sub";
    laterDiffHint.textContent = "体感Diff（任意）";
    const laterDiffRow = document.createElement("div");
    laterDiffRow.className = "chip-row";
    [[-300, "かなり易 -300"], [-150, "やや易 -150"], [0, "妥当"], [150, "やや難 +150"], [300, "かなり難 +300"]].forEach(([dv, lbl]) => {
      const c = document.createElement("button");
      c.type = "button";
      c.className = "chip";
      c.textContent = lbl;
      c.addEventListener("click", () => {
        if (laterSelectedDelta === dv) {
          laterSelectedDelta = null;
          c.classList.remove("active");
        } else {
          laterSelectedDelta = dv;
          laterDiffRow.querySelectorAll(".chip").forEach(b => b.classList.remove("active"));
          c.classList.add("active");
        }
      });
      laterDiffRow.appendChild(c);
    });

    const memoLabel = document.createElement("div");
    memoLabel.className = "sub";
    memoLabel.style.cssText = "margin-top:4px;margin-bottom:4px;font-weight:700;color:#e2e8f0;";
    memoLabel.textContent = "💬 考察・詰まりコメント（コードを書けなかった時も直接ここに記入OK）";

    const laterMemoIn = document.createElement("textarea");
    laterMemoIn.className = "textarea";
    laterMemoIn.style.cssText = "min-height:76px;font-family:system-ui,-apple-system,'Segoe UI',sans-serif;line-height:1.5;margin-bottom:8px;";
    laterMemoIn.placeholder = "例：どこまで考察できたか、どこで実装・証明が詰まったか（複数行OK・任意）";
    laterMemoIn.addEventListener("keydown", e => {
      if (e.key === "Enter" && (e.isComposing || e.keyCode === 229)) e.stopPropagation();
    });

    const codeLabel = document.createElement("div");
    codeLabel.className = "sub";
    codeLabel.style.cssText = "margin-top:2px;margin-bottom:4px;font-weight:700;color:#cbd5e1;";
    codeLabel.textContent = "💻 途中コード（任意・空欄ならローカル .cpp を自動参照）";

    const laterCodeIn = document.createElement("textarea");
    laterCodeIn.className = "textarea";
    laterCodeIn.style.minHeight = "60px";
    laterCodeIn.placeholder = "途中コードがあれば貼り付け（コードが無い場合は空欄のままでOK）";
    if (prefilledCode) laterCodeIn.value = prefilledCode;

    const laterEdDetails = document.createElement("details");
    laterEdDetails.style.cssText = "margin-bottom:8px;font-size:11.5px;color:#94a3b8;";
    const laterEdSummary = document.createElement("summary");
    laterEdSummary.style.cssText = "cursor:pointer;user-select:none;margin-bottom:5px;";
    laterEdSummary.textContent = "📖 公式解説テキストを手動貼付（任意）";
    const laterEditorialIn = document.createElement("textarea");
    laterEditorialIn.className = "textarea";
    laterEditorialIn.style.minHeight = "60px";
    laterEditorialIn.placeholder = "公式解説の本文を貼り付けると最優先で参照して差分診断します（空欄ならAtCoderから自動取得）";
    laterEdDetails.append(laterEdSummary, laterEditorialIn);

    const laterStatusEl = document.createElement("div");
    laterStatusEl.style.cssText = "font-size:11.5px;color:#fde047;margin-top:6px;display:none;";
    const laterMetaEl = document.createElement("div");
    laterMetaEl.style.cssText = "font-size:11px;color:#94a3b8;margin-top:5px;line-height:1.45;display:none;";
    const laterOutEl = document.createElement("div");
    laterOutEl.className = "ai-box";

    const btnRow = document.createElement("div");
    btnRow.style.cssText = "display:flex;gap:6px;flex-wrap:wrap;";
    const diagBtn = document.createElement("button");
    diagBtn.type = "button";
    diagBtn.className = "btn btn-solved";
    diagBtn.style.flex = "1";
    diagBtn.textContent = isLiveContest ? "🏳 ギブアップを記録" : "🏳 ギブアップ & 不足点をAI診断";
    const saveOnlyBtn = document.createElement("button");
    saveOnlyBtn.type = "button";
    saveOnlyBtn.className = "btn";
    saveOnlyBtn.textContent = "⏭ メモだけ保存";
    if (isLiveContest) saveOnlyBtn.style.display = "none";

    const laterCopyPackBtn = document.createElement("button");
    laterCopyPackBtn.type = "button";
    laterCopyPackBtn.className = "btn";
    laterCopyPackBtn.textContent = "📋 相談セットをコピー";
    laterCopyPackBtn.title = "問題ID・URL・途中コード/考察コメント・メモを外部AIチャット用に整形コピー";
    laterCopyPackBtn.addEventListener("click", async () => {
      const codeTxt = (laterCodeIn.value.trim() || prefilledCode || "").trim();
      const memoTxt = laterMemoIn.value.trim();
      const edManual = laterEditorialIn.value.trim();
      const edCid = taskMatch ? taskMatch[1] : (subMatch ? subMatch[1] : problemId.split("_")[0]);
      const edUrl = location.origin + "/contests/" + edCid + "/tasks/" + problemId + "/editorial";
      const lines = [
        "以下のAtCoder問題でギブアップしました。考察・詰まりコメントと途中コードを精読し、①どこまで正しく見えていたか ②正解まであと一歩、何が足りなかったか（差分のみ） ③次回のための1行ルール を診断してください。",
        "",
        "問題ID: " + problemId + (rawTitle ? (" (" + rawTitle + ")") : ""),
        "問題URL: " + problemUrl,
        "解説URL: " + edUrl,
        "ステータス: " + laterStatus + (laterTags.size ? (" / タグ: " + Array.from(laterTags).join(", ")) : ""),
      ];
      if (memoTxt) lines.push("", "【考察・詰まりコメント】", memoTxt);
      if (edManual) lines.push("", "【公式解説メモ】", edManual);
      if (codeTxt) {
        lines.push("", "【途中コード】", "```cpp", codeTxt, "```");
      } else {
        lines.push("", "※途中コード未貼付（必要ならローカルの " + problemId + ".cpp を貼り付けてください）");
      }
      try {
        await navigator.clipboard.writeText(lines.join("\n"));
        showExtToast("📋 外部AI用の相談セットをコピーしました");
      } catch (_) {
        showExtToast("⚠ クリップボードへのコピーに失敗しました");
      }
    });
    btnRow.append(diagBtn, saveOnlyBtn, laterCopyPackBtn);

    async function runGiveUp(withAiDiag) {
      if (diagBtn.disabled || saveOnlyBtn.disabled) return;
      diagBtn.disabled = true;
      saveOnlyBtn.disabled = true;
      const sec = getElapsedSec();
      const timeTag = sec > 0 ? "[所要" + Math.max(1, Math.round(sec / 60)) + "分] " : "";
      const rawMemo = laterMemoIn.value.trim();
      const fullMemo = timeTag + (rawMemo || (laterStatus === "解説AC" ? "解説AC" : "ギブアップ（解けなかった）"));
      if (tickId) { clearInterval(tickId); tickId = null; }
      timerState = { running: false, accumSec: 0, startEpochMs: 0, firstStartEpochMs: 0 };
      renderClock();
      await saveTimerState();

      const logId = "ext-giveup-" + Date.now() + "-" + Math.floor(Math.random() * 1000);
      laterStatusEl.textContent = "⏳ 振り返りへ記録しています...";
      laterStatusEl.style.display = "block";

      function renderLaterStatusWithLinks(mainText, edHref) {
        laterStatusEl.innerHTML = "";
        laterStatusEl.appendChild(document.createTextNode(mainText + " "));
        const edLink = document.createElement("a");
        edLink.href = edHref;
        edLink.textContent = "📖 解説を見る →";
        edLink.style.cssText = "color:#38bdf8;font-weight:700;text-decoration:underline;margin-left:4px;";
        laterStatusEl.appendChild(edLink);
        const dashBtn = document.createElement("button");
        dashBtn.type = "button";
        dashBtn.className = "btn btn-ghost";
        dashBtn.style.cssText = "font-size:11px;padding:2px 6px;margin-left:4px;";
        dashBtn.textContent = "🏠 ダッシュボード";
        dashBtn.addEventListener("click", () => safeSendMessage({ type: "OPEN_DASHBOARD" }));
        laterStatusEl.appendChild(dashBtn);
      }

      safeSendMessage(
        {
          type: "SAVE_QUICK_REVIEW",
          payload: {
            id: logId,
            problem_id: problemId,
            title: rawTitle,
            problem_url: problemUrl,
            status: laterStatus,
            tags: Array.from(laterTags),
            memo: fullMemo,
            prevention: "",
            elapsed_sec: sec,
            felt_delta: laterSelectedDelta,
            code_snippet: laterCodeIn.value.trim() || prefilledCode,
            send_ai: false,
          },
        },
        res => {
          if (!res) {
            diagBtn.disabled = false;
            saveOnlyBtn.disabled = false;
            return;
          }
          const actualLogId = res.server_id || logId;
          const feltTag = res.felt_saved ? " · 体感Diff反映" : "";
          const retryTag = res.retry_scheduled ? (" · 🔁 " + (res.retry_due_date ? (res.retry_due_date + " 再挑戦予約") : "7日後再挑戦予約")) : "";
          const edCid = taskMatch ? taskMatch[1] : (subMatch ? subMatch[1] : problemId.split("_")[0]);
          const edHref = location.origin + "/contests/" + edCid + "/tasks/" + problemId + "/editorial#coach-giveup";
          renderLaterStatusWithLinks((laterStatus === "解説AC" ? "📖 解説ACを記録しました" : "🏳 ギブアップを振り返りへ保存しました") + feltTag + retryTag, edHref);
          if (!withAiDiag || isLiveContest) {
            diagBtn.disabled = false;
            saveOnlyBtn.disabled = false;
            showExtToast("🏳 振り返りログへ保存しました");
            return;
          }
          laterMetaEl.style.color = "#94a3b8";
          laterMetaEl.textContent = "🤖 公式解説を取得し、考察との差分を診断中...";
          laterMetaEl.style.display = "block";
          laterOutEl.textContent = "⏳ 途中コード・コメントと公式解説の差分を分析中...";
          laterOutEl.classList.add("show");
          safeSendMessage(
            {
              type: "AI_FEEDBACK_REQUEST",
              payload: {
                problem_id: problemId,
                title: rawTitle,
                problem_url: problemUrl,
                hint_level: "giveup",
                symptom: "giveup",
                user_note: rawMemo || ("ステータス: " + laterStatus),
                context_tags: Array.from(laterTags),
                code_snippet: laterCodeIn.value.trim() || prefilledCode,
                editorial_text: laterEditorialIn.value.trim(),
                elapsed_sec: sec,
                save_to_log: true,
                log_id: actualLogId,
              },
            },
            aiRes => {
              diagBtn.disabled = false;
              saveOnlyBtn.disabled = false;
              if (aiRes && aiRes.mode === "live" && aiRes.feedback) {
                const metaInfo = formatAiResultMeta("🏳 差分診断", aiRes);
                laterMetaEl.textContent = metaInfo.text;
                laterMetaEl.style.color = metaInfo.warn ? "#fde047" : "#7dd3fc";
                laterMetaEl.style.display = "block";
                laterOutEl.textContent = aiRes.feedback;
                renderLaterStatusWithLinks("🏳 ギブアップ＆AI不足点診断を振り返りへ保存しました" + feltTag + retryTag, edHref);
                showExtToast("🏳 不足点診断を振り返りへ保存しました");
              } else {
                laterMetaEl.style.color = "#fca5a5";
                laterMetaEl.textContent = "⚠ AI診断エラー";
                laterMetaEl.style.display = "block";
                laterOutEl.textContent = "⚠ AI診断を取得できませんでした（ギブアップ記録自体は保存済みです）: " + ((aiRes && aiRes.error) || "");
              }
            }
          );
        }
      );
    }

    diagBtn.addEventListener("click", () => runGiveUp(true));
    saveOnlyBtn.addEventListener("click", () => runGiveUp(false));
    laterPanel.append(head, lead, stRow, tagHint, tagRow, laterDiffHint, laterDiffRow, memoLabel, laterMemoIn, codeLabel, laterCodeIn, laterEdDetails, btnRow, laterStatusEl, laterMetaEl, laterOutEl);
  })();

  function closeAllPanels() {
    acPanel.classList.remove("open");
    hintPanel.classList.remove("open");
    laterPanel.classList.remove("open");
    gearPanel.classList.remove("open");
  }

  if (!isLiveContest) {
    btnHint.addEventListener("click", () => {
      const open = !hintPanel.classList.contains("open");
      closeAllPanels();
      if (open) hintPanel.classList.add("open");
    });
  }
  btnLater.addEventListener("click", () => {
    const open = !laterPanel.classList.contains("open");
    closeAllPanels();
    if (open) laterPanel.classList.add("open");
  });
  btnGear.addEventListener("click", () => {
    const open = !gearPanel.classList.contains("open");
    closeAllPanels();
    if (open) gearPanel.classList.add("open");
  });

  const btnMinBar = document.createElement("button");
  btnMinBar.type = "button";
  btnMinBar.className = "btn btn-ghost";
  btnMinBar.textContent = "＿";
  btnMinBar.title = "バーを折りたたむ（計測中の時間は表示したまま）";
  btnMinBar.addEventListener("click", () => setCollapsed(true, true));
  bar.append(pidSpan, clockSpan, btnTimer, btnReset, btnAcReview, btnHint, btnLater, btnGear, btnMinBar);
  wrap.append(acPanel, hintPanel, laterPanel, gearPanel, bar, pillBtn, toastEl);
  shadow.append(styleEl, wrap);
  document.body.appendChild(host);
  initBarState();
})();
