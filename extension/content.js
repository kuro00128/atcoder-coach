(function () {
  if (document.getElementById("ac-coach-ext-host")) return;

  const taskMatch = location.pathname.match(/^\/contests\/([^/]+)\/tasks\/([^/]+)/);
  const subMatch = location.pathname.match(/^\/contests\/([^/]+)\/submissions(?:\/(\d+))?/);
  if (!taskMatch && !subMatch) return;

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
  const AUTO_TIMER_KEY = "ac_coach_auto_timer";
  const COLLAPSED_KEY = "ac_coach_bar_collapsed";
  let timerState = { running: false, accumSec: 0, startEpochMs: 0 };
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
      const map = (res && res[TIMER_KEY]) || {};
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

  const btnSolved = document.createElement("button");
  btnSolved.type = "button";
  btnSolved.className = "btn btn-solved";
  btnSolved.textContent = detectedAcOnSub ? "✓ 解いたとして記録" : "✓ 解いた！";
  btnSolved.title = "ワンクリックで拡張機能に蓄える（更新時にまとめて反映）";

  const btnQr = document.createElement("button");
  btnQr.type = "button";
  btnQr.className = "btn";
  btnQr.textContent = "📝 振り返り";
  btnQr.title = "詰まった原因・解説ACメモを残す";

  const btnHint = document.createElement("button");
  btnHint.type = "button";
  btnHint.className = "btn btn-hint";
  btnHint.textContent = "💡 AI相談";
  if (isLiveContest) btnHint.style.display = "none";

  const btnGear = document.createElement("button");
  btnGear.type = "button";
  btnGear.className = "btn btn-ghost";
  btnGear.textContent = "⚙";
  btnGear.title = "設定・ダッシュボード";

  function formatQuietElapsed(sec) {
    const m = Math.floor(sec / 60);
    if (m < 5) return "";
    return "~" + (Math.floor(m / 5) * 5) + "m";
  }

  function renderClock() {
    const sec = getElapsedSec();
    const quiet = formatQuietElapsed(sec);
    clockSpan.textContent = quiet || (timerState.running ? "計測中" : "");
    clockSpan.title = "経過目安（5分刻み・秒数は非表示でバックグラウンド計測）";
    btnTimer.textContent = timerState.running ? "⏸" : "▶";
    if (pillBtn.classList.contains("show")) {
      pillBtn.textContent = "Coach";
      pillBtn.title = "AtCoder Coach を開く" + (quiet ? ("（目安 " + quiet + "）") : "");
    }
  }

  function startTick() {
    if (tickId) clearInterval(tickId);
    tickId = setInterval(renderClock, 5000);
    renderClock();
  }

  btnTimer.addEventListener("click", async () => {
    if (timerState.running) {
      timerState.accumSec = getElapsedSec();
      timerState.running = false;
    } else {
      timerState.startEpochMs = Date.now();
      timerState.running = true;
      startTick();
    }
    renderClock();
    await saveTimerState();
  });

  btnSolved.addEventListener("click", async () => {
    if (btnSolved.disabled) return;
    btnSolved.disabled = true;
    const sec = getElapsedSec();
    timerState = { running: false, accumSec: 0, startEpochMs: 0 };
    renderClock();
    await saveTimerState();
    safeSendMessage(
      {
        type: "SAVE_SOLVED_QUICK",
        payload: {
          problem_id: problemId,
          title: rawTitle,
          problem_url: problemUrl,
          elapsed_sec: sec,
        },
      },
      res => {
        btnSolved.disabled = false;
        if (!res) return;
        bar.classList.add("flash-ok");
        setTimeout(() => bar.classList.remove("flash-ok"), 1800);
        if (res && res.syncedToServer) {
          showExtToast("✓ 記録しました！（ダッシュボードへ即時反映済）");
        } else {
          const n = (res && res.unsyncedCount) || 1;
          showExtToast("✓ 蓄えました！（未反映 " + n + "件・あとでまとめて更新）");
        }
      }
    );
  });

  // Settings Popover
  const gearPanel = document.createElement("div");
  gearPanel.className = "panel panel-sm";
  const autoLbl = document.createElement("label");
  autoLbl.style.cssText = "display:flex;align-items:center;gap:6px;font-size:12px;color:#cbd5e1;cursor:pointer;margin-bottom:8px;";
  const autoChk = document.createElement("input");
  autoChk.type = "checkbox";
  autoLbl.append(autoChk, document.createTextNode("ページを開いたら自動計測"));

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

  gearPanel.append(autoLbl, btnVscode, btnDash, btnMin);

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
      timerState.startEpochMs = Date.now();
      timerState.running = true;
      startTick();
      await saveTimerState();
    }
  });

  async function initBarState() {
    try {
      const res = await chrome.storage.local.get([TIMER_KEY, AUTO_TIMER_KEY, COLLAPSED_KEY]);
      const map = (res && res[TIMER_KEY]) || {};
      if (map[problemId]) timerState = map[problemId];
      const autoOn = Boolean(res && res[AUTO_TIMER_KEY]);
      autoChk.checked = autoOn;
      if (autoOn && taskMatch && !timerState.running && (timerState.accumSec || 0) === 0) {
        timerState.startEpochMs = Date.now();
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
  }

  // AI Feedback / Hint Panel
  const hintPanel = document.createElement("div");
  hintPanel.className = "panel";
  if (!isLiveContest) {
    const head = document.createElement("div");
    head.className = "panel-head";
    const t = document.createElement("div");
    t.className = "panel-title";
    t.textContent = "💡 AIフィードバック・相談";
    const xBtn = document.createElement("button");
    xBtn.type = "button";
    xBtn.className = "btn btn-ghost";
    xBtn.textContent = "✕";
    xBtn.addEventListener("click", () => hintPanel.classList.remove("open"));
    head.append(t, xBtn);

    let sit = prefilledCode ? "wa" : "stuck";
    let currentLv = "lv1";

    const noteIn = document.createElement("input");
    noteIn.className = "input";
    noteIn.placeholder = "聞きたいこと（空欄のままでもOK・ローカル.cpp自動読込）";

    const optDetails = document.createElement("details");
    optDetails.style.cssText = "margin-bottom:8px;font-size:11.5px;color:#94a3b8;";
    const optSummary = document.createElement("summary");
    optSummary.style.cssText = "cursor:pointer;user-select:none;margin-bottom:6px;";
    optSummary.textContent = "⚙ 状況・コードを手動指定（省略時はローカル.cppを自動参照）";
    optDetails.appendChild(optSummary);

    const sitRow = document.createElement("div");
    sitRow.className = "chip-row";
    [["stuck", "方針が立たない"], ["wa", "WAが取れない"], ["tle", "TLEする"], ["review", "ACコード講評"]].forEach(([val, lbl]) => {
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

    const codeIn = document.createElement("textarea");
    codeIn.className = "textarea";
    codeIn.placeholder = "書いたコード（空欄ならローカルの " + problemId + ".cpp を自動読込）";
    if (prefilledCode) codeIn.value = prefilledCode;
    optDetails.append(sitRow, codeIn);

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
            user_note: noteIn.value.trim() || ("[" + sit + "/" + targetLv + "] AIフィードバック依頼"),
            code_snippet: codeIn.value.trim(),
            elapsed_sec: sec,
          },
        },
        res => {
          aiBusy = false;
          sendBtn.disabled = false;
          sendBtn.textContent = "💡 最小ヒントをもらう（Lv1）";
          stepRow.querySelectorAll("button").forEach(b => { b.disabled = false; });
          if (res && res.mode === "live" && res.feedback) {
            if (lv1GuardTimer) { clearInterval(lv1GuardTimer); lv1GuardTimer = null; }
            aiOut.textContent = res.feedback;
            aiOut.classList.add("show");
            const lvTag = targetLv === "lv1" ? "Lv1 きっかけ" : (targetLv === "lv2" ? "Lv2 着眼点・反例" : "Lv3 原因特定・解法");
            const fileTag = res.auto_loaded_file ? (" · 📂 " + res.auto_loaded_file + " を自動参照") : "";
            aiMeta.textContent = "🤖 " + lvTag + fileTag;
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
            aiOut.textContent = res.message || "AI相談メモに保存しました（GEMINI_API_KEYを設定するとその場で即時返答できます）";
            aiOut.classList.add("show");
            showExtToast("🤖 AI相談メモに保存しました");
          } else if (res && res.mode === "server_error") {
            aiOut.textContent = "⚠ サーバーエラー: " + (res.error || "応答に失敗しました");
            aiOut.classList.add("show");
            showExtToast("⚠ AI応答エラー（詳細はパネル参照）");
          } else if (res && res.mode === "offline_queued") {
            showExtToast("✓ 相談メモに蓄えました（更新時にまとめて反映）");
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
    hintPanel.append(head, noteIn, optDetails, btnRow, aiMeta, aiOut, stepRow);
  }

  // Quick Review Panel (for struggles / editorial AC)
  const qrPanel = document.createElement("div");
  qrPanel.className = "panel";
  (function buildQr() {
    const head = document.createElement("div");
    head.className = "panel-head";
    const t = document.createElement("div");
    t.className = "panel-title";
    t.textContent = "📝 振り返りメモ（詰まり・解説AC）";
    const xBtn = document.createElement("button");
    xBtn.type = "button";
    xBtn.className = "btn btn-ghost";
    xBtn.textContent = "✕";
    xBtn.addEventListener("click", () => qrPanel.classList.remove("open"));
    head.append(t, xBtn);

    let qrStatus = "解説AC";
    const qrTags = new Set();

    const tagHint = document.createElement("div");
    tagHint.className = "sub";
    tagHint.textContent = "主因タグ（複数選択可）";

    const stRow = document.createElement("div");
    stRow.className = "chip-row";
    [["AC済", "✓ 苦戦してAC"], ["解説AC", "📖 解説AC"], ["復習中", "⏳ 未AC・撤退"]].forEach(([val, lbl]) => {
      const c = document.createElement("button");
      c.type = "button";
      c.className = "chip" + (val === qrStatus ? " active" : "");
      c.textContent = lbl;
      c.addEventListener("click", () => {
        qrStatus = val;
        stRow.querySelectorAll(".chip").forEach(b => b.classList.remove("active"));
        c.classList.add("active");
      });
      stRow.appendChild(c);
    });

    const tagRow = document.createElement("div");
    tagRow.className = "chip-row";
    ["考察漏れ", "実装バグ", "コーナーケース", "時間配分", "典型不足"].forEach(tg => {
      const c = document.createElement("button");
      c.type = "button";
      c.className = "chip";
      c.textContent = tg;
      c.addEventListener("click", () => {
        if (qrTags.has(tg)) qrTags.delete(tg);
        else qrTags.add(tg);
        c.classList.toggle("active", qrTags.has(tg));
      });
      tagRow.appendChild(c);
    });

    const memoIn = document.createElement("input");
    memoIn.className = "input";
    memoIn.placeholder = "1行教訓（例: 後ろからDPに気づけず20分溶かした）";
    memoIn.addEventListener("keydown", e => {
      if (e.key === "Enter" && (e.isComposing || e.keyCode === 229)) e.preventDefault();
    });

    const aiLabel = document.createElement("label");
    aiLabel.style.cssText = "display:flex;align-items:center;gap:6px;font-size:11.5px;color:#cbd5e1;margin-bottom:9px;cursor:pointer;";
    const aiChk = document.createElement("input");
    aiChk.type = "checkbox";
    aiLabel.append(aiChk, document.createTextNode("🤖 AI相談メモにも送る"));

    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn btn-solved";
    saveBtn.style.width = "100%";
    saveBtn.textContent = "✓ 振り返りを保存";
    saveBtn.addEventListener("click", async () => {
      if (saveBtn.disabled) return;
      saveBtn.disabled = true;
      const sec = getElapsedSec();
      const timeTag = sec > 0 ? "[所要" + Math.max(1, Math.round(sec / 60)) + "分] " : "";
      const rawMemo = memoIn.value.trim();
      const fullMemo = timeTag + (rawMemo || qrStatus);
      if (timerState.running) {
        timerState = { running: false, accumSec: 0, startEpochMs: 0 };
        renderClock();
        await saveTimerState();
      }
      safeSendMessage(
        {
          type: "SAVE_QUICK_REVIEW",
          payload: {
            problem_id: problemId,
            title: rawTitle,
            problem_url: problemUrl,
            status: qrStatus,
            tags: Array.from(qrTags),
            memo: fullMemo,
            prevention: rawMemo,
            elapsed_sec: sec,
            code_snippet: prefilledCode,
            send_ai: aiChk.checked,
          },
        },
        res => {
          saveBtn.disabled = false;
          if (!res) return;
          qrPanel.classList.remove("open");
          memoIn.value = "";
          aiChk.checked = false;
          showExtToast(res && res.syncedToServer
            ? "✓ 弱点カルテへ即時保存しました！"
            : "✓ 拡張機能に蓄えました（更新時にまとめて反映）");
        }
      );
    });

    qrPanel.append(head, stRow, tagHint, tagRow, memoIn, aiLabel, saveBtn);
  })();

  function closeAllPanels() {
    hintPanel.classList.remove("open");
    qrPanel.classList.remove("open");
    gearPanel.classList.remove("open");
  }

  if (!isLiveContest) {
    btnHint.addEventListener("click", () => {
      const open = !hintPanel.classList.contains("open");
      closeAllPanels();
      if (open) hintPanel.classList.add("open");
    });
  }
  btnQr.addEventListener("click", () => {
    const open = !qrPanel.classList.contains("open");
    closeAllPanels();
    if (open) qrPanel.classList.add("open");
  });
  btnGear.addEventListener("click", () => {
    const open = !gearPanel.classList.contains("open");
    closeAllPanels();
    if (open) gearPanel.classList.add("open");
  });

  bar.append(pidSpan, clockSpan, btnTimer, btnSolved, btnQr, btnHint, btnGear);
  wrap.append(hintPanel, qrPanel, gearPanel, bar, pillBtn, toastEl);
  shadow.append(styleEl, wrap);
  document.body.appendChild(host);
  initBarState();
})();
