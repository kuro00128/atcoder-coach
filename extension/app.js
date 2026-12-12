const EMBEDDED_DATA = /*__EMBEDDED_DASHBOARD_DATA__*/null;
const LOCAL_STORAGE_STATE_KEY = "atcoder_coach_state_v1";
const LOCAL_STORAGE_VCON_ACTIVE_KEY = "atcoder_coach_vcon_active_v1";
const LOCAL_STORAGE_VCON_HIST_KEY = "atcoder_coach_vcon_history_v1";
const LOCAL_STORAGE_DRILL_KEY = "atcoder_coach_flash_drill_v1";

const DEFAULT_VCON_PRESETS = [
  {
    id: "abc_100",
    name: "本番想定 100分セット（A〜F / 6問）",
    duration_min: 100,
    description: "A(灰) / B(灰〜茶) / C(茶〜緑) / D(緑〜水) / E(水〜青下位) / F(水上位〜青) を各1問ずつ選出",
    slots: [
      { label: "A", min_diff: 0, max_diff: 399, fallback_max: 799, target_min: 5, alert_min: null },
      { label: "B", min_diff: 200, max_diff: 799, fallback_max: 999, target_min: 10, alert_min: null },
      { label: "C", min_diff: 500, max_diff: 1199, fallback_max: 1350, target_min: 15, alert_min: null },
      { label: "D", min_diff: 800, max_diff: 1599, fallback_max: 1699, target_min: 15, alert_min: 15 },
      { label: "E", min_diff: 1200, max_diff: 1750, fallback_max: 1850, target_min: 20, alert_min: 20 },
      { label: "F", min_diff: 1500, max_diff: 1999, fallback_max: 2100, target_min: 35, alert_min: null },
    ],
  },
  {
    id: "df_75",
    name: "実戦強化 D〜F集中 75分セット（3問）",
    duration_min: 75,
    description: "レート直結の D(1200-1450) / E(1450-1750) / F(1650-1999) 集中演習（目安: D 15m / E 20m / F 35m）",
    slots: [
      { label: "D", min_diff: 1200, max_diff: 1450, fallback_max: 1550, target_min: 15, alert_min: 15 },
      { label: "E", min_diff: 1450, max_diff: 1750, fallback_max: 1850, target_min: 20, alert_min: 20 },
      { label: "F", min_diff: 1650, max_diff: 1999, fallback_max: 2100, target_min: 35, alert_min: null },
    ],
  },
  {
    id: "gc_60",
    name: "大崩れ防止 緑〜水穴埋めセット（4問 / 60分）",
    duration_min: 60,
    description: "未ACの緑Diff(800-1199) 2問 ＋ 水Diff(1200-1599) 2問で下限パフォーマンスを底上げ",
    slots: [
      { label: "G1", min_diff: 800, max_diff: 1199, fallback_max: 1299, target_min: 12, alert_min: null },
      { label: "G2", min_diff: 800, max_diff: 1199, fallback_max: 1299, target_min: 12, alert_min: null },
      { label: "C1", min_diff: 1200, max_diff: 1599, fallback_max: 1699, target_min: 18, alert_min: 20 },
      { label: "C2", min_diff: 1200, max_diff: 1599, fallback_max: 1699, target_min: 18, alert_min: 20 },
    ],
  },
  {
    id: "by_90",
    name: "入青〜入黄チャレンジセット（3問 / 90分）",
    duration_min: 90,
    description: "青上位(1750-1999) 2問 ＋ 黄入門(2000-2150) 1問で高難度への突破力を養成",
    slots: [
      { label: "B1", min_diff: 1750, max_diff: 1999, fallback_max: 2050, target_min: 25, alert_min: null },
      { label: "B2", min_diff: 1750, max_diff: 1999, fallback_max: 2050, target_min: 30, alert_min: null },
      { label: "Y1", min_diff: 2000, max_diff: 2150, fallback_max: 2250, target_min: 35, alert_min: null },
    ],
  },
];

const FOCUS_MODES_DEFAULT = {
  balanced: { id: "balanced", label: "バランス（通常）", tags: [] },
  dp:       { id: "dp",       label: "DP特化", tags: ["DP", "区間DP", "bitDP", "木DP", "期待値DP", "桁DP", "挿入DP", "高速化DP"] },
  ds:       { id: "ds",       label: "データ構造・クエリ特化", tags: ["データ構造", "セグ木", "遅延セグ木", "BIT", "座標圧縮", "オフラインクエリ"] },
  graph:    { id: "graph",    label: "グラフ・木・フロー特化", tags: ["グラフ", "木", "最短経路", "SCC", "LCA", "オイラーツアー", "フロー", "UnionFind"] },
  math:     { id: "math",     label: "数え上げ・数学特化", tags: ["数え上げ", "数学", "組み合わせ", "包除原理", "主客転倒", "期待値", "整数論"] },
  adhoc:    { id: "adhoc",    label: "考察・貪欲・構築特化", tags: ["考察", "貪欲", "構築", "二分探索", "逆順操作", "ゲーム"] },
  special:  { id: "special",  label: "文字列・ビット・幾何特化", tags: ["文字列", "Trie", "RollingHash", "ビット演算", "XOR", "幾何"] },
};

function getFocusTagSet(focusKey) {
  const k = focusKey || "balanced";
  const modes = APP.data?.focus_modes;
  if (Array.isArray(modes)) {
    const found = modes.find(m => m.id === k);
    if (found) return new Set(found.tags || []);
  }
  return new Set((FOCUS_MODES_DEFAULT[k] || FOCUS_MODES_DEFAULT.balanced).tags || []);
}

function problemMatchesFocusJs(pid, focusKey) {
  if (!focusKey || focusKey === "balanced") return true;
  const fset = getFocusTagSet(focusKey);
  if (!fset.size) return true;
  const ptags = (APP.data?.problem_tags || {})[String(pid || "").toLowerCase()] || [];
  return ptags.some(t => fset.has(t));
}

const APP = {
  serverMode: false,
  data: null,
  unsolvedPreset: "blue",
  unsolvedSeries: "all",
  diffMode: "modern",
  unsolvedStatus: "unsolved",
  unsolvedFocus: "balanced",
  unsolvedAttemptedOnly: false,
  unsolvedRecentAbc: false,
  unsolvedShowLimit: 60,
  wlFilterTag: "ALL",
  rqStatusFilter: "pending",
  rqCatFilter: "ALL",
  tab3Sub: "review",
  patFilterTag: "ALL",
  selectedFormTags: new Set(["考察漏れ"]),
  simMode: "id",
  vconSelectedPreset: "df_75",
  vconActive: null,
  vconTimerInterval: null,
  drill: { problem: null, durationSec: 180, remainingSec: 180, running: false, interval: null },
  warmupProblem: null,
};

const DIFF_META = {
  grey:   { color: "#9ca3af", bg: "rgba(156,163,175,0.14)", border: "rgba(156,163,175,0.35)", label: "灰" },
  brown:  { color: "#c8804f", bg: "rgba(200,128,79,0.16)",  border: "rgba(200,128,79,0.40)",  label: "茶" },
  green:  { color: "#22c55e", bg: "rgba(34,197,94,0.15)",   border: "rgba(34,197,94,0.38)",   label: "緑" },
  cyan:   { color: "#06b6d4", bg: "rgba(6,182,212,0.16)",   border: "rgba(6,182,212,0.42)",   label: "水" },
  blue:   { color: "#60a5fa", bg: "rgba(59,130,246,0.18)",  border: "rgba(59,130,246,0.45)",  label: "青" },
  yellow: { color: "#eab308", bg: "rgba(234,179,8,0.16)",   border: "rgba(234,179,8,0.42)",   label: "黄" },
  orange: { color: "#f97316", bg: "rgba(249,115,22,0.16)",  border: "rgba(249,115,22,0.42)",  label: "橙" },
  red:    { color: "#ef4444", bg: "rgba(239,68,68,0.16)",   border: "rgba(239,68,68,0.42)",   label: "赤" },
  unrated:{ color: "#94a3b8", bg: "rgba(148,163,184,0.12)", border: "rgba(148,163,184,0.30)", label: "未設定" },
};

function diffBucket(d) {
  if (d === null || d === undefined) return "unrated";
  if (d < 400) return "grey";
  if (d < 800) return "brown";
  if (d < 1200) return "green";
  if (d < 1600) return "cyan";
  if (d < 2000) return "blue";
  if (d < 2400) return "yellow";
  if (d < 2800) return "orange";
  return "red";
}

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeHref(url) {
  const s = String(url ?? "").trim();
  if (/^https?:\/\//i.test(s)) return escapeHtml(s);
  return "#";
}

function apiUrl(path) {
  const base = (APP && APP.apiBase) ? APP.apiBase : "";
  return base + path;
}

function apiPost(url, payload) {
  const opts = {
    method: "POST",
    headers: { "X-Coach-Request": "1" },
  };
  if (payload !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(payload);
  }
  return fetch(apiUrl(url), opts);
}

async function apiPostJson(url, payload) {
  const res = await apiPost(url, payload);
  const text = await res.text();
  let json = {};
  try {
    json = text ? JSON.parse(text) : {};
  } catch (_) {
    throw new Error(`HTTP ${res.status} (サーバー応答がJSONではありません。server.pyを再起動してください)`);
  }
  if (!res.ok) {
    throw new Error(json.error || `HTTP ${res.status}`);
  }
  return json;
}

function diffBadgeHtml(diff, extra = "") {
  const b = diffBucket(diff);
  const m = DIFF_META[b];
  const txt = diff === null || diff === undefined ? "未設定" : `${diff} ${m.label}${extra}`;
  return `<span class="diff-badge" style="color:${m.color};background:${m.bg};border-color:${m.border};">${escapeHtml(txt)}</span>`;
}

function statusBadgeHtml(st) {
  if (st === "Attempted") return `<span class="status-badge st-attempted">Attempted</span>`;
  if (st === "AC済") return `<span class="status-badge st-ac">AC済</span>`;
  if (st === "解説AC") return `<span class="status-badge st-review">解説AC</span>`;
  if (st === "復習中") return `<span class="status-badge st-review">復習中</span>`;
  return `<span class="status-badge st-unsolved">${escapeHtml(st || "Unsolved")}</span>`;
}

function tagClass(t) {
  if (t.includes("バグ") || t.includes("実装")) return "tag-bug";
  if (t.includes("コーナー")) return "tag-corner";
  if (t.includes("時間")) return "tag-time";
  if (t.includes("考察") || t.includes("典型")) return "tag-idea";
  return "";
}

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.remove("show"), 3200);
}

function daysUntil(dateStr) {
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const [y, m, d] = dateStr.split("-").map(Number);
  const target = new Date(y, m - 1, d);
  return Math.max(0, Math.ceil((target - today) / 86400000));
}

async function detectExtensionServerBase() {
  const candidates = ["http://127.0.0.1:8000", "http://127.0.0.1:8001"];
  for (const base of candidates) {
    try {
      const ctrl = new AbortController();
      const tid = setTimeout(() => ctrl.abort(), 900);
      const r = await fetch(base + "/api/health", { cache: "no-store", signal: ctrl.signal });
      clearTimeout(tid);
      if (r.ok) {
        const j = await r.json().catch(() => ({}));
        if (j && j.ok) return base;
      }
    } catch (_) {}
  }
  return "";
}

async function init() {
  const isExt = location.protocol === "chrome-extension:";
  const isHttp = location.protocol === "http:" || location.protocol === "https:" || isExt;
  const isLocalHost = ["localhost", "127.0.0.1", "::1"].includes(location.hostname);

  if (isExt) {
    APP.apiBase = await detectExtensionServerBase();
  }

  if ((isHttp && isLocalHost) || (isExt && APP.apiBase)) {
    try {
      const [res, hRes] = await Promise.all([
        fetch(apiUrl("/api/data"), { cache: "no-store" }),
        fetch(apiUrl("/api/health"), { cache: "no-store" }).catch(() => null),
      ]);
      if (res.ok) {
        APP.data = await res.json();
        APP.serverMode = true;
        if (hRes && hRes.ok) {
          const hJson = await hRes.json().catch(() => ({}));
          if (!hJson.api_version) {
            setTimeout(() => showToast("⚠ ローカルサーバー(server.py)が旧版です。再起動してください"), 600);
          }
        }
      }
    } catch (_) {
      APP.apiBase = "";
    }
  }

  if (!APP.data && isHttp && !EMBEDDED_DATA) {
    try {
      const res = await fetch("./data.json", { cache: "no-store" });
      if (res.ok) {
        APP.data = await res.json();
        APP.serverMode = false;
      }
    } catch (_) {}
  }

  if (!APP.data && EMBEDDED_DATA) {
    APP.data = JSON.parse(JSON.stringify(EMBEDDED_DATA));
    APP.serverMode = false;
  }

  document.body.classList.toggle("readonly-mode", !APP.serverMode);

  if (!APP.data) {
    document.querySelector(".container").innerHTML =
      `<div class="card empty-state">データが読み込めませんでした。<code>python scripts/coach_cli.py sync</code> を実行するか、<code>python scripts/server.py</code> 経由でアクセスしてください。</div>`;
    return;
  }

  const saveNote = document.getElementById("vcon-save-note");
  if (saveNote) {
    saveNote.innerHTML = APP.serverMode
      ? `保存先は <code>data/vcon_history.json</code>。未AC・多WA問題は <code>/review &lt;problem_id&gt;</code> の対象になります。`
      : `静的公開モード: バチャ結果はブラウザの <code>localStorage</code> に保存されます（ローカルサーバー接続時は <code>data/vcon_history.json</code> に永続保存）。`;
  }

  bindEvents();
  restoreVconActive();
  renderAll();
  runSimilarSearch();
  if (typeof loadExtensionLogs === "function") {
    loadExtensionLogs(APP.serverMode);
  }
  if (APP.serverMode) {
    autoSyncOnStartup();
  }
}

async function autoSyncOnStartup() {
  try {
    // 1. Silently flush unsynced extension logs if running inside extension
    if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
      const store = await chrome.storage.local.get(["ac_coach_ext_logs"]).catch(() => ({}));
      const logs = Array.isArray(store.ac_coach_ext_logs) ? store.ac_coach_ext_logs : [];
      const unsynced = logs.filter(x => x && !x.syncedToServer);
      if (unsynced.length > 0) {
        let flushed = 0;
        for (const item of unsynced) {
          try {
            if (item.kind === "hint") {
              const r = await apiPost("/api/requests", {
                id: item.id, request_type: "hint", problem_id: item.problem_id,
                problem_url: item.problem_url, hint_level: item.hint_level || "lv1",
                symptom: item.symptom || "stuck", user_note: item.memo || "",
                code_snippet: item.code_snippet || "", elapsed_sec: item.elapsed_sec || 0,
              });
              if (r.ok) { item.syncedToServer = true; flushed++; }
            } else {
              const r = await apiPost("/api/weakness", {
                id: item.id, problem_id: item.problem_id, title: item.title || item.problem_id,
                url: item.problem_url, status: item.status || "AC済",
                tags: Array.isArray(item.tags) ? item.tags : [],
                memo: item.memo || "拡張機能から自動反映",
                prevention: item.prevention || "", elapsed_sec: item.elapsed_sec || 0,
              });
              if (r.ok) { item.syncedToServer = true; flushed++; }
            }
          } catch (_) {}
        }
        if (flushed > 0) {
          await chrome.storage.local.set({ ac_coach_ext_logs: logs }).catch(() => {});
          if (typeof renderExtensionLogs === "function") renderExtensionLogs();
          showToast(`✓ 未反映ログ ${flushed}件を自動で反映しました`);
        }
      }
    }
    // 2. Background quick sync if >15 minutes since last auto sync
    const nowMs = Date.now();
    const lastMs = Number(localStorage.getItem("ac_coach_last_auto_sync") || 0);
    if (nowMs - lastMs >= 15 * 60 * 1000) {
      localStorage.setItem("ac_coach_last_auto_sync", String(nowMs));
      const res = await apiPost("/api/sync/quick", {});
      if (res.ok) {
        const j = await res.json().catch(() => null);
        if (j && j.summary) {
          APP.data = j;
          renderAll();
          const added = Number(j.added_submissions || 0);
          if (added > 0) showToast(`🔄 自動同期完了（新規提出 +${added}件）`);
        }
      }
    }
  } catch (_) {}
}

function renderAll() {
  renderHeader();
  renderPatternFlashReview();
  renderOverview();
  renderUnsolved();
  renderWeakness();
  renderSimilarQuickChips();
  renderVconAll();
  renderCurriculumAndCustom();
}

function renderHeader() {
  const prof = APP.data.state.profile;
  const sum = APP.data.summary;
  document.getElementById("hdr-user").textContent =
    `${prof.user} · ${prof.current_rating} (Max ${prof.highest_rating})`;
  const modeEl = document.getElementById("hdr-mode");
  if (APP.serverMode) {
    modeEl.textContent = "● Local";
    modeEl.title = "ローカルサーバー接続中 (自動保存・Sync有効)";
    modeEl.className = "pill pill-live";
  } else {
    modeEl.textContent = "● Read-only";
    modeEl.title = "閲覧専用モード (GitHub Pages / 静的HTML)";
    modeEl.className = "pill pill-offline";
  }
  const syncEl = document.getElementById("hdr-synced");
  const fullSync = String(sum.synced_at_jst || "-");
  const shortSync = fullSync.replace(/^\d{4}-/, "").replace(/:\d{2}\s*JST$/i, "");
  syncEl.textContent = `同期 ${shortSync}`;
  syncEl.title = `最終同期: ${fullSync}`;
  document.getElementById("cnt-unsolved").textContent = APP.data.unsolved_problems.length;
  document.getElementById("cnt-weakness").textContent = (APP.data.state.weakness_logs || []).length;
  document.getElementById("cnt-vcon").textContent = (APP.data.vcon_history || []).length;
  const reqPendingCnt = (APP.data.pending_requests || []).filter(r => r.status === "pending").length;
  const subReqEl = document.getElementById("subcnt-req");
  if (subReqEl) subReqEl.textContent = reqPendingCnt;
}

function renderPatternFlashReview() {
  const card = document.getElementById("pat-flash-card");
  const listEl = document.getElementById("pat-flash-list");
  const pill = document.getElementById("pat-flash-count-pill");
  if (!card || !listEl) return;
  const pats = APP.data?.pattern_book || [];
  const today = new Date();
  const todayIso = `${today.getFullYear()}-${String(today.getMonth()+1).padStart(2,"0")}-${String(today.getDate()).padStart(2,"0")}`;
  const due = pats.filter(p => p && p.id && (!p.next_review_date || String(p.next_review_date) <= todayIso));
  const show = due.slice(0, 3);
  if (pill) pill.textContent = show.length ? `${show.length} 件` : "完了";
  if (!show.length) {
    listEl.innerHTML = `<div class="meta-inline" style="padding:8px 4px;">今日のフラッシュ復習カードはありません。</div>`;
    return;
  }
  listEl.innerHTML = show.map(p => {
    const stage = Number(p.review_stage || 0);
    const nextDays = [3, 7, 21, 60][Math.min(stage, 3)];
    const tagsHtml = (p.tags || []).slice(0, 4).map(t => `<span class="wl-tag">${escapeHtml(t)}</span>`).join("");
    const answerText = p.pattern || p.solution || "";
    return `
      <div class="wl-card" style="padding:12px 14px;" data-flash-pid="${escapeHtml(p.id)}">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-wrap:wrap;">
          <div>
            <div style="font-size:11.5px;color:#d8b4fe;font-weight:700;margin-bottom:3px;">Trigger（問題の見た目・条件）</div>
            <div style="font-size:13.5px;font-weight:600;color:#f8fafc;">${escapeHtml(p.trigger || "")}</div>
          </div>
          <div class="wl-tags" style="margin:0;">${tagsHtml}</div>
        </div>
        <div class="flash-answer" id="flash-ans-${escapeHtml(p.id)}" style="display:none;margin-top:10px;padding:10px 12px;border-radius:8px;background:rgba(15,23,42,0.7);border:1px solid rgba(56,189,248,0.3);">
          <div style="font-size:11.5px;color:#67e8f9;font-weight:700;margin-bottom:3px;">Pattern（定石・解法）</div>
          <div style="font-size:13px;white-space:pre-wrap;line-height:1.55;">${escapeHtml(answerText)}</div>
          <div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap;">
            <button class="btn btn-sm btn-primary server-only" type="button" data-action="review-pattern-flash" data-id="${escapeHtml(p.id)}" data-ok="1">✓ 思い出せた（次回 ${nextDays}日後）</button>
            <button class="btn btn-sm btn-ghost server-only" type="button" data-action="review-pattern-flash" data-id="${escapeHtml(p.id)}" data-ok="0">✕ もう一度（明日）</button>
          </div>
        </div>
        <div style="margin-top:8px;" id="flash-reveal-wrap-${escapeHtml(p.id)}">
          <button class="btn btn-sm" type="button" data-action="reveal-pattern-flash" data-id="${escapeHtml(p.id)}">💡 Pattern（答え）を見る</button>
        </div>
      </div>
    `;
  }).join("");
}

async function submitPatternFlashReview(patternId, remembered) {
  if (!APP.serverMode || !patternId) return;
  try {
    const res = await apiPost("/api/patterns/review", { pattern_id: patternId, remembered });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "更新失敗");
    if (json.pattern_book) APP.data.pattern_book = json.pattern_book;
    renderPatternFlashReview();
    renderPatternBook();
    const nextD = json.entry?.next_review_date || "";
    showToast(remembered ? `✓ 復習完了！（次回確認: ${nextD}）` : `↺ 明日の復習に再セットしました（${nextD}）`);
  } catch (err) {
    showToast("復習記録エラー: " + err.message);
  }
}

function renderOverview() {
  renderDailyMission();
  const prof = APP.data.state.profile;
  const sum = APP.data.summary;
  const statsMeta = document.getElementById("overview-stats-meta");
  if (statsMeta) {
    statsMeta.textContent = `Rate ${prof.current_rating} · 累計AC ${sum.total_ac_unique || 0}`;
  }

  // Goal gauges (baseline = 1200 Cyan entry for meaningful progress display)
  const baseRate = 1200;
  const bluePct = Math.max(0, Math.min(100, ((prof.current_rating - baseRate) / (prof.goal_blue_rating - baseRate)) * 100));
  const blueHighPct = Math.max(0, Math.min(100, ((prof.highest_rating - baseRate) / (prof.goal_blue_rating - baseRate)) * 100));
  const yellowPct = Math.max(0, Math.min(100, ((prof.current_rating - baseRate) / (prof.goal_yellow_rating - baseRate)) * 100));
  const yellowHighPct = Math.max(0, Math.min(100, ((prof.highest_rating - baseRate) / (prof.goal_yellow_rating - baseRate)) * 100));

  const blueDays = daysUntil(prof.goal_blue_date);
  const yellowDays = daysUntil(prof.goal_yellow_date);

  document.getElementById("goal-gauges").innerHTML = `
    <div class="card goal-card blue">
      <div class="goal-top">
        <div>
          <div class="goal-label">Goal 1 · 2027年3月末（年度内）</div>
          <div class="goal-target" style="color:var(--c-blue);">青色到達（Rate ${prof.goal_blue_rating}）</div>
        </div>
        <div class="goal-days">
          <div class="goal-days-num">残り ${blueDays}日</div>
          <div class="goal-days-sub">期限: ${prof.goal_blue_date}</div>
        </div>
      </div>
      <div class="progress-track">
        <div class="progress-fill" style="width:${bluePct.toFixed(1)}%; background:linear-gradient(90deg, var(--c-cyan), var(--c-blue));"></div>
        <div class="progress-marker" style="left:${blueHighPct.toFixed(1)}%;" title="Highest ${prof.highest_rating}"></div>
      </div>
      <div class="goal-foot">
        <span>現在 <strong>${prof.current_rating}</strong>（あと <strong>+${Math.max(0, prof.goal_blue_rating - prof.current_rating)}</strong>）</span>
        <span>Highest <strong>${prof.highest_rating}</strong>（あと <strong>+${Math.max(0, prof.goal_blue_rating - prof.highest_rating)}</strong>）· 達成度 ${bluePct.toFixed(1)}%</span>
      </div>
    </div>

    <div class="card goal-card yellow">
      <div class="goal-top">
        <div>
          <div class="goal-label">Goal 2 · 2027年12月末（1年後）</div>
          <div class="goal-target" style="color:var(--c-yellow);">黄色到達（Rate ${prof.goal_yellow_rating}）</div>
        </div>
        <div class="goal-days">
          <div class="goal-days-num">残り ${yellowDays}日</div>
          <div class="goal-days-sub">期限: ${prof.goal_yellow_date}</div>
        </div>
      </div>
      <div class="progress-track">
        <div class="progress-fill" style="width:${yellowPct.toFixed(1)}%; background:linear-gradient(90deg, var(--c-blue), var(--c-yellow));"></div>
        <div class="progress-marker" style="left:${yellowHighPct.toFixed(1)}%;" title="Highest ${prof.highest_rating}"></div>
      </div>
      <div class="goal-foot">
        <span>現在 <strong>${prof.current_rating}</strong>（あと <strong>+${Math.max(0, prof.goal_yellow_rating - prof.current_rating)}</strong>）</span>
        <span>Highest <strong>${prof.highest_rating}</strong>（あと <strong>+${Math.max(0, prof.goal_yellow_rating - prof.highest_rating)}</strong>）· 達成度 ${yellowPct.toFixed(1)}%</span>
      </div>
    </div>
  `;

  // KPI strip
  const p7 = sum.pace.last_7d;
  const p30 = sum.pace.last_30d;
  const blueRow = sum.difficulty_summary.find(r => r.key === "blue") || { ac: 0, total: 0, rate_pct: 0 };
  document.getElementById("kpi-strip").innerHTML = `
    <div class="card kpi-card">
      <div class="kpi-label">Unique AC 総数</div>
      <div class="kpi-val">${sum.unique_ac.toLocaleString()}</div>
      <div class="kpi-sub">総AC提出 ${sum.total_ac_submissions.toLocaleString()} 件 / Attempted ${sum.attempted_unsolved} 問</div>
    </div>
    <div class="card kpi-card">
      <div class="kpi-label">青Diff (1600–1999) AC</div>
      <div class="kpi-val" style="color:var(--c-blue);">${blueRow.ac} <span style="font-size:14px;color:var(--muted);">/ ${blueRow.total}</span></div>
      <div class="kpi-sub">消化率 ${blueRow.rate_pct.toFixed(1)}% · 未AC ${blueRow.unsolved} 問</div>
    </div>
    <div class="card kpi-card">
      <div class="kpi-label">直近30日の精進ペース</div>
      <div class="kpi-val" style="color:var(--c-cyan);">+${p30.new_unique_ac} <span style="font-size:13px;color:var(--muted);">新規AC</span></div>
      <div class="kpi-sub">活動 ${p30.active_days}日 / AC提出 ${p30.ac_submissions}件（7日: +${p7.new_unique_ac}）</div>
    </div>
    <div class="card kpi-card">
      <div class="kpi-label">Streak（連続AC日数）</div>
      <div class="kpi-val" style="color:var(--c-green);">${sum.current_streak_days}日</div>
      <div class="kpi-sub">最長 ${sum.longest_streak_days}日 · 最終AC ${sum.last_ac_date || "-"}</div>
    </div>
  `;

  // Difficulty bars (grey .. red)
  const mainBuckets = sum.difficulty_summary.filter(r => r.key !== "unrated");
  const presetMap = { green: "green", cyan: "cyan", blue: "blue", yellow: "yellow" };
  document.getElementById("diff-bars").innerHTML = mainBuckets.map(r => {
    const m = DIFF_META[r.key] || DIFF_META.grey;
    const dataAttrs = presetMap[r.key]
      ? `data-action="jump-unsolved-preset" data-preset="${escapeHtml(presetMap[r.key])}"`
      : `data-action="jump-unsolved-custom" data-bucket="${escapeHtml(r.key)}"`;
    return `
      <div class="diff-row" ${dataAttrs} title="クリックして未AC一覧を表示">
        <div class="diff-name"><span class="diff-dot" style="background:${m.color};"></span>${escapeHtml(r.label)}</div>
        <div class="progress-track" style="height:10px;">
          <div class="progress-fill" style="width:${r.rate_pct}%; background:${m.color};"></div>
        </div>
        <div class="diff-nums"><strong>${r.ac}</strong>/${r.total} (${r.rate_pct.toFixed(1)}%)</div>
      </div>
    `;
  }).join("");

  // Weekly hours & checklist
  renderWeeklyPanel();
  renderLibraryChecklist();

  // Roadmap
  const roadmap = APP.data.state.roadmap || [];
  document.getElementById("roadmap-grid").innerHTML = roadmap.map(p => `
    <div class="phase-card ${p.status === "active" ? "active" : ""}">
      <div class="phase-head">
        <span class="phase-badge">${escapeHtml(p.phase)}${p.status === "active" ? " · 現在" : ""}</span>
        <span class="phase-period">${escapeHtml(p.period)}</span>
      </div>
      <div class="phase-title">${escapeHtml(p.title)}</div>
      <div class="phase-target">${escapeHtml(p.target)}</div>
      <ul class="phase-list">
        ${(p.items || []).map(it => `<li>${escapeHtml(it)}</li>`).join("")}
      </ul>
    </div>
  `).join("");
}

function renderWeeklyPanel() {
  const prof = APP.data.state.profile;
  const hrs = Number(prof.weekly_hours_logged || 0);
  const targetMin = Number(prof.weekly_hours_target_min || 15);
  const targetMax = Number(prof.weekly_hours_target_max || 20);
  const pct = Math.min(100, (hrs / targetMin) * 100);
  document.getElementById("week-label").textContent =
    `${prof.week_label || "今週"} · 目標 ${targetMin}〜${targetMax}時間`;
  document.getElementById("hours-text").textContent = `${hrs.toFixed(1)}h / ${targetMin}〜${targetMax}h`;
  document.getElementById("hours-pct").textContent = `(${Math.round(pct)}%)`;
  document.getElementById("hours-bar").style.width = `${pct.toFixed(1)}%`;

  const tasks = APP.data.state.weekly_tasks || [];
  const doneCnt = tasks.filter(t => t.done).length;
  document.getElementById("task-progress-pill").textContent = `${doneCnt} / ${tasks.length} 完了`;
  const weeklyMeta = document.getElementById("weekly-summary-meta");
  if (weeklyMeta) weeklyMeta.textContent = `${hrs.toFixed(1)}h / ${targetMin}–${targetMax}h · ${doneCnt} / ${tasks.length} 完了`;

  const groups = new Map();
  tasks.forEach(t => {
    const g = t.group || "その他";
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(t);
  });

  let html = "";
  for (const [gName, items] of groups.entries()) {
    html += `<div class="task-group-title">${escapeHtml(gName)}</div>`;
    for (const t of items) {
      const linkHtml = t.url
        ? `<a href="${safeHref(t.url)}" target="_blank" rel="noopener" style="margin-left:6px;font-size:11.5px;">↗</a>`
        : "";
      html += `
        <div class="task-item ${t.done ? "done" : ""}">
          <input type="checkbox" ${t.done ? "checked" : ""} ${APP.serverMode ? "" : "disabled"} data-action="toggle-task" data-id="${escapeHtml(t.id)}" />
          <div class="task-body">
            <div class="task-text">${escapeHtml(t.text)}${linkHtml}</div>
            ${t.note ? `<div class="task-note">${escapeHtml(t.note)}</div>` : ""}
          </div>
          <button class="btn btn-sm btn-ghost server-only" type="button" title="削除" data-action="delete-task" data-id="${escapeHtml(t.id)}">×</button>
        </div>
      `;
    }
  }
  document.getElementById("weekly-tasks").innerHTML = html;
}

async function persistState(toastMsg) {
  APP.data.state.updated_at_jst = new Date().toLocaleString("ja-JP");
  if (APP.serverMode) {
    try {
      const res = await apiPost("/api/state", APP.data.state);
      if (!res.ok) throw new Error("Save failed");
      if (toastMsg) showToast(toastMsg);
    } catch (err) {
      showToast("保存に失敗しました: " + err.message);
    }
  } else {
    try {
      localStorage.setItem(LOCAL_STORAGE_STATE_KEY, JSON.stringify(APP.data.state));
      if (toastMsg) showToast(toastMsg + "（ブラウザ一時保存）");
    } catch (_) {}
  }
}

window.adjustHours = function(delta) {
  const cur = Number(APP.data.state.profile.weekly_hours_logged || 0);
  APP.data.state.profile.weekly_hours_logged = Math.max(0, Math.round((cur + delta) * 10) / 10);
  renderWeeklyPanel();
  persistState("学習時間を更新しました");
};

window.resetHours = function() {
  APP.data.state.profile.weekly_hours_logged = 0;
  renderWeeklyPanel();
  persistState("今週の学習時間をリセットしました");
};

window.toggleTask = function(id, checked) {
  const t = (APP.data.state.weekly_tasks || []).find(x => x.id === id);
  if (!t) return;
  t.done = checked;
  renderWeeklyPanel();
  persistState(checked ? "タスクを完了にしました" : "タスクを未完了に戻しました");
};

window.deleteTask = function(id) {
  APP.data.state.weekly_tasks = (APP.data.state.weekly_tasks || []).filter(x => x.id !== id);
  renderWeeklyPanel();
  persistState("タスクを削除しました");
};

/* TAB 2: UNSOLVED */
function applyPresetBounds(preset) {
  const minEl = document.getElementById("unsolved-min");
  const maxEl = document.getElementById("unsolved-max");
  const bounds = {
    all: ["", ""],
    grey: [0, 399],
    brown: [400, 799],
    green: [800, 1199],
    cyan: [1200, 1599],
    blue: [1600, 1999],
    "blue-high": [1750, 1999],
    yellow: [2000, 2399],
    orange: [2400, 2799],
    red: [2800, ""],
    "green-cyan": [800, 1599],
    unrated: ["", ""],
  };
  const [lo, hi] = bounds[preset] || ["", ""];
  minEl.value = lo;
  maxEl.value = hi;
}

