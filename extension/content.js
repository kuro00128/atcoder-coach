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
      pillBtn.textContent = "Coach";
      pillBtn.title = "AtCoder Coach を開く" + ((timerState.running || sec > 0) ? ("（" + mmss + "）") : "");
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
      timerState.startEpochMs = Date.now();
      timerState.running = true;
      startTick();
    }
    renderClock();
    await saveTimerState();
  });

  btnReset.addEventListener("click", async () => {
    if (tickId) { clearInterval(tickId); tickId = null; }
    timerState = { running: false, accumSec: 0, startEpochMs: 0 };
    renderClock();
    await saveTimerState();
    showExtToast("↺ 計測時間をリセットしました");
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

  // 1. AC & Code Review Panel (1-click AC record + instant AI code review)
  const acPanel = document.createElement("div");
  acPanel.className = "panel";
  let acReviewLoaded = false;
  let acReviewBusy = false;
  let lastAcElapsedSec = 0;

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

  const acConfirmBox = document.createElement("div");
  acConfirmBox.style.cssText = "margin-bottom:8px;";
  const acConfirmMsg = document.createElement("div");
  acConfirmMsg.className = "sub";
  acConfirmMsg.style.marginBottom = "8px";
  acConfirmMsg.textContent = "ACとして記録し、ローカルの main.cpp をAIに講評してもらいます（誤押下なら右上の ✕ で閉じられます）。";
  const acConfirmBtnRow = document.createElement("div");
  acConfirmBtnRow.style.cssText = "display:flex;gap:6px;";
  const acConfirmBtn = document.createElement("button");
  acConfirmBtn.type = "button";
  acConfirmBtn.className = "btn btn-solved";
  acConfirmBtn.style.flex = "1";
  acConfirmBtn.textContent = isLiveContest ? "✓ ACを確定する" : "✓ ACを確定してAI講評をもらう";
  const acCancelBtn = document.createElement("button");
  acCancelBtn.type = "button";
  acCancelBtn.className = "btn btn-ghost";
  acCancelBtn.textContent = "キャンセル";
  acCancelBtn.addEventListener("click", () => acPanel.classList.remove("open"));
  acConfirmBtnRow.append(acConfirmBtn, acCancelBtn);
  acConfirmBox.append(acConfirmMsg, acConfirmBtnRow);

  const acStatusEl = document.createElement("div");
  acStatusEl.style.cssText = "font-size:11.5px;color:#86efac;margin-bottom:6px;display:none;";

  const acMetaEl = document.createElement("div");
  acMetaEl.style.cssText = "font-size:11px;color:#94a3b8;margin-bottom:4px;display:none;";

  const acOutEl = document.createElement("div");
  acOutEl.className = "ai-box";

  const acCodeDetails = document.createElement("details");
  acCodeDetails.style.cssText = "margin-top:8px;font-size:11.5px;color:#94a3b8;";
  const acCodeSum = document.createElement("summary");
  acCodeSum.style.cssText = "cursor:pointer;user-select:none;margin-bottom:6px;";
  acCodeSum.textContent = "⚙ コードを手動貼付して講評（通常はローカル.cppを自動参照）";
  const acCodeIn = document.createElement("textarea");
  acCodeIn.className = "textarea";
  acCodeIn.placeholder = "講評してほしいコードを貼り付け（空欄ならローカルの main.cpp 等を自動読込）";
  if (prefilledCode) acCodeIn.value = prefilledCode;
  const acReRunBtn = document.createElement("button");
  acReRunBtn.type = "button";
  acReRunBtn.className = "btn";
  acReRunBtn.style.cssText = "width:100%;margin-bottom:6px;";
  acReRunBtn.textContent = "🔍 このコードで再講評する";
  acCodeDetails.append(acCodeSum, acCodeIn, acReRunBtn);

  const acMemoRow = document.createElement("div");
  acMemoRow.style.cssText = "display:none;gap:6px;margin-top:8px;";
  const acMemoIn = document.createElement("input");
  acMemoIn.className = "input";
  acMemoIn.style.marginBottom = "0";
  acMemoIn.style.flex = "1";
  acMemoIn.placeholder = "残したい1行メモ（任意・空欄のまま閉じてOK）";
  acMemoIn.addEventListener("keydown", e => {
    if (e.key === "Enter" && (e.isComposing || e.keyCode === 229)) e.preventDefault();
  });
  const acMemoSaveBtn = document.createElement("button");
  acMemoSaveBtn.type = "button";
  acMemoSaveBtn.className = "btn";
  acMemoSaveBtn.textContent = "💾 保存";
  acMemoSaveBtn.addEventListener("click", () => {
    const rawMemo = acMemoIn.value.trim();
    if (!rawMemo) {
      showExtToast("メモが空です（未入力ならそのまま閉じてOK）");
      return;
    }
    acMemoSaveBtn.disabled = true;
    const timeTag = lastAcElapsedSec > 0 ? "[所要" + Math.max(1, Math.round(lastAcElapsedSec / 60)) + "分] " : "";
    safeSendMessage(
      {
        type: "SAVE_QUICK_REVIEW",
        payload: {
          problem_id: problemId,
          title: rawTitle,
          problem_url: problemUrl,
          status: "AC済",
          tags: [],
          memo: timeTag + rawMemo,
          prevention: rawMemo,
          elapsed_sec: lastAcElapsedSec,
          code_snippet: acCodeIn.value.trim() || prefilledCode,
          send_ai: false,
        },
      },
      res => {
        acMemoSaveBtn.disabled = false;
        if (!res) return;
        acMemoIn.value = "";
        showExtToast(res.syncedToServer ? "✓ 1行メモを保存しました" : "✓ メモを蓄えました（更新時に反映）");
      }
    );
  });
  acMemoRow.append(acMemoIn, acMemoSaveBtn);

  function runAcCodeReview(elapsedSec) {
    if (acReviewBusy) return;
    acReviewBusy = true;
    acReRunBtn.disabled = true;
    acMetaEl.textContent = "🤖 ACコードを講評中（ローカル.cppを自動参照）...";
    acMetaEl.style.display = "block";
    acOutEl.textContent = "⏳ 良かった点・反省点・別解を分析しています...";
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
          user_note: "AC済みコードの良かった点・反省点・潜在バグ・より良い別解を講評してください",
          code_snippet: acCodeIn.value.trim() || prefilledCode,
          elapsed_sec: elapsedSec,
        },
      },
      res => {
        acReviewBusy = false;
        acReRunBtn.disabled = false;
        if (res && res.mode === "live" && res.feedback) {
          acReviewLoaded = true;
          const fileTag = res.auto_loaded_file ? (" · 📂 " + res.auto_loaded_file + " を自動参照") : "";
          acMetaEl.textContent = "🤖 ACコード講評" + fileTag;
          acOutEl.textContent = res.feedback;
          acOutEl.classList.add("show");
          showExtToast("🤖 ACコード講評を表示しました");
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

  acConfirmBtn.addEventListener("click", async () => {
    if (acConfirmBtn.disabled) return;
    acConfirmBtn.disabled = true;
    acConfirmBox.style.display = "none";
    acMemoRow.style.display = "flex";

    const sec = getElapsedSec();
    lastAcElapsedSec = sec;
    if (tickId) { clearInterval(tickId); tickId = null; }
    timerState = { running: false, accumSec: 0, startEpochMs: 0 };
    renderClock();
    await saveTimerState();

    const mmss = sec > 0 ? ("（所要 " + formatElapsedMmSs(sec) + "）") : "";
    acStatusEl.textContent = "✓ ACを記録しました" + mmss;
    acStatusEl.style.display = "block";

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
        if (!res) return;
        bar.classList.add("flash-ok");
        setTimeout(() => bar.classList.remove("flash-ok"), 1800);
        if (res.syncedToServer) {
          acStatusEl.textContent = "✓ ACを記録しました" + mmss + "（ダッシュボード反映済）";
        } else {
          const n = res.unsyncedCount || 1;
          acStatusEl.textContent = "✓ ACを蓄えました" + mmss + "（未反映 " + n + "件）";
        }
      }
    );

    if (!isLiveContest) {
      runAcCodeReview(sec);
    } else {
      acMetaEl.textContent = "🏁 本番コンテスト中はAI講評を無効化しています";
      acMetaEl.style.display = "block";
    }
  });

  acReRunBtn.addEventListener("click", () => runAcCodeReview(lastAcElapsedSec));
  acPanel.append(acHead, acConfirmBox, acStatusEl, acMetaEl, acOutEl, acCodeDetails, acMemoRow);

  btnAcReview.addEventListener("click", () => {
    const open = !acPanel.classList.contains("open");
    closeAllPanels();
    if (open) acPanel.classList.add("open");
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

  // 3. Later / Give-Up Panel (mark as unsolved-for-now or editorial AC)
  const laterPanel = document.createElement("div");
  laterPanel.className = "panel";
  (function buildLater() {
    const head = document.createElement("div");
    head.className = "panel-head";
    const t = document.createElement("div");
    t.className = "panel-title";
    t.textContent = "⏭ また今度解く（復習リストへ）";
    const xBtn = document.createElement("button");
    xBtn.type = "button";
    xBtn.className = "btn btn-ghost";
    xBtn.textContent = "✕";
    xBtn.addEventListener("click", () => laterPanel.classList.remove("open"));
    head.append(t, xBtn);

    let laterStatus = "復習中";
    const laterTags = new Set();

    const stRow = document.createElement("div");
    stRow.className = "chip-row";
    [["復習中", "⏳ 解けない・また今度"], ["解説AC", "📖 解説ACした"]].forEach(([val, lbl]) => {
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
    tagHint.textContent = "詰まり理由タグ（任意）";

    const tagRow = document.createElement("div");
    tagRow.className = "chip-row";
    ["考察漏れ", "実装バグ", "コーナーケース", "時間配分", "典型不足"].forEach(tg => {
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

    const memoIn = document.createElement("input");
    memoIn.className = "input";
    memoIn.placeholder = "1行メモ（任意・空欄のままマークしてもOK）";
    memoIn.addEventListener("keydown", e => {
      if (e.key === "Enter" && (e.isComposing || e.keyCode === 229)) e.preventDefault();
    });

    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn btn-solved";
    saveBtn.style.width = "100%";
    saveBtn.textContent = "⏭ マークして保存";
    saveBtn.addEventListener("click", async () => {
      if (saveBtn.disabled) return;
      saveBtn.disabled = true;
      const sec = getElapsedSec();
      const timeTag = sec > 0 ? "[所要" + Math.max(1, Math.round(sec / 60)) + "分] " : "";
      const rawMemo = memoIn.value.trim();
      const fullMemo = timeTag + (rawMemo || (laterStatus === "解説AC" ? "解説AC" : "また今度解く"));
      if (tickId) { clearInterval(tickId); tickId = null; }
      timerState = { running: false, accumSec: 0, startEpochMs: 0 };
      renderClock();
      await saveTimerState();
      safeSendMessage(
        {
          type: "SAVE_QUICK_REVIEW",
          payload: {
            problem_id: problemId,
            title: rawTitle,
            problem_url: problemUrl,
            status: laterStatus,
            tags: Array.from(laterTags),
            memo: fullMemo,
            prevention: rawMemo,
            elapsed_sec: sec,
            code_snippet: prefilledCode,
            send_ai: false,
          },
        },
        res => {
          saveBtn.disabled = false;
          if (!res) return;
          laterPanel.classList.remove("open");
          memoIn.value = "";
          showExtToast(laterStatus === "解説AC"
            ? "📖 解説ACとして復習リストへ記録しました"
            : "⏭ 「また今度」にマークしました（復習リストへ追加）");
        }
      );
    });

    laterPanel.append(head, stRow, tagHint, tagRow, memoIn, saveBtn);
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

  bar.append(pidSpan, clockSpan, btnTimer, btnReset, btnAcReview, btnHint, btnLater, btnGear);
  wrap.append(acPanel, hintPanel, laterPanel, gearPanel, bar, pillBtn, toastEl);
  shadow.append(styleEl, wrap);
  document.body.appendChild(host);
  initBarState();
})();
