#!/usr/bin/env python3
"""Build pocket_my_reviews.json for AtCoder Pocket Tactics v2.

Reads:
  - data/weakness_logs.json (if present)
  - data/dashboard_state.json -> weakness_logs (fallback / merged)
  - *.cpreview files under data/, inbox/, data/imported/, and configured inbox_dir

Filtering & Prioritization:
  - Distinguishes true '初見×' (kind/ai_review_kind/symptom == 'giveup' or 解説AC)
    from post-AC AI code reviews (`ai_review_used_editorial` alone is NOT giveup).
  - Excludes low-diff (< 1200) self-AC logs and custom problems that lack both
    problem statement text and an external problem URL.
  - Enriches known contest problems (and local `data/custom_problems.json` entries)
    with full AtCoder-format problem statements, constraints, sample I/O, and Lv1 hints
    so `🙈 ID伏せ: ON` works as a complete standalone drill.
  - Expands `what_if` / `what_ifs` fields into `type: "whatif"` cards.

Outputs:
  - <repo_root>/pocket_my_reviews.json
  - <repo_root>/docs/pocket_my_reviews.json (for GitHub Pages /docs hosting)
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import unicodedata
from typing import Any

JST = timezone(timedelta(hours=9))
REPO_ROOT = Path(__file__).resolve().parent.parent
MIN_REVIEW_DIFF = 1200

# Verified standalone AtCoder-format specs for contest logs that only stored review notes
KNOWN_PROBLEM_SPECS: dict[str, dict[str, Any]] = {
    "abc380_f": {
        "title": "ABC380 F — Exchange Game",
        "diff": 1769,
        "tags": ["ゲームDP", "メモ化再帰", "bitDP", "3進数状態"],
        "statement": (
            "高橋君（先手）は整数 $A_1, \\dots, A_N$ が書かれた $N$ 枚のカードを、"
            "青木君（後手）は $B_1, \\dots, B_M$ が書かれた $M$ 枚のカードを手札として持っており、"
            "場には $C_1, \\dots, C_L$ が書かれた $L$ 枚のカードが置かれています。\n"
            "2人は交互に手番を行い、手番のプレイヤーは次の操作を行います。\n"
            "- 自分の手札からカードを $1$ 枚選んで場に出す。その後、今出したカードに書かれた整数より**真に小さい**整数が書かれた場のカードがあれば、高々 $1$ 枚選んで自分の手札に加えてもよい（加えなくてもよい）。\n\n"
            "手番開始時に手札がなく操作できないプレイヤーの負けです。双方が最適に行動したときの勝者（`Takahashi` または `Aoki`）を求めてください。"
        ),
        "constraints": [
            "$1 \\le N, M, L$",
            "$N + M + L \\le 12$",
            "$1 \\le A_i, B_i, C_i \\le 10^9$",
            "入力はすべて整数",
        ],
        "sample": {
            "input": "1 1 1\n2\n4\n3",
            "output": "Aoki",
            "note": "高橋君は 2 を出すしかなく回収もできません。次の青木君が 4 を出すと高橋君は手札が空になり青木君が勝ちます。",
        },
        "hint1": (
            "カード総数 $K = N + M + L \\le 12$ に注目しましょう。"
            "各カードの状態は「先手の手札・後手の手札・場」の $3$ 通りしかなく、"
            "1手の操作で手札枚数または手札の最大値が必ず減るため盤面はループしません。"
        ),
        "whyWrong": (
            "盤面を `vector<ll>` 3本で値渡しコピーしたり、`std::map<pair<vector<ll>, bool>, bool>` でメモ化すると、"
            "$3^{12} = 531,441$ 状態に対する赤黒木探索の $\\log$ とヒープ確保の定数倍が重なり TLE します。"
            "また勝ち手を見つけた後も残りの遷移を最後まで回し続けると実行時間が数倍に膨らみます。"
        ),
        "core": (
            "全 $K \\le 12$ 枚のカードの所在を $3^K \\le 531,441$ 通りの整数マスク（または `(先手mask, 後手mask)` のビットマスク組）で表すと DAG 上の勝敗判定（AND/OR 木探索）になります。\n"
            "`vector` 値渡しや `std::map` でメモ化すると赤黒木とコピーの定数倍で TLE 危険域に入るため、"
            "固定長配列メモ `int8_t memo[2][531441]` とし、さらに返り値を「現在の手番側が勝てるか（Negamax 型）」に統一して `!dfs(next_state)` を見つけた瞬間に早期 `return true` するのが鉄則です。"
        ),
        "oneLineRule": "小制約ゲームのメモ化再帰は std::map を避けて整数マスク配列メモ＋『現手番が勝つか』統一＋勝ち手即リターンで書く。",
    },
    "abc353_g": {
        "title": "ABC353 G — Merchant Takahashi",
        "diff": 1765,
        "tags": ["DP高速化", "セグメント木", "絶対値分解", "in-place DP"],
        "statement": (
            "番号 $1, 2, \\dots, N$ の $N$ 個の街があり、街 $i$ から街 $j$ へ移動するには $C \\times |i - j|$ 円の通行料がかかります。高橋君は最初、街 $1$ にいます。\n"
            "これから時系列順に $M$ 回の市場が開かれ、$k$ 回目（$k = 1, \\dots, M$）の市場は街 $T_k$ で開催されて参加すると $P_k$ 円を得られます。\n"
            "参加する市場の部分列を自由に選ぶとき（$1$ 回も参加しなくてもよく、終了後に街 $1$ へ戻る必要もありません）、"
            "「得た利益の総和 $-$ 支払った通行料の総和」の最大値を求めてください。"
        ),
        "constraints": [
            "$1 \\le N \\le 2 \\times 10^5$",
            "$1 \\le C \\le 10^9$",
            "$1 \\le M \\le 2 \\times 10^5$",
            "$1 \\le T_k \\le N$",
            "$1 \\le P_k \\le 10^{13}$",
            "入力はすべて整数",
        ],
        "sample": {
            "input": "5 2\n3\n3 10\n1 6\n5 9",
            "output": "11",
            "note": "1回目（街 3: -4+10=6）→ 2回目（街 1: -4+6=2）→ 3回目（街 5: -8+9=1）より、1回目（街 3）→ 3回目（街 5: 6-4+9=11）が最適です。",
        },
        "hint1": (
            "`dp[j]` を「現在街 $j$ にいるときの最大収支」とすると、市場 $(T, P)$ での更新箇所は $j = T$ の **1点だけ** です。"
            "$|T - j|$ の絶対値を $j \\le T$ と $j > T$ に分けて変数分離しましょう。"
        ),
        "whyWrong": (
            "市場ごとに前回参加した街 $j \\in [1, N]$（または直前の市場 $k' < k$）をすべて走査する素朴 DP は $O(NM)$ または $O(M^2) = 4 \\times 10^{10}$ で TLE します。"
            "またセグ木初期化で未到達街に `-INF - C * j` を計算して格納すると、`INF` を大きく取った際に負方向へオーバーフローする罠があります。"
        ),
        "core": (
            "遷移式 $\\max_j (\\text{dp}[j] - C|T - j|) + P$ は、\n"
            "- $j \\le T$ 側：$\\max_{1 \\le j \\le T} (\\text{dp}[j] + Cj) - CT + P$\n"
            "- $j \\ge T$ 側：$\\max_{T \\le j \\le N} (\\text{dp}[j] - Cj) + CT + P$\n\n"
            "の2区間の RMQ に分解できます。1本の ACL `segtree` のノードに `(dp[j] + Cj, dp[j] - Cj)` の組を持ち、"
            "未到達街は単位元 `(-INF, -INF)` のまま `seg.set(0, {0, 0})`（0-indexed 街 $0$）だけで初期化すれば、未到達番兵に $\\pm Cj$ を足し引きするオーバーフロー事故を防いで $O(N + M \\log N)$ で解けます。"
        ),
        "oneLineRule": "絶対値コスト |i - j| の DP 遷移は左右に切って dp[j] ± Cj をセグ木に乗せ、未到達街は単位元のまま始点だけ set する。",
    },
    "abc165_e": {
        "title": "ABC165 E — Rotation Matching",
        "diff": 1620,
        "tags": ["構築", "円環", "偶奇回避"],
        "statement": (
            "$1$ から $N$ までの番号がついた $N$ 人の選手と $M$ 個のコートがあります。\n"
            "$1 \\le a_i, b_i \\le N$ からなる $M$ 個のペア $(a_1, b_1), \\dots, (a_M, b_M)$ であって、次の条件を満たすものを $1$ つ構築してください。\n"
            "- 各ラウンド $k = 0, 1, \\dots, N - 1$ において、$M$ 個のコートでペア $((a_i + k) \\bmod N,\\ (b_i + k) \\bmod N)$（$0$ は $N$ とみなす）が同時に対戦するとき、"
            "同ラウンド内の $2M$ 人はすべて異なり、かつ全 $NM$ 試合を通して**同じ $2$ 人組が $2$ 回以上対戦しない**。"
        ),
        "constraints": [
            "$1 \\le M$",
            "$2M + 1 \\le N \\le 2 \\times 10^5$",
            "入力はすべて整数",
        ],
        "sample": {
            "input": "4 1",
            "output": "1 2",
            "note": "(1, 3) を選ぶと k=0 と k=2 で両方 {1, 3} の対戦になり条件に違反しますが、(1, 2) なら4周すべて異なるペアになります。",
        },
        "hint1": (
            "円環上でペア $(a_i, b_i)$ を $1$ 周回すと、「円周上の最短距離 $\\min(d, N - d)$（$d = |b_i - a_i|$）」が同じペア同士が重なります。"
            "特に $N$ が偶数のとき $d = N / 2$ や $d_1 + d_2 = N$ の衝突が起きない配置を考えましょう。"
        ),
        "whyWrong": (
            "両端から単純に $(1, N), (2, N-1), \\dots, (M, N+1-M)$（または $(1, N-1), (2, N-2), \\dots$）と組むと WA になります！\n"
            "**反例（$N = 6, M = 2$）**：$(1, 5)$（差 $4$, 裏差 $2$）と $(2, 4)$（差 $2$, 裏差 $4$）は、$N$ が偶数のとき差がすべて偶数（またはすべて奇数）に偏るため **$d_1 + d_2 = 4 + 2 = 6 = N$ で裏回りの距離が衝突**し、$2$ 周後に同じペアが再戦してしまいます！"
        ),
        "core": (
            "ペア $(a_i, b_i)$ が生む時計回り・反時計回りの差 $(b_i - a_i) \\bmod N$ と $(a_i - b_i) \\bmod N$ の計 $2M$ 個がすべて相異なれば十分です。\n"
            "制約 $2M + 1 \\le N$ より $M < N / 2$ が常に成り立つため、使う差を **$1, 2, \\dots, M$（すべて $< N/2$）** に揃えれば $d_i + d_j = N$ の裏回り衝突は絶対に起きません！\n"
            "- 前半ブロック（区間 $[1, 2\\lceil M/2 \\rceil]$）を外側から詰めて**奇数差** $1, 3, 5, \\dots$ を作る\n"
            "- 後半ブロック（区間 $[2\\lceil M/2 \\rceil + 1,\\ 2M + 1]$、真ん中 $1$ 個飛ばし）を外側から詰めて**偶数差** $2, 4, 6, \\dots$ を作る\n\n"
            "この2領域分割なら $N$ の偶奇による場合分けゼロで常に差 $\\{1, \\dots, M\\}$ を構成できます。"
        ),
        "oneLineRule": "円環の差構築は奇数差ブロックと偶数差ブロック（中央1点空き）の2領域に分け、全差を 1 <= d < N/2 に収めて N の偶奇分岐を消す。",
    },
    "nupc2024_k": {
        "title": "NUPC2024 K — A Shortcut",
        "diff": 1786,
        "tags": ["インタラクティブ", "二分探索", "最短路", "端点固定"],
        "statement": (
            "頂点 $1, 2, \\dots, N$ からなるパスグラフ（各 $1 \\le i \\le N - 1$ について頂点 $i$ と $i + 1$ を結ぶ長さ $1$ の無向辺がある）に、"
            "$1 \\le x, y \\le N,\\ y - x \\ge 2$ を満たす未知のショートカット辺 $(x, y)$（長さ $1$）が $1$ 本だけ追加されています。\n"
            "あなたは「頂点 $u, v$ 間の最短距離 `dist(u, v)`」を尋ねるクエリを **高々 $\\lceil \\log_2 N \\rceil + 1$ 回** 投げることができます。"
            "クエリ結果から未知の辺 $(x, y)$ を特定するアルゴリズムを設計してください。"
        ),
        "constraints": [
            "$3 \\le N \\le 2 \\times 10^5$",
            "$1 \\le x < y \\le N$ かつ $y - x \\ge 2$",
            "質問回数は $\\lceil \\log_2 N \\rceil + 1$ 回以内",
        ],
        "sample": {
            "input": "N = 6, 隠し辺 (x, y) = (2, 5)",
            "output": "? 1 6 -> 3  /  x = 2, y = 5",
            "note": "dist(1, 6) = 3 より短縮量は (6-1) - 3 = 2 なので d = y - x = 3 と1手で確定し、あとは x を二分探索できます。",
        },
        "hint1": (
            "まず両端 `dist(1, N)` を $1$ 回聞くだけで $d = y - x$ が確定します。"
            "残りの $\\lceil \\log_2 N \\rceil$ 回で $x$ を二分探索するとき、クエリの片方の端点を **$1$ ではなく $N$ に固定** して `dist(m, N)` を見ると何が起きるでしょうか？"
        ),
        "whyWrong": (
            "左端 $1$ を固定して `dist(1, m)` が $m - 1$ より縮む最小の $m$ を二分探索すると、見つかる境界は $x$ ではなく「ショートカットの折り返し分岐点 $\\lfloor (x + y)/2 \\rfloor + 1$」になるため、"
            "$d = y - x$ の偶奇による丸めズレや連立方程式の境界ミスが発生しやすくなります。"
        ),
        "core": (
            "1. 最初に `dist(1, N)` を聞くと、$\\text{dist}(1, N) = (N - 1) - (d - 1) = N - d$ より $d = y - x = N - \\text{dist}(1, N)$ が $1$ 回で確定します。\n"
            "2. 次に右端 $N$ を固定して任意の頂点 $m$ から `dist(m, N)` を聞きます。\n"
            "   - $m \\le x$ のとき：$m \\to x \\to y \\to N$ で短縮量 $d - 1$ を丸ごと享受できるため、$(N - m) - \\text{dist}(m, N) = d - 1$。\n"
            "   - $m > x$ のとき：$x$ へ戻るロスが生じるため短縮量は $(d - 1) - 2(m - x) < d - 1$ に必ず減ります。\n\n"
            "よって **$(N - m) - \\text{dist}(m, N) = d - 1 \\iff m \\le x$** という完全な単調判定が成り立ち、偶奇や連立方程式の復元なしで $x$（および $y = x + d$）が求まります。"
        ),
        "oneLineRule": "パス＋1辺などのグラフ上二分探索は、クエリの片端を『終点 N』に固定して短縮量が最大値のまま保たれる境界 m <= x を直接判定する。",
    },
}


def _normalize_halfwidth_kana(text: str) -> str:
    """Convert half-width katakana (e.g. ﾗﾝﾚﾝｸﾞｽ) to full-width while keeping ASCII/LaTeX untouched."""
    if not text:
        return ""
    return re.sub(r"[\uff61-\uff9f]+", lambda m: unicodedata.normalize("NFKC", m.group(0)), text)


def _read_json_or_b64(path: Path) -> Any:
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    payload = raw.split(":", 1)[1].strip() if raw.startswith(("CPREVIEW:", "CPSTOCK:")) else raw
    try:
        decoded = base64.b64decode(payload).decode("utf-8", errors="replace")
        return json.loads(decoded)
    except Exception:
        return None


def _extract_records(obj: Any, source_name: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                rec = dict(item)
                rec.setdefault("_source", source_name)
                out.append(rec)
    elif isinstance(obj, dict):
        for key in ("weakness_logs", "reviews", "logs", "cards", "items"):
            arr = obj.get(key)
            if isinstance(arr, list):
                for item in arr:
                    if isinstance(item, dict):
                        rec = dict(item)
                        rec.setdefault("_source", source_name)
                        out.append(rec)
                return out
        if any(k in obj for k in ("problem_id", "id", "title", "one_line_rule", "next_rule", "statement")):
            rec = dict(obj)
            rec.setdefault("_source", source_name)
            out.append(rec)
    return out


def _load_custom_problems_map(repo_root: Path) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for rel in ("data/custom_problems.json", "data/custom_problems_history.json"):
        p = repo_root / rel
        if not p.is_file():
            continue
        obj = _read_json_or_b64(p)
        items = obj if isinstance(obj, list) else (obj.get("problems") if isinstance(obj, dict) else None)
        if isinstance(items, list):
            for it in items:
                if isinstance(it, dict) and it.get("id"):
                    out[str(it["id"]).strip().lower()] = it
    return out


def _infer_atcoder_url(problem_id: str, explicit_url: str = "") -> str:
    if explicit_url and explicit_url.startswith(("http://", "https://")):
        return explicit_url
    pid = problem_id.strip().lower()
    m = re.match(r"^([a-z0-9-]+?)_([a-z0-9]+)$", pid)
    if m and not pid.startswith(("custom_", "cp_", "wi-", "pf-", "bg-")):
        contest = m.group(1)
        return f"https://atcoder.jp/contests/{contest}/tasks/{pid}"
    return ""


def _is_giveup_record(rec: dict[str, Any]) -> bool:
    """True only for genuine giveup / editorial-assisted logs (NOT post-AC AI code reviews)."""
    for k in ("kind", "ai_review_kind", "symptom", "type"):
        v = str(rec.get(k) or "").strip().lower()
        if v in {"giveup", "editorial", "unsolved", "wa_giveup", "tle_giveup"}:
            return True
    if bool(rec.get("is_giveup")) or bool(rec.get("used_editorial")):
        return True
    haystack = " ".join(
        [
            str(rec.get("status") or ""),
            str(rec.get("cause") or ""),
            str(rec.get("memo") or ""),
            " ".join(str(t) for t in (rec.get("tags") or [])),
            " ".join(str(t) for t in (rec.get("context_tags") or [])),
        ]
    )
    return any(kw in haystack for kw in ("解説AC", "初見×", "ギブアップ", "未AC", "自力不可", "giveup"))


def _effective_diff(rec: dict[str, Any], known: dict[str, Any] | None = None) -> int:
    vals: list[int] = []
    for k in ("difficulty", "diff", "felt_diff", "estimated_diff"):
        v = rec.get(k)
        if v is not None:
            try:
                vals.append(int(round(float(v))))
            except (TypeError, ValueError):
                pass
    if known and known.get("diff"):
        vals.append(int(known["diff"]))
    if not vals:
        return 1500
    # If user explicitly calibrated felt_diff much lower than inflated custom diff, respect the lower bound for filtering
    if rec.get("felt_diff") is not None and rec.get("difficulty") is not None:
        try:
            return int(round(float(rec["felt_diff"])))
        except (TypeError, ValueError):
            pass
    return vals[0]


def _extract_timestamp_key(rec: dict[str, Any]) -> str:
    for key in ("updated_at", "created_at", "ai_review_updated_at", "reviewed_at", "submitted_at", "date"):
        val = str(rec.get(key) or "").strip()
        if val:
            return val
    return ""


def _clean_tags(rec: dict[str, Any], known: dict[str, Any] | None = None) -> list[str]:
    tags: list[str] = []
    if known and isinstance(known.get("tags"), list):
        for t in known["tags"]:
            ts = str(t).strip()
            if ts and ts not in tags:
                tags.append(ts)
    for key in ("genre_tags", "tags", "topics"):
        val = rec.get(key)
        if isinstance(val, list):
            for t in val:
                ts = str(t).strip()
                if ts and ts not in {"AC済", "Review済", "一発AC"} and ts not in tags:
                    tags.append(ts)
    topic = str(rec.get("topic") or "").strip()
    if topic and topic not in tags:
        tags.append(topic)
    return tags[:5] or ["実戦復習"]


def _clean_markdown_headings(text: str) -> str:
    text = _normalize_halfwidth_kana(text)
    return re.sub(r"^#{1,4}\s*(.+)$", r"**【\1】**", text, flags=re.M).strip()


def _extract_one_line_rule(rec: dict[str, Any], known: dict[str, Any] | None = None) -> str:
    for key in ("one_line_rule", "rule", "prevention", "lesson"):
        val = _normalize_halfwidth_kana(str(rec.get(key) or "").strip())
        if val:
            first_line = val.splitlines()[0].strip()
            if first_line:
                return first_line
    if known and known.get("oneLineRule"):
        return str(known["oneLineRule"]).strip()
    next_rule = _normalize_halfwidth_kana(str(rec.get("next_rule") or "").strip())
    if next_rule:
        first_line = next_rule.splitlines()[0].strip()
        if first_line:
            return first_line
    ai_rev = _normalize_halfwidth_kana(str(rec.get("ai_review") or rec.get("feedback") or "").strip())
    if ai_rev:
        m_inline = re.search(r"\*\*1行教訓\*\*[：:\s]*([^\n]+)", ai_rev)
        if m_inline:
            return m_inline.group(1).strip().strip("*")
        m_bullet = re.search(r"\*\*(?:教訓|再発防止|1行教訓)\*\*[：:\s]*\n+\s*[-*・]\s*([^\n]+)", ai_rev)
        if m_bullet:
            return m_bullet.group(1).strip().strip("*")
        m_sec = re.search(r"#{1,4}[^\n]*(?:教訓|再発防止)[^\n]*\n+([\s\S]+)", ai_rev)
        if m_sec:
            for ln in m_sec.group(1).splitlines():
                cand = ln.strip().lstrip("-*・ ").strip().strip("*")
                if cand and not cand.endswith((":", "：")) and len(cand) >= 10:
                    return cand
    return ""


def _extract_core_insight(rec: dict[str, Any], one_line: str, known: dict[str, Any] | None = None) -> str:
    for key in ("core", "insight", "editorial", "summary"):
        val = str(rec.get(key) or "").strip()
        if val:
            return _clean_markdown_headings(val)
    if known and known.get("core"):
        return str(known["core"]).strip()
    fb = str(rec.get("feedback") or rec.get("ai_review") or "").strip()
    if fb:
        return _clean_markdown_headings(fb)
    next_rule = _normalize_halfwidth_kana(str(rec.get("next_rule") or rec.get("memo") or "").strip())
    return next_rule or one_line


def _normalize_constraints(raw_cons: Any) -> list[str]:
    if isinstance(raw_cons, list):
        items = [str(x).strip().lstrip("-・* ").strip() for x in raw_cons if str(x).strip()]
        if items:
            return items
    elif isinstance(raw_cons, str) and raw_cons.strip():
        items = [ln.strip().lstrip("-・* ").strip() for ln in raw_cons.splitlines() if ln.strip()]
        if items:
            return items
    return []


def _normalize_sample(rec: dict[str, Any]) -> dict[str, str]:
    samp = rec.get("sample")
    if isinstance(samp, dict) and (samp.get("input") or samp.get("output")):
        inp = str(samp.get("input") or "").strip()
        out = str(samp.get("output") or "").strip()
        if inp and inp != "-":
            return {
                "input": inp,
                "output": out or "-",
                "note": _normalize_halfwidth_kana(str(samp.get("note") or samp.get("explanation") or "")),
            }
    samples = rec.get("samples")
    if isinstance(samples, list) and samples and isinstance(samples[0], dict):
        s0 = samples[0]
        inp = str(s0.get("input") or "").strip()
        out = str(s0.get("output") or "").strip()
        if inp and inp != "-":
            return {
                "input": inp,
                "output": out or "-",
                "note": _normalize_halfwidth_kana(str(s0.get("note") or s0.get("explanation") or "")),
            }
    si = str(rec.get("sample_input") or "").strip()
    so = str(rec.get("sample_output") or "").strip()
    if si and si != "-":
        return {
            "input": si,
            "output": so or "-",
            "note": _normalize_halfwidth_kana(str(rec.get("sample_note") or "")),
        }
    return {"input": "", "output": "", "note": ""}


def _build_cards_from_record(
    rec: dict[str, Any],
    custom_map: dict[str, dict[str, Any]],
) -> tuple[bool, str, list[dict[str, Any]]]:
    pid = str(rec.get("problem_id") or rec.get("id") or "").strip()
    pid_lower = pid.lower()
    known = KNOWN_PROBLEM_SPECS.get(pid_lower)
    cp_doc = custom_map.get(pid_lower)

    # Merge custom_problems.json statement/constraints/samples when available
    stmt_raw = _normalize_halfwidth_kana(
        str(
            rec.get("statement")
            or rec.get("prompt")
            or (known.get("statement") if known else "")
            or (cp_doc.get("statement") if cp_doc else "")
            or ""
        ).strip()
    )

    is_giveup = _is_giveup_record(rec)
    eff_diff = _effective_diff(rec, known)
    url = _infer_atcoder_url(pid, str(rec.get("url") or rec.get("problem_url") or ""))

    what_if_items: list[Any] = []
    if rec.get("what_if"):
        if isinstance(rec["what_if"], list):
            what_if_items.extend(rec["what_if"])
        else:
            what_if_items.append(rec["what_if"])
    if isinstance(rec.get("what_ifs"), list):
        what_if_items.extend(rec["what_ifs"])

    one_line = _extract_one_line_rule(rec, known)
    ai_rev = str(rec.get("ai_review") or rec.get("feedback") or "").strip()

    # Skip empty automatic timer records
    if not stmt_raw and not one_line and not ai_rev and not what_if_items:
        return False, "", []

    # Exclude low-diff (< 1200) non-giveup self-AC records (e.g., Diff 568 / felt_diff 650 / Diff 963)
    if not is_giveup and not what_if_items and eff_diff < MIN_REVIEW_DIFF:
        return False, "", []

    # Exclude custom / offline logs that have NEITHER problem statement text NOR a problem URL
    if not stmt_raw and not url and not what_if_items:
        return False, "", []

    title = _normalize_halfwidth_kana(
        str(
            (known.get("title") if known else "")
            or rec.get("title")
            or (cp_doc.get("title") if cp_doc else "")
            or pid
            or "実戦復習カード"
        ).strip()
    )
    ts_key = _extract_timestamp_key(rec)
    tags = _clean_tags(rec, known)
    core = _extract_core_insight(rec, one_line, known)
    if not one_line:
        one_line = core.splitlines()[0][:100] if core else f"{title} の初動と言い換えを再現する"

    hint1 = _normalize_halfwidth_kana(
        str(
            rec.get("hint1")
            or rec.get("hint")
            or (known.get("hint1") if known else "")
            or (cp_doc.get("hint") if cp_doc else "")
            or ""
        ).strip()
    )
    if not hint1:
        hint1 = "制約の上限値から許容計算量を逆算し、状態を潰せる単調性・不変量・寄与分解のいずれが効くか切り分けましょう。"

    cons = _normalize_constraints(
        rec.get("constraints")
        or (known.get("constraints") if known else None)
        or (cp_doc.get("constraints") if cp_doc else None)
    )
    samp = _normalize_sample(rec)
    if not samp["input"] and known and isinstance(known.get("sample"), dict):
        samp = dict(known["sample"])
    elif not samp["input"] and cp_doc:
        samp = _normalize_sample(cp_doc)

    has_statement = bool(stmt_raw)
    if not stmt_raw:
        stmt_raw = "問題本文がログに未同梱の外部問題です。上の問題リンクから問題文を確認し、最初の60秒で立てるべき方針を組み立ててください。"

    explicit_type = str(rec.get("type") or "").strip().lower()
    if explicit_type in {"whatif", "proof", "giveup", "bugline"}:
        card_type = explicit_type
    else:
        card_type = "giveup"

    why_wrong = _normalize_halfwidth_kana(
        str(
            rec.get("whyWrong")
            or rec.get("why_wrong")
            or (known.get("whyWrong") if known else "")
            or ""
        ).strip()
    )

    base_id = pid if pid.startswith(("wi-", "pf-", "gu-", "bg-", "my-")) else f"my-{pid or abs(hash(title)) % 1000000}"
    main_card: dict[str, Any] = {
        "id": base_id,
        "type": card_type,
        "isGiveup": is_giveup,
        "hasStatement": has_statement,
        "sourceId": pid or base_id,
        "sourceTitle": title,
        "title": title,
        "diff": int(rec.get("difficulty") or (known.get("diff") if known else eff_diff) or eff_diff),
        "url": url,
        "tags": tags,
        "statement": stmt_raw,
        "constraints": cons,
        "sample": samp,
        "hint1": hint1,
        "whyWrong": why_wrong,
        "core": core,
        "oneLineRule": one_line,
        "updatedAt": ts_key,
    }
    if card_type == "bugline" and isinstance(rec.get("codeLines"), list):
        main_card["codeLines"] = [str(x) for x in rec["codeLines"]]
        main_card["bugLine"] = int(rec.get("bugLine") or 0)
        main_card["fixLine"] = str(rec.get("fixLine") or "")

    cards: list[dict[str, Any]] = []
    # Include main_card whenever it meets diff/giveup/statement criteria
    if is_giveup or eff_diff >= MIN_REVIEW_DIFF or has_statement:
        if has_statement or url:
            cards.append(main_card)

    # Expand what_if / what_ifs into type: "whatif" cards
    for idx, wi in enumerate(what_if_items, 1):
        if isinstance(wi, str) and wi.strip():
            wi_stmt = _normalize_halfwidth_kana(wi.strip())
            wi_title = f"{title} [What-if #{idx}]"
            wi_hint = "元の解法がどの制約変化で壊れるかを特定し、計算量を1段落とすデータ構造・言い換えを考えましょう。"
            wi_why = ""
            wi_core = f"元問題（{title}）からの発展考察：{wi_stmt}"
            wi_rule = one_line
            wi_cons = cons
            wi_samp = samp
        elif isinstance(wi, dict):
            wi_stmt = _normalize_halfwidth_kana(
                str(wi.get("statement") or wi.get("question") or wi.get("prompt") or "").strip()
            )
            if not wi_stmt:
                continue
            wi_title = _normalize_halfwidth_kana(str(wi.get("title") or f"{title} [What-if #{idx}]").strip())
            wi_hint = _normalize_halfwidth_kana(str(wi.get("hint1") or wi.get("hint") or hint1).strip())
            wi_why = _normalize_halfwidth_kana(str(wi.get("whyWrong") or wi.get("why_wrong") or "").strip())
            wi_core = _clean_markdown_headings(str(wi.get("core") or wi.get("answer") or wi.get("explanation") or core))
            wi_rule = _normalize_halfwidth_kana(
                str(wi.get("one_line_rule") or wi.get("oneLineRule") or wi.get("rule") or one_line).strip()
            )
            wi_cons = _normalize_constraints(wi.get("constraints")) or cons
            wi_samp = _normalize_sample(wi)
            if not wi_samp["input"]:
                wi_samp = samp
        else:
            continue

        cards.append(
            {
                "id": f"my-whatif-{pid or base_id}-{idx}",
                "type": "whatif",
                "isGiveup": is_giveup,
                "hasStatement": True,
                "sourceId": pid or base_id,
                "sourceTitle": title,
                "title": wi_title,
                "diff": int(wi.get("diff", main_card["diff"])) if isinstance(wi, dict) else main_card["diff"],
                "url": url,
                "tags": (wi.get("tags") if isinstance(wi, dict) and isinstance(wi.get("tags"), list) else tags),
                "statement": wi_stmt,
                "constraints": wi_cons,
                "sample": wi_samp,
                "hint1": wi_hint,
                "whyWrong": wi_why,
                "core": wi_core,
                "oneLineRule": wi_rule,
                "updatedAt": ts_key,
            }
        )

    return is_giveup, ts_key, cards


def collect_cpreview_files(repo_root: Path) -> list[Path]:
    search_dirs: list[Path] = [
        repo_root / "data",
        repo_root / "inbox",
        repo_root / "data" / "imported",
    ]
    inbox_cfg = repo_root / "data" / "inbox_config.json"
    if inbox_cfg.exists():
        try:
            cfg_obj = json.loads(inbox_cfg.read_text(encoding="utf-8", errors="replace"))
            ib = str(cfg_obj.get("inbox_dir") or "").strip()
            if ib:
                search_dirs.append(Path(ib))
                search_dirs.append(Path(ib) / "imported")
        except Exception:
            pass

    seen: set[Path] = set()
    files: list[Path] = []
    for d in search_dirs:
        if not d.exists() or not d.is_dir():
            continue
        for p in sorted(d.rglob("*.cpreview")):
            rp = p.resolve()
            if rp not in seen and p.is_file():
                seen.add(rp)
                files.append(p)
    return files


def build_pocket_reviews(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    raw_records: list[dict[str, Any]] = []
    custom_map = _load_custom_problems_map(repo_root)

    # 1. data/weakness_logs.json (if exists)
    wl_json = repo_root / "data" / "weakness_logs.json"
    if wl_json.exists():
        raw_records.extend(_extract_records(_read_json_or_b64(wl_json), "data/weakness_logs.json"))

    # 2. data/dashboard_state.json -> weakness_logs
    ds_json = repo_root / "data" / "dashboard_state.json"
    if ds_json.exists():
        obj = _read_json_or_b64(ds_json)
        if isinstance(obj, dict) and isinstance(obj.get("weakness_logs"), list):
            raw_records.extend(_extract_records(obj["weakness_logs"], "data/dashboard_state.json"))

    # 3. *.cpreview files under data/, inbox/, data/imported/
    cpreview_files = collect_cpreview_files(repo_root)
    for cp in cpreview_files:
        raw_records.extend(_extract_records(_read_json_or_b64(cp), cp.name))

    # Build & sort: 初見× (is_giveup=True) first, then standalone statement cards, then newest timestamp descending
    scored_groups: list[tuple[int, int, str, int, list[dict[str, Any]]]] = []
    for idx, rec in enumerate(raw_records):
        is_gu, ts_key, cards = _build_cards_from_record(rec, custom_map)
        if not cards:
            continue
        has_stmt = 1 if cards[0].get("hasStatement") else 0
        scored_groups.append((1 if is_gu else 0, has_stmt, ts_key, -idx, cards))

    scored_groups.sort(key=lambda x: (x[0], x[1], x[2], x[3]), reverse=True)

    seen_ids: set[str] = set()
    final_cards: list[dict[str, Any]] = []
    for _prio, _hs, _ts, _neg_i, grp in scored_groups:
        for card in grp:
            cid = str(card["id"])
            if cid in seen_ids:
                continue
            seen_ids.add(cid)
            final_cards.append(card)

    payload = {
        "format": "atcoder_pocket_v2_reviews",
        "version": 3,
        "generated_at": datetime.now(JST).isoformat(timespec="seconds"),
        "cpreview_files_scanned": len(cpreview_files),
        "raw_records_scanned": len(raw_records),
        "count": len(final_cards),
        "giveup_count": sum(1 for c in final_cards if c.get("isGiveup")),
        "whatif_count": sum(1 for c in final_cards if c.get("type") == "whatif"),
        "cards": final_cards,
    }

    out_root = repo_root / "pocket_my_reviews.json"
    out_text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    out_root.write_text(out_text, encoding="utf-8")

    docs_dir = repo_root / "docs"
    if docs_dir.is_dir():
        (docs_dir / "pocket_my_reviews.json").write_text(out_text, encoding="utf-8")

    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Build pocket_my_reviews.json for Pocket Tactics v2.")
    parser.add_argument("--repo-root", default=str(REPO_ROOT), help="Repository root directory")
    args = parser.parse_args()

    root = Path(args.repo_root).resolve()
    payload = build_pocket_reviews(root)
    print(
        f"[build_pocket_data] Generated pocket_my_reviews.json "
        f"({payload['count']} cards: giveup={payload['giveup_count']}, whatif={payload['whatif_count']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