window.jumpToUnsolvedPreset = function(preset) {
  APP.unsolvedPreset = preset;
  APP.unsolvedRecentAbc = false;
  applyPresetBounds(preset);
  updateUnsolvedChips();
  switchTab("unsolved");
  renderUnsolved();
};

window.jumpToUnsolvedCustom = function(bucketKey) {
  const ranges = { grey:[0,399], brown:[400,799], orange:[2400,2799], red:[2800,""] };
  const [lo, hi] = ranges[bucketKey] || ["",""];
  APP.unsolvedPreset = "custom";
  APP.unsolvedRecentAbc = false;
  document.getElementById("unsolved-min").value = lo;
  document.getElementById("unsolved-max").value = hi;
  updateUnsolvedChips();
  switchTab("unsolved");
  renderUnsolved();
};

function updateUnsolvedChips() {
  document.querySelectorAll("#diff-preset-chips .chip").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.preset === APP.unsolvedPreset);
  });
  document.querySelectorAll("[data-series]").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.series === APP.unsolvedSeries);
  });
  document.getElementById("toggle-attempted").classList.toggle("active-warn", APP.unsolvedAttemptedOnly);
  document.getElementById("toggle-recent-abc").classList.toggle("active", APP.unsolvedRecentAbc);
  document.querySelectorAll("#unsolved-focus-chips .chip").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.focus === APP.unsolvedFocus);
  });
  const advMeta = document.getElementById("unsolved-adv-meta");
  if (advMeta) {
    const parts = [];
    if (APP.unsolvedSeries !== "all") parts.push(APP.unsolvedSeries.toUpperCase());
    if (APP.unsolvedAttemptedOnly) parts.push("Attemptedのみ");
    if (APP.unsolvedRecentAbc) parts.push("直近ABC D〜F");
    if (APP.unsolvedPreset === "custom") {
      const lo = document.getElementById("unsolved-min").value;
      const hi = document.getElementById("unsolved-max").value;
      if (lo || hi) parts.push(`Diff ${lo || 0}〜${hi || "∞"}`);
    }
    advMeta.textContent = parts.length ? `適用中: ${parts.join(" · ")}` : "";
  }
}

function getEffectiveDiff(p) {
  if (APP.diffMode === "modern") {
    return (p.md !== null && p.md !== undefined) ? p.md : p.d;
  }
  return p.d;
}

function renderUnsolvedDiffCell(p, showAiBtn = false) {
  const hasOff = p.d !== null && p.d !== undefined;
  const hasMod = p.md !== null && p.md !== undefined;
  const pid = p.id || "";
  const aiBtnHtml = (showAiBtn && APP.serverMode && pid && (!hasOff || p.mdk === "est"))
    ? ` <button type="button" class="btn btn-sm btn-ghost" style="padding:1px 5px;font-size:10px;line-height:1.2;" data-action="ai-estimate-diff" data-pid="${escapeHtml(pid)}" title="問題文からAI3軸査定（知識・発想・実装）を実行">🤖査定</button>`
    : "";
  if (APP.diffMode === "modern" && hasMod) {
    let suffix = "";
    if (p.mdk === "fb") suffix = " 体感";
    else if (p.mdk === "ai") suffix = " AI";
    else if (p.mdk === "est" || !hasOff) suffix = " 推定";
    const main = diffBadgeHtml(p.md, suffix);
    let sub = "";
    if (!hasOff) {
      sub = `<div class="meta-inline" style="font-size:10.5px;margin-top:2px;">公式未設定${aiBtnHtml}</div>`;
    } else if (Math.abs(p.md - p.d) >= 60) {
      sub = `<div class="meta-inline" style="font-size:10.5px;margin-top:2px;">公式 ${p.d}</div>`;
    }
    return main + sub;
  }
  const main = diffBadgeHtml(p.d);
  const sub = hasMod && (!hasOff || Math.abs(p.md - p.d) >= 60)
    ? `<div class="meta-inline" style="font-size:10.5px;margin-top:2px;">現代 ~${p.md}${aiBtnHtml}</div>`
    : (aiBtnHtml ? `<div class="meta-inline" style="font-size:10.5px;margin-top:2px;">${aiBtnHtml}</div>` : "");
  return main + sub;
}

function getAllProblemsList() {
  const pidx = APP.data?.problem_index;
  if (!pidx || typeof pidx !== "object") {
    return APP.data?.unsolved_problems || [];
  }
  const attSet = new Set();
  for (const u of (APP.data?.unsolved_problems || [])) {
    if (u && u.st === "Attempted" && u.id) attSet.add(u.id);
  }
  const out = [];
  for (const [id, p] of Object.entries(pidx)) {
    if (!p) continue;
    const st = p.ac ? "AC済" : (attSet.has(id) ? "Attempted" : "Unsolved");
    out.push({ id, ...p, st });
  }
  return out;
}

function getFilteredUnsolved() {
  const list = getAllProblemsList();
  const q = document.getElementById("unsolved-search").value.trim().toLowerCase();
  const minVal = document.getElementById("unsolved-min").value;
  const maxVal = document.getElementById("unsolved-max").value;
  const minD = minVal === "" ? null : Number(minVal);
  const maxD = maxVal === "" ? null : Number(maxVal);
  const sortMode = document.getElementById("unsolved-sort").value;

  const KNOWN_SERIES = new Set(["abc", "arc", "agc", "dp", "typical90", "tessoku-book", "tdpc", "practice2", "aalc", "game", "ndpc", "math-and-algorithm", "joi", "awc"]);
  const matchesSeries = p => {
    if (APP.unsolvedSeries === "all") return true;
    if (APP.unsolvedSeries === "other") return !KNOWN_SERIES.has(p.s);
    return p.s === APP.unsolvedSeries;
  };
  const filtered = list.filter(p => {
    const ed = getEffectiveDiff(p);
    if (APP.unsolvedRecentAbc) {
      if (!(p.s === "abc" && p.n >= 467 && p.n <= 487 && ["D", "E", "F"].includes(p.i))) return false;
    } else if (APP.unsolvedPreset === "unrated") {
      if (p.d !== null) return false;
      if (!matchesSeries(p)) return false;
      if (APP.unsolvedFocus !== "balanced" && !problemMatchesFocusJs(p.id, APP.unsolvedFocus)) return false;
    } else if (APP.unsolvedFocus !== "balanced") {
      if (!problemMatchesFocusJs(p.id, APP.unsolvedFocus)) return false;
      if (!matchesSeries(p)) return false;
      if (minD !== null && ed !== null && ed < minD) return false;
      if (maxD !== null && ed !== null && ed > maxD) return false;
    } else {
      if (!matchesSeries(p)) return false;
      if (minD !== null && (ed === null || ed < minD)) return false;
      if (maxD !== null && (ed === null || ed > maxD)) return false;
    }
    if (APP.unsolvedStatus === "unsolved" && p.st === "AC済") return false;
    if (APP.unsolvedStatus === "ac" && p.st !== "AC済") return false;
    if ((APP.unsolvedStatus === "attempted" || APP.unsolvedAttemptedOnly) && p.st !== "Attempted") return false;
    if (q) {
      const ptags = ((APP.data?.problem_tags || {})[p.id] || []).join(" ");
      const hay = `${p.id} ${p.c} ${p.t} ${p.b} ${ptags}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  filtered.sort((a, b) => {
    const aAtt = a.st === "Attempted" ? 0 : 1;
    const bAtt = b.st === "Attempted" ? 0 : 1;
    const aD = getEffectiveDiff(a) ?? -1;
    const bD = getEffectiveDiff(b) ?? -1;
    if (sortMode === "attempted-newest") {
      if (aAtt !== bAtt) return aAtt - bAtt;
      if (a.n !== b.n) return b.n - a.n;
      return a.id.localeCompare(b.id);
    }
    if (sortMode === "diff-asc") {
      if (aD !== bD) return aD - bD;
      return b.n - a.n;
    }
    if (sortMode === "diff-desc") {
      if (aD !== bD) return bD - aD;
      return b.n - a.n;
    }
    if (a.n !== b.n) return b.n - a.n;
    return a.id.localeCompare(b.id);
  });
  return filtered;
}

function renderUnsolved() {
  const filtered = getFilteredUnsolved();
  const shown = filtered.slice(0, APP.unsolvedShowLimit);
  document.getElementById("unsolved-subtitle").textContent =
    `一致: ${filtered.length} 問（表示中: ${shown.length} 問）`;

  const tbody = document.getElementById("unsolved-tbody");
  if (!shown.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">条件に一致する問題はありません。</td></tr>`;
  } else {
    const tagMap = APP.data?.problem_tags || {};
    tbody.innerHTML = shown.map(p => {
      const ptags = (tagMap[p.id] || []).slice(0, 4);
      const tagsHtml = ptags.length
        ? `<div>${ptags.map(t => `<span class="tag-pill">${escapeHtml(t)}</span>`).join("")}</div>`
        : "";
      return `
      <tr>
        <td class="mono"><a href="${safeHref(p.u)}" target="_blank" rel="noopener">${escapeHtml(p.id)}</a></td>
        <td class="col-band"><span class="meta-inline">${escapeHtml(p.b)}</span></td>
        <td><a href="${safeHref(p.u)}" target="_blank" rel="noopener">${escapeHtml(p.t)}</a>${tagsHtml}</td>
        <td>${renderUnsolvedDiffCell(p, true)}</td>
        <td>${statusBadgeHtml(p.st)}</td>
        <td style="white-space:nowrap;">
          <a class="btn btn-sm" href="${safeHref(p.u)}" target="_blank" rel="noopener">開く ↗</a>
          <button class="btn btn-sm btn-ghost" type="button" data-action="start-solve-timer" data-pid="${escapeHtml(p.id)}" data-title="${escapeHtml(p.t)}" data-url="${safeHref(p.u)}" data-min="20" title="この問題の経過時間を計測">▶ 計測</button>
          <button class="btn btn-sm btn-ghost server-only" type="button" data-action="open-review-modal" data-pid="${escapeHtml(p.id)}" data-url="${safeHref(p.u)}" data-mode="hint" title="解答前ヒントを開く">💡</button>
          <button class="btn btn-sm btn-ghost server-only" type="button" data-action="open-quick-review" data-pid="${escapeHtml(p.id)}" data-title="${escapeHtml(p.t)}" data-url="${safeHref(p.u)}" title="10秒クイック振り返り">🔍</button>
          <button class="btn btn-sm btn-ghost server-only" type="button" data-action="quick-add-weekly" data-pid="${escapeHtml(p.id)}" title="今週のチェックリストへ追加">＋今週</button>
          <button class="btn btn-sm btn-ghost" type="button" data-action="open-similar" data-pid="${escapeHtml(p.id)}">類題</button>
        </td>
      </tr>
    `;
    }).join("");
  }

  const moreBtn = document.getElementById("btn-load-more");
  moreBtn.style.display = filtered.length > shown.length ? "inline-flex" : "none";
}

/* TAB 3: WEAKNESS LOG */
function renderWeakness() {
  renderBugDna();
  renderContestTimeLoss();
  renderReviewQueue();
  if (typeof renderRecentAcHistory === 'function') renderRecentAcHistory();
  renderPatternBook();
  if (typeof renderPendingRequests === "function") renderPendingRequests();
  const logs = APP.data.state.weakness_logs || [];
  const rqAll = APP.data.review_queue || [];
  const rqPending = rqAll.filter(r => r.status === "pending").length;
  const pats = APP.data.pattern_book || [];
  document.getElementById("cnt-weakness").textContent = String(logs.length);
  const scRq = document.getElementById("subcnt-rq");
  const scWl = document.getElementById("subcnt-wl");
  const scPat = document.getElementById("subcnt-pat");
  if (scRq) scRq.textContent = String((APP.data.recent_ac_problems || []).length);
  if (typeof renderClosingModal === "function" && document.getElementById("closing-modal")?.classList.contains("open")) {
    renderClosingModal();
  }
  const scKnow = document.getElementById("subcnt-know");
  if (scKnow) scKnow.textContent = String(pats.length + logs.length);
  const reqBanner = document.getElementById("tab3-pending-req-banner");
  const pendReqs = (APP.data.pending_requests || []).filter(r => r && r.status !== "done");
  if (reqBanner) reqBanner.style.display = pendReqs.length > 0 ? "" : "none";

  const tagCounts = { ALL: logs.length, 考察漏れ: 0, 実装バグ: 0, コーナーケース: 0, 時間配分: 0, 未分析: 0 };
  logs.forEach(l => {
    (l.tags || []).forEach(t => { tagCounts[t] = (tagCounts[t] || 0) + 1; });
  });

  document.getElementById("wl-filter-chips").innerHTML = Object.entries(tagCounts).map(([tag, cnt]) => `
    <button type="button" class="chip ${APP.wlFilterTag === tag ? "active" : ""}" data-action="set-wl-filter" data-tag="${escapeHtml(tag)}">
      ${tag === "ALL" ? "すべて" : escapeHtml(tag)} (${cnt})
    </button>
  `).join("");

  const filtered = APP.wlFilterTag === "ALL"
    ? logs
    : logs.filter(l => (l.tags || []).includes(APP.wlFilterTag));

  const container = document.getElementById("wl-cards");
  if (!filtered.length) {
    container.innerHTML = `<div class="empty-state">該当するカルテ記録はありません。</div>`;
    return;
  }

  container.innerHTML = filtered.map(l => `
    <div class="wl-card">
      <div class="wl-card-top">
        <div class="wl-title">
          <a class="mono" href="${safeHref(l.url)}" target="_blank" rel="noopener">${escapeHtml(l.problem_id)}</a>
          <span>${escapeHtml(l.title || "")}</span>
          ${diffBadgeHtml(l.difficulty)}
          ${statusBadgeHtml(l.status)}
        </div>
        <select class="select server-only" style="padding:4px 8px;font-size:12px;" data-action="update-wl-status" data-id="${escapeHtml(l.id)}">
          ${["未回収", "Attempted", "Unsolved", "復習中", "解説AC", "AC済"].map(st =>
            `<option value="${st}" ${l.status === st ? "selected" : ""}>${st}</option>`
          ).join("")}
        </select>
      </div>
      <div class="wl-tags">
        ${(l.tags || []).map(t => `<span class="wl-tag ${tagClass(t)}">${escapeHtml(t)}</span>`).join("")}
      </div>
      <div class="wl-memo">${escapeHtml(l.memo)}</div>
      ${l.prevention ? `<div class="wl-prev"><strong>再発防止策:</strong> ${escapeHtml(l.prevention)}</div>` : ""}
      <div class="wl-foot">
        <span class="meta-inline">記録日 ${escapeHtml(l.date || "-")}</span>
        <div style="display:flex;gap:6px;">
          <button class="btn btn-sm btn-ghost" type="button" data-action="open-similar" data-pid="${escapeHtml(l.problem_id)}">類題を探す</button>
          <button class="btn btn-sm btn-ghost server-only" type="button" data-action="delete-wl-entry" data-id="${escapeHtml(l.id)}">削除</button>
        </div>
      </div>
    </div>
  `).join("");
}

window.setWlFilter = function(tag) {
  APP.wlFilterTag = tag;
  renderWeakness();
};

window.setRqStatusFilter = function(st) {
  APP.rqStatusFilter = st;
  renderReviewQueue();
  if (st === "recent_ac") {
    renderRecentAcHistory();
  }
  switchTab3Sub("review");
};

window.setRqCatFilter = function(cat) {
  APP.rqCatFilter = cat;
  renderReviewQueue();
};

window.copyAutoReviewCmd = function(pid = "") {
  const cmd = pid ? `/auto-review ${pid}` : "/auto-review";
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(cmd).then(() => showToast(`「${cmd}」をコピーしました`)).catch(() => showToast(cmd));
  } else {
    showToast(`Antigravityチャットで「${cmd}」を実行してください`);
  }
};

function rqCategoryBadge(cat) {
  if (cat === "本番取りこぼし") return `<span class="status-badge rq-badge-contest">本番取りこぼし</span>`;
  if (cat === "苦戦AC") return `<span class="status-badge rq-badge-struggle">苦戦AC</span>`;
  if (cat === "未AC") return `<span class="status-badge rq-badge-unsolved">未AC</span>`;
  if (cat === "高難度AC") return `<span class="status-badge rq-badge-high">高難度AC</span>`;
  return `<span class="status-badge st-unsolved">${escapeHtml(cat || "-")}</span>`;
}

let RAC_SHOW_ALL = false;
function renderRecentAcHistory() {
  const all = APP.data.recent_ac_problems || [];
  const sc = document.getElementById("subcnt-rac");
  if (sc) sc.textContent = String(all.length);
  const el = document.getElementById("rac-cards");
  if (!el) return;
  const toggleBtn = document.getElementById("btn-rac-toggle-limit");
  if (toggleBtn) {
    toggleBtn.style.display = all.length > 20 ? "" : "none";
    toggleBtn.textContent = RAC_SHOW_ALL ? "最新20件に戻す" : `全${all.length}件を表示`;
  }
  if (!all.length) {
    el.innerHTML = `<div class="empty-state" style="padding:20px;">直近のAC履歴がありません。「同期」を実行すると反映されます。</div>`;
    return;
  }
  const rqByPid = {};
  (APP.data.review_queue || []).forEach(r => {
    const pid = (r.problem_id || "").toLowerCase();
    if (pid && (!rqByPid[pid] || r.status === "reviewed")) rqByPid[pid] = r;
  });
  const list = RAC_SHOW_ALL ? all : all.slice(0, 20);
  el.innerHTML = list.map((item, idx) => {
    const rq = rqByPid[(item.problem_id || "").toLowerCase()];
    const isReviewed = rq && rq.status === "reviewed" && rq.feedback;
    const badge = isReviewed
      ? `<span class="status-badge st-ac">✓ AIレビュー済</span>`
      : `<span class="status-badge st-unsolved">AC</span>`;
    const lessonHtml = isReviewed && rq.feedback.one_line_lesson
      ? `<div class="ai-fb-lesson" style="margin-top:6px;">💡 1行教訓: ${escapeHtml(rq.feedback.one_line_lesson)}</div>`
      : "";
    const metaParts = [
      item.language || "",
      item.wa_count > 0 ? `非AC ${item.wa_count}回` : "1発AC",
    ].filter(Boolean);
    return `
      <div class="wl-card">
        <div class="wl-card-top">
          <div class="wl-title">
            ${badge}
            <a class="mono" href="${safeHref(item.problem_url)}" target="_blank" rel="noopener">${escapeHtml(item.problem_id)}</a>
            <span>${escapeHtml(item.title)}</span>
            ${diffBadgeHtml(item.difficulty)}
          </div>
          <span class="meta-inline">${escapeHtml(item.submitted_at || "")}</span>
        </div>
        <div class="meta-inline" style="margin-bottom:6px;">${escapeHtml(metaParts.join(" · "))}</div>
        ${lessonHtml}
        <div class="wl-foot">
          <div style="display:flex;gap:4px;flex-wrap:wrap;">
            <a class="btn btn-sm btn-ghost" href="${safeHref(item.problem_url)}" target="_blank" rel="noopener">問題 ↗</a>
            ${item.ac_url ? `<a class="btn btn-sm btn-ghost" style="color:#86efac;" href="${safeHref(item.ac_url)}" target="_blank" rel="noopener">AC提出 ↗</a>` : ""}
            ${item.latest_non_ac_url ? `<a class="btn btn-sm btn-ghost" style="color:#fde047;" href="${safeHref(item.latest_non_ac_url)}" target="_blank" rel="noopener">非AC提出 ↗</a>` : ""}
          </div>
          <div style="display:flex;gap:4px;flex-wrap:wrap;">
            <button class="btn btn-sm btn-primary server-only" type="button" data-action="open-review-recent-ac" data-idx="${idx}">${isReviewed ? "🔍 レビューを見る/編集" : "🔍 AIレビュー"}</button>
            <button class="btn btn-sm btn-ghost" type="button" data-action="open-similar" data-pid="${escapeHtml(item.problem_id)}">類題</button>
          </div>
        </div>
      </div>
    `;
  }).join("");
}

function renderReviewQueue() {
  const all = APP.data.review_queue || [];
  const pendingCnt = all.filter(x => x.status === "pending").length;
  const reviewedCnt = all.filter(x => x.status === "reviewed").length;

  // Auto-switch to reviewed if pending is 0 and reviewed > 0 on first view
  if (APP.rqStatusFilter === "pending" && pendingCnt === 0 && reviewedCnt > 0) {
    APP.rqStatusFilter = "reviewed";
  }

  const racCnt = (APP.data.recent_ac_problems || []).length;
  const chipsHtml = [
    ["pending", `要レビュー (${pendingCnt})`],
    ["recent_ac", `✅ 直近AC履歴 (${racCnt})`],
    ["reviewed", `AIフィードバック済み (${reviewedCnt})`],
    ["ALL", `すべて (${all.length})`],
  ].map(([val, label]) => `
    <button type="button" class="chip ${APP.rqStatusFilter === val ? "active" : ""}" data-action="set-rq-status" data-status="${escapeHtml(val)}">${escapeHtml(label)}</button>
  `).join("");
  document.getElementById("rq-status-chips").innerHTML = chipsHtml;
  const racChipsEl = document.getElementById("rac-status-chips");
  if (racChipsEl) racChipsEl.innerHTML = chipsHtml;

  const statusFiltered = APP.rqStatusFilter === "ALL"
    ? all
    : all.filter(x => x.status === APP.rqStatusFilter);

  const catCounts = { ALL: statusFiltered.length, 本番取りこぼし: 0, 苦戦AC: 0, 未AC: 0, 高難度AC: 0 };
  statusFiltered.forEach(x => { if (catCounts[x.category] !== undefined) catCounts[x.category]++; });
  document.getElementById("rq-cat-chips").innerHTML = `<span class="card-sub">検知種別:</span>` + Object.entries(catCounts).map(([cat, cnt]) => `
    <button type="button" class="chip ${APP.rqCatFilter === cat ? "active" : ""}" data-action="set-rq-cat" data-cat="${escapeHtml(cat)}">
      ${cat === "ALL" ? "すべて" : escapeHtml(cat)} (${cnt})
    </button>
  `).join("");

  const allItems = APP.rqCatFilter === "ALL"
    ? statusFiltered
    : statusFiltered.filter(x => x.category === APP.rqCatFilter);
  const rqLimitActive = APP.rqStatusFilter === "pending" && !APP.rqShowAllPending && allItems.length > 5;
  const items = rqLimitActive ? allItems.slice(0, 5) : allItems;

  const el = document.getElementById("rq-cards");
  if (!allItems.length) {
    const msg = APP.rqStatusFilter === "reviewed"
      ? "AIフィードバック済みのカードはまだありません。Antigravityチャットで <code>/auto-review</code> を実行するとここに結果が表示されます。"
      : "条件に一致する要レビュー問題はありません。";
    el.innerHTML = `<div class="empty-state" style="padding:22px;">${msg}</div>`;
    return;
  }

  el.innerHTML = items.map(item => {
    const elapsedMin = Math.floor((item.elapsed_sec || 0) / 60);
    const nonAcLink = item.latest_non_ac_url
      ? `<a class="btn btn-sm btn-ghost" style="color:#fde047;" href="${safeHref(item.latest_non_ac_url)}" target="_blank" rel="noopener">非AC提出 ↗</a>`
      : "";
    const acLink = item.ac_url
      ? `<a class="btn btn-sm btn-ghost" style="color:#86efac;" href="${safeHref(item.ac_url)}" target="_blank" rel="noopener">AC提出 ↗</a>`
      : "";
    const fb = item.feedback;
    const rawComments = Array.isArray(item.user_comments) && item.user_comments.length
      ? item.user_comments
      : (fb && Array.isArray(fb.user_comments) ? fb.user_comments : []);
    const userMemoHtml = rawComments.length ? `
      <div class="user-memo-box">
        <strong>📝 ユーザーメモ（提出コード内コメント）</strong>
        <ul>
          ${rawComments.map(c => `<li>${escapeHtml(typeof c === "string" ? c : (c.line ? `L${c.line}: ${c.text}` : c.text))}</li>`).join("")}
        </ul>
      </div>
    ` : "";
    const simProbs = fb && Array.isArray(fb.similar_problems) && fb.similar_problems.length ? `
      <div class="ai-fb-row">
        <strong>🎯 自動提案された類題</strong>
        <div class="vcon-hist-probs" style="margin:4px 0 0;">
          ${fb.similar_problems.map(sp => `
            <a class="vcon-hist-chip" href="${safeHref(sp.url)}" target="_blank" rel="noopener">
              <span class="mono">${escapeHtml(sp.id)}</span>
              <span>${escapeHtml(sp.title || "")}</span>
              ${sp.difficulty !== undefined ? diffBadgeHtml(sp.difficulty) : ""}
            </a>
          `).join("")}
        </div>
      </div>
    ` : "";
    const fbHtml = fb ? `
      <div class="ai-fb-box">
        ${Array.isArray(fb.cause_tags) && fb.cause_tags.length ? `<div class="wl-tags" style="margin:0;">${fb.cause_tags.map(t => `<span class="wl-tag ${tagClass(t)}">${escapeHtml(t)}</span>`).join("")}</div>` : ""}
        ${fb.comment_reply ? `<div class="ai-fb-row"><strong>💬 ユーザーコメントへの回答</strong>${escapeHtml(fb.comment_reply)}</div>` : ""}
        ${fb.why_wa_tle ? `<div class="ai-fb-row"><strong>なぜ WA/TLE になったか・考察ポイント</strong>${escapeHtml(fb.why_wa_tle)}</div>` : ""}
        ${fb.library_suggestion ? `<div class="ai-fb-row"><strong>既存ライブラリ（template/main.cpp・ACL）活用案</strong>${escapeHtml(fb.library_suggestion)}</div>` : ""}
        ${fb.one_line_lesson ? `<div class="ai-fb-lesson">💡 1行教訓: ${escapeHtml(fb.one_line_lesson)}</div>` : ""}
        ${simProbs}
      </div>
    ` : "";

    const statusLabelMap = {
      reviewed: "AIレビュー済",
      skipped: "スキップ済",
      archived: "アーカイブ済",
      pending: "要レビュー",
    };
    const metaParts = [
      statusLabelMap[item.status] || "要レビュー",
      `非AC ${item.wa_count || 0}回`,
      `所要 ${elapsedMin}分`,
    ];
    if (Array.isArray(item.reasons) && item.reasons.length) {
      metaParts.push(item.reasons.join(" / "));
    }

    return `
      <div class="wl-card">
        <div class="wl-card-top">
          <div class="wl-title">
            ${rqCategoryBadge(item.category)}
            <a class="mono" href="${safeHref(item.problem_url)}" target="_blank" rel="noopener">${escapeHtml(item.problem_id)}</a>
            <span>${escapeHtml(item.title)}</span>
            ${diffBadgeHtml(item.difficulty)}
          </div>
          <span class="meta-inline">${escapeHtml(item.submitted_at || item.detected_at || "")}</span>
        </div>
        <div class="meta-inline" style="margin-bottom:8px;">${escapeHtml(metaParts.join(" · "))}</div>
        ${userMemoHtml}
        ${fbHtml}
        <div class="wl-foot">
          <div style="display:flex;gap:4px;flex-wrap:wrap;">
            <a class="btn btn-sm btn-ghost" href="${safeHref(item.problem_url)}" target="_blank" rel="noopener">問題 ↗</a>
            ${nonAcLink}
            ${acLink}
          </div>
          <div style="display:flex;gap:4px;flex-wrap:wrap;">
            <button class="btn btn-sm btn-primary server-only" type="button" data-action="open-review-by-id" data-id="${escapeHtml(item.id)}">🔍 レビュー</button>
            ${item.status === "pending" ? `<button class="btn btn-sm btn-ghost server-only" type="button" data-action="skip-review-item" data-id="${escapeHtml(item.id)}" title="不要なレビューをスキップ">✕ スキップ</button>` : ""}
            <button class="btn btn-sm btn-ghost" type="button" data-action="open-similar" data-pid="${escapeHtml(item.problem_id)}">類題</button>
          </div>
        </div>
      </div>
    `;
  }).join("") + (rqLimitActive ? `
    <div style="text-align:center;padding:8px 0;">
      <button class="btn btn-sm btn-ghost" type="button" data-action="toggle-rq-show-all">残り ${allItems.length - 5} 件をすべて表示（14日超は自動アーカイブ）</button>
    </div>
  ` : (APP.rqStatusFilter === "pending" && APP.rqShowAllPending && allItems.length > 5 ? `
    <div style="text-align:center;padding:8px 0;">
      <button class="btn btn-sm btn-ghost" type="button" data-action="toggle-rq-show-all">優先上位5件に戻す</button>
    </div>
  ` : ""));
}

window.updateWlStatus = function(id, status) {
  const item = (APP.data.state.weakness_logs || []).find(x => x.id === id);
  if (!item) return;
  item.status = status;
  renderWeakness();
  persistState(`ステータスを「${status}」に更新しました`);
};

window.deleteWlEntry = function(id) {
  if (!confirm("このカルテ項目を削除しますか？")) return;
  APP.data.state.weakness_logs = (APP.data.state.weakness_logs || []).filter(x => x.id !== id);
  renderWeakness();
  persistState("カルテ項目を削除しました");
};

window.prefillWeakness = function(pid) {
  document.getElementById("wl-pid").value = pid;
  updateWlPidPreview();
  switchTab("weakness");
  document.getElementById("wl-memo").focus();
};

function updateWlPidPreview() {
  const pid = document.getElementById("wl-pid").value.trim().toLowerCase();
  const prev = document.getElementById("wl-pid-preview");
  const idx = APP.data.problem_index || {};
  const found = idx[pid];
  if (found) {
    prev.innerHTML = `${escapeHtml(found.t)} · ${diffBadgeHtml(found.d)} · 帯: ${escapeHtml(found.b)}`;
  } else {
    prev.textContent = pid ? "ローカルキャッシュに未登録の問題IDです（そのまま登録できます）" : "問題IDを入力するとタイトル・Diffを自動補完します";
  }
}

/* TAB 4: SIMILAR PROBLEMS */
function renderSimilarQuickChips() {
  const recent = (APP.data.summary.recent_abc_unsolved_df || []).slice(0, 8);
  const el = document.getElementById("sim-quick-chips");
  el.innerHTML = `<span class="card-sub">直近未ACから即検索:</span>` + recent.map(r => `
    <button type="button" class="chip mono" data-action="open-similar" data-pid="${escapeHtml(r.id)}">${escapeHtml(r.id)} (${r.difficulty ?? "?"})</button>
  `).join("");
}

window.openSimilarFor = function(pid) {
  APP.simMode = "id";
  updateSimModeUi();
  document.getElementById("sim-pid").value = pid;
  switchTab("similar");
  runSimilarSearch();
};

function updateSimModeUi() {
  document.getElementById("sim-mode-id").classList.toggle("active", APP.simMode === "id");
  document.getElementById("sim-mode-diff").classList.toggle("active", APP.simMode === "diff");
  document.getElementById("sim-id-row").style.display = APP.simMode === "id" ? "flex" : "none";
  document.getElementById("sim-diff-row").style.display = APP.simMode === "diff" ? "flex" : "none";
}

function indexRankJs(idx) {
  const m = { A:1, B:2, C:3, D:4, E:5, F:6, G:7, H:8, EX:8 };
  return m[String(idx || "").toUpperCase()] || null;
}

function runSimilarClientSide() {
  const unsolved = APP.data.unsolved_problems || [];
  const pIndex = APP.data.problem_index || {};
  const tagMap = APP.data.problem_tags || {};
  const limit = Number(document.getElementById("sim-limit").value || 12);
  const attFirst = document.getElementById("sim-att-first").checked;
  const includeAc = Boolean(document.getElementById("sim-include-ac")?.checked);

  let pool = unsolved;
  if (includeAc) {
    const unsolvedMap = Object.create(null);
    for (const u of unsolved) unsolvedMap[u.id] = u;
    pool = Object.entries(pIndex).map(([id, info]) => {
      if (unsolvedMap[id]) return unsolvedMap[id];
      return {
        id,
        t: info.t,
        d: info.d,
        col: info.col,
        b: info.b,
        s: info.s,
        i: info.i,
        n: info.n || 0,
        u: info.u,
        st: "AC済",
      };
    });
  }

  if (APP.simMode === "id") {
    const pid = document.getElementById("sim-pid").value.trim().toLowerCase();
    const range = Number(document.getElementById("sim-range").value || 150);
    const sameBandOnly = document.getElementById("sim-same-band").checked;
    const target = pIndex[pid];
    if (!target) return { error: `問題ID「${pid}」が見つかりません。` };
    if (target.d === null || target.d === undefined) return { error: `問題「${pid}」にはDifficultyが未設定です。難易度帯モードで検索してください。` };

    const refDiff = target.d;
    const targetTags = tagMap[pid] || [];
    const targetTagSet = new Set(targetTags);
    const lo = refDiff - range, hi = refDiff + range;
    const tRank = indexRankJs(target.i);

    let cands = [];
    for (const p of pool) {
      if (p.id === pid || p.d === null || p.d < lo || p.d > hi) continue;
      const sameSeries = p.s === target.s;
      const sameBand = p.b === target.b;
      const pRank = indexRankJs(p.i);
      const adj = sameSeries && tRank && pRank && Math.abs(pRank - tRank) <= 1;
      if (sameBandOnly && !(sameBand || adj)) continue;
      const tier = (sameSeries && p.i === target.i) ? 0 : sameBand ? 1 : adj ? 2 : 3;
      const pTags = tagMap[p.id] || [];
      const shared = pTags.filter(t => targetTagSet.has(t));
      cands.push({ ...p, delta: p.d - refDiff, abs_delta: Math.abs(p.d - refDiff), tier, tags: pTags, shared_tags: shared });
    }
    if (sameBandOnly && cands.length < limit) {
      const seen = new Set(cands.map(c => c.id));
      for (const p of pool) {
        if (p.id === pid || seen.has(p.id) || p.d === null || p.d < lo || p.d > hi) continue;
        const pTags = tagMap[p.id] || [];
        const shared = pTags.filter(t => targetTagSet.has(t));
        cands.push({ ...p, delta: p.d - refDiff, abs_delta: Math.abs(p.d - refDiff), tier: 3, tags: pTags, shared_tags: shared });
      }
    }
    cands.sort((a, b) => {
      if (b.shared_tags.length !== a.shared_tags.length) return b.shared_tags.length - a.shared_tags.length;
      if (attFirst) {
        const aa = a.st === "Attempted" ? 0 : 1, bb = b.st === "Attempted" ? 0 : 1;
        if (aa !== bb) return aa - bb;
      }
      if (a.tier !== b.tier) return a.tier - b.tier;
      if (a.abs_delta !== b.abs_delta) return a.abs_delta - b.abs_delta;
      return b.n - a.n;
    });
    return {
      target: { id: pid, ...target, tags: targetTags },
      reference_difficulty: refDiff,
      range,
      candidates: cands.slice(0, limit),
    };
  } else {
    const refDiff = Number(document.getElementById("sim-ref-diff").value || 1750);
    const range = Number(document.getElementById("sim-diff-range").value || 150);
    const band = document.getElementById("sim-band").value;
    const lo = refDiff - range, hi = refDiff + range;
    let cands = pool.filter(p => {
      if (p.d === null || p.d < lo || p.d > hi) return false;
      if (band === "ALL") return true;
      if (band === "ABC" || band === "ARC") return p.s === band.toLowerCase();
      return p.b === band;
    }).map(p => ({ ...p, delta: p.d - refDiff, abs_delta: Math.abs(p.d - refDiff), tags: tagMap[p.id] || [], shared_tags: [] }));
    cands.sort((a, b) => {
      if (attFirst) {
        const aa = a.st === "Attempted" ? 0 : 1, bb = b.st === "Attempted" ? 0 : 1;
        if (aa !== bb) return aa - bb;
      }
      if (a.abs_delta !== b.abs_delta) return a.abs_delta - b.abs_delta;
      return b.n - a.n;
    });
    return {
      target: null,
      reference_difficulty: refDiff,
      range,
      band_filter: band,
      candidates: cands.slice(0, limit),
    };
  }
}

async function runSimilarSearch() {
  let payload = null;
  if (APP.serverMode) {
    try {
      const params = new URLSearchParams();
      params.set("limit", document.getElementById("sim-limit").value || "12");
      params.set("attempted_first", document.getElementById("sim-att-first").checked ? "1" : "0");
      params.set("include_ac", document.getElementById("sim-include-ac")?.checked ? "1" : "0");
      if (APP.simMode === "id") {
        params.set("problem", document.getElementById("sim-pid").value.trim());
        params.set("range", document.getElementById("sim-range").value || "150");
        params.set("all_contests", document.getElementById("sim-same-band").checked ? "0" : "1");
      } else {
        params.set("diff", document.getElementById("sim-ref-diff").value || "1750");
        params.set("range", document.getElementById("sim-diff-range").value || "150");
        params.set("band", document.getElementById("sim-band").value || "ALL");
      }
      const res = await fetch(apiUrl(`/api/similar?${params.toString()}`));
      const json = await res.json();
      if (res.ok) payload = normalizeSimilarPayload(json);
      else payload = { error: json.error || "検索エラー" };
    } catch (_) {
      payload = runSimilarClientSide();
    }
  } else {
    payload = runSimilarClientSide();
  }

  const refCard = document.getElementById("sim-ref-card");
  const tbody = document.getElementById("sim-tbody");
  if (payload.error) {
    refCard.innerHTML = `<div class="pill" style="color:#fca5a5;border-color:rgba(239,68,68,0.4);">${escapeHtml(payload.error)}</div>`;
    tbody.innerHTML = "";
    return;
  }

  const lo = payload.reference_difficulty - payload.range;
  const hi = payload.reference_difficulty + payload.range;
  if (payload.target) {
    const t = payload.target;
    const tTags = (t.tags || []).map(tg => `<span class="tag-pill">${escapeHtml(tg)}</span>`).join("");
    refCard.innerHTML = `
      <div class="wl-card" style="padding:11px 14px;">
        <div class="wl-title">
          <span class="meta-inline">基準問題:</span>
          <a class="mono" href="${safeHref(t.u || t.url)}" target="_blank" rel="noopener">${escapeHtml(t.id)}</a>
          <span>${escapeHtml(t.t || t.title)}</span>
          ${diffBadgeHtml(payload.reference_difficulty)}
          <span class="meta-inline">${escapeHtml(t.b || t.band)} · 探索 Diff ${lo}〜${hi} (±${payload.range})</span>
        </div>
        ${tTags ? `<div style="margin-top:6px;">${tTags}</div>` : ""}
      </div>`;
  } else {
    refCard.innerHTML = `
      <div class="wl-card" style="padding:11px 14px;">
        <div class="wl-title">
          <span class="meta-inline">探索条件:</span>
          ${diffBadgeHtml(payload.reference_difficulty)}
          <span class="meta-inline">範囲 ${lo}〜${hi} (±${payload.range}) · 帯 ${escapeHtml(payload.band_filter || "ALL")}</span>
        </div>
      </div>`;
  }

  const rows = payload.candidates || [];
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">該当する未AC類題が見つかりませんでした。Diff幅を広げてお試しください。</td></tr>`;
    return;
  }
  tbody.innerHTML = rows.map(c => {
    const sign = c.delta >= 0 ? "+" : "";
    const sharedSet = new Set(c.shared_tags || []);
    const tagHtml = (c.tags || []).length
      ? `<div>${c.tags.map(tg => `<span class="tag-pill ${sharedSet.has(tg) ? "shared" : ""}">${escapeHtml(tg)}</span>`).join("")}</div>`
      : "";
    return `
      <tr>
        <td class="mono"><a href="${safeHref(c.u)}" target="_blank" rel="noopener">${escapeHtml(c.id)}</a></td>
        <td class="col-band"><span class="meta-inline">${escapeHtml(c.b)}</span></td>
        <td>
          <a href="${safeHref(c.u)}" target="_blank" rel="noopener">${escapeHtml(c.t)}</a>
          ${tagHtml}
        </td>
        <td>${diffBadgeHtml(c.d, ` (${sign}${c.delta})`)}</td>
        <td>${statusBadgeHtml(c.st)}</td>
        <td style="white-space:nowrap;">
          <a class="btn btn-sm" href="${safeHref(c.u)}" target="_blank" rel="noopener">開く ↗</a>
          <button class="btn btn-sm btn-ghost" type="button" data-action="start-solve-timer" data-pid="${escapeHtml(c.id)}" data-title="${escapeHtml(c.t)}" data-url="${safeHref(c.u)}" data-min="20" title="経過時間を計測">▶ 計測</button>
          <button class="btn btn-sm btn-ghost server-only" type="button" data-action="open-review-modal" data-pid="${escapeHtml(c.id)}" data-url="${safeHref(c.u)}" data-mode="hint" title="解答前ヒント">💡</button>
          <button class="btn btn-sm btn-ghost server-only" type="button" data-action="open-quick-review" data-pid="${escapeHtml(c.id)}" data-title="${escapeHtml(c.t)}" data-url="${safeHref(c.u)}" title="10秒クイック振り返り">🔍</button>
          <button class="btn btn-sm btn-ghost server-only" type="button" data-action="quick-add-weekly" data-pid="${escapeHtml(c.id)}">＋今週</button>
        </td>
      </tr>
    `;
  }).join("");
}

function normalizeSimilarPayload(p) {
  const tTags = (p.target && p.target.tags) || p.target_tags || [];
  return {
    target: p.target ? { id: p.target.id, t: p.target.title, b: p.target.band, d: p.target.difficulty, u: p.target.url, tags: tTags } : null,
    reference_difficulty: p.reference_difficulty,
    range: p.range,
    band_filter: p.band_filter,
    candidates: (p.candidates || []).map(c => ({
      id: c.id, b: c.band, t: c.title, d: c.difficulty, delta: c.delta, st: c.status, u: c.url,
      tags: c.tags || [], shared_tags: c.shared_tags || [],
    })),
  };
}

/* SYNC & EVENTS */
function switchTab(tabName) {
  if (tabName !== "similar") APP.prevTab = tabName;
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === tabName));
  document.querySelectorAll(".tab-panel").forEach(p => p.classList.toggle("active", p.id === `tab-${tabName}`));
}

async function handleSyncClick() {
  if (!APP.serverMode) {
    showToast("同期機能は `python scripts/server.py` 起動中（http://localhost:8000）で利用できます");
    return;
  }
  const btn = document.getElementById("btn-sync");
  const icon = document.getElementById("sync-icon");
  btn.disabled = true;
  icon.innerHTML = `<span class="spinner"></span>`;
  showToast("AtCoder Problems APIから最新データを差分取得中...");
  try {
    const res = await apiPost("/api/sync");
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "Sync failed");
    APP.data = json;
    renderAll();
    runSimilarSearch();
    const added = json.summary?.added_submissions ?? 0;
    showToast(`同期完了！ 新規提出 +${added} 件 / Unique AC ${json.summary.unique_ac} 問`);
  } catch (err) {
    showToast("同期エラー: " + err.message);
  } finally {
    btn.disabled = false;
    icon.textContent = "↻";
  }
}

async function handleSyncPushClick() {
  if (!APP.serverMode) {
    showToast("GitHub公開機能はローカルサーバー起動中のみ利用できます");
    return;
  }
  const btn = document.getElementById("btn-sync-push");
  const syncBtn = document.getElementById("btn-sync");
  const icon = document.getElementById("sync-push-icon");
  btn.disabled = true;
  syncBtn.disabled = true;
  icon.innerHTML = `<span class="spinner"></span>`;
  showToast("最新データを同期し、docs/index.html + docs/data.json を GitHub へ公開中...");
  try {
    const res = await apiPost("/api/sync_push");
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "Sync & Push failed");
    APP.data = json;
    renderAll();
    runSimilarSearch();
    const pub = json.publish || {};
    const added = json.summary?.added_submissions ?? 0;
    if (pub.ok) {
      showToast(`同期(+${added}件)完了: ${pub.message}`);
    } else {
      showToast(`同期(+${added}件)は完了しましたがGit公開に失敗: ${pub.message || "エラー"}`);
    }
  } catch (err) {
    showToast("Sync & GitHub公開エラー: " + err.message);
  } finally {
    btn.disabled = false;
    syncBtn.disabled = false;
    icon.textContent = "⬆";
  }
}

function bindEvents() {
  document.querySelectorAll(".tab-btn").forEach(btn => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.getElementById("btn-sync").addEventListener("click", handleSyncClick);
  document.getElementById("btn-sync-push").addEventListener("click", handleSyncPushClick);

  // Add weekly task
  document.getElementById("add-task-form").addEventListener("submit", e => {
    e.preventDefault();
    const inp = document.getElementById("new-task-input");
    const txt = inp.value.trim();
    if (!txt) return;
    const mUrl = txt.match(/atcoder\.jp\/contests\/[^/\s]+\/tasks\/([a-z0-9_]+)/i);
    const mId = txt.match(/\b([a-z0-9]+(?:_[a-z0-9]+)+)\b/i);
    const m = mUrl || mId;
    const pid = m ? m[1].toLowerCase() : null;
    const pInfo = pid && APP.data.problem_index ? APP.data.problem_index[pid] : null;
    APP.data.state.weekly_tasks.push({
      id: "task-" + Date.now(),
      group: "カスタムタスク",
      problem_id: pid,
      text: txt,
      note: pInfo ? `${pInfo.t} (Diff ${pInfo.d ?? "未設定"})` : "",
      url: pInfo ? pInfo.u : null,
      done: false,
    });
    inp.value = "";
    renderWeeklyPanel();
    persistState("今週のタスクを追加しました");
  });

  // Unsolved filters
  applyPresetBounds(APP.unsolvedPreset);
  document.querySelectorAll("#diff-preset-chips .chip").forEach(btn => {
    btn.addEventListener("click", () => {
      APP.unsolvedPreset = btn.dataset.preset;
      APP.unsolvedRecentAbc = false;
      APP.unsolvedShowLimit = 60;
      applyPresetBounds(APP.unsolvedPreset);
      updateUnsolvedChips();
      renderUnsolved();
    });
  });
  const UNRATED_SERIES = new Set(["dp", "typical90", "tessoku-book", "tdpc", "practice2", "math-and-algorithm"]);
  document.querySelectorAll("[data-series]").forEach(btn => {
    btn.addEventListener("click", () => {
      APP.unsolvedSeries = btn.dataset.series;
      APP.unsolvedRecentAbc = false;
      APP.unsolvedShowLimit = 60;
      if (APP.diffMode === "official" && UNRATED_SERIES.has(APP.unsolvedSeries) && APP.unsolvedPreset !== "all" && APP.unsolvedPreset !== "unrated") {
        APP.unsolvedPreset = "all";
        applyPresetBounds("all");
      }
      updateUnsolvedChips();
      renderUnsolved();
    });
  });
  document.getElementById("unsolved-status-chips")?.addEventListener("click", e => {
    const btn = e.target.closest("[data-pstatus]");
    if (!btn) return;
    APP.unsolvedStatus = btn.dataset.pstatus || "unsolved";
    APP.unsolvedAttemptedOnly = APP.unsolvedStatus === "attempted";
    document.querySelectorAll("#unsolved-status-chips [data-pstatus]").forEach(b => {
      b.classList.toggle("active", b.dataset.pstatus === APP.unsolvedStatus);
    });
    const attBtn = document.getElementById("toggle-attempted");
    if (attBtn) attBtn.classList.toggle("active", APP.unsolvedAttemptedOnly);
    APP.unsolvedShowLimit = 80;
    renderUnsolved();
  });

  document.getElementById("toggle-diff-mode")?.addEventListener("click", () => {
    APP.diffMode = APP.diffMode === "modern" ? "official" : "modern";
    const btn = document.getElementById("toggle-diff-mode");
    if (btn) {
      btn.classList.toggle("active", APP.diffMode === "modern");
      btn.textContent = APP.diffMode === "modern" ? "🧭 現代・単体換算 (推定込)" : "📊 公式Diff基準";
    }
    APP.unsolvedShowLimit = 60;
    renderUnsolved();
  });
  document.getElementById("toggle-attempted").addEventListener("click", () => {
    APP.unsolvedAttemptedOnly = !APP.unsolvedAttemptedOnly;
    APP.unsolvedShowLimit = 60;
    updateUnsolvedChips();
    renderUnsolved();
  });
  document.getElementById("toggle-recent-abc").addEventListener("click", () => {
    APP.unsolvedRecentAbc = !APP.unsolvedRecentAbc;
    APP.unsolvedShowLimit = 60;
    updateUnsolvedChips();
    renderUnsolved();
  });
  ["unsolved-search", "unsolved-min", "unsolved-max", "unsolved-sort"].forEach(id => {
    document.getElementById(id).addEventListener("input", () => {
      if (id === "unsolved-min" || id === "unsolved-max") {
        APP.unsolvedPreset = "custom";
        updateUnsolvedChips();
      }
      APP.unsolvedShowLimit = 60;
      renderUnsolved();
    });
  });
  document.getElementById("btn-reset-unsolved").addEventListener("click", () => {
    APP.unsolvedPreset = "blue";
    APP.unsolvedSeries = "all";
    APP.unsolvedFocus = "balanced";
    APP.unsolvedAttemptedOnly = false;
    APP.unsolvedRecentAbc = false;
    APP.unsolvedShowLimit = 60;
    document.getElementById("unsolved-search").value = "";
    document.getElementById("unsolved-sort").value = "attempted-newest";
    applyPresetBounds("blue");
    updateUnsolvedChips();
    renderUnsolved();
  });
  document.getElementById("btn-load-more").addEventListener("click", () => {
    APP.unsolvedShowLimit += 60;
    renderUnsolved();
  });

  // Weakness form
  document.getElementById("wl-pid").addEventListener("input", updateWlPidPreview);
  document.querySelectorAll("#wl-tag-selector .chip").forEach(btn => {
    const tag = btn.dataset.tag;
    btn.classList.toggle("active", APP.selectedFormTags.has(tag));
    btn.addEventListener("click", () => {
      if (APP.selectedFormTags.has(tag)) APP.selectedFormTags.delete(tag);
      else APP.selectedFormTags.add(tag);
      btn.classList.toggle("active", APP.selectedFormTags.has(tag));
    });
  });
  const wlFormEl = document.getElementById("wl-form");
  wlFormEl.addEventListener("keydown", e => {
    if (e.key === "Enter" && (e.isComposing || e.keyCode === 229)) e.preventDefault();
  });
  wlFormEl.addEventListener("submit", async e => {
    e.preventDefault();
    const submitBtn = wlFormEl.querySelector("button[type='submit']");
    if (submitBtn && submitBtn.disabled) return;
    const pid = document.getElementById("wl-pid").value.trim().toLowerCase();
    const memo = document.getElementById("wl-memo").value.trim();
    const prev = document.getElementById("wl-prev").value.trim();
    const status = document.getElementById("wl-status").value;
    const tags = Array.from(APP.selectedFormTags);
    if (!pid || !memo) return;

    const pInfo = (APP.data.problem_index || {})[pid];
    const entry = {
      id: "wl-" + Date.now(),
      date: new Date().toISOString().slice(0, 10),
      problem_id: pid,
      title: pInfo ? pInfo.t : pid,
      difficulty: pInfo ? pInfo.d : null,
      color: pInfo ? pInfo.col : "未設定",
      url: pInfo ? pInfo.u : `https://atcoder.jp/contests/${pid.split("_")[0]}/tasks/${pid}`,
      status,
      tags: tags.length ? tags : (status === "AC済" ? [] : ["未分類"]),
      memo,
      prevention: prev,
    };

    if (APP.serverMode) {
      if (submitBtn) submitBtn.disabled = true;
      try {
        const res = await apiPost("/api/weakness", entry);
        const json = await res.json();
        if (!res.ok) throw new Error(json.error || "Save failed");
        APP.data.state.weakness_logs = json.weakness_logs;
        if (json.bug_dna) APP.data.bug_dna = json.bug_dna;
        showToast("カルテ（JSON & weakness_log.md）に保存しました");
      } catch (err) {
        showToast("保存に失敗しました: " + err.message);
        return;
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    } else {
      APP.data.state.weakness_logs.unshift(entry);
      persistState("カルテに追加しました");
    }

    document.getElementById("wl-pid").value = "";
    document.getElementById("wl-memo").value = "";
    document.getElementById("wl-prev").value = "";
    updateWlPidPreview();
    renderWeakness();
  });

  // Similar form
  document.getElementById("sim-mode-id").addEventListener("click", () => { APP.simMode = "id"; updateSimModeUi(); });
  document.getElementById("sim-mode-diff").addEventListener("click", () => { APP.simMode = "diff"; updateSimModeUi(); });
  document.getElementById("sim-form").addEventListener("submit", e => {
    e.preventDefault();
    runSimilarSearch();
  });

  bindVconEvents();
  bindInSiteEvents();
  bindDelegatedActions();
}

function bindDelegatedActions() {
  document.addEventListener("click", e => {
    const el = e.target.closest("[data-action]");
    if (!el) return;
    const act = el.dataset.action;
    if (act === "adjust-hours") adjustHours(Number(el.dataset.delta || 0));
    else if (act === "reset-hours") resetHours();
    else if (act === "jump-unsolved-preset") jumpToUnsolvedPreset(el.dataset.preset);
    else if (act === "jump-unsolved-custom") jumpToUnsolvedCustom(el.dataset.bucket);
    else if (act === "delete-task") deleteTask(el.dataset.id);
    else if (act === "quick-add-weekly") quickAddWeeklyProblem(el.dataset.pid);
    else if (act === "open-similar") openSimilarFor(el.dataset.pid);
    else if (act === "open-review-modal") {
      const pid = el.dataset.pid;
      const mode = el.dataset.mode || "review";
      openReviewModal(pid ? { problem_id: pid, problem_url: el.dataset.url || "", initialMode: mode } : { initialMode: mode });
    }
    else if (act === "open-review-by-id") {
      document.getElementById("closing-modal")?.classList.remove("open");
      openReviewModalById(el.dataset.id);
    }
    else if (act === "skip-review-item") skipReviewQueueItem(el.dataset.id);
    else if (act === "reveal-pattern-flash") {
      const pid = el.dataset.id;
      const ans = document.getElementById("flash-ans-" + pid);
      const wrap = document.getElementById("flash-reveal-wrap-" + pid);
      if (ans) ans.style.display = "block";
      if (wrap) wrap.style.display = "none";
    }
    else if (act === "review-pattern-flash") {
      submitPatternFlashReview(el.dataset.id, el.dataset.ok === "1");
    }
    else if (act === "close-similar-view") {
      switchTab(APP.prevTab || "overview");
    }
    else if (act === "toggle-rq-show-all") { APP.rqShowAllPending = !APP.rqShowAllPending; renderReviewQueue(); }
    else if (act === "open-review-recent-ac") {
      const idx = Number(el.dataset.idx);
      const list = RAC_SHOW_ALL ? (APP.data.recent_ac_problems || []) : (APP.data.recent_ac_problems || []).slice(0, 20);
      const it = list[idx];
      if (it) {
        const rq = (APP.data.review_queue || []).find(r => (r.problem_id || "").toLowerCase() === (it.problem_id || "").toLowerCase());
        openReviewModal(rq ? { ...rq, ac_url: rq.ac_url || it.ac_url, latest_non_ac_url: rq.latest_non_ac_url || it.latest_non_ac_url } : {
          problem_id: it.problem_id,
          problem_url: it.problem_url,
          ac_url: it.ac_url,
          latest_non_ac_url: it.latest_non_ac_url,
          initialMode: "review",
        });
      }
    }
    else if (act === "copy-auto-review") copyAutoReviewCmd(el.dataset.pid || "");
    else if (act === "set-wl-filter") setWlFilter(el.dataset.tag);
    else if (act === "delete-wl-entry") deleteWlEntry(el.dataset.id);
    else if (act === "set-rq-status") setRqStatusFilter(el.dataset.status);
    else if (act === "set-rq-cat") setRqCatFilter(el.dataset.cat);
    else if (act === "fetch-sub-modal") fetchSubmissionIntoModal(el.dataset.url, el.dataset.label || "提出コード");
    else if (act === "select-vcon-preset") selectVconPreset(el.dataset.preset);
    else if (act === "focus-vcon-slot") focusVconSlot(Number(el.dataset.idx));
    else if (act === "adjust-vcon-wa") adjustVconWa(Number(el.dataset.idx), Number(el.dataset.delta));
    else if (act === "toggle-vcon-ac") toggleVconAc(Number(el.dataset.idx));
    else if (act === "reroll-vcon-slot") rerollVconSlot(Number(el.dataset.idx));
    else if (act === "delete-vcon-history") deleteVconHistory(el.dataset.id);
    else if (act === "prefill-weakness") prefillWeakness(el.dataset.pid);
    else if (act === "set-daily-mode") setDailyMode(el.dataset.mode);
    else if (act === "reroll-daily-slot") rerollDailySlot(el.dataset.slot);
    else if (act === "rate-daily-sr") rateDailySr(el.dataset.slot, el.dataset.rating);
    else if (act === "toggle-daily-done") toggleDailyDone(el.dataset.slot, el.dataset.done === "1");
    else if (act === "switch-tab3-sub") switchTab3Sub(el.dataset.sub);
    else if (act === "set-pat-tag") { APP.patFilterTag = el.dataset.tag; renderPatternBook(); }
    else if (act === "delete-pattern") deletePatternEntry(el.dataset.id);
    else if (act === "set-drill-dur") setDrillDuration(Number(el.dataset.sec || 180));
    else if (act === "record-drill") recordDrillOutcome(el.dataset.outcome);
    else if (act === "set-rm-mode") setReviewModalMode(el.dataset.mode);
    else if (act === "set-hint-situation") setHintSituation(el.dataset.sit);
    else if (act === "set-hint-level") setHintLevel(el.dataset.lv);
    else if (act === "set-unsolved-focus") {
      APP.unsolvedFocus = el.dataset.focus || "balanced";
      APP.unsolvedRecentAbc = false;
      APP.unsolvedShowLimit = 60;
      if (APP.unsolvedFocus !== "balanced") {
        APP.unsolvedPreset = "all";
        applyPresetBounds("all");
      }
      updateUnsolvedChips();
      renderUnsolved();
    }
    else if (act === "start-solve-timer") {
      startSolveTimer({
        problem_id: el.dataset.pid || "",
        title: el.dataset.title || el.dataset.pid || "",
        url: el.dataset.url || "",
        target_min: Number(el.dataset.min || 20),
      });
    }
    else if (act === "open-quick-review") {
      openQuickReviewModal({
        problem_id: el.dataset.pid || "",
        title: el.dataset.title || el.dataset.pid || "",
        url: el.dataset.url || "",
        slot_id: el.dataset.slot || "",
      });
    }
    else if (act === "set-qr-status") setQrStatus(el.dataset.status || "AC済");
    else if (act === "toggle-qr-tag") toggleQrTag(el.dataset.tag || "");
    else if (act === "set-qr-diff-delta") setQrDiffDelta(Number(el.dataset.delta || 0), el);
    else if (act === "ai-estimate-diff") runAiEstimateDiff(el.dataset.pid || "", el);
    else if (act === "resolve-pending-req") resolvePendingReq(el.dataset.id || "", el.dataset.status || "done");
    else if (act === "toggle-rm-genre") {
      const g = el.dataset.gtag;
      if (g) {
        if (RM.genreTags.has(g)) RM.genreTags.delete(g);
        else RM.genreTags.add(g);
        updateRmTagUi();
      }
    }
  });

  document.addEventListener("change", e => {
    const el = e.target.closest("[data-action]");
    if (!el) return;
    const act = el.dataset.action;
    if (act === "toggle-task") toggleTask(el.dataset.id, el.checked);
    else if (act === "toggle-library-task") toggleLibraryTask(el.dataset.id, el.checked);
    else if (act === "update-wl-status") updateWlStatus(el.dataset.id, el.value);
  });
}

/* ============================================================
   IN-SITE COMPLETION: LIBRARY CHECKLIST, RATE EDITOR, QUICK ADD, REVIEW MODAL
   ============================================================ */
const RM = {
  mode: "review",
  hintSituation: "wa",
  hintLevel: "lv1",
  queueId: "",
  acUrl: "",
  nonAcUrl: "",
  userComments: [],
  similarProblems: [],
  tags: new Set(["考察漏れ"]),
  genreTags: new Set(),
};

function setReviewModalMode(mode) {
  RM.mode = mode === "hint" ? "hint" : "review";
  document.querySelectorAll('[data-action="set-rm-mode"]').forEach(b => {
    b.classList.toggle("active", b.dataset.mode === RM.mode);
  });
  const revPane = document.getElementById("rm-review-pane");
  const hintPane = document.getElementById("rm-hint-pane");
  if (revPane) revPane.style.display = RM.mode === "review" ? "block" : "none";
  if (hintPane) hintPane.style.display = RM.mode === "hint" ? "block" : "none";
}

function setHintSituation(sit) {
  RM.hintSituation = sit || "wa";
  document.querySelectorAll("#hint-sit-chips .chip").forEach(b => {
    b.classList.toggle("active", b.dataset.sit === RM.hintSituation);
  });
}

function setHintLevel(lv) {
  RM.hintLevel = lv || "lv1";
  document.querySelectorAll("#hint-lv-chips .chip").forEach(b => {
    b.classList.toggle("active", b.dataset.lv === RM.hintLevel);
  });
}

function stripCppTemplateClient(code) {
  const lines = String(code || "").split(/\r?\n/);
  let i = 0;
  let depth = 0;
  let stripped = false;
  while (i < lines.length) {
    const s = lines[i].trim();
    if (depth === 0) {
      if (!s || (!stripped && (s.startsWith("//") || s.startsWith("#include") || s.startsWith("using ")))) {
        i++;
        continue;
      }
      if (/^#\s*pragma\s+region\b/i.test(s)) {
        depth = 1;
        stripped = true;
        i++;
        continue;
      }
      break;
    } else {
      if (/^#\s*pragma\s+region\b/i.test(s)) depth++;
      else if (/^#\s*pragma\s+endregion\b/i.test(s)) depth = Math.max(0, depth - 1);
      i++;
    }
  }
  return stripped ? lines.slice(i).join("\n").trim() : String(code || "").trim();
}

async function runHintQuickBugCheck() {
  if (!APP.serverMode) {
    showToast("ローカル簡易バグチェックはローカルサーバー接続中に利用できます");
    return;
  }
  const pid = document.getElementById("rm-pid").value.trim().toLowerCase();
  const code = document.getElementById("rm-code").value;
  if (!code.trim()) {
    showToast("チェックするC++コードを入力または読み込んでください");
    return;
  }
  const out = document.getElementById("rm-hint-output");
  out.innerHTML = `<div class="card-sub">静的チェック実行中...</div>`;
  try {
    const res = await apiPost("/api/review/analyze", { problem_id: pid, code, include_similar: false });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "チェック失敗");
    const df = json.draft_feedback || {};
    out.innerHTML = `
      <div class="ai-fb-box">
        <div class="ai-fb-row"><strong>🔍 ローカル静的警告（ネタバレなし・テンプレート/典型罠チェック）</strong>${escapeHtml(df.why_wa_tle || "明らかな静的罠は検出されませんでした。")}</div>
        ${df.library_suggestion ? `<div class="ai-fb-row"><strong>🧰 保有ライブラリ確認</strong>${escapeHtml(df.library_suggestion)}</div>` : ""}
      </div>
    `;
    showToast("ローカル簡易バグチェックが完了しました");
  } catch (err) {
    out.innerHTML = `<div class="card-sub" style="color:#fca5a5;">チェックエラー: ${escapeHtml(err.message)}</div>`;
  }
}

function copyHintRequestPrompt() {
  const pid = document.getElementById("rm-pid").value.trim().toLowerCase() || "<problem_id>";
  const rawCode = document.getElementById("rm-code").value;
  const userCode = stripCppTemplateClient(rawCode);
  const sitLabels = { wa: "WA（答えが合わない）", tle: "TLE（時間超過）", re: "RE（実行時エラー）", stuck: "方針が立たない(stuck)" };
  const cmd = `/hint ${pid} ${RM.hintSituation} ${RM.hintLevel}`;
  let text = `${cmd}\n\n【状況】${sitLabels[RM.hintSituation] || RM.hintSituation} / ヒントレベル: ${RM.hintLevel}\n※過去問精進・復習です。完成コードや修正パッチは出さず、ルール通り段階的ヒントのみお願いします。`;
  if (userCode) {
    text += `\n\n\`\`\`cpp\n${userCode}\n\`\`\``;
  }
  const out = document.getElementById("rm-hint-output");
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text)
      .then(() => {
        showToast(`「${cmd}」の依頼文をコピーしました！Antigravityチャットに貼り付けてください`);
        out.innerHTML = `<div class="ai-fb-lesson">✓ コピー完了: <code>${escapeHtml(cmd)}</code>（テンプレート除外済みコード付き）を Antigravity チャットへ貼り付けて送信してください。</div>`;
      })
      .catch(() => showToast(`Antigravityチャットで「${cmd}」を実行してください`));
  } else {
    showToast(`Antigravityチャットで「${cmd}」を実行してください`);
  }
}

function renderLibraryChecklist() {
  const libs = APP.data.state.library_tasks || [];
  const doneCnt = libs.filter(x => x.done).length;
  const pill = document.getElementById("lib-progress-pill");
  if (pill) pill.textContent = `${doneCnt} / ${libs.length} 整備済み`;
  const sumMeta = document.getElementById("lib-summary-meta");
  if (sumMeta) sumMeta.textContent = `${doneCnt} / ${libs.length} 整備済み`;

  const grid = document.getElementById("library-tasks-grid");
  if (!grid) return;
  const groups = [
    ["S", "Priority S · 年度内入青（1600）まで"],
    ["A", "Priority A · 青定着〜上位（1750–1999）"],
    ["B", "Priority B · 入黄（2000）向け上級"],
  ];
  grid.innerHTML = groups.map(([prio, heading]) => {
    const items = libs.filter(x => x.priority === prio);
    return `
      <div class="lib-col">
        <div class="task-group-title" style="margin-top:0;">${escapeHtml(heading)}</div>
        ${items.map(it => `
          <div class="task-item ${it.done ? "done" : ""}" style="padding:6px 4px;">
            <input type="checkbox" ${it.done ? "checked" : ""} ${APP.serverMode ? "" : "disabled"} data-action="toggle-library-task" data-id="${escapeHtml(it.id)}" />
            <div class="task-body"><div class="task-text" style="font-size:12.5px;">${escapeHtml(it.text)}</div></div>
          </div>
        `).join("")}
      </div>
    `;
  }).join("");
}

window.toggleLibraryTask = function(id, checked) {
  const item = (APP.data.state.library_tasks || []).find(x => x.id === id);
  if (!item) return;
  item.done = checked;
  renderLibraryChecklist();
  persistState(checked ? "ライブラリ整備を完了にしました" : "ライブラリ整備を未完了に戻しました");
};

window.quickAddWeeklyProblem = function(pid) {
  if (!pid) return;
  const norm = pid.trim().toLowerCase();
  const tasks = APP.data.state.weekly_tasks || [];
  if (tasks.some(t => t.problem_id === norm)) {
    showToast(`${norm} はすでに今週のチェックリストに入っています`);
    return;
  }
  const pInfo = (APP.data.problem_index || {})[norm];
  const diffStr = pInfo && pInfo.d !== null ? ` (Diff ${pInfo.d} ${pInfo.col})` : "";
  tasks.unshift({
    id: "task-q-" + Date.now(),
    group: "サイト内追加タスク",
    problem_id: norm,
    text: pInfo ? `${norm} ${pInfo.t}${diffStr}` : norm,
    note: "演習リストから追加",
    url: pInfo ? pInfo.u : `https://atcoder.jp/contests/${norm.split("_")[0]}/tasks/${norm}`,
    done: false,
  });
  renderWeeklyPanel();
  persistState(`「${norm}」を今週のチェックリストに追加しました`);
};

function updateRmTagUi() {
  document.querySelectorAll("#rm-tag-selector .chip").forEach(btn => {
    btn.classList.toggle("active", RM.tags.has(btn.dataset.rtag));
  });
  document.querySelectorAll("#rm-genre-selector .chip").forEach(btn => {
    btn.classList.toggle("active", RM.genreTags.has(btn.dataset.gtag));
  });
}

function renderRmCommentsAndSimilar() {
  const cEl = document.getElementById("rm-extracted-comments");
  if (RM.userComments.length) {
    cEl.innerHTML = `
      <div class="user-memo-box">
        <strong>📝 抽出されたテンプレート外ユーザーコメント（${RM.userComments.length}件）</strong>
        <ul>${RM.userComments.map(c => `<li>${escapeHtml(c)}</li>`).join("")}</ul>
      </div>`;
  } else {
    cEl.innerHTML = "";
  }

  const sEl = document.getElementById("rm-similar-box");
  if (RM.similarProblems.length) {
    sEl.innerHTML = `
      <div class="ai-fb-box">
        <div class="ai-fb-row">
          <strong>🎯 自動抽出された類題（定着演習におすすめ）</strong>
          <div class="vcon-hist-probs" style="margin:4px 0 0;">
            ${RM.similarProblems.map(sp => `
              <div class="vcon-hist-chip">
                <a class="mono" href="${safeHref(sp.url)}" target="_blank" rel="noopener">${escapeHtml(sp.id)}</a>
                <span>${escapeHtml(sp.title)}</span>
                ${diffBadgeHtml(sp.difficulty)}
                <button type="button" class="btn btn-sm btn-ghost" style="padding:1px 6px;font-size:11px;" data-action="quick-add-weekly" data-pid="${escapeHtml(sp.id)}">＋今週</button>
              </div>
            `).join("")}
          </div>
        </div>
      </div>`;
  } else {
    sEl.innerHTML = "";
  }
}

async function skipReviewQueueItem(queueId) {
  if (!APP.serverMode || !queueId) return;
  try {
    const res = await apiPost("/api/review/skip", { queue_id: queueId });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "スキップ失敗");
    if (json.review_queue) APP.data.review_queue = json.review_queue;
    renderWeakness();
    showToast("✓ レビューをスキップしました");
  } catch (err) {
    showToast("スキップエラー: " + err.message);
  }
}

window.openReviewModalById = function(queueId) {
  const item = (APP.data.review_queue || []).find(x => x.id === queueId);
  if (item) openReviewModal(item);
};

window.openReviewModal = function(item = null) {
  RM.queueId = item && item.id ? item.id : "";
  RM.acUrl = item && item.ac_url ? item.ac_url : "";
  RM.nonAcUrl = item && item.latest_non_ac_url ? item.latest_non_ac_url : "";
  const pid = item && item.problem_id ? item.problem_id : "";
  document.getElementById("rm-pid").value = pid;
  document.getElementById("rm-code").value = "";
  document.getElementById("rm-code-status").textContent = "";

  const links = [];
  if (item && item.problem_url) links.push(`<a class="btn btn-sm" href="${safeHref(item.problem_url)}" target="_blank" rel="noopener">問題 ↗</a>`);
  if (RM.nonAcUrl) {
    links.push(`<button class="btn btn-sm btn-warn" type="button" data-action="fetch-sub-modal" data-url="${safeHref(RM.nonAcUrl)}" data-label="非AC提出">🌐 非AC提出を読込</button>`);
    links.push(`<a class="btn btn-sm btn-ghost" href="${safeHref(RM.nonAcUrl)}" target="_blank" rel="noopener">非AC ↗</a>`);
  }
  if (RM.acUrl) {
    links.push(`<button class="btn btn-sm btn-ac-on" type="button" data-action="fetch-sub-modal" data-url="${safeHref(RM.acUrl)}" data-label="AC提出">🌐 AC提出を読込</button>`);
    links.push(`<a class="btn btn-sm btn-ghost" href="${safeHref(RM.acUrl)}" target="_blank" rel="noopener">AC ↗</a>`);
  }
  document.getElementById("rm-links").innerHTML = links.join("");

  const fb = (item && item.feedback) || {};
  RM.userComments = Array.isArray(item && item.user_comments) ? [...item.user_comments] : [];
  RM.similarProblems = Array.isArray(fb.similar_problems) ? [...fb.similar_problems] : [];
  RM.tags = new Set(Array.isArray(fb.cause_tags) && fb.cause_tags.length ? fb.cause_tags : ["考察漏れ"]);
  const existingGenre = pid ? ((APP.data?.problem_tags || {})[pid.toLowerCase()] || []) : [];
  RM.genreTags = new Set(existingGenre);
  updateRmTagUi();

  document.getElementById("rm-comment-reply").value = fb.comment_reply || "";
  document.getElementById("rm-why").value = fb.why_wa_tle || "";
  document.getElementById("rm-lib").value = fb.library_suggestion || "";
  document.getElementById("rm-lesson").value = fb.one_line_lesson || "";
  document.getElementById("rm-pat-trigger") && (document.getElementById("rm-pat-trigger").value = "");
  document.getElementById("rm-pat-solution") && (document.getElementById("rm-pat-solution").value = "");
  const hintOut = document.getElementById("rm-hint-output");
  if (hintOut) hintOut.innerHTML = "";
  setReviewModalMode(item && item.initialMode === "hint" ? "hint" : "review");
  renderRmCommentsAndSimilar();

  document.getElementById("review-modal").classList.add("open");
  if (pid && APP.serverMode) {
    loadLocalCodeForModal(true);
  }
};

window.fetchSubmissionIntoModal = async function(subUrl, label = "提出コード") {
  if (!APP.serverMode || !subUrl) return;
  const statusEl = document.getElementById("rm-code-status");
  statusEl.textContent = `AtCoder から ${label} を取得中...`;
  try {
    const res = await fetch(apiUrl(`/api/fetch_submission?url=${encodeURIComponent(subUrl)}`), {
      headers: { "X-Coach-Request": "1" },
    });
    const json = await res.json();
    if (res.ok && json.found) {
      document.getElementById("rm-code").value = json.code;
      statusEl.textContent = `✓ AtCoder の ${label} を自動取得しました (${subUrl})`;
      showToast(`AtCoder から ${label} を読み込みました`);
    } else {
      statusEl.textContent = json.error || "提出コードの取得に失敗しました。";
      showToast(json.error || "取得に失敗しました");
    }
  } catch (err) {
    statusEl.textContent = "取得エラー: " + err.message;
  }
};

function closeReviewModal() {
  document.getElementById("review-modal").classList.remove("open");
}

async function loadLocalCodeForModal(silent = false) {
  const pid = document.getElementById("rm-pid").value.trim().toLowerCase();
  const statusEl = document.getElementById("rm-code-status");
  if (!pid) {
    if (!silent) showToast("先に問題IDを入力してください");
    return;
  }
  if (!APP.serverMode) return;
  try {
    const res = await fetch(apiUrl(`/api/local_code?problem=${encodeURIComponent(pid)}`), {
      headers: { "X-Coach-Request": "1" },
    });
    const json = await res.json();
    if (res.ok && json.found) {
      document.getElementById("rm-code").value = json.code;
      statusEl.textContent = `✓ ローカルファイルを自動読込しました: ${json.path}`;
      if (!silent) showToast("WSLのローカルコードを読み込みました");
    } else if (silent && (RM.acUrl || RM.nonAcUrl)) {
      const targetUrl = RM.acUrl || RM.nonAcUrl;
      const targetLabel = RM.acUrl ? "AC提出" : "非AC提出";
      await fetchSubmissionIntoModal(targetUrl, targetLabel);
    } else {
      statusEl.textContent = "ローカルに該当 .cpp が見つかりませんでした。コードを直接貼り付けるか、上の提出読込ボタンを押してください。";
      if (!silent) showToast("該当するローカル .cpp が見つかりませんでした");
    }
  } catch (err) {
    if (!silent) showToast("ローカル読込エラー: " + err.message);
  }
}

async function runInSiteAnalyze() {
  if (!APP.serverMode) {
    showToast("コード解析はローカルサーバー起動中に利用できます");
    return;
  }
  const pid = document.getElementById("rm-pid").value.trim().toLowerCase();
  const code = document.getElementById("rm-code").value;
  const includeSimilar = document.getElementById("rm-include-similar").checked;
  if (!code.trim() && !pid) {
    showToast("問題IDまたは解析するC++コードを入力してください");
    return;
  }
  const btn = document.getElementById("btn-rm-analyze");
  btn.disabled = true;
  btn.textContent = "🤖 AIが詳細レビューを生成中...";
  try {
    const res = await apiPost("/api/review/analyze", { problem_id: pid, code, include_similar: includeSimilar });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "解析失敗");

    RM.userComments = json.user_comments_formatted || [];
    RM.similarProblems = json.similar_problems || [];
    const df = json.draft_feedback || {};
    RM.tags = new Set(df.cause_tags && df.cause_tags.length ? df.cause_tags : ["考察漏れ"]);
    if (Array.isArray(df.genre_tags) && df.genre_tags.length) {
      df.genre_tags.forEach(g => RM.genreTags.add(g));
    }
    updateRmTagUi();
    document.getElementById("rm-comment-reply").value = df.comment_reply || "";
    document.getElementById("rm-why").value = df.why_wa_tle || "";
    document.getElementById("rm-lib").value = df.library_suggestion || "";
    document.getElementById("rm-lesson").value = df.one_line_lesson || "";
    const trigEl = document.getElementById("rm-pat-trigger");
    const solEl = document.getElementById("rm-pat-solution");
    if (trigEl && !trigEl.value.trim() && df.pattern_trigger) trigEl.value = df.pattern_trigger;
    if (solEl && !solEl.value.trim() && df.pattern_solution) solEl.value = df.pattern_solution;
    renderRmCommentsAndSimilar();
    if (json.ai_used) {
      showToast(`🤖 AI詳細レビュー完了（${json.ai_model || "Gemini"}・コメント ${RM.userComments.length}件・類題 ${RM.similarProblems.length}問）`);
    } else if (json.ai_error) {
      showToast(`静的解析で代替しました（AIエラー: ${json.ai_error.slice(0, 60)}）`);
    } else {
      showToast(`解析完了（ユーザーコメント ${RM.userComments.length}件・類題 ${RM.similarProblems.length}問を抽出）`);
    }
  } catch (err) {
    showToast("解析エラー: " + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "🤖 AI詳細レビュー & コメント抽出を実行";
  }
}

async function submitInSiteReview(e) {
  e.preventDefault();
  if (!APP.serverMode) return;
  const submitBtn = document.getElementById("btn-rm-save");
  if (submitBtn && submitBtn.disabled) return;
  const pid = document.getElementById("rm-pid").value.trim().toLowerCase();
  if (!pid) {
    showToast("問題IDを入力してください");
    return;
  }
  if (submitBtn) submitBtn.disabled = true;
  const feedback = {
    cause_tags: Array.from(RM.tags).length ? Array.from(RM.tags) : ["考察漏れ"],
    comment_reply: document.getElementById("rm-comment-reply").value.trim(),
    why_wa_tle: document.getElementById("rm-why").value.trim(),
    library_suggestion: document.getElementById("rm-lib").value.trim(),
    one_line_lesson: document.getElementById("rm-lesson").value.trim(),
    similar_problems: RM.similarProblems,
  };
  const alsoWl = document.getElementById("rm-also-wl").checked;

  const patTrigger = (document.getElementById("rm-pat-trigger")?.value || "").trim();
  const patSolution = (document.getElementById("rm-pat-solution")?.value || "").trim();

  try {
    const res = await apiPost("/api/review/complete", {
      queue_id: RM.queueId,
      problem_id: pid,
      user_comments: RM.userComments,
      feedback,
      also_add_weakness_log: alsoWl,
      genre_tags: Array.from(RM.genreTags),
      pattern_trigger: patTrigger,
      pattern_solution: patSolution,
    });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "保存失敗");
    APP.data.review_queue = json.review_queue;
    APP.data.state.weakness_logs = json.weakness_logs;
    if (json.pattern_book) APP.data.pattern_book = json.pattern_book;
    if (json.problem_tags) APP.data.problem_tags = json.problem_tags;
    if (json.bug_dna) APP.data.bug_dna = json.bug_dna;
    APP.rqStatusFilter = "reviewed";
    closeReviewModal();
    renderHeader();
    renderWeakness();
    showToast(`「${pid}」のレビューを完了・保存しました！`);
  } catch (err) {
    showToast("保存エラー: " + err.message);
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

function bindInSiteEvents() {
  // Rate editor
  const rateBtn = document.getElementById("btn-edit-rate");
  const rateBar = document.getElementById("rate-editor-form");
  if (rateBtn && rateBar) {
    rateBtn.addEventListener("click", () => {
      const prof = APP.data.state.profile;
      document.getElementById("edit-cur-rate").value = prof.current_rating;
      document.getElementById("edit-high-rate").value = prof.highest_rating;
      switchTab("overview");
      rateBar.classList.toggle("open");
    });
    document.getElementById("btn-cancel-rate").addEventListener("click", () => rateBar.classList.remove("open"));
    rateBar.addEventListener("submit", e => {
      e.preventDefault();
      const cur = Number(document.getElementById("edit-cur-rate").value);
      const hi = Math.max(cur, Number(document.getElementById("edit-high-rate").value));
      APP.data.state.profile.current_rating = cur;
      APP.data.state.profile.highest_rating = hi;
      rateBar.classList.remove("open");
      renderHeader();
      renderOverview();
      persistState(`Rating を ${cur} (Max ${hi}) に更新しました`);
    });
  }

  // Review Modal
  document.getElementById("btn-close-rm").addEventListener("click", closeReviewModal);
  document.getElementById("review-modal").addEventListener("click", e => {
    if (e.target.id === "review-modal") closeReviewModal();
  });
  document.getElementById("btn-rm-load-local").addEventListener("click", () => loadLocalCodeForModal(false));
  document.getElementById("btn-rm-analyze").addEventListener("click", runInSiteAnalyze);
  document.getElementById("btn-rac-toggle-limit")?.addEventListener("click", () => {
    RAC_SHOW_ALL = !RAC_SHOW_ALL;
    renderRecentAcHistory();
  });
  document.getElementById("rm-save-form").addEventListener("submit", submitInSiteReview);
  document.querySelectorAll("#rm-tag-selector .chip").forEach(btn => {
    btn.addEventListener("click", () => {
      const t = btn.dataset.rtag;
      if (RM.tags.has(t)) RM.tags.delete(t);
      else RM.tags.add(t);
      updateRmTagUi();
    });
  });

  // Daily Mission regen & focus switcher
  const dmRegen = document.getElementById("btn-dm-regen");
  if (dmRegen) {
    dmRegen.addEventListener("click", () => {
      const curMode = APP.data?.daily_plan?.today?.mode || "standard";
      const curFocus = document.getElementById("dm-focus-select")?.value || APP.data?.daily_plan?.today?.focus || "balanced";
      setDailyMode(curMode, true, curFocus);
    });
  }
  const dmFocusSel = document.getElementById("dm-focus-select");
  if (dmFocusSel) {
    dmFocusSel.addEventListener("change", () => {
      const curMode = APP.data?.daily_plan?.today?.mode || "standard";
      setDailyMode(curMode, true, dmFocusSel.value || "balanced");
    });
  }
  const dmResetFocus = document.getElementById("btn-dm-reset-focus");
  if (dmResetFocus) {
    dmResetFocus.addEventListener("click", () => {
      const curMode = APP.data?.daily_plan?.today?.mode || "standard";
      setDailyMode(curMode, true, "balanced");
    });
  }

  // Pattern Book search & form
  const patSearch = document.getElementById("pat-search");
  if (patSearch) patSearch.addEventListener("input", renderPatternBook);
  const patForm = document.getElementById("pat-form");
  if (patForm) {
    patForm.addEventListener("submit", async e => {
      e.preventDefault();
      const trigger = document.getElementById("pat-trigger").value.trim();
      const pattern = document.getElementById("pat-solution").value.trim();
      const tags = document.getElementById("pat-tags").value.trim();
      const pids = document.getElementById("pat-pids").value.trim();
      if (!trigger || !pattern) return;
      if (!APP.serverMode) return;
      try {
        const res = await apiPost("/api/patterns", { trigger, pattern, tags, problem_ids: pids });
        const json = await res.json();
        if (!res.ok) throw new Error(json.error || "登録失敗");
        APP.data.pattern_book = json.pattern_book;
        if (json.problem_tags) APP.data.problem_tags = json.problem_tags;
        patForm.reset();
        renderWeakness();
        showToast("逆引き典型図鑑（＋問題タグ）に登録しました！");
      } catch (err) {
        showToast("登録エラー: " + err.message);
      }
    });
  }

  // 3-Minute Flash Thinking Drill Modal
  const openDrillBtn = document.getElementById("btn-open-drill");
  if (openDrillBtn) openDrillBtn.addEventListener("click", openDrillModal);
  const closeDrillBtn = document.getElementById("btn-close-drill");
  if (closeDrillBtn) closeDrillBtn.addEventListener("click", closeDrillModal);
  const drillBackdrop = document.getElementById("drill-modal");
  if (drillBackdrop) drillBackdrop.addEventListener("click", e => { if (e.target.id === "drill-modal") closeDrillModal(); });
  document.getElementById("btn-drill-next")?.addEventListener("click", () => pickDrillProblem());
  document.getElementById("drill-pool-mode")?.addEventListener("change", () => pickDrillProblem());
  document.getElementById("btn-drill-start")?.addEventListener("click", startDrillTimer);
  document.getElementById("btn-drill-pause")?.addEventListener("click", pauseDrillTimer);
  document.getElementById("btn-drill-reset")?.addEventListener("click", resetDrillTimer);
  document.getElementById("btn-hint-check")?.addEventListener("click", runHintQuickBugCheck);
  document.getElementById("btn-hint-copy")?.addEventListener("click", copyHintRequestPrompt);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      if (APP.drill.running) syncDrillTimerFromClock();
      if (typeof syncSolveTimerClock === "function" && SOLVE_TIMER.running) syncSolveTimerClock();
      if (typeof maybeRunAutoSync === "function") maybeRunAutoSync();
    }
  });

  // Pre-Contest Mode Modal
  const preBtn = document.getElementById("btn-precontest");
  if (preBtn) preBtn.addEventListener("click", openPreContestModal);
  const closePreBtn = document.getElementById("btn-close-precontest");
  if (closePreBtn) closePreBtn.addEventListener("click", closePreContestModal);
  const preBackdrop = document.getElementById("precontest-modal");
  if (preBackdrop) preBackdrop.addEventListener("click", e => { if (e.target.id === "precontest-modal") closePreContestModal(); });
  document.getElementById("btn-pre-reroll")?.addEventListener("click", () => pickPreWarmup(true));
}

/* ============================================================
   STEP 2 MODULES: TODAY'S MISSION, BUG DNA, TIME-LOSS, PATTERN BOOK,
   3-MIN FLASH DRILL, PRE-CONTEST MODE
   ============================================================ */
function renderDailyMission() {
  const dp = APP.data?.daily_plan;
  const plan = dp?.today;
  const box = document.getElementById("dm-items");
  if (!box) return;
  if (!plan || !Array.isArray(plan.items)) {
    box.innerHTML = `<div class="empty-state">日次ミッションがありません。<code>python scripts/coach_cli.py daily</code> を実行してください。</div>`;
    return;
  }

  document.getElementById("dm-title").textContent =
    `🎯 Today's Mission（${plan.date} ${plan.weekday_ja}曜）— ${plan.theme_title}`;
  document.getElementById("dm-subtitle").textContent =
    `${plan.theme_desc} · 合計目安 ${plan.total_target_min || 0}分`;

  const doneCnt = plan.items.filter(x => x.done).length;
  document.getElementById("dm-progress-pill").textContent = `${doneCnt} / ${plan.items.length} 完了`;
  const wk = APP.data?.state?.weekly;
  const wkPill = document.getElementById("dm-weekly-pill");
  if (wkPill && wk) {
    const hrs = Number(wk.hours_logged || 0).toFixed(1);
    const tgt = Number(wk.target_hours_min || 15);
    wkPill.textContent = `今週 ${hrs} / ${tgt}h`;
  }

  const curFocus = plan.focus || "balanced";
  const focusSel = document.getElementById("dm-focus-select");
  if (focusSel) focusSel.value = curFocus;
  const focusPill = document.getElementById("dm-focus-pill");
  if (focusPill) {
    if (curFocus !== "balanced") {
      focusPill.textContent = `🎯 ${plan.focus_label || curFocus}`;
      focusPill.style.display = "inline-flex";
    } else {
      focusPill.style.display = "none";
    }
  }
  const resetFocusBtn = document.getElementById("btn-dm-reset-focus");
  if (resetFocusBtn) {
    resetFocusBtn.style.display = curFocus !== "balanced" ? "inline-flex" : "none";
  }

  document.querySelectorAll("#dm-mode-controls [data-mode]").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.mode === plan.mode);
    if (!APP.serverMode) btn.disabled = true;
  });

  const tagMap = APP.data?.problem_tags || {};
  box.innerHTML = plan.items.map(it => {
    const isReac = it.kind === "reac";
    const isAntiOverfit = it.kind === "anti_overfit";
    const kindBadge = isReac
      ? `<span class="status-badge badge-reac">既AC復習 (SR)</span>`
      : (isAntiOverfit
        ? `<span class="status-badge" style="background:rgba(167,139,250,0.22);color:#c4b5fd;border:1px solid rgba(167,139,250,0.4);">🧪 過学習防止・自作初見</span>`
        : `<span class="status-badge badge-new">未AC演習</span>`);
    const metaParts = [`目安 ${it.target_min || 20}分`];
    if (it.next_due_date) metaParts.push(`次回 ${it.next_due_date}`);
    const itemTags = (it.tags && it.tags.length ? it.tags : (tagMap[it.problem_id] || [])).slice(0, 4);
    const itemTagsHtml = itemTags.length
      ? `<div>${itemTags.map(t => `<span class="tag-pill">${escapeHtml(t)}</span>`).join("")}</div>`
      : "";
    const actionArea = isReac
      ? `
        <div class="sr-btn-row server-only">
          <button type="button" class="btn btn-sm sr-btn-easy ${it.sr_rating === "easy" ? "sr-btn-active" : ""}" data-action="rate-daily-sr" data-slot="${escapeHtml(it.slot_id)}" data-rating="easy">余裕 +90日</button>
          <button type="button" class="btn btn-sm sr-btn-mid ${it.sr_rating === "slightly_stuck" ? "sr-btn-active" : ""}" data-action="rate-daily-sr" data-slot="${escapeHtml(it.slot_id)}" data-rating="slightly_stuck">少し詰まった +21日</button>
          <button type="button" class="btn btn-sm sr-btn-hard ${it.sr_rating === "unsolved" ? "sr-btn-active" : ""}" data-action="rate-daily-sr" data-slot="${escapeHtml(it.slot_id)}" data-rating="unsolved">解けず +7日</button>
        </div>`
      : `
        <div class="sr-btn-row server-only">
          <button type="button" class="btn btn-sm ${it.done ? "btn-ac-on" : "btn-primary"}" data-action="toggle-daily-done" data-slot="${escapeHtml(it.slot_id)}" data-done="${it.done ? "0" : "1"}">${it.done ? "✓ 完了済（戻す）" : "完了にする"}</button>
          ${isAntiOverfit ? `<button type="button" class="btn btn-sm btn-primary" data-action="open-custom-gen" data-source-item-id="${escapeHtml(it.problem_id || "")}" data-diff="${escapeHtml(String(it.difficulty || 1600))}" data-site="自作初見">🧪 問題を開いて解く</button>` : ""}
        </div>`;

    return `
      <div class="mission-item ${it.done ? "done" : ""}">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            ${kindBadge}
            <span class="meta-inline">${escapeHtml(metaParts.join(" · "))}</span>
          </div>
          <div style="display:flex;gap:2px;">
            ${isAntiOverfit ? "" : `<a class="btn btn-sm btn-ghost" href="${safeHref(it.url)}" target="_blank" rel="noopener">問題 ↗</a>
            <button type="button" class="btn btn-sm btn-ghost" data-action="start-solve-timer" data-pid="${escapeHtml(it.problem_id)}" data-title="${escapeHtml(it.title)}" data-url="${safeHref(it.url)}" data-min="${Number(it.target_min || 20)}" title="経過時間を計測">▶ 計測</button>
            <button type="button" class="btn btn-sm btn-ghost server-only" data-action="open-review-modal" data-pid="${escapeHtml(it.problem_id)}" data-url="${safeHref(it.url)}" data-mode="hint" title="解答前ヒント（ネタバレなし）を開く">💡</button>
            <button type="button" class="btn btn-sm btn-ghost server-only" data-action="open-quick-review" data-pid="${escapeHtml(it.problem_id)}" data-title="${escapeHtml(it.title)}" data-url="${safeHref(it.url)}" data-slot="${escapeHtml(it.slot_id)}" title="10秒クイック振り返り">🔍</button>`}
            <button type="button" class="btn btn-sm btn-ghost server-only" data-action="reroll-daily-slot" data-slot="${escapeHtml(it.slot_id)}" title="この1枠だけ差し替え">↻</button>
          </div>
        </div>
        <div class="wl-title" style="font-size:13.5px;">
          ${isAntiOverfit ? `<strong>${escapeHtml(it.title)}</strong>` : `<a class="mono" href="${safeHref(it.url)}" target="_blank" rel="noopener">${escapeHtml(it.problem_id)}</a>
          <span>${escapeHtml(it.title)}</span>`}
          ${(() => { if (isAntiOverfit) return `${diffBadgeHtml(it.difficulty)} <button type="button" class="ai-diff-why" data-why="${escapeHtml(it.ai_reason || "現代ABC基準のAI3軸査定による推定Diffです。")}" data-title="${escapeHtml(it.title || it.problem_id)}" data-diff="${escapeHtml(String(it.difficulty || ""))}" title="${escapeHtml(it.ai_reason || "クリックでAI査定の根拠を表示")}" style="background:none;border:none;padding:0 3px;font-size:10.5px;color:#c4b5fd;cursor:pointer;text-decoration:underline dotted;">AI査定ⓘ</button>`; const pi = (APP.data?.problem_index || {})[it.problem_id]; return pi ? renderUnsolvedDiffCell({ d: it.difficulty ?? pi.d, md: pi.md, mdk: pi.mdk }) : diffBadgeHtml(it.difficulty); })()}
        </div>
        ${itemTagsHtml}
        <div class="mission-reason"><strong>なぜ今日有益か:</strong> ${escapeHtml(it.reason || it.role || "")}</div>
        ${actionArea}
      </div>
    `;
  }).join("");
}

let DM_UPDATING = false;
document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-action='open-custom-gen']");
  if (!btn) return;
  const sourceItemId = btn.dataset.sourceItemId || "";
  const diffVal = Number(btn.dataset.diff || 1650);
  const siteLabel = btn.dataset.site || "外部";
  const tabBtn = document.querySelector(".tab-btn[data-tab='curriculum']");
  if (tabBtn) tabBtn.click();
  setTimeout(() => {
    const genBtn = document.getElementById("btn-cp-generate");
    if (genBtn) genBtn.scrollIntoView({ behavior: "smooth", block: "center" });
    if (sourceItemId && typeof triggerCustomProblemGenerate === "function") {
      triggerCustomProblemGenerate({
        sourceItemId,
        difficulty: diffVal,
        topic: `外部良問アレンジ (${siteLabel})`,
      });
    }
  }, 80);
});

async function setDailyMode(mode, regenerate = false, focusOverride = null) {
  if (!APP.serverMode) {
    showToast("モード切替・再編成はローカルサーバー接続中に利用できます");
    return;
  }
  if (DM_UPDATING) return;
  DM_UPDATING = true;
  const focus = focusOverride || document.getElementById("dm-focus-select")?.value || APP.data?.daily_plan?.today?.focus || "balanced";
  try {
    const res = await apiPost("/api/daily/generate", { mode, focus, regenerate });
    const text = await res.text();
    let json = {};
    try { json = JSON.parse(text); } catch (_) {
      throw new Error(`HTTP ${res.status} (サーバー応答がJSONではありません。server.pyを再起動してください)`);
    }
    if (!res.ok) {
      const msg = json.error || `HTTP ${res.status}`;
      if (msg.includes("unexpected keyword argument") || msg.includes("focus")) {
        throw new Error(`${msg}（server.pyを最新化して再起動してください）`);
      }
      throw new Error(msg);
    }
    APP.data.daily_plan = json.daily_plan;
    renderDailyMission();
    const fLbl = json.daily_plan?.today?.focus_label || "バランス";
    showToast(regenerate ? `Today's Mission を再編成しました（${fLbl}）` : `モードを「${json.daily_plan.today.mode_label} / ${fLbl}」に切り替えました`);
  } catch (err) {
    showToast("日次ミッション更新エラー: " + err.message);
  } finally {
    DM_UPDATING = false;
  }
}

async function rerollDailySlot(slotId) {
  if (!APP.serverMode) return;
  try {
    const res = await apiPost("/api/daily/reroll", { slot_id: slotId });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "リロール失敗");
    APP.data.daily_plan = json.daily_plan;
    renderDailyMission();
    showToast("1枠を差し替えました");
  } catch (err) {
    showToast("リロールエラー: " + err.message);
  }
}

async function rateDailySr(slotId, rating) {
  if (!APP.serverMode) return;
  const labelMap = { easy: "余裕 (+90日)", slightly_stuck: "少し詰まった (+21日)", unsolved: "解けず (+7日)" };
  try {
    const res = await apiPost("/api/daily/complete", { slot_id: slotId, sr_rating: rating });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "保存失敗");
    APP.data.daily_plan = json.daily_plan;
    if (json.weekly && APP.data?.state) APP.data.state.weekly = json.weekly;
    renderDailyMission();
    if (typeof renderOverview === "function") renderOverview();
    showToast(`Spaced Repetition を記録しました：${labelMap[rating] || rating}`);
  } catch (err) {
    showToast("記録エラー: " + err.message);
  }
}

async function toggleDailyDone(slotId, done) {
  if (!APP.serverMode) return;
  try {
    const res = await apiPost("/api/daily/complete", { slot_id: slotId, done });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "保存失敗");
    APP.data.daily_plan = json.daily_plan;
    if (json.weekly && APP.data?.state) APP.data.state.weekly = json.weekly;
    renderDailyMission();
    if (typeof renderOverview === "function") renderOverview();
    showToast(done ? "ミッションを完了にしました！（今週の学習時間も自動更新）" : "未完了に戻しました");
  } catch (err) {
    showToast("更新エラー: " + err.message);
  }
}

function switchTab3Sub(sub) {
  const norm = (sub === "weakness" || sub === "patterns" || sub === "knowledge") ? "knowledge" : "review";
  APP.tab3Sub = norm;
  document.querySelectorAll(".subtab-btn").forEach(b => b.classList.toggle("active", b.dataset.sub === norm));
  const pRev = document.getElementById("tab3-sub-review");
  const pRac = document.getElementById("tab3-sub-recent_ac");
  const pWl = document.getElementById("tab3-sub-weakness");
  const pPat = document.getElementById("tab3-sub-patterns");
  if (norm === "review") {
    const showRac = APP.rqStatusFilter === "recent_ac";
    pRev?.classList.toggle("active", !showRac);
    pRac?.classList.toggle("active", showRac);
    pWl?.classList.remove("active");
    pPat?.classList.remove("active");
  } else {
    pRev?.classList.remove("active");
    pRac?.classList.remove("active");
    pPat?.classList.add("active");
    pWl?.classList.add("active");
  }
}

function updateTab3AnalyticsSummary() {
  const el = document.getElementById("tab3-analytics-summary-meta");
  if (!el) return;
  const parts = [];
  const top1 = APP.data?.bug_dna?.top5?.[0];
  if (top1) parts.push(`最警戒DNA: ${top1.label} (${top1.pct}%)`);
  const tls = APP.data?.contest_time_loss?.summary;
  if (tls) {
    parts.push(`平均WAロス: ${tls.avg_debug_min ?? 0}分`);
    parts.push(`D/E逃し: D:${tls.missed_d_count || 0}/E:${tls.missed_e_count || 0}`);
  }
  el.textContent = parts.length ? parts.join(" · ") : "クリックして展開";
}

function renderBugDna() {
  updateTab3AnalyticsSummary();
  const dna = APP.data?.bug_dna;
  const el = document.getElementById("bug-dna-panel");
  const pill = document.getElementById("dna-total-pill");
  if (!el) return;
  if (!dna || !Array.isArray(dna.top5)) {
    el.innerHTML = `<div class="empty-state" style="padding:18px;">バグDNAデータがまだありません。</div>`;
    return;
  }
  if (pill) pill.textContent = `計 ${dna.total_signals || 0} シグナル`;
  const colors = ["#ef4444", "#f97316", "#eab308", "#a855f7", "#06b6d4"];
  el.innerHTML = dna.top5.map((row, idx) => {
    const samples = (row.sample_problems || []).map(p => `<code style="margin-right:4px;">${escapeHtml(p)}</code>`).join("");
    return `
      <div class="dna-row">
        <div class="dna-top">
          <strong>${idx + 1}. ${escapeHtml(row.label)}</strong>
          <span class="mono" style="color:${colors[idx] || "#67e8f9"};">${row.pct}% (${row.count})</span>
        </div>
        <div class="progress-track" style="height:8px;">
          <div class="progress-fill" style="width:${Math.max(4, row.pct)}%;background:${colors[idx] || "var(--accent)"};"></div>
        </div>
        <div class="dna-tip">${escapeHtml(row.tip)}${samples ? ` · 例: ${samples}` : ""}</div>
      </div>
    `;
  }).join("");
}

function renderContestTimeLoss() {
  updateTab3AnalyticsSummary();
  const tl = APP.data?.contest_time_loss;
  const el = document.getElementById("timeloss-panel");
  if (!el) return;
  if (!tl || !tl.contests || !tl.contests.length) {
    el.innerHTML = `<div class="empty-state" style="padding:18px;">直近の本番ABC参加履歴がありません。</div>`;
    return;
  }
  const s = tl.summary || {};
  const miniHtml = `
    <div class="tl-mini-grid">
      <div class="tl-mini"><div class="tl-mini-label">平均デバッグロス</div><div class="tl-mini-val" style="color:#fca5a5;">${s.avg_debug_min ?? 0}分</div></div>
      <div class="tl-mini"><div class="tl-mini-label">D平均初提出</div><div class="tl-mini-val" style="color:#67e8f9;">${s.avg_d_think_min ?? "-"}分</div></div>
      <div class="tl-mini"><div class="tl-mini-label">E平均初提出</div><div class="tl-mini-val" style="color:#93c5fd;">${s.avg_e_think_min ?? "-"}分</div></div>
      <div class="tl-mini"><div class="tl-mini-label">本番D/E逃し</div><div class="tl-mini-val" style="color:#fde047;">D:${s.missed_d_count || 0} / E:${s.missed_e_count || 0}</div></div>
    </div>
  `;
  const rowsHtml = tl.contests.slice(0, 8).map(c => {
    const deMiss = (c.missed_de || []).length
      ? `<span class="status-badge rq-badge-contest">${escapeHtml(c.missed_de.join(","))}逃し</span>`
      : `<span class="status-badge st-ac">D/E完</span>`;
    const probChips = (c.problems || []).filter(p => ["D", "E", "F"].includes(p.slot)).map(p => {
      const cls = p.status === "AC" ? "color:#86efac;" : "color:#fca5a5;";
      return `<span class="mono" style="font-size:11px;margin-right:6px;${cls}">${escapeHtml(p.slot)}:${p.status === "未提出" ? "未" : `${p.think_min}m+${p.debug_min}m`}</span>`;
    }).join("");
    return `
      <tr>
        <td class="mono"><strong>${escapeHtml(c.contest_id.toUpperCase())}</strong><div class="card-sub" style="font-size:10.5px;">${escapeHtml(c.date)}</div></td>
        <td><strong>${c.ac_count}AC</strong> / ${c.total_wa}WA</td>
        <td class="mono" style="color:${c.total_debug_min >= 15 ? "#fca5a5" : "var(--text)"};">${c.total_debug_min}m</td>
        <td>${deMiss}<div>${probChips}</div></td>
      </tr>
    `;
  }).join("");

  el.innerHTML = `
    ${miniHtml}
    <div class="table-wrap">
      <table>
        <thead><tr><th>ABC回</th><th>AC/WA</th><th>WAロス</th><th>D〜F内訳(考察+WA)</th></tr></thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
  `;
}

function renderPatternBook() {
  const pats = APP.data?.pattern_book || [];
  const q = (document.getElementById("pat-search")?.value || "").trim().toLowerCase();

  const tagCounts = { ALL: pats.length };
  pats.forEach(p => (p.tags || []).forEach(t => { tagCounts[t] = (tagCounts[t] || 0) + 1; }));
  const tagBox = document.getElementById("pat-tag-chips");
  if (tagBox) {
    tagBox.innerHTML = Object.entries(tagCounts).slice(0, 14).map(([t, c]) => `
      <button type="button" class="chip ${APP.patFilterTag === t ? "active" : ""}" data-action="set-pat-tag" data-tag="${escapeHtml(t)}">
        ${t === "ALL" ? "すべて" : escapeHtml(t)} (${c})
      </button>
    `).join("");
  }

  const filtered = pats.filter(p => {
    if (APP.patFilterTag !== "ALL" && !(p.tags || []).includes(APP.patFilterTag)) return false;
    if (q) {
      const hay = `${p.trigger} ${p.pattern} ${(p.tags || []).join(" ")} ${(p.problem_ids || []).join(" ")}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const el = document.getElementById("pat-cards");
  if (!el) return;
  if (!filtered.length) {
    el.innerHTML = `<div class="empty-state">一致する典型パターンはありません。</div>`;
    return;
  }
  const pIndex = APP.data?.problem_index || {};
  el.innerHTML = filtered.map(p => {
    const probLinks = (p.problem_ids || []).map(pid => {
      const info = pIndex[pid];
      const url = info ? info.u : `https://atcoder.jp/contests/${pid.split("_")[0]}/tasks/${pid}`;
      return `<a class="mono" style="font-size:12px;" href="${safeHref(url)}" target="_blank" rel="noopener">${escapeHtml(pid)} ↗</a>`;
    }).join(" <span class=\"meta-inline\">·</span> ");
    return `
      <div class="wl-card">
        <div class="wl-card-top">
          <div class="pat-trigger">⚡ ${escapeHtml(p.trigger)}</div>
          <button class="btn btn-sm btn-ghost server-only" type="button" data-action="delete-pattern" data-id="${escapeHtml(p.id)}">削除</button>
        </div>
        <div class="pat-solution">${escapeHtml(p.pattern)}</div>
        <div class="wl-tags" style="margin-bottom:4px;">
          ${(p.tags || []).map(t => `<span class="tag-pill">${escapeHtml(t)}</span>`).join("")}
        </div>
        <div class="wl-foot">
          <div style="display:flex;gap:6px;flex-wrap:wrap;">${probLinks}</div>
          <span>${escapeHtml(p.created_at || "")}</span>
        </div>
      </div>
    `;
  }).join("");
}

async function deletePatternEntry(id) {
  if (!APP.serverMode) return;
  try {
    const res = await apiPost("/api/patterns/delete", { id });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "削除失敗");
    APP.data.pattern_book = json.pattern_book;
    renderWeakness();
    showToast("典型パターンを削除しました");
  } catch (err) {
    showToast("削除エラー: " + err.message);
  }
}

/* 3-MINUTE FLASH THINKING DRILL */
function openDrillModal() {
  document.getElementById("drill-modal").classList.add("open");
  if (!APP.drill.problem) pickDrillProblem();
  renderDrillFoot();
}

function closeDrillModal() {
  pauseDrillTimer();
  document.getElementById("drill-modal").classList.remove("open");
}

function pickDrillProblem() {
  pauseDrillTimer();
  const mode = document.getElementById("drill-pool-mode")?.value || "blue-high-yellow";
  let pool = [];
  if (mode === "current-filter") {
    pool = getFilteredUnsolved();
  } else if (mode === "current-focus") {
    const activeFocus = APP.unsolvedFocus !== "balanced"
      ? APP.unsolvedFocus
      : (APP.data?.daily_plan?.today?.focus || "balanced");
    if (activeFocus !== "balanced") {
      pool = (APP.data.unsolved_problems || []).filter(p => problemMatchesFocusJs(p.id, activeFocus));
    } else {
      pool = (APP.data.unsolved_problems || []).filter(p => p.d !== null && p.d >= 1600 && p.d <= 2150);
    }
  } else if (mode === "blue") {
    pool = (APP.data.unsolved_problems || []).filter(p => p.d !== null && p.d >= 1600 && p.d <= 1999);
  } else {
    pool = (APP.data.unsolved_problems || []).filter(p => p.d !== null && p.d >= 1750 && p.d <= 2150);
  }
  if (!pool.length) pool = APP.data.unsolved_problems || [];
  const chosen = pool.length ? pool[Math.floor(Math.random() * Math.min(pool.length, 120))] : null;
  APP.drill.problem = chosen;
  APP.drill.remainingSec = APP.drill.durationSec;
  document.getElementById("drill-memo").value = "";
  renderDrillProblem();
  updateDrillClock();
}

function renderDrillProblem() {
  const box = document.getElementById("drill-problem-box");
  const p = APP.drill.problem;
  if (!p) {
    box.innerHTML = `<div class="empty-state" style="padding:10px;">対象問題が見つかりませんでした。</div>`;
    return;
  }
  box.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
      <div class="wl-title">
        <a class="mono" href="${safeHref(p.u)}" target="_blank" rel="noopener">${escapeHtml(p.id)}</a>
        <span>${escapeHtml(p.t)}</span>
        ${diffBadgeHtml(p.d)}
        <span class="meta-inline">${escapeHtml(p.b)}</span>
      </div>
      <a class="btn btn-sm btn-primary" href="${safeHref(p.u)}" target="_blank" rel="noopener">問題文を開く ↗</a>
    </div>
  `;
}

function setDrillDuration(sec) {
  pauseDrillTimer();
  APP.drill.durationSec = sec;
  APP.drill.remainingSec = sec;
  document.querySelectorAll('[data-action="set-drill-dur"]').forEach(b => {
    b.classList.toggle("active", Number(b.dataset.sec) === sec);
  });
  updateDrillClock();
}

function updateDrillClock() {
  const el = document.getElementById("drill-clock");
  if (!el) return;
  const r = Math.max(0, APP.drill.remainingSec);
  el.textContent = formatSecClock(r);
  el.className = "drill-clock mono " + (r === 0 ? "done" : r <= 30 ? "warn" : "");
}

function syncDrillTimerFromClock() {
  if (!APP.drill.running || !APP.drill.endAtMs) return;
  APP.drill.remainingSec = Math.max(0, Math.ceil((APP.drill.endAtMs - Date.now()) / 1000));
  updateDrillClock();
  if (APP.drill.remainingSec <= 0) {
    pauseDrillTimer();
    showToast("⏰ タイムアップ！今の思考を3択で記録しましょう");
  }
}

function startDrillTimer() {
  if (APP.drill.running) return;
  if (APP.drill.remainingSec <= 0) APP.drill.remainingSec = APP.drill.durationSec;
  APP.drill.running = true;
  APP.drill.endAtMs = Date.now() + APP.drill.remainingSec * 1000;
  updateDrillClock();
  APP.drill.interval = setInterval(syncDrillTimerFromClock, 250);
}

function pauseDrillTimer() {
  if (APP.drill.running && APP.drill.endAtMs) {
    APP.drill.remainingSec = Math.max(0, Math.ceil((APP.drill.endAtMs - Date.now()) / 1000));
  }
  APP.drill.running = false;
  APP.drill.endAtMs = null;
  if (APP.drill.interval) {
    clearInterval(APP.drill.interval);
    APP.drill.interval = null;
  }
  updateDrillClock();
}

function resetDrillTimer() {
  pauseDrillTimer();
  APP.drill.remainingSec = APP.drill.durationSec;
  updateDrillClock();
}

function renderDrillFoot() {
  const el = document.getElementById("drill-stats-foot");
  if (!el) return;
  let logs = APP.data?.daily_plan?.flash_drill_logs || [];
  if (!APP.serverMode) {
    try {
      const local = JSON.parse(localStorage.getItem(LOCAL_STORAGE_DRILL_KEY) || "[]");
      if (Array.isArray(local) && local.length) logs = local;
    } catch (_) {}
  }
  const matched = logs.filter(x => x.outcome === "matched").length;
  const close = logs.filter(x => x.outcome === "close").length;
  const inv = logs.filter(x => x.outcome === "invisible").length;
  el.textContent = `累計フラッシュドリル: ${logs.length}問（方針一致 ${matched} / 惜しい ${close} / 見えず ${inv}）`;
}

async function recordDrillOutcome(outcome) {
  const p = APP.drill.problem;
  if (!p) return;
  pauseDrillTimer();
  const memo = (document.getElementById("drill-memo")?.value || "").trim();
  const addQueue = outcome === "invisible";

  if (APP.serverMode) {
    try {
      const res = await apiPost("/api/flash_drill/record", {
        problem_id: p.id,
        outcome,
        memo,
        add_to_queue: addQueue,
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || "保存失敗");
      if (json.weekly_tasks) {
        APP.data.state.weekly_tasks = json.weekly_tasks;
        renderWeeklyPanel();
      }
      if (APP.data.daily_plan && json.flash_drill_logs) {
        APP.data.daily_plan.flash_drill_logs = json.flash_drill_logs;
      }
      showToast(addQueue ? `「${p.id}」を実装キュー（今週のタスク）に追加しました！` : `ドリル結果を記録しました（${p.id}）`);
    } catch (err) {
      showToast("記録エラー: " + err.message);
      return;
    }
  } else {
    try {
      const prev = JSON.parse(localStorage.getItem(LOCAL_STORAGE_DRILL_KEY) || "[]");
      prev.unshift({ date: new Date().toISOString().slice(0, 10), problem_id: p.id, outcome, memo });
      localStorage.setItem(LOCAL_STORAGE_DRILL_KEY, JSON.stringify(prev.slice(0, 60)));
      showToast(addQueue ? `「${p.id}」をブラウザ(localStorage)の要実装メモに保存しました` : `ドリル結果をブラウザ保存しました（${p.id}）`);
    } catch (_) {}
  }
  renderDrillFoot();
  pickDrillProblem();
}

/* PRE-CONTEST 15-MINUTE CHECK MODAL */
function openPreContestModal() {
  const dnaTop3 = APP.data?.bug_dna?.top3 || [];
  const dnaEl = document.getElementById("pre-dna-list");
  if (dnaEl) {
    dnaEl.innerHTML = dnaTop3.length
      ? dnaTop3.map((d, i) => `
          <div style="margin-bottom:7px;font-size:12.5px;">
            <strong>#${i + 1} ${escapeHtml(d.label)}</strong>
            <span class="pill" style="margin-left:6px;">${d.pct}%</span>
            <div class="card-sub">${escapeHtml(d.tip)}</div>
          </div>`).join("")
      : `<div class="card-sub">バグDNAデータ蓄積中（提出前4点チェックを意識して臨みましょう）</div>`;
  }
  if (!APP.warmupProblem) pickPreWarmup(false);
  else renderPreWarmup();
  document.getElementById("precontest-modal").classList.add("open");
}

function closePreContestModal() {
  document.getElementById("precontest-modal").classList.remove("open");
}

function pickPreWarmup(avoidCurrent = true) {
  const pool = APP.data?.warmup_pool || [];
  if (!pool.length) {
    APP.warmupProblem = null;
    renderPreWarmup();
    return;
  }
  const curId = APP.warmupProblem?.id;
  const filtered = avoidCurrent && pool.length > 1 ? pool.filter(x => x.id !== curId) : pool;
  APP.warmupProblem = filtered[Math.floor(Math.random() * filtered.length)];
  renderPreWarmup();
}

function renderPreWarmup() {
  const el = document.getElementById("pre-warmup-box");
  if (!el) return;
  const w = APP.warmupProblem;
  if (!w) {
    el.innerHTML = `<div class="card-sub">脳慣らし候補が見つかりません。</div>`;
    return;
  }
  el.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
      <div class="wl-title">
        <a class="mono" href="${safeHref(w.url)}" target="_blank" rel="noopener">${escapeHtml(w.id)}</a>
        <span>${escapeHtml(w.title)}</span>
        ${diffBadgeHtml(w.difficulty)}
        <span class="pill">${w.ac ? "既AC再確認" : "未AC"}</span>
      </div>
      <a class="btn btn-sm btn-primary" href="${safeHref(w.url)}" target="_blank" rel="noopener">5分で解く ↗</a>
    </div>
  `;
}

/* ============================================================
   TAB 5: VIRTUAL CONTEST (バチャ)
   ============================================================ */
function getVconPresets() {
  return (APP.data && APP.data.vcon_presets && APP.data.vcon_presets.length)
    ? APP.data.vcon_presets
    : DEFAULT_VCON_PRESETS;
}

function formatSecClock(sec) {
  const s = Math.max(0, Math.floor(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  const pad = n => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(r)}` : `${pad(m)}:${pad(r)}`;
}

function getVconElapsedSec(vc) {
  if (!vc) return 0;
  if (vc.status === "ready") return 0;
  if (vc.status === "finished") return Math.max(0, Math.floor(vc.final_elapsed_sec || 0));
  const now = vc.status === "paused" && vc.paused_at_ms ? vc.paused_at_ms : Date.now();
  const ms = now - (vc.started_at_ms || now) - (vc.accumulated_pause_ms || 0);
  return Math.max(0, Math.floor(ms / 1000));
}

function saveVconActiveLocal() {
  try {
    if (APP.vconActive) {
      localStorage.setItem(LOCAL_STORAGE_VCON_ACTIVE_KEY, JSON.stringify(APP.vconActive));
    } else {
      localStorage.removeItem(LOCAL_STORAGE_VCON_ACTIVE_KEY);
    }
  } catch (_) {}
}

function restoreVconActive() {
  try {
    const raw = localStorage.getItem(LOCAL_STORAGE_VCON_ACTIVE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && Array.isArray(parsed.problems) && parsed.problems.length) {
        APP.vconActive = parsed;
        APP.vconSelectedPreset = parsed.preset_id || "df_75";
        document.getElementById("vcon-duration-min").value = parsed.duration_min || 75;
        if (parsed.reflection) document.getElementById("vcon-reflection").value = parsed.reflection;
        if (parsed.status === "running") startVconTickLoop();
      }
    }
    if (!APP.serverMode) {
      const hRaw = localStorage.getItem(LOCAL_STORAGE_VCON_HIST_KEY);
      if (hRaw) {
        const hParsed = JSON.parse(hRaw);
        if (Array.isArray(hParsed) && hParsed.length) {
          APP.data.vcon_history = hParsed;
          APP.data.vcon_analytics = computeVconAnalyticsClient(hParsed);
        }
      }
    }
  } catch (_) {}
}

function pickSlotClientSide(spec, excludeIds, attemptedMode, contestScope, focus = "balanced") {
  const unsolved = APP.data.unsolved_problems || [];
  const lo = spec.min_diff, hi = spec.max_diff, fbHi = spec.fallback_max || (hi + 200);
  function collect(minD, maxD, scope, focusOnly = false) {
    return unsolved.filter(p => {
      if (excludeIds.has(p.id)) return false;
      if (focusOnly && !problemMatchesFocusJs(p.id, focus)) return false;
      if (p.d === null) {
        if (!focusOnly) return false;
      } else if (p.d < minD || p.d > maxD) {
        return false;
      }
      if (attemptedMode === "exclude" && p.st === "Attempted") return false;
      if (scope === "abc" && p.s !== "abc") return false;
      if (scope === "abc_arc" && p.s !== "abc" && p.s !== "arc") return false;
      return true;
    });
  }
  let pool = [];
  if (focus && focus !== "balanced") {
    pool = collect(lo, hi, contestScope, true);
    if (!pool.length && contestScope !== "all") pool = collect(lo, hi, "all", true);
    if (!pool.length) pool = collect(Math.max(0, lo - 200), fbHi + 100, "all", true);
  }
  if (!pool.length) pool = collect(lo, hi, contestScope, false);
  if (!pool.length && contestScope !== "all") pool = collect(lo, hi, "all", false);
  if (!pool.length) pool = collect(Math.max(0, lo - 100), fbHi, "all", false);
  if (!pool.length) return null;
  if (attemptedMode === "prefer") {
    const att = pool.filter(p => p.st === "Attempted");
    if (att.length && (Math.random() < 0.7 || att.length === pool.length)) pool = att;
  }
  const c = pool[Math.floor(Math.random() * pool.length)];
  const alertMin = spec.alert_min ?? (spec.alert25 ? 25 : null);
  return {
    slot: spec.label,
    target_min: spec.target_min,
    alert_min: alertMin,
    alert25: alertMin !== null,
    min_diff: lo,
    max_diff: hi,
    id: c.id,
    contest_id: c.c,
    band: c.b,
    title: c.t,
    difficulty: c.d,
    color: c.col,
    status: c.st,
    url: c.u,
    tags: (APP.data?.problem_tags || {})[c.id] || [],
  };
}

function normalizeVconProblemRow(p) {
  const alertMin = (typeof p.alert_min === "number")
    ? (p.alert_min > 0 ? p.alert_min : null)
    : (p.alert25 ? 25 : null);
  return {
    ...p,
    alert_min: alertMin,
    alert25: alertMin !== null,
    result: p.result || "未着手",
    lap_sec: p.lap_sec ?? null,
    spent_sec: Number(p.spent_sec || 0),
    wa: Number(p.wa || 0),
  };
}

function commitActiveSlotTime(vc, nowElapsed) {
  if (!vc || vc.status !== "running") return;
  const idx = vc.active_slot_idx;
  if (typeof idx === "number" && vc.problems[idx]) {
    const startEl = Number(vc.active_slot_started_elapsed || 0);
    const delta = Math.max(0, nowElapsed - startEl);
    vc.problems[idx].spent_sec = Number(vc.problems[idx].spent_sec || 0) + delta;
  }
  vc.active_slot_started_elapsed = nowElapsed;
}

function getSlotSpentSec(vc, idx, elapsedSec) {
  const p = vc && vc.problems ? vc.problems[idx] : null;
  if (!p) return 0;
  let base = Number(p.spent_sec || 0);
  if (vc.status === "running" && vc.active_slot_idx === idx) {
    base += Math.max(0, elapsedSec - Number(vc.active_slot_started_elapsed || 0));
  }
  return base;
}

function getSlotAlertMin(p) {
  if (!p) return null;
  if (typeof p.alert_min === "number" && p.alert_min > 0) return p.alert_min;
  if (p.alert25) return 25;
  return null;
}

async function generateVconSet() {
  const presetId = APP.vconSelectedPreset;
  const attemptedMode = document.getElementById("vcon-attempted-mode").value;
  const contestScope = document.getElementById("vcon-scope").value;
  const focus = document.getElementById("vcon-focus")?.value || "balanced";
  const customMin = Math.max(5, Number(document.getElementById("vcon-duration-min").value || 75));
  const preset = getVconPresets().find(x => x.id === presetId) || getVconPresets()[1];

  let generated = null;
  if (APP.serverMode) {
    try {
      const res = await apiPost("/api/vcon/generate", {
        preset_id: presetId,
        attempted_mode: attemptedMode,
        contest_scope: contestScope,
        focus,
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || "編成に失敗しました");
      generated = json;
    } catch (err) {
      showToast("編成エラー: " + err.message);
      return;
    }
  } else {
    const used = new Set();
    const picked = [];
    for (const spec of preset.slots) {
      const item = pickSlotClientSide(spec, used, attemptedMode, contestScope, focus);
      if (item) {
        used.add(item.id);
        picked.push(item);
      }
    }
    const fObj = FOCUS_MODES_DEFAULT[focus] || FOCUS_MODES_DEFAULT.balanced;
    generated = {
      preset_id: preset.id,
      preset_name: preset.name,
      duration_min: preset.duration_min,
      description: preset.description,
      attempted_mode: attemptedMode,
      contest_scope: contestScope,
      focus,
      focus_label: fObj.label,
      problems: picked,
    };
  }

  stopVconTickLoop();
  APP.vconActive = {
    preset_id: generated.preset_id,
    preset_name: generated.preset_name,
    duration_min: customMin,
    duration_sec: customMin * 60,
    attempted_mode: attemptedMode,
    contest_scope: contestScope,
    focus: generated.focus || focus,
    focus_label: generated.focus_label || (FOCUS_MODES_DEFAULT[focus]?.label || "バランス（通常）"),
    status: "ready",
    started_at_ms: null,
    started_at_epoch: null,
    paused_at_ms: null,
    accumulated_pause_ms: 0,
    final_elapsed_sec: 0,
    active_slot_idx: 0,
    active_slot_started_elapsed: 0,
    reveal_diff: false,
    alert25_dismissed_slots: [],
    reflection: "",
    problems: (generated.problems || []).map(normalizeVconProblemRow),
  };
  document.getElementById("vcon-reflection").value = "";
  saveVconActiveLocal();
  renderVconArena();
  const fNote = APP.vconActive.focus !== "balanced" ? ` [${APP.vconActive.focus_label}]` : "";
  showToast(`バチャセット「${generated.preset_name}」${fNote}を編成しました（Diffは非表示）`);
}

window.rerollVconSlot = async function(slotIdx) {
  const vc = APP.vconActive;
  if (!vc || !vc.problems[slotIdx]) return;
  if (vc.status === "running" && !confirm("コンテスト実施中です。この枠の問題を差し替えますか？")) return;

  const excludeIds = vc.problems.map(p => p.id);
  let replacement = null;
  if (APP.serverMode) {
    try {
      const res = await apiPost("/api/vcon/reroll", {
        preset_id: vc.preset_id,
        slot_index: slotIdx,
        attempted_mode: vc.attempted_mode || "prefer",
        contest_scope: vc.contest_scope || "abc_arc",
        focus: vc.focus || "balanced",
        exclude_ids: excludeIds,
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || "リロール失敗");
      replacement = json;
    } catch (err) {
      showToast("リロールエラー: " + err.message);
      return;
    }
  } else {
    const preset = getVconPresets().find(x => x.id === vc.preset_id);
    if (!preset || !preset.slots[slotIdx]) return;
    replacement = pickSlotClientSide(
      preset.slots[slotIdx],
      new Set(excludeIds),
      vc.attempted_mode || "prefer",
      vc.contest_scope || "abc_arc",
      vc.focus || "balanced"
    );
    if (!replacement) {
      showToast("差し替え候補が見つかりませんでした");
      return;
    }
  }

  vc.problems[slotIdx] = normalizeVconProblemRow(replacement);
  saveVconActiveLocal();
  renderVconArena();
  showToast(`枠 ${replacement.slot} をリロールしました`);
};

function startVconTickLoop() {
  stopVconTickLoop();
  APP.vconTimerInterval = setInterval(updateVconTimerTick, 500);
  updateVconTimerTick();
}

function stopVconTickLoop() {
  if (APP.vconTimerInterval) {
    clearInterval(APP.vconTimerInterval);
    APP.vconTimerInterval = null;
  }
}

function startVcon() {
  const vc = APP.vconActive;
  if (!vc || !vc.problems.length) {
    showToast("先に「セットを自動編成」で問題を作成してください");
    return;
  }
  const durMin = Math.max(5, Number(document.getElementById("vcon-duration-min").value || vc.duration_min));
  vc.duration_min = durMin;
  vc.duration_sec = durMin * 60;
  vc.status = "running";
  vc.started_at_ms = Date.now();
  vc.started_at_epoch = Math.floor(vc.started_at_ms / 1000);
  vc.paused_at_ms = null;
  vc.accumulated_pause_ms = 0;
  vc.final_elapsed_sec = 0;
  const firstUnsolved = vc.problems.findIndex(p => p.result !== "AC");
  vc.active_slot_idx = firstUnsolved >= 0 ? firstUnsolved : 0;
  vc.active_slot_started_elapsed = 0;
  vc.problems.forEach(p => { p.spent_sec = 0; });
  vc.alert25_dismissed_slots = [];
  saveVconActiveLocal();
  startVconTickLoop();
  renderVconArena();
  showToast(`バーチャルコンテスト開始！（制限時間 ${durMin}分）`);
}

function togglePauseVcon() {
  const vc = APP.vconActive;
  if (!vc) return;
  if (vc.status === "running") {
    commitActiveSlotTime(vc, getVconElapsedSec(vc));
    vc.status = "paused";
    vc.paused_at_ms = Date.now();
    stopVconTickLoop();
    saveVconActiveLocal();
    renderVconArena();
    showToast("タイマーを一時停止しました");
  } else if (vc.status === "paused") {
    const pausedDur = Date.now() - (vc.paused_at_ms || Date.now());
    vc.accumulated_pause_ms = (vc.accumulated_pause_ms || 0) + Math.max(0, pausedDur);
    vc.paused_at_ms = null;
    vc.status = "running";
    vc.active_slot_started_elapsed = getVconElapsedSec(vc);
    saveVconActiveLocal();
    startVconTickLoop();
    renderVconArena();
    showToast("タイマーを再開しました");
  }
}

function finishVcon(autoTimeout = false) {
  const vc = APP.vconActive;
  if (!vc) return;
  const nowEl = Math.min(vc.duration_sec, getVconElapsedSec(vc));
  commitActiveSlotTime(vc, nowEl);
  vc.final_elapsed_sec = nowEl;
  vc.status = "finished";
  vc.reveal_diff = true;
  stopVconTickLoop();
  saveVconActiveLocal();
  renderVconArena();
  showToast(autoTimeout ? "制限時間終了！Diffを公開しました。振り返りを保存してください。" : "バチャを終了しDiffを公開しました。振り返りを入力して保存してください。");
}

function resetVcon() {
  const vc = APP.vconActive;
  if (!vc) return;
  stopVconTickLoop();
  vc.status = "ready";
  vc.started_at_ms = null;
  vc.started_at_epoch = null;
  vc.paused_at_ms = null;
  vc.accumulated_pause_ms = 0;
  vc.final_elapsed_sec = 0;
  vc.active_slot_idx = 0;
  vc.active_slot_started_elapsed = 0;
  vc.reveal_diff = false;
  vc.alert25_dismissed_slots = [];
  vc.problems.forEach(p => { p.result = "未着手"; p.lap_sec = null; p.spent_sec = 0; p.wa = 0; });
  saveVconActiveLocal();
  renderVconArena();
  showToast("タイマーと記録をリセットしました");
}

window.focusVconSlot = function(idx) {
  const vc = APP.vconActive;
  if (!vc || !vc.problems[idx]) return;
  const nowEl = getVconElapsedSec(vc);
  if (vc.status === "running") {
    commitActiveSlotTime(vc, nowEl);
  }
  vc.active_slot_idx = idx;
  vc.active_slot_started_elapsed = nowEl;
  saveVconActiveLocal();
  renderVconArena();
  showToast(`枠 ${vc.problems[idx].slot}（${vc.problems[idx].id}）の計測に切り替えました`);
};

window.toggleVconAc = function(idx) {
  const vc = APP.vconActive;
  if (!vc || !vc.problems[idx]) return;
  const p = vc.problems[idx];
  const nowEl = getVconElapsedSec(vc);
  if (vc.status === "running") commitActiveSlotTime(vc, nowEl);
  if (p.result === "AC") {
    p.result = p.wa > 0 ? "WA" : "未着手";
    p.lap_sec = null;
  } else {
    p.result = "AC";
    p.lap_sec = nowEl;
    if (vc.active_slot_idx === idx) {
      const nextIdx = vc.problems.findIndex((x, i) => i > idx && x.result !== "AC");
      const anyUnsolved = nextIdx >= 0 ? nextIdx : vc.problems.findIndex(x => x.result !== "AC");
      if (anyUnsolved >= 0) {
        vc.active_slot_idx = anyUnsolved;
        vc.active_slot_started_elapsed = nowEl;
      }
    }
  }
  saveVconActiveLocal();
  renderVconArena();
};

window.adjustVconWa = function(idx, delta) {
  const vc = APP.vconActive;
  if (!vc || !vc.problems[idx]) return;
  const p = vc.problems[idx];
  p.wa = Math.max(0, Number(p.wa || 0) + delta);
  if (p.result !== "AC") {
    p.result = p.wa > 0 ? "WA" : "未着手";
  }
  saveVconActiveLocal();
  renderVconArena();
};

function computeActiveSlotTiming(vc, elapsedSec) {
  if (!vc || !vc.problems.length) return { activeProblem: null, spentSec: 0, alertMin: null };
  let idx = typeof vc.active_slot_idx === "number" ? vc.active_slot_idx : -1;
  if (idx < 0 || idx >= vc.problems.length || vc.problems[idx].result === "AC") {
    idx = vc.problems.findIndex(p => p.result !== "AC");
  }
  if (idx < 0) return { activeProblem: null, spentSec: 0, alertMin: null };
  const activeProblem = vc.problems[idx];
  const spentSec = getSlotSpentSec(vc, idx, elapsedSec);
  const alertMin = getSlotAlertMin(activeProblem);
  return { activeProblem, spentSec, alertMin };
}

function updateVconTimerTick() {
  const vc = APP.vconActive;
  if (!vc) return;
  const elapsed = getVconElapsedSec(vc);
  const remaining = Math.max(0, vc.duration_sec - elapsed);

  const clockEl = document.getElementById("vcon-clock");
  clockEl.textContent = formatSecClock(remaining);
  clockEl.className = "vcon-clock mono " + (
    vc.status === "finished" ? "finished"
    : vc.status === "running" ? (remaining <= 300 ? "danger" : remaining <= 900 ? "warning" : "running")
    : ""
  );

  document.getElementById("vcon-elapsed-label").textContent = `経過: ${formatSecClock(elapsed)}`;
  const pct = vc.duration_sec > 0 ? Math.min(100, (elapsed / vc.duration_sec) * 100) : 0;
  document.getElementById("vcon-timer-bar-fill").style.width = `${pct.toFixed(1)}%`;

  // Update per-slot elapsed time labels in-place
  vc.problems.forEach((p, i) => {
    const el = document.querySelector(`[data-vcon-slot-timer="${i}"]`);
    if (el) {
      const s = getSlotSpentSec(vc, i, elapsed);
      el.textContent = s > 0 ? `滞在 ${formatSecClock(s)}` : "";
    }
  });

  // Per-slot alert check (D: 15 min, E/C1/C2: 20 min)
  const { activeProblem, spentSec, alertMin } = computeActiveSlotTiming(vc, elapsed);
  const deLabel = document.getElementById("vcon-de-elapsed-label");
  const alertEl = document.getElementById("vcon-alert-25");
  const dismissed = vc.alert25_dismissed_slots || [];

  if (vc.status === "running" && activeProblem) {
    const limitNote = alertMin ? ` / 警戒 ${alertMin}分` : "";
    deLabel.textContent = `· 挑戦中(${activeProblem.slot}): ${formatSecClock(spentSec)}${limitNote}`;
    if (alertMin && spentSec >= alertMin * 60 && !dismissed.includes(activeProblem.slot)) {
      document.getElementById("vcon-alert-25-text").textContent =
        `⚠ ${activeProblem.slot}問題（${activeProblem.id}）で警戒ラインの${alertMin}分を超過（滞在 ${formatSecClock(spentSec)}）！方針切替・撤退・次問スキップの判断目安です。`;
      alertEl.classList.add("show");
    } else {
      alertEl.classList.remove("show");
    }
  } else {
    deLabel.textContent = "";
    alertEl.classList.remove("show");
  }

  if (vc.status === "running" && remaining <= 0) {
    finishVcon(true);
  }
}

async function runVconSyncCheck() {
  const vc = APP.vconActive;
  if (!vc || !vc.problems.length) {
    showToast("先にバチャセットを編成してください");
    return;
  }
  if (!APP.serverMode) {
    showToast("API自動判定は `python scripts/server.py` 起動中に利用できます");
    return;
  }
  if (!vc.started_at_epoch) {
    showToast("コンテスト開始後に利用できます（開始時刻を基準に提出を判定します）");
    return;
  }

  const btn = document.getElementById("btn-vcon-sync-check");
  btn.disabled = true;
  btn.textContent = "API取得・判定中...";
  try {
    const res = await apiPost("/api/vcon/sync_check", {
      started_at_epoch: vc.started_at_epoch,
      duration_sec: vc.duration_sec,
      problem_ids: vc.problems.map(p => p.id),
    });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "Sync Check 失敗");

    let acCount = 0;
    vc.problems.forEach(p => {
      const r = json.results && json.results[p.id];
      if (!r) return;
      p.result = r.result;
      p.lap_sec = r.lap_sec;
      p.wa = r.wa;
      if (r.result === "AC") acCount++;
    });
    saveVconActiveLocal();
    renderVconArena();
    showToast(`自動判定完了！ 新規取得 +${json.added_submissions}件 / 制限時間内AC: ${acCount}/${vc.problems.length}問`);
  } catch (err) {
    showToast("自動判定エラー: " + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "APIから自動判定 (Sync Check)";
  }
}

async function saveVconResult() {
  const vc = APP.vconActive;
  if (!vc || !vc.problems.length) {
    showToast("保存するバチャセットがありません");
    return;
  }
  const reflection = document.getElementById("vcon-reflection").value.trim();
  const elapsedSec = getVconElapsedSec(vc);
  if (vc.status === "running") commitActiveSlotTime(vc, elapsedSec);
  const payload = {
    preset_id: vc.preset_id,
    preset_name: vc.preset_name,
    duration_min: vc.duration_min,
    elapsed_sec: elapsedSec,
    reflection,
    problems: vc.problems.map(p => ({
      slot: p.slot,
      id: p.id,
      title: p.title,
      difficulty: p.difficulty,
      color: p.color,
      url: p.url,
      result: p.result,
      lap_sec: p.lap_sec,
      spent_sec: Number(p.spent_sec || 0),
      wa: Number(p.wa || 0),
    })),
  };

  if (APP.serverMode) {
    try {
      const res = await apiPost("/api/vcon/history", payload);
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || "保存失敗");
      APP.data.vcon_history = json.history;
      APP.data.vcon_analytics = json.analytics;
      showToast("バチャ結果を data/vcon_history.json に保存しました！");
    } catch (err) {
      showToast("保存エラー: " + err.message);
      return;
    }
  } else {
    const entry = {
      ...payload,
      id: "vcon-" + Date.now(),
      date: new Date().toLocaleString("ja-JP"),
      score_ac: payload.problems.filter(p => p.result === "AC").length,
      total_problems: payload.problems.length,
      total_wa: payload.problems.reduce((a, b) => a + b.wa, 0),
    };
    APP.data.vcon_history = [entry, ...(APP.data.vcon_history || [])];
    APP.data.vcon_analytics = computeVconAnalyticsClient(APP.data.vcon_history);
    try {
      localStorage.setItem(LOCAL_STORAGE_VCON_HIST_KEY, JSON.stringify(APP.data.vcon_history));
    } catch (_) {}
    showToast("バチャ結果をブラウザ(localStorage)に保存しました");
  }

  vc.reveal_diff = true;
  vc.status = "finished";
  vc.final_elapsed_sec = elapsedSec;
  stopVconTickLoop();
  saveVconActiveLocal();
  renderHeader();
  renderVconAll();
}

window.deleteVconHistory = async function(id) {
  if (APP.serverMode) {
    try {
      const res = await apiPost("/api/vcon/history/delete", { id });
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || "削除失敗");
      APP.data.vcon_history = json.history;
      APP.data.vcon_analytics = json.analytics;
    } catch (err) {
      showToast("削除エラー: " + err.message);
      return;
    }
  } else {
    APP.data.vcon_history = (APP.data.vcon_history || []).filter(h => h.id !== id);
    APP.data.vcon_analytics = computeVconAnalyticsClient(APP.data.vcon_history);
    try {
      localStorage.setItem(LOCAL_STORAGE_VCON_HIST_KEY, JSON.stringify(APP.data.vcon_history));
    } catch (_) {}
  }
  renderHeader();
  renderVconHistory();
  showToast("履歴を削除しました");
};

function computeVconAnalyticsClient(history) {
  const deLaps = [], deTrend = [], reviewTargets = [];
  let fTotal = 0, fAc = 0;
  [...history].reverse().forEach(sess => {
    const sDe = [];
    (sess.problems || []).forEach(p => {
      const slot = String(p.slot || "").toUpperCase();
      const isDe = ["D", "E", "C1", "C2"].includes(slot);
      if (isDe && p.result === "AC" && typeof p.lap_sec === "number") {
        deLaps.push(p.lap_sec); sDe.push(p.lap_sec);
      }
      if (slot === "F") { fTotal++; if (p.result === "AC") fAc++; }
      if (p.result !== "AC" || (p.wa || 0) >= 2) {
        reviewTargets.push({ session_date: sess.date, preset_name: sess.preset_name, ...p });
      }
    });
    if (sDe.length) {
      const avg = Math.round(sDe.reduce((a, b) => a + b, 0) / sDe.length);
      deTrend.push({ date: String(sess.date || "").slice(0, 10), avg_sec: avg, avg_min: +(avg / 60).toFixed(1) });
    }
  });
  const deAvg = deLaps.length ? Math.round(deLaps.reduce((a, b) => a + b, 0) / deLaps.length) : null;
  return {
    total_sessions: history.length,
    de_avg_sec: deAvg,
    de_avg_min: deAvg !== null ? +(deAvg / 60).toFixed(1) : null,
    de_ac_count: deLaps.length,
    de_trend: deTrend.slice(-12),
    f_ac: fAc,
    f_total: fTotal,
    f_solve_rate_pct: fTotal ? +((fAc / fTotal) * 100).toFixed(1) : null,
    review_targets: reviewTargets.reverse().slice(0, 20),
  };
}

function renderVconPresets() {
  const presets = getVconPresets();
  document.getElementById("vcon-preset-grid").innerHTML = presets.map(pr => `
    <button type="button" class="preset-card ${APP.vconSelectedPreset === pr.id ? "active" : ""}" data-action="select-vcon-preset" data-preset="${escapeHtml(pr.id)}">
      <div class="preset-name">${escapeHtml(pr.name)}</div>
      <div class="preset-desc">${escapeHtml(pr.description)}</div>
    </button>
  `).join("");
}

window.selectVconPreset = function(id) {
  APP.vconSelectedPreset = id;
  const pr = getVconPresets().find(x => x.id === id);
  if (pr) document.getElementById("vcon-duration-min").value = pr.duration_min;
  renderVconPresets();
};

function renderVconArena() {
  const vc = APP.vconActive;
  const startBtn = document.getElementById("btn-vcon-start");
  const pauseBtn = document.getElementById("btn-vcon-pause");
  const finishBtn = document.getElementById("btn-vcon-finish");
  const spoilerBtn = document.getElementById("btn-vcon-spoiler");
  const statusPill = document.getElementById("vcon-status-pill");
  const tbody = document.getElementById("vcon-tbody");

  if (!vc || !vc.problems.length) {
    document.getElementById("vcon-active-title").textContent = "バチャ模擬戦アリーナ";
    document.getElementById("vcon-active-sub").textContent = "プリセットを選んで「セットを自動編成」を押してください（経過時間は自動保存されます）";
    document.getElementById("vcon-clock").textContent = formatSecClock((Number(document.getElementById("vcon-duration-min").value || 75)) * 60);
    statusPill.textContent = "未編成";
    startBtn.disabled = false; pauseBtn.disabled = true; finishBtn.disabled = true;
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">「セットを自動編成」をクリックして問題セットを作成してください。</td></tr>`;
    return;
  }

  const fTitle = vc.focus && vc.focus !== "balanced" ? ` [${vc.focus_label || vc.focus}]` : "";
  document.getElementById("vcon-active-title").textContent = `${vc.preset_name}${fTitle}（${vc.duration_min}分）`;
  document.getElementById("vcon-active-sub").textContent =
    vc.reveal_diff ? "Difficulty公開中" : "ネタバレ防止のためDifficultyを非表示にしています（終了後または右上ボタンで公開）";

  const stMap = { ready: "待機中", running: "実施中", paused: "一時停止中", finished: "終了" };
  statusPill.textContent = stMap[vc.status] || vc.status;
  statusPill.className = "pill " + (vc.status === "running" ? "pill-live" : vc.status === "paused" ? "pill-offline" : "pill-cyan");

  startBtn.disabled = vc.status === "running" || vc.status === "paused";
  pauseBtn.disabled = !(vc.status === "running" || vc.status === "paused");
  pauseBtn.textContent = vc.status === "paused" ? "▶ 再開" : "⏸ 一時停止";
  finishBtn.disabled = vc.status === "ready" || vc.status === "finished";
  spoilerBtn.textContent = vc.reveal_diff ? "Diffを隠す" : "Diffを表示（ネタバレ注意）";

  tbody.innerHTML = vc.problems.map((p, idx) => {
    const isFocused = vc.active_slot_idx === idx && p.result !== "AC";
    const alertMin = getSlotAlertMin(p);
    const targetHint = p.target_min
      ? `<div class="card-sub" style="font-size:11px;">目安 ${p.target_min}m${alertMin ? ` / 警戒${alertMin}m` : ""}</div>`
      : "";
    const diffCell = vc.reveal_diff
      ? diffBadgeHtml(p.difficulty)
      : `<span class="diff-masked" title="ネタバレ防止のため非表示">???</span>`;
    const resCell = p.result === "AC"
      ? `${statusBadgeHtml("AC済")} <span class="mono" style="margin-left:6px;color:#86efac;font-weight:700;">${p.lap_sec !== null ? formatSecClock(p.lap_sec) : "--:--"}</span>`
      : p.result === "WA"
        ? statusBadgeHtml("Attempted").replace("Attempted", "WA")
        : statusBadgeHtml("未着手");
    return `
      <tr class="${isFocused && vc.status === "running" ? "vcon-row-active" : ""}">
        <td>
          <span class="vcon-slot-badge">${escapeHtml(p.slot)}</span>
          ${targetHint}
          <div class="card-sub mono" style="font-size:10.5px;color:#67e8f9;" data-vcon-slot-timer="${idx}"></div>
        </td>
        <td>
          <div><a class="mono" href="${safeHref(p.url)}" target="_blank" rel="noopener" style="font-weight:700;">${escapeHtml(p.id)}</a>
          <span style="margin-left:8px;"><a href="${safeHref(p.url)}" target="_blank" rel="noopener">${escapeHtml(p.title)} ↗</a></span></div>
          <div class="card-sub">${escapeHtml(p.band || "")}${p.status === "Attempted" ? " · 以前Attempted" : ""}</div>
        </td>
        <td>${diffCell}</td>
        <td>${resCell}</td>
        <td style="white-space:nowrap;">
          <button class="btn btn-sm" type="button" data-action="adjust-vcon-wa" data-idx="${idx}" data-delta="-1">-</button>
          <span class="mono" style="display:inline-block;min-width:26px;text-align:center;font-weight:700;color:${p.wa > 0 ? '#fca5a5' : 'var(--muted)'};">${p.wa}</span>
          <button class="btn btn-sm btn-warn" type="button" data-action="adjust-vcon-wa" data-idx="${idx}" data-delta="1">WA +1</button>
        </td>
        <td class="vcon-actions" style="white-space:nowrap;">
          ${p.result !== "AC" ? `<button class="btn btn-sm ${isFocused ? "btn-focus-on" : ""}" type="button" data-action="focus-vcon-slot" data-idx="${idx}" title="現在取り組んでいる枠に切り替え">${isFocused ? "🎯 挑戦中" : "着手"}</button>` : ""}
          <button class="btn btn-sm ${p.result === "AC" ? "btn-ac-on" : "btn-primary"}" type="button" data-action="toggle-vcon-ac" data-idx="${idx}">
            ${p.result === "AC" ? "✓ AC取消" : "AC記録"}
          </button>
          <button class="btn btn-sm" type="button" data-action="reroll-vcon-slot" data-idx="${idx}" title="この枠の問題を差し替え">↻ リロール</button>
        </td>
      </tr>
    `;
  }).join("");

  updateVconTimerTick();
}

function renderVconHistory() {
  const history = APP.data.vcon_history || [];
  const an = APP.data.vcon_analytics || computeVconAnalyticsClient(history);
  document.getElementById("cnt-vcon").textContent = history.length;
  document.getElementById("vcon-hist-sub").textContent = `全 ${history.length} 回保存済み（data/vcon_history.json）`;

  // KPI strip
  const deText = an.de_avg_sec !== null ? formatSecClock(an.de_avg_sec) : "--:--";
  const fRateText = an.f_solve_rate_pct !== null ? `${an.f_solve_rate_pct.toFixed(1)}%` : "--%";
  const fSub = an.f_total > 0 ? `${an.f_ac} / ${an.f_total} 問完答` : "F出題履歴なし";
  const revCnt = (an.review_targets || []).length;

  document.getElementById("vcon-kpi-strip").innerHTML = `
    <div class="card kpi-card">
      <div class="kpi-label">累計バチャ実施回数</div>
      <div class="kpi-val">${an.total_sessions} <span style="font-size:14px;color:var(--muted);">回</span></div>
      <div class="kpi-sub">data/vcon_history.json に蓄積</div>
    </div>
    <div class="card kpi-card">
      <div class="kpi-label">D・E 平均通過タイム</div>
      <div class="kpi-val" style="color:${an.de_avg_sec !== null && an.de_avg_sec <= 1200 ? 'var(--c-green)' : 'var(--c-cyan)'};">${deText}</div>
      <div class="kpi-sub">対象AC数: ${an.de_ac_count || 0} 問（目標: 20:00以内）</div>
    </div>
    <div class="card kpi-card">
      <div class="kpi-label">F問題 完答率</div>
      <div class="kpi-val" style="color:var(--c-blue);">${fRateText}</div>
      <div class="kpi-sub">${fSub}</div>
      <div class="progress-track" style="height:6px;margin-top:6px;">
        <div class="progress-fill" style="width:${an.f_solve_rate_pct || 0}%;background:var(--c-blue);"></div>
      </div>
    </div>
    <div class="card kpi-card">
      <div class="kpi-label">/review 要復習対象</div>
      <div class="kpi-val" style="color:var(--c-yellow);">${revCnt} <span style="font-size:14px;color:var(--muted);">問</span></div>
      <div class="kpi-sub">バチャ未AC または 2WA以上</div>
    </div>
  `;

  // D/E Average Lap SVG Trend Chart
  const trend = an.de_trend || [];
  const chartEl = document.getElementById("vcon-de-chart");
  if (!trend.length) {
    chartEl.innerHTML = `<div class="empty-state" style="padding:24px;">バチャ結果を保存すると、D・E平均通過タイムの推移グラフがここに表示されます。</div>`;
  } else {
    const W = 520, H = 175, padL = 38, padR = 16, padT = 18, padB = 28;
    const maxMin = Math.max(35, ...trend.map(t => t.avg_min + 5));
    const plotW = W - padL - padR, plotH = H - padT - padB;
    const xAt = i => trend.length === 1 ? padL + plotW / 2 : padL + (i / (trend.length - 1)) * plotW;
    const yAt = m => padT + plotH - (m / maxMin) * plotH;
    const y20 = yAt(20);
    const pts = trend.map((t, i) => `${xAt(i).toFixed(1)},${yAt(t.avg_min).toFixed(1)}`).join(" ");
    const dots = trend.map((t, i) => `
      <circle cx="${xAt(i).toFixed(1)}" cy="${yAt(t.avg_min).toFixed(1)}" r="4.5" fill="${t.avg_min <= 20 ? '#22c55e' : '#f97316'}" stroke="#0b101b" stroke-width="1.5">
        <title>${escapeHtml(t.date)}: 平均 ${t.avg_min}分</title>
      </circle>
      <text x="${xAt(i).toFixed(1)}" y="${(yAt(t.avg_min) - 8).toFixed(1)}" fill="#e6edf7" font-size="10.5" text-anchor="middle">${t.avg_min}m</text>
      <text x="${xAt(i).toFixed(1)}" y="${H - 8}" fill="#93a4bd" font-size="10" text-anchor="middle">${escapeHtml(t.date.slice(5))}</text>
    `).join("");

    chartEl.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" style="width:100%;max-width:${W}px;height:auto;display:block;">
        <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${H - padB}" stroke="#24324a" />
        <line x1="${padL}" y1="${H - padB}" x2="${W - padR}" y2="${H - padB}" stroke="#24324a" />
        <line x1="${padL}" y1="${y20.toFixed(1)}" x2="${W - padR}" y2="${y20.toFixed(1)}" stroke="#ef4444" stroke-dasharray="4 4" opacity="0.7" />
        <text x="${padL - 5}" y="${(y20 + 3).toFixed(1)}" fill="#fca5a5" font-size="10" text-anchor="end">20m</text>
        <text x="${padL - 5}" y="${padT + 4}" fill="#93a4bd" font-size="10" text-anchor="end">${Math.round(maxMin)}m</text>
        <text x="${padL - 5}" y="${H - padB}" fill="#93a4bd" font-size="10" text-anchor="end">0m</text>
        ${trend.length > 1 ? `<polyline fill="none" stroke="#06b6d4" stroke-width="2.5" points="${pts}" />` : ""}
        ${dots}
      </svg>`;
  }

  // Review targets from vcon
  const revList = an.review_targets || [];
  const revEl = document.getElementById("vcon-review-list");
  if (!revList.length) {
    revEl.innerHTML = `<div class="empty-state" style="padding:24px;">要復習のバチャ問題はまだありません。</div>`;
  } else {
    revEl.innerHTML = revList.slice(0, 6).map(r => `
      <div class="task-item" style="align-items:center;">
        <span class="vcon-slot-badge">${escapeHtml(r.slot || "?")}</span>
        <div class="task-body">
          <div class="task-text">
            <a class="mono" href="${safeHref(r.url)}" target="_blank" rel="noopener">${escapeHtml(r.id)}</a>
            ${diffBadgeHtml(r.difficulty)}
            ${statusBadgeHtml(r.result === "AC" ? "AC済" : r.result === "WA" ? "Attempted" : "未着手")}
            ${r.wa >= 2 ? `<span class="pill" style="color:#fca5a5;">${r.wa} WA</span>` : ""}
          </div>
          <div class="task-note">${escapeHtml(r.title || "")} · ${escapeHtml(r.session_date || "")}</div>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <button class="btn btn-sm btn-primary server-only" type="button" data-action="open-review-modal" data-pid="${escapeHtml(r.id)}" data-url="${safeHref(r.url)}">🔍 レビュー</button>
          <button class="btn btn-sm server-only" type="button" data-action="quick-add-weekly" data-pid="${escapeHtml(r.id)}">＋今週</button>
        </div>
      </div>
    `).join("");
  }

  // History list
  const histEl = document.getElementById("vcon-history-list");
  if (!history.length) {
    histEl.innerHTML = `<div class="empty-state">まだバチャ履歴がありません。上のアリーナで模擬戦を実施して「結果を保存」すると履歴が蓄積されます。</div>`;
    return;
  }

  histEl.innerHTML = history.map(h => `
    <div class="wl-card">
      <div class="wl-card-top">
        <div class="wl-title">
          <span>${escapeHtml(h.preset_name)}</span>
          <span class="pill pill-cyan">${h.score_ac} / ${h.total_problems} AC</span>
          <span class="pill">WA: ${h.total_wa}</span>
          <span class="card-sub">所要: ${formatSecClock(h.elapsed_sec || 0)} / ${h.duration_min}分</span>
        </div>
        <div style="display:flex;align-items:center;gap:8px;">
          <span class="card-sub">${escapeHtml(h.date)}</span>
          <button class="btn btn-sm btn-ghost" type="button" data-action="delete-vcon-history" data-id="${escapeHtml(h.id)}">削除</button>
        </div>
      </div>
      <div class="vcon-hist-probs">
        ${(h.problems || []).map(p => `
          <div class="vcon-hist-chip ${p.result === "AC" ? "is-ac" : p.result === "WA" ? "is-wa" : ""}">
            <strong>${escapeHtml(p.slot)}</strong>
            <a class="mono" href="${safeHref(p.url)}" target="_blank" rel="noopener">${escapeHtml(p.id)}</a>
            ${diffBadgeHtml(p.difficulty)}
            <span>${p.result === "AC" ? `AC (${p.lap_sec !== null ? formatSecClock(p.lap_sec) : "-"})` : escapeHtml(p.result)}</span>
            ${p.wa > 0 ? `<span style="color:#fca5a5;">+${p.wa}WA</span>` : ""}
            ${p.result !== "AC" ? `<button class="btn btn-sm btn-ghost server-only" style="padding:1px 5px;font-size:11px;" type="button" data-action="prefill-weakness" data-pid="${escapeHtml(p.id)}">カルテ</button>` : ""}
          </div>
        `).join("")}
      </div>
      ${h.reflection ? `<div class="wl-memo" style="margin-top:6px;">${escapeHtml(h.reflection)}</div>` : ""}
    </div>
  `).join("");
}

window.copyReviewCmd = function(pid) {
  const cmd = `/review ${pid}`;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(cmd).then(() => showToast(`「${cmd}」をコピーしました`)).catch(() => showToast(cmd));
  } else {
    showToast(`Antigravityチャットで「${cmd}」を実行してください`);
  }
};

function renderVconAll() {
  renderVconPresets();
  renderVconArena();
  renderVconHistory();
}

function bindVconEvents() {
  document.getElementById("btn-vcon-generate").addEventListener("click", generateVconSet);
  document.getElementById("btn-vcon-start").addEventListener("click", startVcon);
  document.getElementById("btn-vcon-pause").addEventListener("click", togglePauseVcon);
  document.getElementById("btn-vcon-finish").addEventListener("click", () => finishVcon(false));
  document.getElementById("btn-vcon-reset").addEventListener("click", resetVcon);
  document.getElementById("btn-vcon-spoiler").addEventListener("click", () => {
    if (!APP.vconActive) return;
    APP.vconActive.reveal_diff = !APP.vconActive.reveal_diff;
    saveVconActiveLocal();
    renderVconArena();
  });
  document.getElementById("btn-vcon-sync-check").addEventListener("click", runVconSyncCheck);
  document.getElementById("btn-vcon-save").addEventListener("click", saveVconResult);
  document.getElementById("vcon-reflection").addEventListener("input", e => {
    if (APP.vconActive) {
      APP.vconActive.reflection = e.target.value;
      saveVconActiveLocal();
    }
  });
  document.getElementById("btn-dismiss-alert25").addEventListener("click", () => {
    const vc = APP.vconActive;
    if (!vc) return;
    const { activeProblem } = computeActiveSlotTiming(vc, getVconElapsedSec(vc));
    if (activeProblem) {
      vc.alert25_dismissed_slots = [...(vc.alert25_dismissed_slots || []), activeProblem.slot];
      saveVconActiveLocal();
    }
    document.getElementById("vcon-alert-25").classList.remove("show");
  });
}


// =============================================================================
// Structured Curriculum & Real C++ Judge Custom Problems (v2.15.0)
// =============================================================================
let ACTIVE_CUSTOM_PROBLEM_ID = null;

function renderCurriculumAndCustom() {
  const cur = APP.data?.curriculum;
  const cntBadge = document.getElementById("cnt-curriculum");
  if (cur && cntBadge) cntBadge.textContent = `${Math.round(cur.pct || 0)}%`;
  const rndOpt = document.querySelector("#cp-topic option[value^='外部良問アレンジ: ランダム']");
  if (rndOpt && cur && cur.external_pool_count) {
    rndOpt.textContent = `🎲 外部良問アレンジ: ランダム未挑戦（全${Number(cur.external_pool_count).toLocaleString()}種プール）`;
  }

  const pill = document.getElementById("cur-overall-pill");
  const bar = document.getElementById("cur-overall-bar");
  const grid = document.getElementById("cur-modules-grid");
  if (cur && pill && bar && grid) {
    pill.textContent = `${cur.done_count || 0} / ${cur.total_count || 0} 問 (${cur.pct || 0}%)`;
    bar.style.width = `${Math.min(100, Math.max(0, cur.pct || 0))}%`;
    grid.innerHTML = (cur.modules || []).map(mod => {
      const itemsHtml = (mod.items || []).map(it => {
        const siteColor = it.site === "AtCoder" ? "#38bdf8" : "#a78bfa";
        const isBlind = Boolean(it.blind || !it.auto_tracked);
        const checkHtml = it.auto_tracked
          ? `<span class="badge" style="background:${it.done ? "rgba(34,197,94,0.22)" : "rgba(148,163,184,0.14)"};color:${it.done ? "#86efac" : "#94a3b8"};">${it.done ? "✓ AC" : "未AC"}</span>`
          : `<div style="display:inline-flex;align-items:center;gap:6px;flex-shrink:0;">
               ${APP.serverMode ? `<button type="button" class="btn btn-sm cur-remix-btn" data-source-item-id="${escapeHtml(it.id)}" data-diff="${escapeHtml(String(it.diff || 1600))}" data-site="自作初見" title="この単元の完全初見アレンジ自作問題を生成してローカルジャッジで解く">🧪 解く</button>` : ""}
               <label style="display:inline-flex;align-items:center;gap:4px;cursor:pointer;font-size:11.5px;color:${it.done ? "#86efac" : "#cbd5e1"};">
                 <input type="checkbox" class="cur-ext-chk" data-item-id="${escapeHtml(it.id)}" ${it.done ? "checked" : ""} ${APP.serverMode ? "" : "disabled"} />
                 ${it.done ? "AC済" : "未"}
               </label>
             </div>`;
        const titleHtml = isBlind
          ? `<span style="color:${it.done ? "#94a3b8" : "#e2e8f0"};text-decoration:${it.done ? "line-through" : "none"};font-size:12.5px;">${escapeHtml(it.title)}</span>`
          : `<a href="${escapeHtml(it.url)}" target="_blank" rel="noopener" style="color:${it.done ? "#94a3b8" : "#e2e8f0"};text-decoration:${it.done ? "line-through" : "none"};font-size:12.5px;">${escapeHtml(it.title)}</a>`;
        return `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 8px;border-radius:8px;background:rgba(15,23,42,0.45);border:1px solid rgba(148,163,184,0.12);">
          <div style="min-width:0;flex:1;">
            <span style="font-size:10.5px;font-weight:700;color:${siteColor};margin-right:6px;">[${escapeHtml(it.site)}]</span>
            ${titleHtml}
            <span style="margin-left:6px;">${diffBadgeHtml(it.diff)}</span>${it.diff_source === "ai" ? `<button type="button" class="ai-diff-why" data-why="${escapeHtml(it.ai_reason || "現代ABC基準のAI3軸査定による推定Diffです。")}" data-title="${escapeHtml(it.title || it.id)}" data-diff="${escapeHtml(String(it.diff || ""))}" title="${escapeHtml(it.ai_reason || "クリックでAI査定の根拠を表示")}" style="background:none;border:none;padding:0 3px;margin-left:3px;font-size:10.5px;color:#c4b5fd;cursor:pointer;text-decoration:underline dotted;">AI査定ⓘ</button>` : ""}
          </div>
          ${checkHtml}
        </div>`;
      }).join("");
      return `<div class="pre-box" style="margin:0;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:4px;">
          <div style="font-weight:700;font-size:13.5px;color:#f8fafc;">${escapeHtml(mod.title)}</div>
          <span class="mono" style="font-size:11.5px;color:#93c5fd;">${mod.done_count}/${mod.total_count} (${mod.pct}%)</span>
        </div>
        <div class="card-sub" style="margin-bottom:8px;">${escapeHtml(mod.target || "")}</div>
        <div style="height:5px;border-radius:999px;background:rgba(148,163,184,0.15);overflow:hidden;margin-bottom:10px;">
          <div style="height:100%;width:${Math.min(100, mod.pct || 0)}%;background:#22c55e;"></div>
        </div>
        <div style="display:flex;flex-direction:column;gap:5px;">${itemsHtml}</div>
      </div>`;
    }).join("");

    grid.querySelectorAll(".cur-ext-chk").forEach(chk => {
      chk.addEventListener("change", async () => {
        const itemId = chk.dataset.itemId;
        try {
          const json = await apiPostJson("/api/curriculum/toggle", { item_id: itemId });
          if (json && json.curriculum) {
            APP.data.curriculum = json.curriculum;
            renderCurriculumAndCustom();
            showToast(json.done ? "✓ カリキュラム問題を完了にしました" : "未完了に戻しました");
          }
        } catch (err) {
          showToast(`⚠ 更新エラー: ${err.message}`);
        }
      });
    });
    grid.querySelectorAll(".cur-remix-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        const sourceItemId = btn.dataset.sourceItemId || "";
        const diffVal = Number(btn.dataset.diff || 1600);
        const siteLabel = btn.dataset.site || "外部";
        const genBtn = document.getElementById("btn-cp-generate");
        if (genBtn) genBtn.scrollIntoView({ behavior: "smooth", block: "center" });
        triggerCustomProblemGenerate({
          sourceItemId,
          difficulty: diffVal,
          topic: `外部良問アレンジ (${siteLabel})`,
        });
      });
    });
  }

  renderCustomProblemsList();
}

function renderCustomProblemsList() {
  const listEl = document.getElementById("cp-list");
  const viewerEl = document.getElementById("cp-viewer");
  if (!listEl || !viewerEl) return;
  const items = APP.data?.custom_problems || [];
  if (!items.length) {
    listEl.innerHTML = `<div class="card-sub">まだ自作問題はありません。上の「✨ 自作問題を生成」で作成してください。</div>`;
    viewerEl.innerHTML = `<div class="empty-state">「✨ 自作問題を生成」を押すと、テストケース検証済みのオリジナル問題がここに表示されます。</div>`;
    return;
  }
  if (!ACTIVE_CUSTOM_PROBLEM_ID || !items.some(x => x.id === ACTIVE_CUSTOM_PROBLEM_ID)) {
    ACTIVE_CUSTOM_PROBLEM_ID = items[0].id;
  }
  listEl.innerHTML = items.map(p => {
    const active = p.id === ACTIVE_CUSTOM_PROBLEM_ID;
    const isAc = p.status === "AC";
    const effDiff = Number(p.difficulty != null ? p.difficulty : (p.user_diff != null ? p.user_diff : 0));
    const dColor = typeof diffColorHex === "function" ? diffColorHex(effDiff) : "#38bdf8";
    const ratedTag = p.user_diff != null ? `🎯 ${effDiff}` : `Diff ${effDiff}`;
    return `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 10px;border-radius:8px;cursor:pointer;border:1px solid ${active ? "#38bdf8" : "rgba(148,163,184,0.18)"};background:${active ? "rgba(56,189,248,0.12)" : "rgba(15,23,42,0.45)"};" class="cp-list-row" data-cp-id="${escapeHtml(p.id)}">
      <div style="min-width:0;flex:1;">
        <span class="badge" style="background:${isAc ? "rgba(34,197,94,0.22)" : "rgba(251,191,36,0.18)"};color:${isAc ? "#86efac" : "#fde047"};margin-right:6px;">${isAc ? "✓ AC" : "未AC"}</span>
        <strong style="font-size:12.5px;color:#f8fafc;">${escapeHtml(p.title || p.id)}</strong>
        <span class="card-sub" style="margin-left:6px;"><span style="color:${dColor};font-weight:700;">${escapeHtml(ratedTag)}</span> · ${(p.samples || []).length + (p.hidden_tests || []).length} cases${p.verified_by_ref ? " · 想定解検証済" : ""}</span>
      </div>
      ${APP.serverMode ? `<button type="button" class="btn btn-sm btn-ghost cp-del-btn" data-cp-del="${escapeHtml(p.id)}" title="削除">✕</button>` : ""}
    </div>`;
  }).join("");

  listEl.querySelectorAll(".cp-list-row").forEach(row => {
    row.addEventListener("click", (e) => {
      if (e.target.closest(".cp-del-btn")) return;
      ACTIVE_CUSTOM_PROBLEM_ID = row.dataset.cpId;
      renderCustomProblemsList();
    });
  });
  listEl.querySelectorAll(".cp-del-btn").forEach(btn => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const pid = btn.dataset.cpDel;
      try {
        const json = await apiPostJson("/api/custom_problem/delete", { problem_id: pid });
        APP.data.custom_problems = json.custom_problems || [];
        if (ACTIVE_CUSTOM_PROBLEM_ID === pid) ACTIVE_CUSTOM_PROBLEM_ID = null;
        renderCustomProblemsList();
        showToast("自作問題を削除しました");
      } catch (err) {
        showToast(`⚠ 削除エラー: ${err.message}`);
      }
    });
  });

  const cur = items.find(x => x.id === ACTIVE_CUSTOM_PROBLEM_ID);
  if (!cur) return;
  function repairEscapedLatex(s) {
    return String(s || "")
      .replace(/\x0c(rac|loor|orall)\b/g, "\\f$1")
      .replace(/\x08(mod|inom|ig|igl|igr|egin|f)\b/g, "\\b$1")
      .replace(/\t(imes|ext|frac)\b/g, "\\t$1");
  }

  function readBalancedGroup(str, startIdx) {
    if (str[startIdx] !== "{") return null;
    let depth = 0;
    for (let i = startIdx; i < str.length; i++) {
      if (str[i] === "{") depth++;
      else if (str[i] === "}") {
        depth--;
        if (depth === 0) return { content: str.slice(startIdx + 1, i), end: i + 1 };
      }
    }
    return null;
  }

  function replaceLatexTwoArg(str, cmdRegex, formatter) {
    let out = "";
    let i = 0;
    while (i < str.length) {
      cmdRegex.lastIndex = i;
      const m = cmdRegex.exec(str);
      if (!m) { out += str.slice(i); break; }
      out += str.slice(i, m.index);
      const g1 = readBalancedGroup(str, m.index + m[0].length);
      if (!g1) { out += m[0]; i = m.index + m[0].length; continue; }
      const g2 = readBalancedGroup(str, g1.end);
      if (!g2) { out += m[0]; i = m.index + m[0].length; continue; }
      out += formatter(g1.content, g2.content);
      i = g2.end;
    }
    return out;
  }

  function replaceLatexOneArg(str, cmdRegex, formatter) {
    let out = "";
    let i = 0;
    while (i < str.length) {
      cmdRegex.lastIndex = i;
      const m = cmdRegex.exec(str);
      if (!m) { out += str.slice(i); break; }
      out += str.slice(i, m.index);
      const g1 = readBalancedGroup(str, m.index + m[0].length);
      if (!g1) { out += m[0]; i = m.index + m[0].length; continue; }
      out += formatter(g1.content);
      i = g1.end;
    }
    return out;
  }

  function renderTexInline(tex, displayMode = false) {
    const src = repairEscapedLatex(tex).trim();
    if (!src) return "";
    if (window.katex && typeof window.katex.renderToString === "function") {
      try {
        return window.katex.renderToString(src, { displayMode, throwOnError: false });
      } catch (_) {}
    }
    let fb = escapeHtml(src);
    fb = replaceLatexTwoArg(fb, /\\(?:d|t)?frac\s*/g, (a, b) => `<span class="atc-frac"><span class="num">${a}</span><span class="den">${b}</span></span>`);
    fb = replaceLatexTwoArg(fb, /\\(?:d|t)?binom\s*/g, (a, b) => `C(${a}, ${b})`);
    fb = replaceLatexOneArg(fb, /\\sqrt\s*/g, (a) => `√(${a})`);
    fb = replaceLatexOneArg(fb, /\\pmod\s*/g, (a) => ` (mod ${a})`);
    fb = replaceLatexOneArg(fb, /\\text\s*/g, (a) => a);
    fb = fb
      .replace(/\\le\b|\\leq\b/g, "≤")
      .replace(/\\ge\b|\\geq\b/g, "≥")
      .replace(/\\neq\b|\\ne\b/g, "≠")
      .replace(/\\dots\b|\\ldots\b|\\cdots\b/g, "…")
      .replace(/\\times\b/g, "×")
      .replace(/\\cdot\b/g, "·")
      .replace(/\\bmod\b/g, " mod ")
      .replace(/\\sum(?![a-zA-Z])/g, "∑")
      .replace(/\\prod(?![a-zA-Z])/g, "∏")
      .replace(/\\infty\b/g, "∞")
      .replace(/\\to\b|\\rightarrow\b/g, "→")
      .replace(/\\lfloor\b/g, "⌊").replace(/\\rfloor\b/g, "⌋")
      .replace(/\\lceil\b/g, "⌈").replace(/\\rceil\b/g, "⌉")
      .replace(/\\left|\\right/g, "")
      .replace(/\\ /g, " ")
      .replace(/\^\{([^}]+)\}/g, "<sup>$1</sup>")
      .replace(/\^([0-9a-zA-Z])/g, "<sup>$1</sup>")
      .replace(/_\{([^}]+)\}/g, "<sub>$1</sub>")
      .replace(/_([0-9a-zA-Z])/g, "<sub>$1</sub>");
    return `<span class="atc-math-var">${fb}</span>`;
  }

  function extractBareLatexTokens(text, tokens) {
    // Auto-detect bare LaTeX commands written without $...$ (e.g. \frac{N(N+1)}{2}, \binom{N}{2}, \sqrt{N}, \sum_{i=1}^{N})
    let out = "";
    let i = 0;
    const twoArgCmd = /^\\(?:d|t)?(?:frac|binom)\b/;
    const oneArgCmd = /^\\(?:sqrt|pmod|overline|underline|hat|tilde|vec|mathrm|mathbf|text)\b/;
    const symCmd = /^\\(?:sum|prod|le|leq|ge|geq|neq|ne|times|cdot|dots|ldots|cdots|bmod|lfloor|rfloor|lceil|rceil|infty|to|rightarrow)(?![a-zA-Z])(?:_\{[^}]+\}|_[0-9a-zA-Z])?(?:\^\{[^}]+\}|\^[0-9a-zA-Z])?/;
    while (i < text.length) {
      if (text[i] === "\\") {
        const slice = text.slice(i);
        const m2 = slice.match(twoArgCmd);
        if (m2) {
          let pos = i + m2[0].length;
          while (pos < text.length && text[pos] === " ") pos++;
          const g1 = readBalancedGroup(text, pos);
          if (g1) {
            let pos2 = g1.end;
            while (pos2 < text.length && text[pos2] === " ") pos2++;
            const g2 = readBalancedGroup(text, pos2);
            if (g2) {
              const rawCmd = text.slice(i, g2.end);
              const idx = tokens.length;
              tokens.push(renderTexInline(rawCmd, false));
              out += `@@MATH_TOK_${idx}@@`;
              i = g2.end;
              continue;
            }
          }
        }
        const m1 = slice.match(oneArgCmd);
        if (m1) {
          let pos = i + m1[0].length;
          while (pos < text.length && text[pos] === " ") pos++;
          const g1 = readBalancedGroup(text, pos);
          if (g1) {
            const rawCmd = text.slice(i, g1.end);
            const idx = tokens.length;
            tokens.push(renderTexInline(rawCmd, false));
            out += `@@MATH_TOK_${idx}@@`;
            i = g1.end;
            continue;
          }
        }
        const ms = slice.match(symCmd);
        if (ms) {
          const idx = tokens.length;
          tokens.push(renderTexInline(ms[0], false));
          out += `@@MATH_TOK_${idx}@@`;
          i += ms[0].length;
          continue;
        }
      }
      out += text[i];
      i++;
    }
    return out;
  }

  function renderAtCoderText(raw, isBareMath = false) {
    const str = repairEscapedLatex(raw);
    if (!str) return "";
    if (isBareMath && !str.includes("$") && !str.includes("\\(") && /\\(le|ge|dots|times|neq|frac|binom|sqrt|sum)|[_^]/.test(str)) {
      return renderTexInline(str, false);
    }
    const tokens = [];
    let out = str.replace(/\$\$([\s\S]+?)\$\$/g, (_, m) => {
      const idx = tokens.length;
      tokens.push(renderTexInline(m, true));
      return `@@MATH_TOK_${idx}@@`;
    });
    out = out.replace(/\\\[([\s\S]+?)\\\]/g, (_, m) => {
      const idx = tokens.length;
      tokens.push(renderTexInline(m, true));
      return `@@MATH_TOK_${idx}@@`;
    });
    out = out.replace(/\\\(([^\n]+?)\\\)/g, (_, m) => {
      const idx = tokens.length;
      tokens.push(renderTexInline(m, false));
      return `@@MATH_TOK_${idx}@@`;
    });
    out = out.replace(/\$([^\n$]+?)\$/g, (_, m) => {
      const idx = tokens.length;
      tokens.push(renderTexInline(m, false));
      return `@@MATH_TOK_${idx}@@`;
    });
    out = extractBareLatexTokens(out, tokens);
    out = escapeHtml(out).replace(/\n/g, "<br>");
    out = out.replace(/@@MATH_TOK_(\d+)@@/g, (_, idx) => tokens[Number(idx)] || "");
    return out;
  }

  const constraintLines = String(cur.constraints || "")
    .split(/\r?\n/)
    .map(l => l.replace(/^[-*・]\s*/, "").trim())
    .filter(Boolean);
  const constraintsHtml = constraintLines.length
    ? `<ul class="atc-constraints">${constraintLines.map(l => `<li>${renderAtCoderText(l, true)}</li>`).join("")}</ul>`
    : `<div class="card-sub">-</div>`;

  const samplesHtml = (cur.samples || []).map((s, idx) => {
    const num = idx + 1;
    return `
      <div class="atc-sample-block">
        <div class="atc-h3">
          <span>入力例 ${num}</span>
          <button type="button" class="atc-copy-btn cp-copy-sample" data-copy-kind="in" data-sample-idx="${idx}">📋 Copy</button>
        </div>
        <pre class="atc-pre">${escapeHtml(s.input || "")}</pre>
        <div class="atc-h3" style="margin-top:10px;">
          <span>出力例 ${num}</span>
          <button type="button" class="atc-copy-btn cp-copy-sample" data-copy-kind="out" data-sample-idx="${idx}">📋 Copy</button>
        </div>
        <pre class="atc-pre">${escapeHtml(s.output || "")}</pre>
        ${s.explanation ? `<div style="margin-top:8px;font-size:13px;color:#cbd5e1;">${renderAtCoderText(s.explanation)}</div>` : ""}
      </div>`;
  }).join("");

  const totalCases = (cur.samples || []).length + (cur.hidden_tests || []).length;
  viewerEl.innerHTML = `
    <div class="atc-stmt">
      <div class="atc-title-bar">
        <div class="atc-title">${escapeHtml(cur.title || cur.id)}</div>
        <div class="atc-meta">実行時間制限: ${((cur.time_limit_ms || 2000) / 1000).toFixed(1)} sec / テスト計 ${totalCases}件 (Sample ${(cur.samples || []).length} + Hidden ${(cur.hidden_tests || []).length})${cur.verified_by_ref ? " · ✓ 想定解検算済" : ""}</div>
      </div>
      <div class="atc-sec">
        <div class="atc-h3"><span>問題文</span></div>
        <div>${renderAtCoderText(cur.statement || "")}</div>
      </div>
      <div class="atc-sec">
        <div class="atc-h3"><span>制約</span></div>
        ${constraintsHtml}
      </div>
      <div class="atc-sec">
        <div class="atc-h3"><span>入力</span></div>
        <pre class="atc-pre">${renderAtCoderText(cur.input_format || "", true)}</pre>
      </div>
      <div class="atc-sec">
        <div class="atc-h3"><span>出力</span></div>
        <div>${renderAtCoderText(cur.output_format || "")}</div>
      </div>
      ${samplesHtml}
      <div class="cp-rate-box ${cur.status === "AC" ? "is-ac" : ""}">
        ${(() => {
          const aiDiff = Number(cur.estimated_diff != null ? cur.estimated_diff : (cur.difficulty || 1600));
          const hasUser = cur.user_diff != null;
          const effDiff = Number(cur.difficulty != null ? cur.difficulty : (hasUser ? cur.user_diff : aiDiff));
          const bInfo = cur.bayes_diff_info || null;
          const delta = effDiff - aiDiff;
          const deltaStr = delta === 0 ? "±0" : (delta > 0 ? `+${delta}` : `${delta}`);
          const dColor = typeof diffColorHex === "function" ? diffColorHex(effDiff) : "#38bdf8";
          return `
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
              <div style="font-size:12.5px;font-weight:700;color:#f8fafc;">
                🎯 ${cur.status === "AC" ? "AC後の体感Diff査定・決定" : "この自作問題のDiff査定・決定"}
              </div>
              <div class="mono" style="font-size:12px;">
                現在: <strong style="color:${dColor};font-size:13.5px;">${effDiff}</strong>
                ${hasUser ? `<span style="color:#94a3b8;margin-left:6px;">(AI予想 ${aiDiff} / ${deltaStr})</span>` : `<span style="color:#94a3b8;margin-left:6px;">(AI予想)</span>`}
              </div>
            </div>
            <div style="display:flex;gap:5px;flex-wrap:wrap;align-items:center;margin-bottom:7px;">
              ${[-300, -150, -50, 50, 150, 300].map(d => `<button type="button" class="chip cp-rate-delta" data-delta="${d}" style="padding:2px 8px;font-size:11px;">${d > 0 ? "+" + d : d}</button>`).join("")}
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
              <input class="input mono" id="cp-rate-input" type="number" min="0" max="4000" step="1" value="${effDiff}" style="width:94px;" />
              <input class="input" id="cp-rate-note" type="text" value="${escapeHtml(cur.user_diff_note || "")}" placeholder="一言メモ（任意: 例 典型気づけば簡単）" style="flex:1;min-width:140px;" />
              <label style="display:inline-flex;align-items:center;gap:4px;font-size:11px;color:#cbd5e1;cursor:pointer;" title="ONならAI事前分布とベイズ更新で滑らかに融合、OFFなら入力値をそのまま上書き"><input type="checkbox" id="cp-rate-bayes" checked />ベイズ更新</label>
              <button type="button" class="btn btn-sm btn-primary server-only" id="btn-cp-rate-save">💾 Diffを決定</button>
              ${hasUser ? `<button type="button" class="btn btn-sm btn-ghost server-only" id="btn-cp-rate-reset">↩ AI予想に戻す</button>` : ""}
            </div>`;
        })()}
      </div>
      <details style="margin-top:14px;padding-top:10px;border-top:1px solid rgba(148,163,184,0.2);font-size:12.5px;color:#94a3b8;">
        <summary style="cursor:pointer;color:#fde047;font-weight:700;">💡 罠の意図・着想元・解説・想定解C++を見る（AC後または降参時）</summary>
        ${(cur.inspiration_note || cur.source_title) ? `<div style="margin-top:8px;color:#c4b5fd;"><strong>着想元・アレンジメモ:</strong> ${escapeHtml(cur.source_title ? `[${cur.source_site || "外部"}] ${cur.source_title} — ` : "")}${escapeHtml(cur.inspiration_note || "")}</div>` : ""}
        <div style="margin-top:8px;color:#e2e8f0;"><strong>罠の意図:</strong> ${renderAtCoderText(cur.trap_intent || "-")}</div>
        <div style="margin-top:8px;color:#cbd5e1;"><strong>解説:</strong><br>${renderAtCoderText(cur.editorial || "-")}</div>
        ${cur.reference_cpp ? `<pre class="atc-pre" style="margin-top:10px;color:#86efac;font-size:11.5px;">${escapeHtml(cur.reference_cpp)}</pre>` : ""}
      </details>
    </div>
  `;

  viewerEl.querySelectorAll(".cp-rate-delta").forEach(btn => {
    btn.addEventListener("click", () => {
      const inp = document.getElementById("cp-rate-input");
      if (!inp) return;
      const curVal = Number(inp.value || cur.difficulty || 1600);
      const nextVal = Math.max(0, Math.min(4000, Math.round(curVal + Number(btn.dataset.delta || 0))));
      inp.value = String(nextVal);
    });
  });

  document.getElementById("btn-cp-rate-save")?.addEventListener("click", async () => {
    const inp = document.getElementById("cp-rate-input");
    const noteEl = document.getElementById("cp-rate-note");
    const val = Number(inp?.value);
    if (!Number.isFinite(val) || val < 0 || val > 4000) {
      showToast("Diffは 0〜4000 の整数で入力してください");
      return;
    }
    try {
      const useBayes = document.getElementById("cp-rate-bayes")?.checked !== false;
      const json = await apiPostJson("/api/custom_problem/rate", {
        problem_id: cur.id,
        user_diff: Math.round(val),
        note: noteEl?.value || "",
        use_bayes: useBayes,
      });
      APP.data.custom_problems = json.custom_problems || [];
      renderCustomProblemsList();
      const b = json.problem?.bayes_diff_info;
      if (b) {
        showToast(`✓ ベイズ更新: 事前${b.prior} + あなた${b.user} ⇒ 事後 ${b.posterior} (重み ${Math.round(b.weight * 100)}%)`);
      } else {
        showToast(`✓ Diffを ${Math.round(val)} に決定しました`);
      }
    } catch (err) {
      showToast(`⚠ Diff保存エラー: ${err.message}`);
    }
  });

  document.getElementById("btn-cp-rate-reset")?.addEventListener("click", async () => {
    try {
      const json = await apiPostJson("/api/custom_problem/rate", {
        problem_id: cur.id,
        user_diff: null,
        note: "",
      });
      APP.data.custom_problems = json.custom_problems || [];
      renderCustomProblemsList();
      showToast("↩ AI予想Diffに戻しました");
    } catch (err) {
      showToast(`⚠ リセットエラー: ${err.message}`);
    }
  });

  viewerEl.querySelectorAll(".cp-copy-sample").forEach(btn => {
    btn.addEventListener("click", async () => {
      const idx = Number(btn.dataset.sampleIdx);
      const kind = btn.dataset.copyKind;
      const s = (cur.samples || [])[idx];
      if (!s) return;
      const txt = kind === "in" ? String(s.input || "") : String(s.output || "");
      try {
        await navigator.clipboard.writeText(txt);
        const orig = btn.textContent;
        btn.textContent = "✓ Copied!";
        setTimeout(() => { btn.textContent = orig; }, 1400);
      } catch (_) {
        showToast("⚠ コピーに失敗しました");
      }
    });
  });
}

document.getElementById("btn-cp-paste")?.addEventListener("click", async () => {
  try {
    const txt = await navigator.clipboard.readText();
    document.getElementById("cp-code-input").value = txt;
    showToast("📋 クリップボードから貼り付けました");
  } catch (err) {
    showToast("⚠ クリップボード読取に失敗しました（Ctrl+Vで貼付してください）");
  }
});

async function triggerCustomProblemGenerate(opts = {}) {
  const btn = document.getElementById("btn-cp-generate");
  const stEl = document.getElementById("cp-gen-status");
  const topic = opts.topic || document.getElementById("cp-topic")?.value || "Bug DNA: 境界・添字・二分探索";
  const diff = Number(opts.difficulty || document.getElementById("cp-diff-custom")?.value || document.getElementById("cp-diff")?.value || 1750);
  const sourceItemId = opts.sourceItemId || "";
  if (btn) btn.disabled = true;
  if (stEl) {
    stEl.textContent = sourceItemId
      ? "⏳ 外部良問エッセンスをアレンジしてオリジナル問題＆テストケースを生成・検算中..."
      : "⏳ Geminiで問題＆テストケースを生成し、想定解で検算中...";
  }
  try {
    const payload = { topic, difficulty: diff };
    if (sourceItemId) payload.source_item_id = sourceItemId;
    const json = await apiPostJson("/api/custom_problem/generate", payload);
    APP.data.custom_problems = json.custom_problems || [];
    if (json.problem?.id) ACTIVE_CUSTOM_PROBLEM_ID = json.problem.id;
    renderCustomProblemsList();
    const jRes = document.getElementById("cp-judge-result");
    if (jRes) jRes.innerHTML = "";
    const rBox = document.getElementById("cp-ai-review-box");
    if (rBox) rBox.style.display = "none";
    const rBtn = document.getElementById("btn-cp-ai-review");
    if (rBtn) rBtn.style.display = "none";
    if (stEl) stEl.textContent = json.problem?.verified_by_ref ? "✓ 生成＆想定解C++による全ケース検算OK！" : "✓ 生成完了";
    showToast("✨ 自作問題を生成しました！");
  } catch (err) {
    if (stEl) stEl.textContent = `⚠ ${err.message}`;
    showToast(`⚠ 生成失敗: ${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

document.getElementById("cp-diff")?.addEventListener("change", (e) => {
  const customEl = document.getElementById("cp-diff-custom");
  if (customEl && e.target?.value) customEl.value = e.target.value;
});
document.getElementById("btn-cp-generate")?.addEventListener("click", () => {
  triggerCustomProblemGenerate();
});


document.getElementById("btn-reset-review-patterns")?.addEventListener("click", async () => {
  if (!APP.serverMode) {
    showToast("初期化はローカルサーバー接続中に利用できます");
    return;
  }
  const ok = window.confirm(
    "振り返り（弱点ログ・レビューキュー）と典型図鑑を初期化しますか？\n※念のため data/backups/ に自動バックアップが保存されます。"
  );
  if (!ok) return;
  const btn = document.getElementById("btn-reset-review-patterns");
  if (btn) btn.disabled = true;
  try {
    const json = await apiPostJson("/api/system/reset_review_and_patterns", {});
    if (json.state) APP.data.state = json.state;
    APP.data.review_queue = json.review_queue || [];
    APP.data.pattern_book = json.pattern_book || [];
    if (json.bug_dna) APP.data.bug_dna = json.bug_dna;
    if (typeof renderAll === "function") renderAll();
    const cl = json.cleared || {};
    showToast(`✓ 振り返り・図鑑を初期化しました（弱点ログ ${cl.weakness_logs || 0}件 / キュー ${cl.review_queue || 0}件 / 図鑑 ${cl.pattern_book || 0}件）`);
  } catch (err) {
    showToast(`⚠ 初期化エラー: ${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
});

document.getElementById("btn-ext-catalog-sync")?.addEventListener("click", async () => {
  const btn = document.getElementById("btn-ext-catalog-sync");
  const stEl = document.getElementById("cp-gen-status");
  if (btn) btn.disabled = true;
  if (stEl) stEl.textContent = "⏳ Codeforces・yukicoder・AOJ(ICPC/JAG/JOI)・Library Checker公式APIから良問プールを取得中...";
  try {
    const json = await apiPostJson("/api/external_catalog/sync", { cf_min_rating: 800, cf_max_rating: 2900, min_solved: 400, yuki_min_level: 1.5, yuki_max_level: 5.0 });
    if (json.curriculum) {
      APP.data.curriculum = json.curriculum;
      renderCurriculumAndCustom();
    }
    const c = json.counts || {};
    const msg = `✓ 外部良問プールを ${Number(c.total || 0).toLocaleString()} 問に拡充しました！(CF: ${Number(c.codeforces || 0).toLocaleString()} / yuki: ${Number(c.yukicoder || 0).toLocaleString()} / AOJ: ${Number(c.aoj || 0).toLocaleString()} / LC: ${Number(c.library_checker || 0)} / 内蔵: ${Number(c.builtin || 65)})`;
    if (stEl) stEl.textContent = msg;
    showToast(msg);
  } catch (err) {
    if (stEl) stEl.textContent = `⚠ ${err.message}`;
    showToast(`⚠ 外部プール拡充エラー: ${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
});

document.getElementById("btn-cp-judge")?.addEventListener("click", async () => {
  const btn = document.getElementById("btn-cp-judge");
  const outEl = document.getElementById("cp-judge-result");
  const revBtn = document.getElementById("btn-cp-ai-review");
  if (!ACTIVE_CUSTOM_PROBLEM_ID) {
    showToast("先に自作問題を生成してください");
    return;
  }
  const code = document.getElementById("cp-code-input")?.value || "";
  if (!code.trim()) {
    showToast("C++コードを入力してください");
    return;
  }
  btn.disabled = true;
  outEl.innerHTML = `<div class="pre-box">⏳ コンパイル＆全テストケース実行中...</div>`;
  try {
    const json = await apiPostJson("/api/custom_problem/judge", { problem_id: ACTIVE_CUSTOM_PROBLEM_ID, code });
    const res = json.result || {};
    if (json.custom_problems) {
      APP.data.custom_problems = json.custom_problems;
      renderCustomProblemsList();
    }
    if (json.curriculum) {
      APP.data.curriculum = json.curriculum;
      renderCurriculumAndCustom();
    }
    if (json.daily_plan) {
      APP.data.daily_plan = json.daily_plan;
      if (typeof renderDailyMission === "function") renderDailyMission();
    }
    const v = res.verdict || "ERR";
    const vColor = v === "AC" ? "#22c55e" : (v === "CE" ? "#94a3b8" : "#f59e0b");
    let bodyHtml = `<div class="pre-box" style="border-color:${vColor};">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
        <strong style="font-size:16px;color:${vColor};">${escapeHtml(v)}</strong>
        <span class="mono" style="font-size:12px;color:#cbd5e1;">${res.passed || 0} / ${res.total || 0} Passed · Max ${res.max_time_ms || 0}ms (${escapeHtml(res.compiler || "")})</span>
      </div>`;
    if (res.compile_error) {
      bodyHtml += `<pre class="mono" style="font-size:11.5px;color:#fca5a5;white-space:pre-wrap;max-height:180px;overflow:auto;">${escapeHtml(res.compile_error)}</pre>`;
    } else {
      bodyHtml += `<div style="display:flex;flex-direction:column;gap:4px;">` + (res.cases || []).map(c => {
        const cc = c.status === "AC" ? "#86efac" : "#fbbf24";
        let extra = "";
        if (c.expected !== undefined) {
          extra = `<div class="card-sub mono" style="margin-top:2px;">期待: ${escapeHtml(c.expected)} / 出力: ${escapeHtml(c.actual || "")}</div>`;
        } else if (c.detail) {
          extra = `<div class="card-sub mono">${escapeHtml(c.detail)}</div>`;
        }
        return `<div style="display:flex;justify-content:space-between;align-items:center;font-size:12px;padding:3px 6px;border-radius:6px;background:rgba(2,6,23,0.45);">
          <span>${escapeHtml(c.name)} <span class="card-sub">(${c.kind === "sample" ? "Sample" : "Hidden"})</span>${extra}</span>
          <span class="mono" style="color:${cc};font-weight:700;">${escapeHtml(c.status)} · ${c.time_ms}ms</span>
        </div>`;
      }).join("") + `</div>`;
    }
    bodyHtml += `</div>`;
    outEl.innerHTML = bodyHtml;
    if (revBtn) revBtn.style.display = v === "AC" ? "inline-flex" : "none";
    showToast(v === "AC" ? "🎉 AC！全テストケースを通過しました！" : `判定結果: ${v} (${res.passed || 0}/${res.total || 0})`);
  } catch (err) {
    outEl.innerHTML = `<div class="pre-box" style="color:#fca5a5;">⚠ ジャッジエラー: ${escapeHtml(err.message)}</div>`;
  } finally {
    btn.disabled = false;
  }
});

document.getElementById("btn-cp-ai-review")?.addEventListener("click", async () => {
  const box = document.getElementById("cp-ai-review-box");
  const cur = (APP.data?.custom_problems || []).find(x => x.id === ACTIVE_CUSTOM_PROBLEM_ID);
  const code = document.getElementById("cp-code-input")?.value || "";
  if (!cur || !code.trim()) return;
  box.style.display = "block";
  box.textContent = "🤖 ACコードを講評中...";
  try {
    const json = await apiPostJson("/api/ai/feedback", {
      problem_id: cur.id,
      title: cur.title,
      hint_level: "review",
      symptom: "review",
      user_note: `自作問題「${cur.title}」(${cur.topic})でACしたコードの良かった点・反省点・改善点を講評してください。問題文: ${cur.statement}`,
      code_snippet: code,
    });
    box.textContent = json.feedback || "(応答が空でした)";
  } catch (err) {
    box.textContent = `⚠ 講評エラー: ${err.message}`;
  }
});


document.addEventListener("click", (e) => {
  const btn = e.target.closest(".ai-diff-why");
  if (!btn) return;
  const title = btn.dataset.title || "";
  const diff = btn.dataset.diff || "";
  const why = btn.dataset.why || "現代ABC基準のAI3軸査定による推定Diffです。";
  showToast(`🤖 ${title} (Diff ${diff}): ${why}`, 7000);
});

init();

/* ============================================================
   UX FRICTION REDUCTION: AUTO-SYNC, SOLVE TIMER,
   10-SEC QUICK REVIEW & AI COACH PENDING REQUESTS QUEUE
   ============================================================ */
const AUTO_SYNC_KEY = "atcoder_coach_auto_sync_v1";
let LAST_AUTO_SYNC_MS = Date.now();
let AUTO_SYNC_BUSY = false;

function isAutoSyncEnabled() {
  const saved = localStorage.getItem(AUTO_SYNC_KEY);
  return saved === null ? true : saved === "1";
}

async function maybeRunAutoSync() {
  if (!APP.serverMode || !isAutoSyncEnabled() || AUTO_SYNC_BUSY) return;
  const elapsed = Date.now() - LAST_AUTO_SYNC_MS;
  if (elapsed < 90000) return; // 90s cooldown
  AUTO_SYNC_BUSY = true;
  LAST_AUTO_SYNC_MS = Date.now();
  try {
    const res = await apiPost("/api/sync/quick", {});
    if (!res.ok) return;
    const json = await res.json();
    if (json.skipped) return;
    APP.data = json;
    renderAll();
    const newlyAc = Array.isArray(json.newly_ac_problems) ? json.newly_ac_problems : [];
    if (newlyAc.length > 0) {
      showToast(`🎉 新規AC検知 (${newlyAc.slice(0, 3).join(", ")})！ミッション・チェックリストを自動完了しました`);
    } else if ((json.added_submissions || 0) > 0) {
      showToast(`↻ 自動差分同期完了 (+${json.added_submissions}件)`);
    }
  } catch (_) {
    // Silent background sync
  } finally {
    AUTO_SYNC_BUSY = false;
  }
}

const SOLVE_TIMER_KEY = "atcoder_coach_solve_timer_v1";
const SOLVE_TIMER = {
  pid: "",
  title: "",
  url: "",
  targetMin: 20,
  running: false,
  startEpochMs: 0,
  accumSec: 0,
  intervalId: null,
};

function saveSolveTimer() {
  try {
    if (!SOLVE_TIMER.pid) {
      localStorage.removeItem(SOLVE_TIMER_KEY);
      return;
    }
    localStorage.setItem(SOLVE_TIMER_KEY, JSON.stringify({
      pid: SOLVE_TIMER.pid,
      title: SOLVE_TIMER.title,
      url: SOLVE_TIMER.url,
      targetMin: SOLVE_TIMER.targetMin,
      running: SOLVE_TIMER.running,
      startEpochMs: SOLVE_TIMER.startEpochMs,
      accumSec: SOLVE_TIMER.accumSec,
    }));
  } catch (_) {}
}

function restoreSolveTimer() {
  try {
    const raw = localStorage.getItem(SOLVE_TIMER_KEY);
    if (!raw) return;
    const saved = JSON.parse(raw);
    if (!saved || !saved.pid) return;
    SOLVE_TIMER.pid = saved.pid;
    SOLVE_TIMER.title = saved.title || saved.pid;
    SOLVE_TIMER.url = saved.url || "";
    SOLVE_TIMER.targetMin = saved.targetMin || 20;
    SOLVE_TIMER.running = Boolean(saved.running);
    SOLVE_TIMER.startEpochMs = Number(saved.startEpochMs || Date.now());
    SOLVE_TIMER.accumSec = Number(saved.accumSec || 0);
    document.getElementById("st-prob-title").textContent = `${SOLVE_TIMER.pid} ${SOLVE_TIMER.title}`.slice(0, 36);
    document.getElementById("st-prob-meta").textContent = `目安 ${SOLVE_TIMER.targetMin}分`;
    document.getElementById("btn-st-toggle").textContent = SOLVE_TIMER.running ? "⏸" : "▶";
    document.getElementById("solve-timer-bar").classList.add("open");
    if (SOLVE_TIMER.intervalId) clearInterval(SOLVE_TIMER.intervalId);
    SOLVE_TIMER.intervalId = setInterval(syncSolveTimerClock, 500);
    syncSolveTimerClock();
  } catch (_) {}
}

function getSolveElapsedSec() {
  if (!SOLVE_TIMER.running) return SOLVE_TIMER.accumSec;
  return SOLVE_TIMER.accumSec + Math.max(0, Math.floor((Date.now() - SOLVE_TIMER.startEpochMs) / 1000));
}

function syncSolveTimerClock() {
  const sec = getSolveElapsedSec();
  const mm = String(Math.floor(sec / 60)).padStart(2, "0");
  const ss = String(sec % 60).padStart(2, "0");
  const clockEl = document.getElementById("st-clock");
  if (clockEl) clockEl.textContent = `${mm}:${ss}`;
  const bar = document.getElementById("solve-timer-bar");
  if (bar) {
    const targetSec = (SOLVE_TIMER.targetMin || 20) * 60;
    bar.classList.toggle("warn", sec >= targetSec * 0.8 && sec < targetSec);
    bar.classList.toggle("over", sec >= targetSec);
  }
}

function startSolveTimer(info) {
  if (!info || !info.problem_id) return;
  SOLVE_TIMER.pid = info.problem_id;
  SOLVE_TIMER.title = info.title || info.problem_id;
  SOLVE_TIMER.url = info.url || "";
  SOLVE_TIMER.targetMin = info.target_min || 20;
  SOLVE_TIMER.accumSec = 0;
  SOLVE_TIMER.startEpochMs = Date.now();
  SOLVE_TIMER.running = true;

  document.getElementById("st-prob-title").textContent = `${SOLVE_TIMER.pid} ${SOLVE_TIMER.title}`.slice(0, 36);
  document.getElementById("st-prob-meta").textContent = `目安 ${SOLVE_TIMER.targetMin}分`;
  document.getElementById("btn-st-toggle").textContent = "⏸";
  document.getElementById("solve-timer-bar").classList.add("open");

  if (SOLVE_TIMER.intervalId) clearInterval(SOLVE_TIMER.intervalId);
  SOLVE_TIMER.intervalId = setInterval(syncSolveTimerClock, 500);
  syncSolveTimerClock();
  saveSolveTimer();
  showToast(`⏱ ${SOLVE_TIMER.pid} の計測を開始しました`);
}

function toggleSolveTimer() {
  if (!SOLVE_TIMER.pid) return;
  if (SOLVE_TIMER.running) {
    SOLVE_TIMER.accumSec = getSolveElapsedSec();
    SOLVE_TIMER.running = false;
    document.getElementById("btn-st-toggle").textContent = "▶";
  } else {
    SOLVE_TIMER.startEpochMs = Date.now();
    SOLVE_TIMER.running = true;
    document.getElementById("btn-st-toggle").textContent = "⏸";
  }
  syncSolveTimerClock();
  saveSolveTimer();
}

function closeSolveTimer(force = false) {
  if (!force && getSolveElapsedSec() >= 60) {
    if (!confirm("1分以上計測中です。タイマーを破棄して閉じますか？")) return;
  }
  SOLVE_TIMER.pid = "";
  SOLVE_TIMER.running = false;
  SOLVE_TIMER.accumSec = 0;
  if (SOLVE_TIMER.intervalId) clearInterval(SOLVE_TIMER.intervalId);
  SOLVE_TIMER.intervalId = null;
  saveSolveTimer();
  document.getElementById("solve-timer-bar").classList.remove("open", "warn", "over");
}

const QR_STATE = { status: "AC済", tags: new Set(), slotId: "" };

function openQuickReviewModal(info) {
  const pid = (info?.problem_id || "").trim().toLowerCase();
  if (!pid) return;
  document.getElementById("qr-pid").value = pid;
  document.getElementById("qr-url").value = info.url || "";
  const elapsed = SOLVE_TIMER.pid === pid ? getSolveElapsedSec() : 0;
  document.getElementById("qr-elapsed").value = String(elapsed);
  QR_STATE.slotId = info.slot_id || "";
  const minNote = elapsed > 0 ? `（計測 ${Math.floor(elapsed / 60)}分${elapsed % 60}秒）` : "";
  document.getElementById("qr-prob-label").textContent = `${pid} ${info.title || ""} ${minNote}`;
  document.getElementById("qr-memo").value = "";
  const fdInp = document.getElementById("qr-felt-diff");
  if (fdInp) {
    fdInp.value = "";
    const pi = (APP.data?.problem_index || {})[pid];
    const curD = (pi && pi.md !== null && pi.md !== undefined) ? pi.md : (pi ? pi.d : null);
    fdInp.placeholder = curD !== null && curD !== undefined
      ? `現行 ${curD}（空欄なら変更なし）`
      : "空欄なら変更なし（例: 1300）";
  }
  document.querySelectorAll("#qr-diff-chips .chip").forEach(b => b.classList.remove("active"));
  const qrSendAiEl = document.getElementById("qr-send-ai"); if (qrSendAiEl) qrSendAiEl.checked = false;
  QR_STATE.tags = new Set();
  setQrStatus("AC済");
  document.querySelectorAll("#qr-tag-chips .chip").forEach(b => {
    b.classList.toggle("active", QR_STATE.tags.has(b.dataset.tag));
  });
  document.getElementById("quick-review-modal").classList.add("open");
}

function setQrStatus(st) {
  QR_STATE.status = st;
  document.querySelectorAll("#qr-status-chips .chip").forEach(b => {
    b.classList.toggle("active", b.dataset.status === st);
  });
  const label = document.getElementById("qr-tag-label");
  if (label) {
    label.textContent = st === "AC済"
      ? "主因タグ（自力AC時は空のままでOK）"
      : "主因タグ（該当する原因を選択してください）";
  }
}

function toggleQrTag(tag) {
  if (!tag) return;
  if (QR_STATE.tags.has(tag)) QR_STATE.tags.delete(tag);
  else QR_STATE.tags.add(tag);
  document.querySelectorAll("#qr-tag-chips .chip").forEach(b => {
    b.classList.toggle("active", QR_STATE.tags.has(b.dataset.tag));
  });
}

function setQrDiffDelta(delta, btnEl) {
  const pid = (document.getElementById("qr-pid")?.value || "").trim().toLowerCase();
  const inp = document.getElementById("qr-felt-diff");
  if (!inp) return;
  const wasActive = btnEl && btnEl.classList.contains("active");
  document.querySelectorAll("#qr-diff-chips .chip").forEach(b => b.classList.remove("active"));
  if (wasActive) {
    inp.value = "";
    return;
  }
  if (btnEl) btnEl.classList.add("active");
  const pi = (APP.data?.problem_index || {})[pid];
  const base = (pi && pi.md !== null && pi.md !== undefined) ? pi.md : (pi && pi.d !== null && pi.d !== undefined ? pi.d : 1000);
  inp.value = String(Math.max(0, Math.min(3800, Math.round(base + delta))));
}

async function runAiEstimateDiff(pid, btnEl) {
  if (!APP.serverMode || !pid) return;
  if (btnEl && btnEl.disabled) return;
  const origText = btnEl ? btnEl.textContent : "";
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = "査定中...";
  }
  try {
    const res = await apiPost("/api/ai/estimate_diff", { problem_id: pid });
    const json = await res.json();
    if (!res.ok || !json.ok) throw new Error(json.error || "AI査定に失敗しました");
    const est = json.estimate || {};
    const newMd = est.modern_abc_diff;
    if (typeof newMd === "number") {
      if (APP.data?.problem_index?.[pid]) {
        APP.data.problem_index[pid].md = newMd;
        APP.data.problem_index[pid].mdk = "ai";
      }
      for (const row of (APP.data?.unsolved_problems || [])) {
        if (row.id === pid) {
          row.md = newMd;
          row.mdk = "ai";
        }
      }
    }
    renderUnsolved();
    renderDailyMission();
    showToast(`🤖 ${pid} 現代ABC査定: ${newMd}（知識${est.knowledge}/発想${est.insight}/実装${est.impl}）${est.reason ? " " + est.reason : ""}`);
  } catch (err) {
    showToast("AI査定エラー: " + err.message);
  } finally {
    if (btnEl) {
      btnEl.disabled = false;
      btnEl.textContent = origText || "🤖査定";
    }
  }
}

async function submitQuickReview(e) {
  e.preventDefault();
  if (!APP.serverMode) return;
  const submitBtn = document.getElementById("btn-qr-submit");
  if (submitBtn && submitBtn.disabled) return;
  if (submitBtn) submitBtn.disabled = true;

  const pid = document.getElementById("qr-pid").value.trim().toLowerCase();
  const url = document.getElementById("qr-url").value.trim();
  const elapsedSec = Number(document.getElementById("qr-elapsed").value || 0);
  const rawMemo = document.getElementById("qr-memo").value.trim();
  const tags = Array.from(QR_STATE.tags);
  const timeTag = elapsedSec > 0 ? `[所要${Math.round(elapsedSec / 60)}m] ` : "";
  const memo = `${timeTag}${rawMemo || QR_STATE.status}`;
  const markDone = document.getElementById("qr-mark-done").checked;
  const sendAi = Boolean(document.getElementById("qr-send-ai")?.checked);

  try {
    const res = await apiPost("/api/weakness", {
      problem_id: pid,
      url,
      status: QR_STATE.status,
      tags: tags.length ? tags : (QR_STATE.status === "AC済" ? [] : ["未分類"]),
      memo,
      prevention: rawMemo,
    });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "保存失敗");
    APP.data.state.weakness_logs = json.weakness_logs;
    if (json.bug_dna) APP.data.bug_dna = json.bug_dna;

    if (markDone) {
      const dmItems = APP.data?.daily_plan?.today?.items || [];
      const matchedSlot = QR_STATE.slotId || (dmItems.find(x => x.problem_id === pid && !x.done)?.slot_id || "");
      if (matchedSlot) {
        const dRes = await apiPost("/api/daily/complete", { slot_id: matchedSlot, done: true });
        if (dRes.ok) {
          const dJson = await dRes.json();
          APP.data.daily_plan = dJson.daily_plan;
        }
      }
    }

    const feltRaw = (document.getElementById("qr-felt-diff")?.value || "").trim();
    if (feltRaw !== "" && !Number.isNaN(Number(feltRaw))) {
      const feltNum = Math.max(0, Math.min(3800, Math.round(Number(feltRaw))));
      const fbRes = await apiPost("/api/diff_feedback", {
        problem_id: pid,
        felt_diff: feltNum,
        note: rawMemo,
      });
      if (fbRes.ok) {
        if (APP.data?.problem_index?.[pid]) {
          APP.data.problem_index[pid].md = feltNum;
          APP.data.problem_index[pid].mdk = "fb";
        }
        for (const row of (APP.data?.unsolved_problems || [])) {
          if (row.id === pid) {
            row.md = feltNum;
            row.mdk = "fb";
          }
        }
      }
    }

    if (sendAi) {
      await enqueueAiRequest({
        request_type: QR_STATE.status === "解説AC" ? "similar" : "review",
        problem_id: pid,
        problem_url: url,
        user_note: `[${QR_STATE.status} / ${(tags.join(",") || "記録")}] ${memo}`,
        elapsed_sec: elapsedSec,
      });
    }

    document.getElementById("quick-review-modal").classList.remove("open");
    if (SOLVE_TIMER.pid === pid) closeSolveTimer(true);
    renderAll();
    showToast(sendAi ? `✓ ${pid} を記録し、AI相談キューへ送りました` : `✓ ${pid} の10秒振り返りを保存しました`);
  } catch (err) {
    showToast("保存エラー: " + err.message);
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

async function enqueueAiRequest(payload) {
  if (!APP.serverMode) return null;
  const res = await apiPost("/api/requests", payload);
  const json = await res.json();
  if (!res.ok) throw new Error(json.error || "キュー送信失敗");
  APP.data.pending_requests = json.pending_requests || [];
  renderPendingRequests();
  renderHeader();
  return json.entry;
}

function renderPendingRequests() {
  const box = document.getElementById("req-cards");
  if (!box) return;
  const list = APP.data?.pending_requests || [];
  const subCnt = document.getElementById("subcnt-req");
  if (subCnt) subCnt.textContent = list.filter(x => x.status === "pending").length;
  if (!list.length) {
    box.innerHTML = `<div class="empty-state">現在、AI相談キューは空です。問題カードやモーダルから「🤖 AI相談キューへ送る」を押すとここに溜まります。</div>`;
    return;
  }
  box.innerHTML = list.map(x => {
    const isPending = x.status === "pending";
    const badge = isPending
      ? `<span class="status-badge badge-new">未処理</span>`
      : `<span class="status-badge badge-reac">対応済</span>`;
    const meta = [x.request_type, x.hint_level, x.symptom].filter(Boolean).join(" / ");
    return `
      <div class="req-card ${isPending ? "pending" : "done"}">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:8px;">
            ${badge}
            <strong class="mono">${escapeHtml(x.problem_id || "-")}</strong>
            <span class="meta-inline">${escapeHtml(meta)} · ${escapeHtml(x.created_at || "")}</span>
          </div>
          <div style="display:flex;gap:6px;">
            ${isPending ? `<button type="button" class="btn btn-sm btn-ac-on" data-action="resolve-pending-req" data-id="${escapeHtml(x.id)}" data-status="done">✓ 完了</button>` : ""}
            <button type="button" class="btn btn-sm btn-ghost" data-action="resolve-pending-req" data-id="${escapeHtml(x.id)}" data-status="delete">削除</button>
          </div>
        </div>
        ${x.user_note ? `<div style="font-size:12.5px;">${escapeHtml(x.user_note)}</div>` : ""}
        ${x.code_snippet ? `<div class="card-sub">添付コード: ${x.code_snippet.length} 文字</div>` : ""}
      </div>
    `;
  }).join("");
}

async function resolvePendingReq(id, status) {
  if (!APP.serverMode || !id) return;
  if (status === "delete" && !confirm("このAI相談リクエストをキューから削除しますか？")) return;
  try {
    const res = await apiPost("/api/requests/resolve", { id, status });
    const json = await res.json();
    if (!res.ok) throw new Error(json.error || "更新失敗");
    APP.data.pending_requests = json.pending_requests || [];
    renderPendingRequests();
    renderHeader();
    showToast(status === "delete" ? "キューから削除しました" : "相談リクエストを完了にしました");
  } catch (err) {
    showToast("更新エラー: " + err.message);
  }
}

(function bindFrictionReductionEvents() {
  const chkAuto = document.getElementById("chk-auto-sync");
  if (chkAuto) {
    chkAuto.checked = isAutoSyncEnabled();
    chkAuto.addEventListener("change", () => {
      localStorage.setItem(AUTO_SYNC_KEY, chkAuto.checked ? "1" : "0");
      showToast(chkAuto.checked ? "タブ復帰時の自動差分同期を ON にしました" : "自動差分同期を OFF にしました");
    });
  }

  restoreSolveTimer();
  document.getElementById("btn-st-toggle")?.addEventListener("click", toggleSolveTimer);
  document.getElementById("btn-st-close")?.addEventListener("click", () => closeSolveTimer(false));
  document.getElementById("btn-st-quick-review")?.addEventListener("click", () => {
    openQuickReviewModal({
      problem_id: SOLVE_TIMER.pid,
      title: SOLVE_TIMER.title,
      url: SOLVE_TIMER.url,
    });
  });
  document.getElementById("btn-st-hint")?.addEventListener("click", () => {
    if (!SOLVE_TIMER.pid) return;
    openReviewModal({ problem_id: SOLVE_TIMER.pid, problem_url: SOLVE_TIMER.url, initialMode: "hint" });
  });

  document.getElementById("btn-close-qr")?.addEventListener("click", () => {
    document.getElementById("quick-review-modal").classList.remove("open");
  });
  document.getElementById("quick-review-modal")?.addEventListener("click", e => {
    if (e.target.id === "quick-review-modal") e.target.classList.remove("open");
  });
  document.getElementById("qr-form")?.addEventListener("keydown", e => {
    if (e.key === "Enter" && (e.isComposing || e.keyCode === 229)) e.preventDefault();
  });
  document.getElementById("qr-form")?.addEventListener("submit", submitQuickReview);
  document.getElementById("btn-qr-open-full")?.addEventListener("click", () => {
    const pid = document.getElementById("qr-pid").value;
    const url = document.getElementById("qr-url").value;
    document.getElementById("quick-review-modal").classList.remove("open");
    openReviewModal({ problem_id: pid, problem_url: url, initialMode: "review" });
  });

  async function requestModalHint(targetLv) {
    const pid = document.getElementById("rm-pid").value.trim().toLowerCase();
    const code = document.getElementById("rm-code").value;
    if (!pid) { showToast("問題IDを入力してください"); return; }
    const lv = targetLv || RM.hintLevel || "lv1";
    RM.hintLevel = lv;
    const outEl = document.getElementById("rm-hint-output");
    outEl.innerHTML = `<div class="card-sub">🤖 ${lv.toUpperCase()} ヒントを取得中...</div>`;
    try {
      const res = await apiPost("/api/ai/feedback", {
        problem_id: pid,
        hint_level: lv,
        symptom: RM.hintSituation || "stuck",
        user_note: `Web UIからのAIフィードバック依頼`,
        code_snippet: code,
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || "取得失敗");
      if (json.mode === "live" && json.feedback) {
        const fileNote = json.auto_loaded_file ? ` <span class="meta-inline">（📂 ${escapeHtml(json.auto_loaded_file)} を自動参照）</span>` : "";
        const nextBtns = lv === "lv1"
          ? `<div style="display:flex;gap:8px;margin-top:10px;"><button class="btn btn-sm btn-primary" type="button" id="btn-modal-step-lv2">▶ もう少し具体的に（Lv2）</button><button class="btn btn-sm btn-ghost" type="button" id="btn-modal-step-lv3">Lv3 原因・解法</button></div>`
          : (lv === "lv2" ? `<div style="display:flex;gap:8px;margin-top:10px;"><button class="btn btn-sm btn-primary" type="button" id="btn-modal-step-lv3">▶ 原因・解法を見る（Lv3）</button></div>` : "");
        outEl.innerHTML = `<div class="wl-card"><div class="meta-inline" style="margin-bottom:6px;">🤖 ${lv.toUpperCase()} ヒント${fileNote}</div><div style="white-space:pre-wrap;font-size:13px;line-height:1.6;">${escapeHtml(json.feedback)}</div>${nextBtns}</div>`;
        document.getElementById("btn-modal-step-lv2")?.addEventListener("click", () => requestModalHint("lv2"));
        document.getElementById("btn-modal-step-lv3")?.addEventListener("click", () => requestModalHint("lv3"));
      } else {
        if (json.pending_requests) APP.data.pending_requests = json.pending_requests;
        renderPendingRequests();
        renderHeader();
        outEl.innerHTML = `<div class="wl-card" style="font-size:12.5px;">${escapeHtml(json.message || "AI相談メモに保存しました")}</div>`;
      }
    } catch (err) {
      outEl.innerHTML = `<div class="pill" style="color:#fca5a5;">エラー: ${escapeHtml(err.message)}</div>`;
    }
  }
  document.getElementById("btn-hint-ai-live")?.addEventListener("click", () => requestModalHint(RM.hintLevel || "lv1"));

  document.getElementById("btn-hint-vscode")?.addEventListener("click", async () => {
    const pid = document.getElementById("rm-pid").value.trim().toLowerCase();
    try {
      const res = await apiPost("/api/system/open_vscode", { problem_id: pid });
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || "起動失敗");
      showToast("💻 VS Code で開きました");
    } catch (err) {
      showToast("VS Code 起動エラー: " + err.message);
    }
  });

  document.getElementById("btn-hint-send-queue")?.addEventListener("click", async () => {
    const pid = document.getElementById("rm-pid").value.trim().toLowerCase();
    const code = document.getElementById("rm-code").value;
    if (!pid) { showToast("問題IDを入力してください"); return; }
    try {
      await enqueueAiRequest({
        request_type: "hint",
        problem_id: pid,
        hint_level: RM.hintLevel || "lv1",
        symptom: RM.hintSituation || "stuck",
        user_note: `Web UIからのヒント依頼 (/hint ${pid} ${RM.hintSituation || "stuck"} ${RM.hintLevel || "lv1"})`,
        code_snippet: code,
      });
      showToast(`🤖 ${pid} のヒント依頼をキューへ送信しました（コピペ不要）`);
    } catch (err) {
      showToast("送信エラー: " + err.message);
    }
  });

  document.getElementById("btn-rm-send-queue")?.addEventListener("click", async () => {
    const pid = document.getElementById("rm-pid").value.trim().toLowerCase();
    const code = document.getElementById("rm-code").value;
    const why = document.getElementById("rm-why").value.trim();
    if (!pid) { showToast("問題IDを入力してください"); return; }
    try {
      await enqueueAiRequest({
        request_type: "review",
        problem_id: pid,
        user_note: why || `Web UIからの詳細コードレビュー依頼 (/review ${pid})`,
        code_snippet: code,
      });
      showToast(`🤖 ${pid} のレビュー依頼をキューへ送信しました（コピペ不要）`);
    } catch (err) {
      showToast("送信エラー: " + err.message);
    }
  });

  document.getElementById("btn-copy-pending-summary")?.addEventListener("click", async () => {
    const pending = (APP.data?.pending_requests || []).filter(x => x.status === "pending");
    if (!pending.length) { showToast("未処理のリクエストはありません"); return; }
    const text = pending.map(x => `- [${x.request_type}] ${x.problem_id} (${x.hint_level || ""} ${x.symptom || ""}): ${x.user_note || ""}`).join("\n");
    try {
      await navigator.clipboard.writeText(`data/pending_requests.json の未処理 ${pending.length} 件を確認して対応してください:\n${text}`);
      showToast("未処理キューの案内をコピーしました");
    } catch (_) {
      showToast("クリップボードへのコピーに失敗しました");
    }
  });
})();

async function restartServerAndReload(statusEl) {
  if (statusEl) statusEl.textContent = "ローカルサーバーを再起動中...（自動でリロードします）";
  showToast("↻ サーバーを再起動中...");
  let prevBootId = "";
  try {
    const r = await apiPost("/api/system/restart", {});
    const j = await r.json().catch(() => ({}));
    if (j && j.boot_id) prevBootId = String(j.boot_id);
  } catch (_) {}
  for (let i = 0; i < 25; i++) {
    await new Promise(r => setTimeout(r, 500));
    try {
      const h = await fetch(apiUrl("/api/health"), { cache: "no-store" });
      if (h.ok) {
        const hj = await h.json().catch(() => ({}));
        const curBootId = hj && hj.boot_id ? String(hj.boot_id) : "";
        if (!prevBootId || (curBootId && curBootId !== prevBootId)) {
          location.reload();
          return;
        }
      }
    } catch (_) {}
  }
  if (statusEl) statusEl.textContent = "再起動後の応答待ちタイムアウト。手動でページをリロードしてください。";
}

(function bindSysUpdateEvents() {
  const modal = document.getElementById("sysupdate-modal");
  const statusEl = document.getElementById("sys-update-status");
  document.getElementById("btn-open-sysupdate")?.addEventListener("click", () => {
    if (statusEl) statusEl.textContent = "";
    modal?.classList.add("open");
    const vsDirEl = document.getElementById("sys-vscode-dir");
    if (vsDirEl && APP.serverMode) {
      fetch(apiUrl("/api/system/vscode_config")).then(r => r.json()).then(d => {
        if (d && d.workspace_dir) vsDirEl.value = d.workspace_dir;
      }).catch(() => {});
    }
  });
  document.getElementById("btn-close-sysupdate")?.addEventListener("click", () => modal?.classList.remove("open"));
  modal?.addEventListener("click", e => { if (e.target.id === "sysupdate-modal") modal.classList.remove("open"); });

  document.getElementById("btn-sys-apply-zip")?.addEventListener("click", async () => {
    const fileInput = document.getElementById("sys-zip-file");
    const file = fileInput?.files?.[0];
    if (!file) { showToast("ZIPファイルを選択してください"); return; }
    if (statusEl) statusEl.textContent = "ZIPを展開中...";
    try {
      const buf = await file.arrayBuffer();
      let bin = "";
      const bytes = new Uint8Array(buf);
      for (let i = 0; i < bytes.length; i += 8192) {
        bin += String.fromCharCode(...bytes.subarray(i, i + 8192));
      }
      const b64 = btoa(bin);
      const res = await apiPost("/api/system/apply_zip", { zip_base64: b64 });
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || "ZIP適用失敗");
      if (statusEl) statusEl.textContent = `✓ ${(json.updated_files || []).length} ファイルを更新しました。再起動します...`;
      await restartServerAndReload(statusEl);
    } catch (err) {
      if (statusEl) statusEl.textContent = "エラー: " + err.message;
      showToast("ZIP適用エラー: " + err.message);
    }
  });

  document.getElementById("btn-sys-git-pull")?.addEventListener("click", async () => {
    if (statusEl) statusEl.textContent = "git pull を実行中...";
    try {
      const res = await apiPost("/api/system/pull", {});
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || "git pull 失敗");
      if (statusEl) statusEl.textContent = `✓ ${json.message} — 再起動します...`;
      await restartServerAndReload(statusEl);
    } catch (err) {
      if (statusEl) statusEl.textContent = "エラー: " + err.message;
      showToast("Git Pull エラー: " + err.message);
    }
  });

  document.getElementById("btn-sys-restart-only")?.addEventListener("click", () => restartServerAndReload(statusEl));
  const vsDirIn = document.getElementById("sys-vscode-dir");
  document.getElementById("btn-sys-vscode-save")?.addEventListener("click", async () => {
    const dir = (vsDirIn?.value || "").trim();
    if (!dir) { showToast("フォルダパスを入力してください"); return; }
    try {
      const res = await apiPost("/api/system/vscode_config", { workspace_dir: dir, install_tasks: true });
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || "保存失敗");
      statusEl.textContent = `✓ VS Code フォルダを「${json.workspace_dir}」に設定し、.vscode/tasks.json を導入しました！`;
      showToast("💻 VS Code 連携設定を保存しました");
    } catch (err) {
      statusEl.textContent = "エラー: " + err.message;
    }
  });
})();

/* ============================================================
   CHROME EXTENSION LOGS INTEGRATION (ac_coach_ext_logs)
   ============================================================ */
let EXT_LOGS = [];

function hasChromeStorage() {
  return typeof chrome !== "undefined" && chrome.storage && chrome.storage.local;
}

async function loadExtensionLogs(autoSyncIfServer = true) {
  if (!hasChromeStorage()) return;
  try {
    const res = await chrome.storage.local.get(["ac_coach_ext_logs"]);
    EXT_LOGS = Array.isArray(res.ac_coach_ext_logs) ? res.ac_coach_ext_logs : [];
    renderExtensionLogs();
    if (autoSyncIfServer && APP.serverMode) {
      if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) {
        try { chrome.runtime.sendMessage({ type: "FLUSH_EXT_LOGS" }, () => {}); } catch (_) {}
      }
      await syncExtensionLogsToServer(true);
    }
  } catch (_) {}
}

function renderExtensionLogs() {
  const card = document.getElementById("ext-logs-card");
  const listEl = document.getElementById("ext-logs-list");
  const banner = document.getElementById("ext-unsynced-banner");
  const bannerTitle = document.getElementById("ext-banner-title");
  const unsynced = EXT_LOGS.filter(x => !x.syncedToServer).length;
  if (banner) {
    banner.style.display = (hasChromeStorage() && unsynced > 0) ? "block" : "none";
    if (bannerTitle) bannerTitle.textContent = `📦 拡張機能で記録した未反映の問題が ${unsynced} 件あります`;
  }
  if (!card || !listEl) return;
  if (!hasChromeStorage() || !EXT_LOGS.length) {
    card.style.display = "none";
    return;
  }
  card.style.display = "block";
  const pill = document.getElementById("ext-logs-unsynced-pill");
  const syncBtn = document.getElementById("btn-sync-ext-logs");
  if (pill) {
    pill.style.display = unsynced > 0 ? "inline-flex" : "none";
    pill.textContent = `未同期 ${unsynced}件`;
  }
  if (syncBtn) {
    syncBtn.style.display = (unsynced > 0 && APP.serverMode) ? "inline-flex" : "none";
  }

  listEl.innerHTML = EXT_LOGS.slice(0, 30).map(x => {
    const isHint = x.kind === "hint";
    const isSolved = x.kind === "solved";
    const badge = isHint
      ? `<span class="status-badge badge-new">💡 AI相談</span>`
      : isSolved
        ? `<span class="status-badge st-ac">✓ 解いた！</span>`
        : `<span class="status-badge badge-reac">📝 ${escapeHtml(x.status || "記録")}</span>`;
    const syncBadge = x.syncedToServer
      ? `<span class="meta-inline" style="color:#86efac;">✓ 同期済</span>`
      : `<span class="meta-inline" style="color:#fde047;">● 拡張保存</span>`;
    const elapsedMin = x.elapsed_sec > 0 ? ` · 計測 ${Math.floor(x.elapsed_sec / 60)}分${x.elapsed_sec % 60}秒` : "";
    const tags = Array.isArray(x.tags) && x.tags.length
      ? x.tags.map(t => `<span class="tag-pill">${escapeHtml(t)}</span>`).join("")
      : "";
    return `
      <div class="req-card ${x.syncedToServer ? "done" : "pending"}">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            ${badge}
            <a class="mono" href="${safeHref(x.problem_url)}" target="_blank" rel="noopener"><strong>${escapeHtml(x.problem_id || "-")}</strong></a>
            <span class="meta-inline">${escapeHtml(x.title || "")}${elapsedMin} · ${escapeHtml(x.created_at || "")}</span>
          </div>
          ${syncBadge}
        </div>
        ${tags ? `<div>${tags}</div>` : ""}
        ${x.memo ? `<div style="font-size:12.5px;">${escapeHtml(x.memo)}</div>` : ""}
      </div>
    `;
  }).join("");
}

async function syncExtensionLogsToServer(silent = false) {
  if (!hasChromeStorage() || !APP.serverMode) return;
  const unsynced = EXT_LOGS.filter(x => !x.syncedToServer);
  if (!unsynced.length) return;

  let syncedCount = 0;
  for (const item of unsynced) {
    try {
      if (item.kind === "hint") {
        const res = await apiPost("/api/requests", {
          id: item.id,
          request_type: "hint",
          problem_id: item.problem_id,
          problem_url: item.problem_url,
          hint_level: item.hint_level || "lv1",
          symptom: item.symptom || "stuck",
          user_note: item.memo || `問題ページからのヒント依頼`,
          elapsed_sec: item.elapsed_sec || 0,
        });
        if (res.ok) {
          item.syncedToServer = true;
          syncedCount++;
        }
      } else {
        const res = await apiPost("/api/weakness", {
          id: item.id,
          problem_id: item.problem_id,
          title: item.title || item.problem_id,
          url: item.problem_url,
          status: item.status || "AC済",
          tags: Array.isArray(item.tags) ? item.tags : [],
          memo: item.memo || item.status || "問題ページ記録",
          prevention: item.prevention || "",
          elapsed_sec: item.elapsed_sec || 0,
        });
        if (res.ok) {
          const j = await res.json();
          if (j.weakness_logs) APP.data.state.weakness_logs = j.weakness_logs;
          if (j.bug_dna) APP.data.bug_dna = j.bug_dna;
          if (j.daily_plan) APP.data.daily_plan = j.daily_plan;
          if (j.weekly && APP.data?.state) APP.data.state.weekly = j.weekly;
          if (item.send_ai) {
            await apiPost("/api/requests", {
              request_type: item.status === "解説AC" ? "similar" : "review",
              problem_id: item.problem_id,
              problem_url: item.problem_url,
              user_note: item.memo || "",
              elapsed_sec: item.elapsed_sec || 0,
            }).catch(() => {});
          }
          item.syncedToServer = true;
          syncedCount++;
        }
      }
    } catch (_) {}
  }

  if (syncedCount > 0) {
    await chrome.storage.local.set({ ac_coach_ext_logs: EXT_LOGS });
    renderExtensionLogs();
    renderAll();
    if (!silent) showToast(`✓ 記録 ${syncedCount} 件をまとめて反映しました`);
  }
}

(function bindExtLogEvents() {
  async function syncAllWithExtension() {
    await syncExtensionLogsToServer(false);
    if (APP.serverMode) {
      try {
        const res = await apiPost("/api/sync/quick", {});
        if (res.ok) {
          const json = await res.json();
          if (!json.skipped) {
            APP.data = json;
            renderAll();
            showToast("🔄 拡張機能の記録とAtCoder最新提出をまとめて更新しました！");
          }
        }
      } catch (_) {}
    }
  }
  document.getElementById("btn-sync-ext-logs")?.addEventListener("click", syncAllWithExtension);
  document.getElementById("btn-banner-sync-all")?.addEventListener("click", syncAllWithExtension);
  document.getElementById("btn-clear-ext-logs")?.addEventListener("click", async () => {
    if (!hasChromeStorage()) return;
    EXT_LOGS = [];
    await chrome.storage.local.set({ ac_coach_ext_logs: [] });
    renderExtensionLogs();
    showToast("拡張機能ログをクリアしました");
  });
  if (hasChromeStorage() && chrome.storage.onChanged) {
    chrome.storage.onChanged.addListener((changes, area) => {
      if (area === "local" && changes.ac_coach_ext_logs) {
        EXT_LOGS = Array.isArray(changes.ac_coach_ext_logs.newValue) ? changes.ac_coach_ext_logs.newValue : [];
        renderExtensionLogs();
      }
    });
  }
})();

/* ============================================================
   ACT 3: CLOSING RITUAL (🌙 今日の締め)
   ============================================================ */
function getTodayJstIso() {
  const now = new Date();
  const jst = new Date(now.getTime() + (9 * 60 + now.getTimezoneOffset()) * 60000);
  return `${jst.getFullYear()}-${String(jst.getMonth() + 1).padStart(2, "0")}-${String(jst.getDate()).padStart(2, "0")}`;
}

function renderClosingModal() {
  renderPatternFlashReview();
  const listEl = document.getElementById("closing-review-list");
  if (!listEl) return;
  const todayIso = getTodayJstIso();
  const pending = (APP.data?.review_queue || []).filter(x => x && x.status === "pending");
  const todayFirst = [
    ...pending.filter(x => String(x.submitted_at || x.detected_at || "").startsWith(todayIso)),
    ...pending.filter(x => !String(x.submitted_at || x.detected_at || "").startsWith(todayIso)),
  ].slice(0, 2);

  if (!todayFirst.length) {
    listEl.innerHTML = `<div class="meta-inline" style="padding:8px 4px;">今日の要レビューはありません。そのまま締められます。</div>`;
    return;
  }

  listEl.innerHTML = todayFirst.map(item => `
    <div class="wl-card" style="padding:11px 14px;">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
        <div class="wl-title" style="margin:0;">
          ${rqCategoryBadge(item.category)}
          <a class="mono" href="${safeHref(item.problem_url)}" target="_blank" rel="noopener">${escapeHtml(item.problem_id)}</a>
          <span>${escapeHtml(item.title || "")}</span>
          ${diffBadgeHtml(item.difficulty)}
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <button class="btn btn-sm btn-primary server-only" type="button" data-action="open-review-by-id" data-id="${escapeHtml(item.id)}">🔍 AIレビュー</button>
          <button class="btn btn-sm btn-ghost server-only" type="button" data-action="skip-review-item" data-id="${escapeHtml(item.id)}">✕ 今日はスキップ</button>
        </div>
      </div>
    </div>
  `).join("");
}

function openClosingModal() {
  const modal = document.getElementById("closing-modal");
  const activeView = document.getElementById("closing-active-view");
  const doneView = document.getElementById("closing-done-view");
  if (!modal) return;
  if (activeView) activeView.style.display = "grid";
  if (doneView) doneView.style.display = "none";
  renderClosingModal();
  modal.classList.add("open");
}

function showClosingDoneView() {
  const activeView = document.getElementById("closing-active-view");
  const doneView = document.getElementById("closing-done-view");
  const sumEl = document.getElementById("closing-done-summary");
  const todayIso = getTodayJstIso();
  const todayAcs = (APP.data?.recent_ac_problems || []).filter(x => String(x.ac_at || "").startsWith(todayIso)).length;
  const dmItems = APP.data?.daily_plan?.today?.items || [];
  const dmDone = dmItems.filter(x => x && x.done).length;
  const parts = [];
  if (todayAcs > 0) parts.push(`今日のAC: ${todayAcs}問`);
  if (dmDone > 0) parts.push(`ミッション完了: ${dmDone}枠`);
  if (sumEl) {
    sumEl.textContent = parts.length
      ? `${parts.join(" ／ ")}。しっかり積み上げられました。また明日、気持ちよく始めましょう。`
      : `今日も机に向かっただけで十分です。また明日、気持ちよく始めましょう。`;
  }
  if (activeView) activeView.style.display = "none";
  if (doneView) doneView.style.display = "block";
}

(function bindClosingEvents() {
  const modal = document.getElementById("closing-modal");
  document.getElementById("btn-open-closing")?.addEventListener("click", openClosingModal);
  document.getElementById("btn-open-closing-mission")?.addEventListener("click", openClosingModal);
  document.getElementById("btn-close-closing")?.addEventListener("click", () => modal?.classList.remove("open"));
  document.getElementById("btn-closing-done-close")?.addEventListener("click", () => modal?.classList.remove("open"));
  document.getElementById("btn-closing-reopen")?.addEventListener("click", () => {
    const activeView = document.getElementById("closing-active-view");
    const doneView = document.getElementById("closing-done-view");
    if (activeView) activeView.style.display = "grid";
    if (doneView) doneView.style.display = "none";
    renderClosingModal();
  });
  document.getElementById("btn-finish-today")?.addEventListener("click", showClosingDoneView);
  modal?.addEventListener("click", e => { if (e.target.id === "closing-modal") modal.classList.remove("open"); });
})();
