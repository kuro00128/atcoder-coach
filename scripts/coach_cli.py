#!/usr/bin/env python3
"""AtCoder local coach CLI for kurooo.

Fetches and caches public data from AtCoder Problems API using only the
Python standard library, then provides analytics, unsolved recommendations,
and similar-problem search.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import gzip
import html
import json
import math
import statistics
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

# Ensure UTF-8 output on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

DEFAULT_USER = "kurooo"
PROBLEMS_URL = "https://kenkoooo.com/atcoder/resources/problems.json"
MODELS_URL = "https://kenkoooo.com/atcoder/resources/problem-models.json"
CONTESTS_URL = "https://kenkoooo.com/atcoder/resources/contests.json"
MERGED_PROBLEMS_URL = "https://kenkoooo.com/atcoder/resources/merged-problems.json"
SUBMISSIONS_URL = "https://kenkoooo.com/atcoder/atcoder-api/v3/user/submissions"

REQUEST_INTERVAL_SEC = 1.15
META_TTL_SEC = 6 * 3600  # Refresh problems/models metadata if older than 6 hours
JST = timezone(timedelta(hours=9))

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = REPO_ROOT / "data"
DEFAULT_CACHE_DIR = DEFAULT_DATA_DIR / "cache"
LOCAL_CONFIG_PATH = REPO_ROOT / "config.local.json"
WEB_INDEX_PATH = REPO_ROOT / "web" / "index.html"
STANDALONE_DASHBOARD_PATH = REPO_ROOT / "dashboard.html"
DOCS_INDEX_PATH = REPO_ROOT / "docs" / "index.html"
DOCS_DATA_PATH = REPO_ROOT / "docs" / "data.json"
EXTENSION_DIR = REPO_ROOT / "extension"
EMBEDDED_DATA_MARKER = "/*__EMBEDDED_DASHBOARD_DATA__*/null"

DIFF_BUCKETS: list[tuple[str, str, int, int | None]] = [
    ("grey", "灰 (0-399)", 0, 399),
    ("brown", "茶 (400-799)", 400, 799),
    ("green", "緑 (800-1199)", 800, 1199),
    ("cyan", "水 (1200-1599)", 1200, 1599),
    ("blue", "青 (1600-1999)", 1600, 1999),
    ("yellow", "黄 (2000-2399)", 2000, 2399),
    ("orange", "橙 (2400-2799)", 2400, 2799),
    ("red", "赤 (2800+)", 2800, None),
]

INDEX_ORDER = {
    "A": 1,
    "B": 2,
    "C": 3,
    "D": 4,
    "E": 5,
    "F": 6,
    "G": 7,
    "H": 8,
    "EX": 8,
    "I": 9,
    "J": 10,
}

_last_request_ts = 0.0


def rate_limited_get_json(url: str, timeout: int = 30, retries: int = 3) -> Any:
    """Fetch JSON from URL with gzip support and >= 1s rate limiting."""
    global _last_request_ts
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        elapsed = time.monotonic() - _last_request_ts
        if _last_request_ts > 0 and elapsed < REQUEST_INTERVAL_SEC:
            time.sleep(REQUEST_INTERVAL_SEC - elapsed)

        req = Request(
            url,
            headers={
                "Accept-Encoding": "gzip",
                "Accept": "application/json",
                "User-Agent": "atcoder-local-coach-cli/1.0 (+https://atcoder.jp)",
            },
        )
        try:
            _last_request_ts = time.monotonic()
            with urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                encoding = (resp.headers.get("Content-Encoding") or "").lower()
                if "gzip" in encoding or raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_err = exc
            if attempt < retries:
                wait = max(REQUEST_INTERVAL_SEC, 2.0 * attempt)
                print(
                    f"[warn] Request failed ({exc}); retrying in {wait:.1f}s "
                    f"(attempt {attempt}/{retries})...",
                    file=sys.stderr,
                )
                time.sleep(wait)
    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def _load_local_config() -> dict[str, Any]:
    """Load optional gitignored machine-local settings (config.local.json)."""
    if not LOCAL_CONFIG_PATH.exists():
        return {}
    try:
        data = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _load_atcoder_revel_session() -> str | None:
    """Load AtCoder REVEL_SESSION token in memory only (never logged or serialized)."""
    env_val = (os.environ.get("ATCODER_REVEL_SESSION") or "").strip()
    if env_val:
        return env_val
    candidates: list[Path] = []
    env_file = (os.environ.get("ATCODER_SESSION_FILE") or "").strip()
    if env_file:
        candidates.append(Path(env_file))
    cfg = _load_local_config()
    cfg_session = str(cfg.get("atcoder_session_file") or "").strip()
    if cfg_session:
        candidates.append(Path(cfg_session))
    candidates.append(Path.home() / ".atcoder_session")
    candidates.append(REPO_ROOT / ".atcoder_session")

    for path in candidates:
        try:
            if path.exists() and path.is_file():
                val = path.read_text(encoding="utf-8", errors="ignore").strip()
                if val:
                    return val
        except OSError:
            continue
    return None


class _AtCoderSameHostRedirectHandler(HTTPRedirectHandler):
    """Block cross-host redirects when sending AtCoder session cookies."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        p = urlparse(newurl)
        if p.scheme != "https" or p.hostname != "atcoder.jp":
            raise URLError(f"Blocked cross-host redirect from atcoder.jp to {p.hostname}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def rate_limited_get_text(url: str, timeout: int = 30, retries: int = 2) -> str:
    """Fetch HTML/text from URL with gzip support, >= 1s rate limiting, and same-host AtCoder session."""
    global _last_request_ts
    last_err: Exception | None = None
    parsed_url = urlparse(url)
    cookie_header: str | None = None
    opener = None
    if parsed_url.scheme == "https" and parsed_url.hostname == "atcoder.jp":
        token = _load_atcoder_revel_session()
        if token:
            cookie_header = f"REVEL_SESSION={token}"
            opener = build_opener(_AtCoderSameHostRedirectHandler())

    for attempt in range(1, retries + 1):
        elapsed = time.monotonic() - _last_request_ts
        if _last_request_ts > 0 and elapsed < REQUEST_INTERVAL_SEC:
            time.sleep(REQUEST_INTERVAL_SEC - elapsed)

        headers = {
            "Accept-Encoding": "gzip",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
        }
        if cookie_header:
            headers["Cookie"] = cookie_header

        req = Request(url, headers=headers)
        try:
            _last_request_ts = time.monotonic()
            open_fn = opener.open if opener is not None else urlopen
            with open_fn(req, timeout=timeout) as resp:
                raw = resp.read()
                encoding = (resp.headers.get("Content-Encoding") or "").lower()
                if "gzip" in encoding or raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                return raw.decode("utf-8", errors="replace")
        except (HTTPError, URLError, TimeoutError) as exc:
            last_err = exc
            if attempt < retries:
                wait = max(REQUEST_INTERVAL_SEC, 1.5 * attempt)
                print(
                    f"[warn] HTML fetch failed ({exc}); retrying in {wait:.1f}s "
                    f"(attempt {attempt}/{retries})...",
                    file=sys.stderr,
                )
                time.sleep(wait)
    raise RuntimeError(f"Failed to fetch HTML {url}: {last_err}")


def extract_submission_code_from_html(html_text: str) -> str | None:
    """Extract source code from AtCoder submission page `<pre id='submission-code'>`."""
    m = re.search(
        r'<pre\b[^>]*\bid=["\']submission-code["\'][^>]*>(.*?)</pre>',
        html_text,
        re.DOTALL | re.IGNORECASE,
    )
    if not m:
        return None
    inner = m.group(1)
    # Strip any inner span/tag markup if present, then unescape HTML entities
    inner = re.sub(r"<[^>]+>", "", inner)
    return html.unescape(inner).replace("\r\n", "\n").replace("\r", "\n")


SIMILAR_TRIGGER_KEYWORDS = (
    "解説ac",
    "解説みた",
    "解説見",
    "発想が出なかった",
    "思いつかなかった",
    "類題希望",
    "類題",
)


def strip_template_and_extract_comments(code: str) -> dict[str, Any]:
    """Strip leading `#pragma region ... #pragma endregion` template blocks and extract user C++ comments.

    Handles leading template regions (without dropping user regions placed after user code),
    `#if 0 ... #endif` disabled blocks, and C++11 raw string literals `R"delim(...)delim"`.
    """
    normalized = code.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")

    # Strip ONLY leading template `#pragma region ... #pragma endregion` blocks
    depth = 0
    in_leading_template = True
    has_leading_pragma = False
    last_template_endregion_idx = -1

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if in_leading_template:
            if re.match(r"^#\s*pragma\s+region\b", stripped, re.IGNORECASE):
                has_leading_pragma = True
                depth += 1
                continue
            if re.match(r"^#\s*pragma\s+endregion\b", stripped, re.IGNORECASE):
                has_leading_pragma = True
                if depth > 0:
                    depth -= 1
                if depth == 0:
                    last_template_endregion_idx = idx
                continue
            if depth > 0:
                continue
            # Outside any pragma region: blank lines or top-of-file repo URL comments before regions are allowed
            if stripped == "" or (not has_leading_pragma and stripped.startswith("//")):
                continue
            # First real user code/comment line after leading pragma regions ends the template preamble
            in_leading_template = False

    if has_leading_pragma and last_template_endregion_idx >= 0:
        template_strip_mode = "pragma_region"
        raw_user_lines = [(idx + 1, lines[idx]) for idx in range(last_template_endregion_idx + 1, len(lines))]
    else:
        main_idx = -1
        for idx, line in enumerate(lines):
            if re.search(r"\b(?:int|signed)\s+main\s*\(", line):
                main_idx = idx
                break
        if main_idx >= 0:
            template_strip_mode = "main_fallback"
            raw_user_lines = [(idx + 1, lines[idx]) for idx in range(main_idx, len(lines))]
        else:
            template_strip_mode = "full_code"
            raw_user_lines = [(idx + 1, lines[idx]) for idx in range(len(lines))]

    # Filter out `#if 0 ... #endif` disabled blocks while preserving line numbers
    user_lines: list[tuple[int, str]] = []
    if0_depth = 0
    for ln, txt in raw_user_lines:
        st = txt.strip()
        if if0_depth > 0:
            if re.match(r"^#\s*if\b", st):
                if0_depth += 1
            elif re.match(r"^#\s*endif\b", st):
                if0_depth -= 1
            continue
        if re.match(r"^#\s*if\s+0\b", st):
            if0_depth = 1
            continue
        user_lines.append((ln, txt))

    user_start_line = user_lines[0][0] if user_lines else len(lines)
    user_code = "\n".join(txt for _ln, txt in user_lines).strip("\n")

    # State-machine C++ lexer over user_lines (handles //, /*...*/, "...", '...', R"delim(...)delim")
    comments: list[dict[str, Any]] = []
    in_block = False
    in_raw_str = False
    raw_end_seq = ""
    block_buf: list[str] = []
    block_start_line = 0

    for ln, txt in user_lines:
        i = 0
        n = len(txt)
        in_str = False
        in_chr = False
        while i < n:
            if in_raw_str:
                pos = txt.find(raw_end_seq, i)
                if pos == -1:
                    break
                in_raw_str = False
                i = pos + len(raw_end_seq)
                continue

            ch = txt[i]
            nxt = txt[i + 1] if i + 1 < n else ""
            if in_block:
                if ch == "*" and nxt == "/":
                    in_block = False
                    raw_block = "\n".join(block_buf).strip()
                    if raw_block:
                        comments.append(
                            {
                                "line": block_start_line,
                                "end_line": ln,
                                "kind": "block",
                                "text": raw_block,
                            }
                        )
                    block_buf = []
                    i += 2
                else:
                    if not block_buf:
                        block_buf.append("")
                    block_buf[-1] += ch
                    i += 1
            elif in_str:
                if ch == "\\" and i + 1 < n:
                    i += 2
                elif ch == '"':
                    in_str = False
                    i += 1
                else:
                    i += 1
            elif in_chr:
                if ch == "\\" and i + 1 < n:
                    i += 2
                elif ch == "'":
                    in_chr = False
                    i += 1
                else:
                    i += 1
            else:
                # C++11 raw string literal: R"delim( ... )delim"
                if ch == "R" and nxt == '"':
                    m_raw = re.match(r'R"([^\s()\\]{0,16})\(', txt[i:])
                    if m_raw:
                        in_raw_str = True
                        raw_end_seq = f'){m_raw.group(1)}"'
                        i += len(m_raw.group(0))
                        continue
                if ch == '"':
                    in_str = True
                    i += 1
                elif ch == "'":
                    in_chr = True
                    i += 1
                elif ch == "/" and nxt == "/":
                    c_text = txt[i + 2 :].strip()
                    if c_text:
                        comments.append(
                            {
                                "line": ln,
                                "end_line": ln,
                                "kind": "line",
                                "text": c_text,
                            }
                        )
                    break
                elif ch == "/" and nxt == "*":
                    in_block = True
                    block_start_line = ln
                    block_buf = [""]
                    i += 2
                else:
                    i += 1
        if in_block:
            block_buf.append("")

    # Parse bracketed intent tags like [迷い], [解説AC], [詰まり] and detect similar-problem trigger
    all_tags: list[str] = []
    suggest_similar = False
    for c in comments:
        # Clean leading `*` decoration on multiline block comments
        cleaned = "\n".join(re.sub(r"^\s*\*\s?", "", row) for row in c["text"].split("\n")).strip()
        c["text"] = cleaned
        tags = re.findall(r"\[([^\[\]]{1,24})\]", cleaned)
        c["tags"] = tags
        for t in tags:
            if t not in all_tags:
                all_tags.append(t)
        low = cleaned.lower()
        if any(kw in low for kw in SIMILAR_TRIGGER_KEYWORDS):
            suggest_similar = True

    return {
        "template_strip_mode": template_strip_mode,
        "total_lines": len(lines),
        "user_code_start_line": user_start_line,
        "user_code": user_code,
        "comments": comments,
        "detected_tags": all_tags,
        "suggest_similar": suggest_similar,
    }


def analyze_cpp_for_review(
    code: str,
    problem_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run template-aware C++ static review and comment extraction for in-site feedback."""
    parsed = strip_template_and_extract_comments(code)
    user_code = parsed["user_code"]
    comments = parsed["comments"]
    detected_tags = parsed["detected_tags"]

    findings: list[str] = []
    lib_tips: list[str] = []
    cause_tags: list[str] = []

    def add_cause(tag: str) -> None:
        if tag not in cause_tags:
            cause_tags.append(tag)

    # 1) Template-specific checks (template/main.cpp)
    if (
        re.search(r"^\s*using\s+mint\s*=\s*modint1000000007\s*;", code, re.MULTILINE)
        and re.search(r"\b(?:mint|nCr|nPr|nHr|comb_init)\b", user_code)
    ):
        findings.append("`mint` が `modint1000000007` になっています。問題指定の法（998244353 / 10^9+7 / 任意mod）と一致しているか確認してください。")
        add_cause("実装バグ")

    if re.search(r"\brle\s*\(", user_code) and not re.search(r"\.empty\s*\(", user_code):
        findings.append("`rle(...)` が `.empty()` チェックなしで使われています。空文字列・空配列を渡すと `s.back()` で未定義動作(RE)になります。")
        add_cause("コーナーケース")

    if re.search(r"\b(?:nCr|nPr|nHr)\s*\(", user_code):
        if not re.search(r"\bcomb_init\s*\(", user_code):
            findings.append("`nCr`/`nPr`/`nHr` を呼んでいますが `comb_init(n)` の呼び出しが見当たりません（REの原因）。")
            add_cause("実装バグ")
        elif re.search(r"\bnHr\s*\(", user_code):
            findings.append("`nHr(n, r)` 使用時は `comb_init(n + r)` 以上を確保しているか確認してください。")

    if re.search(r"\bintersect\s*\(", user_code):
        findings.append("テンプレートの `intersect(A, B, C, D)` は厳密交差のみ `true` です（端点接触・同一直線上の重なりを含まない点に注意）。")
        add_cause("コーナーケース")

    if re.search(r"\bRollingHash\b", user_code):
        findings.append("`RollingHash` に負の数を含む `vector<ll>` を渡す場合は、正の値へオフセットしてから渡してください。")

    if re.search(r"\bUnionFind\s*<", user_code) and re.search(r"\.merge\s*\(", user_code):
        findings.append("重み付き `UnionFind` の `merge(x, y, w)` は `weight(y) - weight(x) = w` です。矛盾判定が必要な場合は `issame(x, y)` 時に `diff(x, y) == w` を明示チェックしてください。")

    # 2) General C++ competitive programming pitfalls
    if re.search(r"\bendl\b", user_code):
        findings.append("`endl` が使われています。出力行が多い問題ではフラッシュでTLEの原因になるため `'\\n'` の使用を推奨します。")
        add_cause("時間配分")

    if re.search(r"(?<![A-Za-z0-9_])1\s*<<\s*[A-Za-z_]", user_code):
        findings.append("`1 << x`（32bit intシフト）を検出しました。`x >= 31` でオーバーフローするため `1LL << x` にしてください。")
        add_cause("実装バグ")

    if re.search(r"\.size\s*\(\s*\)\s*-\s*1", user_code) and not re.search(r"\((?:int|ll|long long)\)\s*[A-Za-z0-9_.]+\.size\s*\(\s*\)\s*-\s*1", user_code):
        findings.append("`.size() - 1` の符号なし整数アンダーフローに注意（空配列時に `size_t` が巨大な正数になります。`(ll)v.size() - 1` 等でキャスト推奨）。")
        add_cause("コーナーケース")

    if re.search(r"\b(?:std::)?pow\s*\(", user_code):
        findings.append("浮動小数点 `pow()` を検出しました。整数累乗では精度誤差の原因になります。")
        lib_tips.append("浮動小数点 `pow()` の代わりに既存テンプレートの `ipow(x, n)`（または `powmod(x, n, m)`）を使うと誤差ゼロで安全です。")
        add_cause("実装バグ")

    if re.search(r"\b(?:double|lb|long double)\b", user_code) and not re.search(r"\bsetprecision\b", user_code):
        findings.append("浮動小数点型を使用していますが `setprecision` が見当たりません。出力桁数不足によるWAに注意してください。")
        add_cause("コーナーケース")

    if re.search(r"\bll\s+dx\b|\bint\s+dx\b|\bll\s+dy\b|\bint\s+dy\b", user_code):
        findings.append("ローカル変数 `dx`/`dy` がグローバル配列 `dx[4], dy[4]` をシャドーイングしています（`-Wshadow` 警告対象）。")
        add_cause("実装バグ")

    if re.search(r"\baccumulate\s*\([^;\n]*,\s*0\s*\)", user_code):
        findings.append("`accumulate(..., 0)` を検出しました。初期値が 32bit `int` になるため合計が 2e9 を超えるとオーバーフローします（`0LL` にしてください）。")
        add_cause("実装バグ")

    if re.search(r"\b(?:std::)?(?:lower_bound|upper_bound)\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\.begin\s*\(\s*\)", user_code):
        set_vars = set(re.findall(r"\b(?:multi)?(?:set|map)\s*<[^>]+>\s+([A-Za-z_][A-Za-z0-9_]*)", user_code))
        for var in re.findall(r"\b(?:std::)?(?:lower_bound|upper_bound)\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\.begin\s*\(\s*\)", user_code):
            if var in set_vars:
                findings.append(f"`lower_bound({var}.begin(), ...)` は `set`/`map` に対して O(N) になりTLEします。メンバ関数 `{var}.lower_bound(x)`（O(log N)）を使ってください。")
                add_cause("時間配分")
                break

    if re.search(r"\bunordered_(?:map|set)\b", user_code):
        findings.append("`unordered_map` / `unordered_set` を検出しました。AtCoder ではハッシュ衝突テストケースで O(N) TLE になるリスクがあるため、`map` / 座標圧縮 / カスタムハッシュを検討してください。")
        add_cause("時間配分")

    # 3) Existing template / ACL reuse suggestions (avoid reinventing the wheel)
    if (
        re.search(r"while\s*\([^)]*(?:abs\s*\(|-\s*[a-zA-Z_]+\s*>\s*1|<\s*r|l\s*<\s*r)", user_code)
        and not re.search(r"\bbsearch\s*\(", user_code)
    ):
        lib_tips.append("自前の二分探索ループを検出しました。既存テンプレートのめぐる式 `bsearch(ok, ng, [&](ll mid){ ... })` を使うと境界バグとオーバーフローを防げます。")

    if re.search(r"\bvector\s*<\s*int\s*>\s*par\b", user_code) and not re.search(r"\bdsu\b|\bUnionFind\b", user_code):
        lib_tips.append("自前のUnion-Find実装を検出しました。単純連結性なら ACL `dsu`、重み付きなら既存テンプレートの `UnionFind<T>` を活用できます。")

    if re.search(r"\bwhile\s*\([^)]*>\s*0\s*\)[^}]*>>=\s*1", user_code, re.DOTALL) and not re.search(r"\b(?:ipow|powmod)\s*\(", user_code):
        lib_tips.append("自前の繰り返し二乗法を検出しました。既存テンプレートの `ipow(x, n)` / `powmod(x, n, m)` または `mint::pow(n)` を使えます。")

    if not lib_tips:
        used_libs = []
        for name, pat in [
            ("ACL `dsu`", r"\bdsu\b"),
            ("ACL `segtree`/`lazy_segtree`", r"\b(?:lazy_)?segtree\b"),
            ("ACL `fenwick_tree`", r"\bfenwick_tree\b"),
            ("`mint` / 組み合わせ", r"\bmint\b|\bnCr\b"),
            ("`bsearch`", r"\bbsearch\s*\("),
            ("`RollingHash`", r"\bRollingHash\b"),
            ("`rle`", r"\brle\s*\("),
            ("重み付き`UnionFind`", r"\bUnionFind\s*<"),
        ]:
            if re.search(pat, user_code):
                used_libs.append(name)
        if used_libs:
            lib_tips.append(f"既存テンプレート/ACL（{', '.join(used_libs)}）を適切に活用できています。車輪の再発明は見つかりませんでした。")
        else:
            lib_tips.append("テンプレートの `bsearch` / `rle` / `comb_init` / ACL（`dsu`, `fenwick_tree`, `segtree`）でさらに簡潔に書ける部分がないか確認してみてください。")

    # Map detected user comment tags to standard cause tags
    for t in detected_tags:
        if any(k in t for k in ("迷い", "解説", "考察", "発想")):
            add_cause("考察漏れ")
        elif any(k in t for k in ("バグ", "修正", "WA", "RE")):
            add_cause("実装バグ")
        elif any(k in t for k in ("境界", "コーナー", "端")):
            add_cause("コーナーケース")
        elif any(k in t for k in ("時間", "TLE", "詰まり")):
            add_cause("時間配分")
    if parsed["suggest_similar"]:
        add_cause("考察漏れ")
    if not cause_tags:
        cause_tags.append("考察漏れ")

    # Build direct reply to user comments
    comment_reply = ""
    if comments:
        reply_parts = [f"提出コード内から {len(comments)} 件のユーザーコメントを検出しました。"]
        if parsed["suggest_similar"]:
            reply_parts.append("「解説AC / 発想不足 / 類題希望」の記録があるため、下の類題候補から2〜3問を定着演習として解くのがおすすめです。")
        if findings:
            reply_parts.append("コメント箇所の振り返りとあわせて、自動検出された実装・コーナーケース注意点も点検してください。")
        else:
            reply_parts.append("静的チェック上はテンプレート特有の重大な罠は見つかりませんでした。考察の分岐点（なぜ最初の方針で詰まったか）を1行教訓に言語化しておくと本番で再現できます。")
        comment_reply = " ".join(reply_parts)

    why_text = (
        "\n".join(f"・{f}" for f in findings)
        if findings
        else "静的チェック上、明らかなテンプレート罠・オーバーフロー・出力遅延パターンは検出されませんでした。WA/TLEが出た場合は境界値（N=1・同値・0/負数）と計算量の定数倍・アルゴリズム正当性を確認してください。"
    )
    lib_text = " ".join(lib_tips)

    if parsed["suggest_similar"]:
        lesson = "解説ACで得た着眼点を「どの制約・キーワードからその発想に飛ぶか」の1文に言語化し、同帯の類題2問で再現する。"
    elif findings:
        lesson = findings[0]
    else:
        lesson = "提出前に N=1・同値・境界値・オーバーフローの4点チェックを15秒で実施してから投げる。"

    return {
        **parsed,
        "problem_meta": problem_meta,
        "user_comments_formatted": [
            f"L{c['line']}: {c['text']}" for c in comments
        ],
        "draft_feedback": {
            "cause_tags": cause_tags,
            "comment_reply": comment_reply,
            "why_wa_tle": why_text,
            "library_suggestion": lib_text,
            "one_line_lesson": lesson,
        },
    }


def _get_local_code_roots() -> list[Path]:
    roots: list[Path] = []
    env_dirs = (os.environ.get("ATCODER_LOCAL_DIRS") or "").strip()
    if env_dirs:
        for seg in env_dirs.split(os.pathsep):
            if seg.strip():
                roots.append(Path(seg.strip()))
    vsc_cfg_path = REPO_ROOT / "data" / "vscode_config.json"
    if vsc_cfg_path.exists():
        try:
            vsc_cfg = json.loads(vsc_cfg_path.read_text(encoding="utf-8-sig"))
            ws_dir = str(vsc_cfg.get("workspace_dir") or "").strip()
            if ws_dir:
                roots.append(Path(ws_dir))
        except Exception:
            pass
    cfg = _load_local_config()
    for d in cfg.get("local_code_dirs") or []:
        if str(d).strip():
            roots.append(Path(str(d).strip()))
    if os.name == "nt":
        for wsl_base in (Path(r"\\wsl.localhost\Ubuntu\home"), Path(r"\\wsl$\Ubuntu\home")):
            try:
                if wsl_base.exists():
                    for home_dir in wsl_base.iterdir():
                        cand_atcoder = home_dir / "atcoder"
                        if cand_atcoder.exists() and cand_atcoder not in roots:
                            roots.append(cand_atcoder)
                    break
            except OSError:
                continue
    roots.append(REPO_ROOT / "submissions")
    return roots


def find_local_submission_code(problem_id: str) -> dict[str, Any]:
    """Safely search configured local code directories for a matching .cpp file (path-traversal safe)."""
    pid = problem_id.strip().lower()
    m = re.match(r"^([a-z0-9_-]{2,40})_([a-z0-9]{1,8})$", pid)
    if not m or ".." in pid or "/" in pid or "\\" in pid:
        return {"found": False, "path": None, "code": ""}

    contest, task = m.group(1), m.group(2)
    roots = _get_local_code_roots()

    for root in roots:
        try:
            root_resolved = root.resolve()
        except OSError:
            continue
        rel_candidates = [
            Path("contest") / contest / task / "main.cpp",
            Path("practice") / contest / task / "main.cpp",
            Path(contest) / task / "main.cpp",
            Path(contest) / f"{task}.cpp",
            Path(contest) / f"{pid}.cpp",
            Path("scratch") / pid / "main.cpp",
            Path("scratch") / f"{pid}.cpp",
            Path(f"{pid}.cpp"),
        ]
        for rel in rel_candidates:
            cand = root / rel
            try:
                cand_resolved = cand.resolve()
                if not cand_resolved.is_relative_to(root_resolved):
                    continue
                if cand_resolved.exists() and cand_resolved.is_file():
                    return {
                        "found": True,
                        "path": str(cand_resolved),
                        "code": cand_resolved.read_text(encoding="utf-8", errors="replace"),
                    }
            except OSError:
                continue

    return {"found": False, "path": None, "code": ""}


def cmd_fetch_code(args: argparse.Namespace) -> int:
    source_label = ""
    code: str | None = None

    if args.file:
        fpath = Path(args.file)
        if not fpath.exists():
            print(f"[error] Local file not found: {fpath}", file=sys.stderr)
            return 1
        code = fpath.read_text(encoding="utf-8", errors="replace")
        source_label = str(fpath)
    else:
        url = args.url
        if not url:
            if args.contest and args.id:
                url = submission_url(args.contest.strip(), int(args.id))
            else:
                print(
                    "[error] Specify `--url <submission_url>`, `--contest <cid> --id <sid>`, or `--file <path>`.",
                    file=sys.stderr,
                )
                return 1
        source_label = url
        try:
            html_text = rate_limited_get_text(url)
            code = extract_submission_code_from_html(html_text)
        except Exception as exc:
            err_payload = {
                "ok": False,
                "source": url,
                "fallback_browser": True,
                "error": str(exc),
            }
            if args.format == "json":
                print(json.dumps(err_payload, ensure_ascii=False, indent=2))
            else:
                print(
                    f"[error] 提出コードの直接取得に失敗しました ({exc})。\n"
                    f"フォールバック: ブラウザサブエージェント（@browser）で {url} を開いてコードを読み取ってください。",
                    file=sys.stderr,
                )
            return 1

        if code is None:
            is_login_redirect = bool(
                re.search(r"<title>\s*Sign In\s*-\s*AtCoder\s*</title>", html_text, re.IGNORECASE)
            )
            reason = (
                "AtCoderの個別提出ページはログイン必須のため未認証HTTPでは取得できませんでした（Sign In - AtCoder へリダイレクト）。"
                if is_login_redirect
                else "<pre id='submission-code'> がHTML内に見つかりませんでした（認証・アクセス制限・HTML構造変更の可能性）。"
            )
            err_payload = {
                "ok": False,
                "source": url,
                "login_required": is_login_redirect,
                "fallback_browser": True,
                "error": reason,
            }
            if args.format == "json":
                print(json.dumps(err_payload, ensure_ascii=False, indent=2))
            else:
                print(
                    f"[error] {err_payload['error']}\n"
                    f"フォールバック: ローカルの `.cpp` ファイルを `--file` で渡すか、ログイン済みのブラウザサブエージェント（@browser）で {url} を開いてコードを読み取ってください。",
                    file=sys.stderr,
                )
            return 1

    parsed = strip_template_and_extract_comments(code)
    payload = {
        "ok": True,
        "source": source_label,
        "full_code_length": len(code),
        **parsed,
    }

    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"## 提出コード・ユーザーコメント抽出結果")
    print(f"- **取得元**: {source_label}")
    print(
        f"- **テンプレート除外方式**: `{parsed['template_strip_mode']}` "
        f"（全 {parsed['total_lines']} 行中、ユーザー領域 {parsed['user_code_start_line']} 行目以降）"
    )
    print(f"- **抽出コメント数**: `{len(parsed['comments'])}` 件")
    if parsed["detected_tags"]:
        print(f"- **検出タグ**: {', '.join(f'`[{t}]`' for t in parsed['detected_tags'])}")
    if parsed["suggest_similar"]:
        print("- **類題提案トリガー**: `ON`（解説AC / 発想不足 / 類題希望キーワードを検出）")
    print("")

    print("### テンプレート外のユーザーコメント一覧")
    if not parsed["comments"]:
        print("- （ユーザーコメントは記載されていませんでした）")
    else:
        for c in parsed["comments"]:
            loc = f"L{c['line']}" if c["line"] == c["end_line"] else f"L{c['line']}-L{c['end_line']}"
            print(f"- **{loc}** (`{c['kind']}`): {c['text']}")

    if args.show_code:
        print("\n### ユーザー実装コード（テンプレート除外後）")
        print("```cpp")
        print(parsed["user_code"])
        print("```")
    return 0


def clip_difficulty(raw_diff: float | int | None) -> int | None:
    """Convert AtCoder Problems raw model difficulty to displayed difficulty."""
    if raw_diff is None:
        return None
    if raw_diff >= 400:
        return int(round(raw_diff))
    return int(round(400.0 / math.exp((400.0 - float(raw_diff)) / 400.0)))


def diff_color_label(diff: int | None) -> str:
    if diff is None:
        return "未設定"
    for _key, label, lo, hi in DIFF_BUCKETS:
        if hi is None and diff >= lo:
            return label.split()[0]
        if hi is not None and lo <= diff <= hi:
            return label.split()[0]
    return "灰"


def diff_bucket_key(diff: int | None) -> str:
    if diff is None:
        return "unrated"
    for key, _label, lo, hi in DIFF_BUCKETS:
        if hi is None and diff >= lo:
            return key
        if hi is not None and lo <= diff <= hi:
            return key
    return "grey"


def problem_url(contest_id: str, problem_id: str) -> str:
    return f"https://atcoder.jp/contests/{contest_id}/tasks/{problem_id}"


def submission_url(contest_id: str, submission_id: int) -> str:
    return f"https://atcoder.jp/contests/{contest_id}/submissions/{submission_id}"


def parse_contest_series(contest_id: str) -> tuple[str, int]:
    """Extract contest prefix and numeric index if present (e.g. abc487 -> ('abc', 487))."""
    cid = contest_id.strip().lower()
    special_exact = {
        "dp": ("dp", 0),
        "tdpc": ("tdpc", 0),
        "typical90": ("typical90", 0),
        "tessoku-book": ("tessoku-book", 0),
        "math-and-algorithm": ("math-and-algorithm", 0),
        "practice2": ("practice2", 0),
    }
    if cid in special_exact:
        return special_exact[cid]
    if cid.startswith("joi"):
        m_joi = re.search(r"(\d{4})", cid)
        return "joi", int(m_joi.group(1)) if m_joi else 0
    m = re.match(r"^([a-zA-Z]+)(\d+)$", cid)
    if m:
        return m.group(1).lower(), int(m.group(2))
    m2 = re.match(r"^([a-zA-Z-]+?)(\d+)?$", cid)
    if m2:
        prefix = m2.group(1).lower().rstrip("-")
        num = int(m2.group(2)) if m2.group(2) else 0
        return prefix, num
    return cid, 0


def normalize_problem_index(problem: dict[str, Any]) -> str:
    idx = str(problem.get("problem_index") or "").strip().upper()
    if idx:
        return idx
    pid = str(problem.get("id") or "")
    if "_" in pid:
        return pid.rsplit("_", 1)[-1].upper()
    return ""


def index_rank(idx: str) -> int | None:
    u = idx.upper()
    if u in INDEX_ORDER:
        return INDEX_ORDER[u]
    if u.isdigit():
        return int(u)
    return None


def contest_band(contest_id: str, prob_index: str) -> str:
    series, _ = parse_contest_series(contest_id)
    u = prob_index.upper()
    if series == "abc":
        if u in {"A", "B"}:
            return "ABC-A/B"
        if u in {"C", "D"}:
            return "ABC-C/D"
        if u in {"E", "F"}:
            return "ABC-E/F"
        return "ABC-G+"
    if series == "arc":
        if u in {"A", "B"}:
            return "ARC-A/B"
        if u in {"C", "D"}:
            return "ARC-C/D"
        return "ARC-E+"
    if series == "agc":
        if u in {"A", "B"}:
            return "AGC-A/B"
        return "AGC-C+"
    special_band = {
        "dp": "EDPC",
        "tdpc": "TDPC",
        "typical90": "典型90",
        "tessoku-book": "鉄則",
        "practice2": "ACL",
        "math-and-algorithm": "数学本",
    }
    if series in special_band:
        return f"{special_band[series]}-{u or '?'}"
    return f"{series.upper()}-{u or '?'}"


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def is_cache_fresh(path: Path, ttl_sec: int) -> bool:
    if not path.exists():
        return False
    age = time.time() - path.stat().st_mtime
    return age < ttl_sec


def fetch_or_load_metadata(
    cache_dir: Path, force_refresh: bool = False, offline: bool = False
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    problems_path = cache_dir / "problems.json"
    models_path = cache_dir / "problem-models.json"

    if offline:
        if not problems_path.exists() or not models_path.exists():
            raise FileNotFoundError(
                "Offline mode requested, but metadata cache is missing. Run `sync` first."
            )
        return load_json(problems_path), load_json(models_path)

    if force_refresh or not is_cache_fresh(problems_path, META_TTL_SEC):
        print("[sync] Fetching problems.json ...", file=sys.stderr)
        problems = rate_limited_get_json(PROBLEMS_URL)
        save_json(problems_path, problems)
    else:
        problems = load_json(problems_path)

    if force_refresh or not is_cache_fresh(models_path, META_TTL_SEC):
        print("[sync] Fetching problem-models.json ...", file=sys.stderr)
        models = rate_limited_get_json(MODELS_URL)
        save_json(models_path, models)
    else:
        models = load_json(models_path)

    return problems, models


def sync_submissions(
    user: str, cache_dir: Path, full: bool = False, offline: bool = False
) -> tuple[list[dict[str, Any]], int]:
    """Incrementally fetch all user submissions (500/page) and store in cache."""
    sub_path = cache_dir / f"submissions_{user}.json"
    existing: list[dict[str, Any]] = []
    if not full and sub_path.exists():
        existing = load_json(sub_path)

    if offline:
        if not sub_path.exists():
            raise FileNotFoundError(
                f"Offline mode requested, but {sub_path} is missing. Run `sync` first."
            )
        return existing, 0

    by_id: dict[int, dict[str, Any]] = {int(s["id"]): s for s in existing}
    before_count = len(by_id)

    if by_id and not full:
        from_second = max(int(s["epoch_second"]) for s in by_id.values())
    else:
        from_second = 0

    page = 0
    while True:
        page += 1
        query = urlencode({"user": user, "from_second": from_second})
        url = f"{SUBMISSIONS_URL}?{query}"
        print(
            f"[sync] Fetching submissions page {page} (from_second={from_second}) ...",
            file=sys.stderr,
        )
        batch = rate_limited_get_json(url)
        if not isinstance(batch, list):
            raise RuntimeError(f"Unexpected submissions response type: {type(batch)}")

        if not batch:
            break

        for s in batch:
            by_id[int(s["id"])] = s

        if len(batch) < 500:
            break

        max_epoch = max(int(s["epoch_second"]) for s in batch)
        if max_epoch <= from_second:
            from_second = max_epoch + 1
        else:
            from_second = max_epoch

    merged = sorted(by_id.values(), key=lambda x: (int(x["epoch_second"]), int(x["id"])))
    added = len(merged) - before_count
    save_json(sub_path, merged)
    return merged, added


def build_problem_catalog(
    problems: list[dict[str, Any]], models: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    catalog: dict[str, dict[str, Any]] = {}
    for p in problems:
        pid = str(p["id"])
        cid = str(p["contest_id"])
        idx = normalize_problem_index(p)
        title = str(p.get("title") or p.get("name") or pid)
        # Canonicalize ABC/ARC/AGC problems whose contest_id was overwritten by ADT (AtCoder Daily Training)
        m_pid = re.match(r"^((?:abc|arc|agc)\d+)_([a-z0-9]+)$", pid, re.IGNORECASE)
        if m_pid and cid.lower().startswith("adt_"):
            cid = m_pid.group(1).lower()
            idx = m_pid.group(2).upper()
            name = str(p.get("name") or "").strip()
            if name:
                title = f"{idx}. {name}"
        model = models.get(pid) or {}
        raw_diff = model.get("difficulty")
        diff = clip_difficulty(raw_diff)
        series, contest_num = parse_contest_series(cid)
        catalog[pid] = {
            "id": pid,
            "contest_id": cid,
            "series": series,
            "contest_num": contest_num,
            "problem_index": idx,
            "band": contest_band(cid, idx),
            "title": title,
            "difficulty": diff,
            "raw_difficulty": raw_diff,
            "discrimination": float(model["discrimination"]) if isinstance(model.get("discrimination"), (int, float)) else None,
            "is_experimental": bool(model.get("is_experimental", False)),
            "color": diff_color_label(diff),
            "bucket": diff_bucket_key(diff),
            "url": problem_url(cid, pid),
        }
    return catalog


def fetch_or_load_merged_problems(
    cache_dir: Path, force_refresh: bool = False, offline: bool = False
) -> dict[str, dict[str, Any]]:
    """Fetch or load AtCoder Problems merged-problems.json keyed by problem_id (provides solver_count & point)."""
    merged_path = cache_dir / "merged-problems.json"
    items: list[dict[str, Any]] = []
    need_fetch = force_refresh or not merged_path.exists()
    if not need_fetch and not offline:
        age_sec = time.time() - merged_path.stat().st_mtime
        if age_sec > META_TTL_SEC:
            need_fetch = True
    if need_fetch and not offline:
        try:
            print("[sync] Fetching merged-problems.json (solver counts) ...", file=sys.stderr)
            fetched = rate_limited_get_json(MERGED_PROBLEMS_URL)
            if isinstance(fetched, list) and fetched:
                save_json(merged_path, fetched)
                items = fetched
        except Exception as exc:
            print(f"[warn] Failed to fetch merged-problems.json: {exc}", file=sys.stderr)
    if not items and merged_path.exists():
        try:
            loaded = load_json(merged_path)
            if isinstance(loaded, list):
                items = loaded
        except Exception:
            items = []
    return {str(p.get("id") or ""): p for p in items if p.get("id")}


def load_ml_diff_priors(data_dir: Path | None) -> dict[str, dict[str, Any]]:
    if data_dir is None:
        return {}
    p = data_dir / "ml_diff_prior.json"
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def bayesian_update_diff(
    prior_mean: float,
    prior_std: float,
    user_diff: float,
    user_std: float = 220.0,
) -> dict[str, Any]:
    """Conjugate Normal-Normal Bayesian update combining model prior with user felt Diff."""
    p_var = max(100.0, float(prior_std) ** 2)
    u_var = max(100.0, float(user_std) ** 2)
    w = p_var / (p_var + u_var)
    post_mean = (1.0 - w) * float(prior_mean) + w * float(user_diff)
    post_std = math.sqrt((p_var * u_var) / (p_var + u_var))
    return {
        "prior": int(round(float(prior_mean))),
        "prior_std": round(float(prior_std), 1),
        "user": int(round(float(user_diff))),
        "weight": round(w, 3),
        "posterior": max(0, min(3800, int(round(post_mean)))),
        "posterior_std": round(post_std, 1),
    }


def load_diff_feedback(data_dir: Path | None) -> dict[str, dict[str, Any]]:
    if not data_dir:
        return {}
    fp = data_dir / "diff_feedback.json"
    if not fp.exists():
        return {}
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_diff_feedback(data_dir: Path, feedback: dict[str, dict[str, Any]]) -> None:
    save_json(data_dir / "diff_feedback.json", feedback)


DIFF_FORECAST_LOG_FILENAME = "diff_forecast_log.json"


def load_diff_forecast_log(data_dir: Path | None) -> dict[str, Any]:
    if data_dir is None:
        return {"version": 1, "entries": {}, "summary": {}}
    fp = data_dir / DIFF_FORECAST_LOG_FILENAME
    if not fp.exists():
        return {"version": 1, "entries": {}, "summary": {}}
    raw = load_json(fp)
    if not isinstance(raw, dict):
        return {"version": 1, "entries": {}, "summary": {}}
    entries = raw.get("entries")
    if not isinstance(entries, dict):
        entries = {}
    return {
        "version": int(raw.get("version") or 1),
        "updated_at": raw.get("updated_at"),
        "entries": entries,
        "summary": raw.get("summary") if isinstance(raw.get("summary"), dict) else {},
    }


def summarize_diff_forecast_log(entries: dict[str, dict[str, Any]]) -> dict[str, Any]:
    pending: list[dict[str, Any]] = []
    resolved: list[dict[str, Any]] = []
    by_series_errs: dict[str, list[int]] = defaultdict(list)
    for pid, rec in entries.items():
        if not isinstance(rec, dict):
            continue
        if rec.get("official_diff") is None:
            pending.append(rec)
        else:
            err = rec.get("error")
            if isinstance(err, (int, float)):
                resolved.append(rec)
                ser = str(rec.get("series") or "other")
                by_series_errs[ser].append(int(round(err)))
    abs_errs = [abs(int(round(r["error"]))) for r in resolved]
    signed_errs = [int(round(r["error"])) for r in resolved]
    mae = round(sum(abs_errs) / len(abs_errs), 1) if abs_errs else None
    bias = round(sum(signed_errs) / len(signed_errs), 1) if signed_errs else None
    rmse = round(math.sqrt(sum(e * e for e in signed_errs) / len(signed_errs)), 1) if signed_errs else None
    by_series: dict[str, dict[str, Any]] = {}
    for ser, errs in sorted(by_series_errs.items()):
        by_series[ser] = {
            "count": len(errs),
            "mae": round(sum(abs(e) for e in errs) / len(errs), 1),
            "bias": round(sum(errs) / len(errs), 1),
        }
    pending.sort(key=lambda x: str(x.get("updated_at") or x.get("predicted_at") or ""), reverse=True)
    resolved.sort(key=lambda x: str(x.get("resolved_at") or ""), reverse=True)
    return {
        "pending_count": len(pending),
        "resolved_count": len(resolved),
        "mae": mae,
        "bias": bias,
        "rmse": rmse,
        "by_series": by_series,
        "recent_pending": [
            {
                "problem_id": r.get("problem_id"),
                "contest_id": r.get("contest_id"),
                "series": r.get("series"),
                "problem_index": r.get("problem_index"),
                "predicted_diff": r.get("predicted_diff"),
                "predicted_method": r.get("predicted_method"),
            }
            for r in pending[:15]
        ],
        "recent_resolved": [
            {
                "problem_id": r.get("problem_id"),
                "contest_id": r.get("contest_id"),
                "series": r.get("series"),
                "predicted_diff": r.get("predicted_diff"),
                "official_diff": r.get("official_diff"),
                "error": r.get("error"),
                "resolved_at": r.get("resolved_at"),
            }
            for r in resolved[:15]
        ],
    }


def save_diff_forecast_log(data_dir: Path, entries: dict[str, dict[str, Any]]) -> dict[str, Any]:
    summary = summarize_diff_forecast_log(entries)
    payload = {
        "version": 1,
        "updated_at": datetime.now(JST).isoformat(timespec="seconds"),
        "entries": entries,
        "summary": summary,
    }
    save_json(data_dir / DIFF_FORECAST_LOG_FILENAME, payload)
    return summary


def load_ai_diff_cache(data_dir: Path | None) -> dict[str, dict[str, Any]]:
    if not data_dir:
        return {}
    fp = data_dir / "ai_diff_cache.json"
    if not fp.exists():
        return {}
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_ai_diff_cache(data_dir: Path, cache: dict[str, dict[str, Any]]) -> None:
    save_json(data_dir / "ai_diff_cache.json", cache)


def compute_feedback_calibration(feedback: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Hierarchical Empirical-Bayes calibration from user felt-diff feedback (active from n >= 1).
    Series bias delta_s ~ N(0, 200^2) with observation noise sigma_obs = 250 -> shrinkage w_n = n / (n + 1.5625).
    When >= 10 samples exist, also validates via deterministic 80/20 holdout MAE."""
    rows: list[tuple[str, str, int, int]] = []
    for pid, rec in sorted(feedback.items()):
        if not isinstance(rec, dict):
            continue
        felt = rec.get("felt_diff")
        base = rec.get("base_diff")
        series = str(rec.get("series") or "other")
        if isinstance(felt, (int, float)) and isinstance(base, (int, float)):
            rows.append((pid, series, int(round(felt)), int(round(base))))

    summary: dict[str, Any] = {
        "count": len(feedback),
        "usable_pairs": len(rows),
        "series_bias": {},
        "series_weights": {},
        "hierarchical_bayes_active": False,
        "holdout_active": False,
        "holdout_mae_before": None,
        "holdout_mae_after": None,
    }
    if not rows:
        return summary

    def _fit_hb(sample_rows: list[tuple[str, str, int, int]]) -> tuple[dict[str, int], dict[str, float]]:
        by_ser: dict[str, list[float]] = defaultdict(list)
        for _, ser, felt, base in sample_rows:
            # Clamp single-problem residual to [-600, +600] for outlier safety
            r_val = max(-600.0, min(600.0, float(felt - base)))
            by_ser[ser].append(r_val)
        bias_map: dict[str, int] = {}
        weight_map: dict[str, float] = {}
        kappa = (250.0 / 200.0) ** 2  # 1.5625
        for ser, errs in by_ser.items():
            n_s = len(errs)
            w_s = n_s / (n_s + kappa)
            mean_r = sum(errs) / n_s
            b_val = max(-350, min(350, int(round(w_s * mean_r))))
            if b_val != 0:
                bias_map[ser] = b_val
                weight_map[ser] = round(w_s, 3)
        return bias_map, weight_map

    full_bias, full_weights = _fit_hb(rows)
    if len(rows) < 10:
        summary["series_bias"] = full_bias
        summary["series_weights"] = full_weights
        summary["hierarchical_bayes_active"] = bool(full_bias)
        return summary

    # Deterministic 80/20 split by stable hash of problem_id
    train_rows = []
    test_rows = []
    for row in rows:
        h = sum(ord(ch) * (idx + 1) for idx, ch in enumerate(row[0])) % 5
        if h == 0:
            test_rows.append(row)
        else:
            train_rows.append(row)
    if not test_rows or not train_rows:
        summary["series_bias"] = full_bias
        summary["series_weights"] = full_weights
        summary["hierarchical_bayes_active"] = bool(full_bias)
        return summary

    cand_bias, _ = _fit_hb(train_rows)
    mae_before = sum(abs(felt - base) for _, _, felt, base in test_rows) / len(test_rows)
    mae_after = sum(
        abs(felt - (base + cand_bias.get(ser, 0))) for _, ser, felt, base in test_rows
    ) / len(test_rows)
    summary["holdout_mae_before"] = round(mae_before, 1)
    summary["holdout_mae_after"] = round(mae_after, 1)
    if full_bias and mae_after <= mae_before + 15.0:
        summary["series_bias"] = full_bias
        summary["series_weights"] = full_weights
        summary["hierarchical_bayes_active"] = True
        summary["holdout_active"] = True
    return summary




def display_to_internal_rating(r: float) -> float:
    """Inverse of AtCoder's <=400 exponential display rating compression."""
    val = float(r)
    if val >= 400.0:
        return val
    return 400.0 * (1.0 - math.log(400.0 / max(1.0, val)))


def internal_to_display_rating(x: float) -> float:
    """AtCoder's <=400 exponential display rating compression."""
    val = float(x)
    if val >= 400.0:
        return val
    return 400.0 / math.exp((400.0 - val) / 400.0)


def load_contest_standings_irt(data_dir: Path | None) -> dict[str, Any]:
    if data_dir is None:
        return {"version": 1, "contests": {}, "problems": {}}
    path = data_dir / "contest_standings_irt.json"
    if not path.exists():
        return {"version": 1, "contests": {}, "problems": {}}
    try:
        raw = load_json(path)
        if isinstance(raw, dict):
            return {
                "version": int(raw.get("version") or 1),
                "updated_at": raw.get("updated_at"),
                "contests": dict(raw.get("contests") or {}),
                "problems": dict(raw.get("problems") or {}),
            }
    except Exception:
        pass
    return {"version": 1, "contests": {}, "problems": {}}


def save_contest_standings_irt(data_dir: Path, doc: dict[str, Any]) -> dict[str, Any]:
    data_dir.mkdir(parents=True, exist_ok=True)
    out = {
        "version": 1,
        "updated_at": datetime.now(JST).isoformat(timespec="seconds"),
        "contests": dict(doc.get("contests") or {}),
        "problems": dict(doc.get("problems") or {}),
    }
    save_json(data_dir / "contest_standings_irt.json", out)
    return out


def _fit_2pl_irt_map(xs: list[float], ys: list[int]) -> tuple[float, float] | None:
    """Fit 2PL-IRT P(y=1|theta) = sigmoid(a*(theta - b)) via L2-regularized Newton-Raphson (MAP).
    Returns (b_internal, a_per_rating) or None if degenerate.
    """
    n = len(xs)
    if n < 15:
        return None
    pos = sum(ys)
    if pos < 3 or pos > n - 2:
        return None

    # Standardize theta to z = (theta - 1200) / 400 for numerical stability
    zs = [(x - 1200.0) / 400.0 for x in xs]
    # Mild Gaussian prior: w ~ N(1.6, 1.5^2), c ~ N(0, 4.0^2)
    w_prior_mean = 1.6
    lam_w = 1.0 / (1.5 * 1.5)
    lam_c = 1.0 / (4.0 * 4.0)

    w = 1.6
    p0 = max(1e-4, min(1.0 - 1e-4, pos / float(n)))
    c = math.log(p0 / (1.0 - p0))

    for _ in range(32):
        gw = -lam_w * (w - w_prior_mean)
        gc = -lam_c * c
        h_ww = lam_w
        h_cc = lam_c
        h_wc = 0.0
        for z, y in zip(zs, ys):
            eta = w * z + c
            if eta >= 0.0:
                ez = math.exp(-min(50.0, eta))
                p = 1.0 / (1.0 + ez)
            else:
                ez = math.exp(max(-50.0, eta))
                p = ez / (1.0 + ez)
            diff = y - p
            wt = p * (1.0 - p)
            gw += diff * z
            gc += diff
            h_ww += wt * z * z
            h_cc += wt
            h_wc += wt * z

        det = h_ww * h_cc - h_wc * h_wc
        if det <= 1e-12:
            break
        dw = (h_cc * gw - h_wc * gc) / det
        dc = (-h_wc * gw + h_ww * gc) / det
        # Damping for stability
        step = 1.0
        max_delta = max(abs(dw), abs(dc))
        if max_delta > 2.5:
            step = 2.5 / max_delta
        w = max(0.08, min(12.0, w + step * dw))
        c = max(-25.0, min(25.0, c + step * dc))
        if abs(dw) < 1e-5 and abs(dc) < 1e-5:
            break

    if w <= 0.085:
        return None
    b_internal = 1200.0 - 400.0 * (c / w)
    a_per_rating = w / 400.0
    return (b_internal, a_per_rating)


def fit_contest_standings_irt(contest_id: str, standings_payload: dict[str, Any]) -> dict[str, Any]:
    """Compute live-contest 2PL-IRT difficulty and solving-behavior features from AtCoder standings/json.

    Supports both raw AtCoder standings/json (`TaskInfo` + `StandingsData`) and
    compact extension payload (`task_info` + `rows`).
    """
    cid = str(contest_id or "").strip().lower()
    if not cid:
        raise ValueError("contest_id is required")

    raw_tasks = standings_payload.get("TaskInfo")
    if raw_tasks is None:
        raw_tasks = standings_payload.get("task_info") or []
    raw_rows = standings_payload.get("StandingsData")
    if raw_rows is None:
        raw_rows = standings_payload.get("rows") or []

    tasks: list[dict[str, str]] = []
    seen_tids: set[str] = set()
    for t in (raw_tasks if isinstance(raw_tasks, list) else []):
        if not isinstance(t, dict):
            continue
        tid = str(t.get("TaskScreenName") or t.get("id") or "").strip().lower()
        if not tid or tid in seen_tids:
            continue
        seen_tids.add(tid)
        idx = str(t.get("Assignment") or t.get("idx") or tid.split("_")[-1]).strip().upper()
        name = str(t.get("TaskName") or t.get("name") or tid).strip()
        tasks.append({"id": tid, "idx": idx, "name": name})

    parsed_rows: list[dict[str, Any]] = []
    for row in (raw_rows if isinstance(raw_rows, list) else []):
        if not isinstance(row, dict):
            continue
        is_rated = bool(row.get("IsRated") if "IsRated" in row else row.get("r", False))
        old_r = row.get("OldRating") if "OldRating" in row else row.get("or", 0)
        cur_r = row.get("Rating") if "Rating" in row else row.get("rt", 0)
        try:
            old_rf = float(old_r or 0)
        except Exception:
            old_rf = 0.0
        try:
            cur_rf = float(cur_r or 0)
        except Exception:
            cur_rf = 0.0
        base_rating = old_rf if old_rf > 0 else cur_rf
        tr_raw = row.get("TaskResults") if "TaskResults" in row else (row.get("t") or {})
        if not isinstance(tr_raw, dict):
            tr_raw = {}
        tr_norm: dict[str, dict[str, int]] = {}
        for k, v in tr_raw.items():
            if not isinstance(v, dict):
                continue
            tk = str(k).strip().lower()
            sc = int(v.get("Score") if "Score" in v else (v.get("s") or 0))
            el = int(v.get("Elapsed") if "Elapsed" in v else (v.get("e") or 0))
            fl = int(v.get("Failure") if "Failure" in v else (v.get("f") or 0))
            st = int(v.get("Status") if "Status" in v else (v.get("st") or 0))
            tr_norm[tk] = {"s": sc, "e": el, "f": fl, "st": st}
            if tk not in seen_tids:
                seen_tids.add(tk)
                tasks.append({"id": tk, "idx": tk.split("_")[-1].upper(), "name": tk})
        parsed_rows.append({
            "is_rated": is_rated,
            "rating": base_rating,
            "tr": tr_norm,
            "has_any_sub": len(tr_norm) > 0,
        })

    if not tasks:
        raise ValueError("No tasks found in standings payload.")

    rated_pool = [r for r in parsed_rows if r["is_rated"] and r["rating"] > 0]
    used_rated_only = len(rated_pool) >= 30
    if used_rated_only:
        cohort = rated_pool
    else:
        cohort = [r for r in parsed_rows if r["rating"] > 0 and r["has_any_sub"]]

    if len(cohort) < 15:
        raise ValueError(f"Not enough rated/active participants with rating ({len(cohort)} < 15).")

    for r in cohort:
        r["theta_int"] = display_to_internal_rating(r["rating"])
        ac_times: list[tuple[int, str]] = []
        for tk, res in r["tr"].items():
            if res["s"] > 0 and res["e"] > 0:
                ac_times.append((res["e"], tk))
        ac_times.sort(key=lambda x: x[0])
        prev_e = 0
        deltas: dict[str, float] = {}
        for el_ns, tk in ac_times:
            delta_ns = max(0, el_ns - prev_e)
            scale = 1e9 if el_ns > 1_000_000 else 1.0
            deltas[tk] = delta_ns / scale
            prev_e = el_ns
        r["ac_deltas"] = deltas

    def _band_key(rating_disp: float) -> str:
        if rating_disp < 400:
            return "gray"
        if rating_disp < 800:
            return "brown"
        if rating_disp < 1200:
            return "green"
        if rating_disp < 1600:
            return "cyan"
        if rating_disp < 2000:
            return "blue"
        return "yellow_plus"

    now_iso = datetime.now(JST).isoformat(timespec="seconds")
    problem_results: dict[str, dict[str, Any]] = {}
    for t in tasks:
        tid = t["id"]
        xs: list[float] = []
        ys: list[int] = []
        ac_count = 0
        attempt_count = 0
        wa_among_ac = 0
        total_fail_ac = 0
        giveup_count = 0
        elapsed_secs: list[float] = []
        delta_secs: list[float] = []
        band_tot: dict[str, int] = defaultdict(int)
        band_ac: dict[str, int] = defaultdict(int)

        for r in cohort:
            xs.append(r["theta_int"])
            res = r["tr"].get(tid)
            is_ac = bool(res and res["s"] > 0)
            ys.append(1 if is_ac else 0)
            bk = _band_key(r["rating"])
            band_tot[bk] += 1
            if is_ac:
                ac_count += 1
                attempt_count += 1
                band_ac[bk] += 1
                fl = int(res["f"])
                if fl > 0:
                    wa_among_ac += 1
                    total_fail_ac += fl
                el_raw = int(res["e"])
                if el_raw > 0:
                    scale = 1e9 if el_raw > 1_000_000 else 1.0
                    elapsed_secs.append(el_raw / scale)
                if tid in r["ac_deltas"]:
                    delta_secs.append(r["ac_deltas"][tid])
            elif res and (res["f"] > 0 or res["st"] > 0):
                attempt_count += 1
                giveup_count += 1

        fit = _fit_2pl_irt_map(xs, ys)
        irt_diff: int | None = None
        irt_raw: float | None = None
        disc: float | None = None
        if fit is not None:
            b_int, a_val = fit
            disp_d = internal_to_display_rating(b_int)
            irt_raw = round(disp_d, 1)
            irt_diff = max(0, min(4500, int(round(disp_d))))
            disc = round(a_val, 5)

        n_cohort = len(cohort)
        rated_ac_rate = round(ac_count / float(n_cohort), 4) if n_cohort else 0.0
        wa_rate = round(wa_among_ac / float(ac_count), 3) if ac_count > 0 else 0.0
        avg_fail_ac = round(total_fail_ac / float(ac_count), 2) if ac_count > 0 else 0.0
        giveup_rate = round(giveup_count / float(attempt_count), 3) if attempt_count > 0 else 0.0
        med_elapsed = int(round(statistics.median(elapsed_secs))) if elapsed_secs else None
        med_delta = int(round(statistics.median(delta_secs))) if delta_secs else None

        disc_risk = 0.0
        if disc is not None:
            disc_risk = max(0.0, min(1.0, (0.0055 - disc) / 0.0035))
        wa_risk = max(0.0, min(1.0, wa_rate / 0.55))
        gu_risk = max(0.0, min(1.0, giveup_rate / 0.45))
        trap_score = round(0.40 * disc_risk + 0.35 * wa_risk + 0.25 * gu_risk, 3)

        band_rates = {
            bk: round(band_ac[bk] / float(band_tot[bk]), 3)
            for bk in ("gray", "brown", "green", "cyan", "blue", "yellow_plus")
            if band_tot[bk] >= 5
        }

        problem_results[tid] = {
            "problem_id": tid,
            "contest_id": cid,
            "problem_index": t["idx"],
            "title": t["name"],
            "irt_diff": irt_diff,
            "irt_raw_diff": irt_raw,
            "discrimination": disc,
            "ac_count": ac_count,
            "attempt_count": attempt_count,
            "rated_ac_rate": rated_ac_rate,
            "wa_rate": wa_rate,
            "avg_failures_ac": avg_fail_ac,
            "giveup_rate": giveup_rate,
            "median_elapsed_sec": med_elapsed,
            "median_delta_sec": med_delta,
            "trap_score": trap_score,
            "band_ac_rates": band_rates,
            "used_rated_only": used_rated_only,
            "cohort_size": n_cohort,
            "computed_at": now_iso,
        }

    contest_meta = {
        "contest_id": cid,
        "imported_at": now_iso,
        "rated_participants": len(rated_pool),
        "cohort_size": len(cohort),
        "total_participants": len(parsed_rows),
        "used_rated_only": used_rated_only,
        "task_count": len(tasks),
        "fitted_count": sum(1 for v in problem_results.values() if v.get("irt_diff") is not None),
    }
    return {"contest": contest_meta, "problems": problem_results}


def import_contest_standings_irt(
    data_dir: Path, contest_id: str, standings_payload: dict[str, Any]
) -> dict[str, Any]:
    """Fit 2PL-IRT + solving behavior features from standings payload and persist to data/contest_standings_irt.json."""
    res = fit_contest_standings_irt(contest_id, standings_payload)
    doc = load_contest_standings_irt(data_dir)
    cid = res["contest"]["contest_id"]
    doc["contests"][cid] = res["contest"]
    for pid, pinfo in res["problems"].items():
        doc["problems"][pid] = pinfo
    save_contest_standings_irt(data_dir, doc)
    return res


def annotate_modern_difficulties(
    catalog: dict[str, dict[str, Any]],
    contests: list[dict[str, Any]] | None = None,
    merged_by_id: dict[str, dict[str, Any]] | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Compute modern standalone-practice difficulty (`modern_diff`) for all rated & unrated problems."""
    contests_map = {str(c.get("id") or "").lower(): c for c in (contests or []) if c.get("id")}
    merged_map = merged_by_id or {}
    feedback_map = load_diff_feedback(data_dir)
    ml_prior_map = load_ml_diff_priors(data_dir)
    ai_cache_map = load_ai_diff_cache(data_dir)
    standings_irt_doc = load_contest_standings_irt(data_dir)
    standings_irt_probs: dict[str, dict[str, Any]] = standings_irt_doc.get("problems") or {}
    cal_info = compute_feedback_calibration(feedback_map)
    learned_series_bias: dict[str, int] = cal_info.get("series_bias") or {}

    forecast_log_doc = load_diff_forecast_log(data_dir)
    forecast_entries: dict[str, dict[str, Any]] = dict(forecast_log_doc.get("entries") or {})
    forecast_summary_init = summarize_diff_forecast_log(forecast_entries)
    # Self-calibration from resolved pre-official forecast outcomes (shrinkage-capped)
    forecast_series_bias: dict[str, int] = {}
    for _fser, _fstat in (forecast_summary_init.get("by_series") or {}).items():
        _fcnt = int(_fstat.get("count") or 0)
        _fbias = float(_fstat.get("bias") or 0.0)
        if _fcnt >= 5:
            _shrink = min(0.5, _fcnt / 20.0)
            forecast_series_bias[_fser] = max(-150, min(150, -int(round(_fbias * _shrink))))

    # Precompute recent-30 official difficulty medians per (series, problem_index) for brand-new contests
    _si_peers: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)
    for _p in catalog.values():
        if _p.get("difficulty") is not None:
            _si_key = (str(_p.get("series") or ""), str(_p.get("problem_index") or "").strip().upper())
            _si_peers[_si_key].append((int(_p.get("contest_num") or 0), int(_p["difficulty"])))
    series_index_medians: dict[tuple[str, str], int] = {}
    for _si_key, _vals in _si_peers.items():
        _vals.sort(key=lambda t: -t[0])
        _recent_diffs = [d for _, d in _vals[:30]]
        if _recent_diffs:
            series_index_medians[_si_key] = int(round(statistics.median(_recent_diffs)))
    forecast_dirty = False
    now_iso_jst = datetime.now(JST).isoformat(timespec="seconds")

    by_contest: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pid, p in catalog.items():
        mp = merged_map.get(pid) or {}
        solvers = int(mp.get("solver_count") or 0)
        p["solver_count"] = solvers
        by_contest[p["contest_id"]].append(p)

    # 1. Build data-driven ABC300+ modern solver_ratio -> diff curve
    pairs: list[tuple[float, int]] = []
    for cid, plist in by_contest.items():
        if not (cid.startswith("abc") and cid[3:].isdigit() and int(cid[3:]) >= 300):
            continue
        max_s = max((x["solver_count"] for x in plist), default=0)
        if max_s < 2000:
            continue
        for x in plist:
            if x["difficulty"] is not None and x["solver_count"] >= 10:
                pairs.append((x["solver_count"] / max_s, int(x["difficulty"])))

    bins = [
        (0.8, 1.01), (0.6, 0.8), (0.4, 0.6), (0.25, 0.4), (0.15, 0.25),
        (0.08, 0.15), (0.04, 0.08), (0.02, 0.04), (0.01, 0.02), (0.003, 0.01),
    ]
    knots: list[tuple[float, int]] = []
    for lo, hi in bins:
        sub = [(r, d) for r, d in pairs if lo <= r < hi]
        if sub:
            knots.append((math.log10(statistics.median(r for r, _ in sub)), int(statistics.median(d for _, d in sub))))
    if len(knots) < 2:
        knots = [(-2.3, 3300), (-1.8, 2990), (-1.5, 2590), (-1.2, 2250), (-0.95, 1980), (-0.7, 1600), (-0.5, 1230), (-0.3, 790), (-0.15, 300), (-0.02, 30)]
    knots.sort(key=lambda t: t[0])

    def base_curve(ratio: float) -> int:
        lr = math.log10(max(1e-4, min(1.0, ratio)))
        if lr <= knots[0][0]:
            x0, y0 = knots[0]
            x1, y1 = knots[1]
            return int(round(y0 + (y1 - y0) / (x1 - x0) * (lr - x0)))
        if lr >= knots[-1][0]:
            return knots[-1][1]
        for i in range(len(knots) - 1):
            x0, y0 = knots[i]
            x1, y1 = knots[i + 1]
            if x0 <= lr <= x1:
                t = (lr - x0) / (x1 - x0) if x1 != x0 else 0.0
                return int(round(y0 + t * (y1 - y0)))
        return knots[-1][1]

    # Modern ABC (ABC350-450+) anchor maps for canonical textbook/educational sets
    # (calibrated by "if this exact problem appeared in a modern ABC today", factoring in
    # knowledge/typicality saturation, insight, and implementation rather than beginner attrition)
    star_map = {2: 300, 3: 650, 4: 1000, 5: 1400, 6: 1850, 7: 2350}
    edpc_modern_abc = {
        "dp_a": 150,  "dp_b": 200,  "dp_c": 300,  "dp_d": 400,  "dp_e": 650,
        "dp_f": 600,  "dp_g": 650,  "dp_h": 350,  "dp_i": 650,  "dp_j": 1150,
        "dp_k": 700,  "dp_l": 900,  "dp_m": 950,  "dp_n": 900,  "dp_o": 1050,
        "dp_p": 850,  "dp_q": 1150, "dp_r": 1100, "dp_s": 950,  "dp_t": 1350,
        "dp_u": 1200, "dp_v": 1450, "dp_w": 1650, "dp_x": 1350, "dp_y": 1350,
        "dp_z": 1600,
    }
    acl_modern_abc = {
        "practice2_a": 350,  "practice2_b": 500,  "practice2_c": 1150, "practice2_d": 1200,
        "practice2_e": 1450, "practice2_f": 1100, "practice2_g": 850,  "practice2_h": 1200,
        "practice2_i": 1200, "practice2_j": 800,  "practice2_k": 1050, "practice2_l": 1250,
    }
    aalc_modern_abc = {
        "aalc001_a": 850,  "aalc001_b": 1250, "aalc001_c": 1200, "aalc001_d": 950,
        "aalc001_e": 1150, "aalc001_f": 1250, "aalc001_g": 1400, "aalc001_h": 1350,
        "aalc001_i": 1650, "aalc001_j": 1500, "aalc001_k": 1550, "aalc001_l": 1750,
        "aalc001_m": 1750, "aalc001_n": 1900, "aalc001_o": 2150, "aalc001_p": 2250,
        "aalc001_q": 2600, "aalc001_r": 2450, "aalc001_s": 2700, "aalc001_t": 2650,
        "aalc001_u": 3150, "aalc001_v": 3050, "aalc001_w": 3100, "aalc001_x": 3250,
    }
    tdpc_modern_abc = {
        "tdpc_contest": 350, "tdpc_game": 800, "tdpc_tournament": 1050, "tdpc_dice": 950,
        "tdpc_number": 1000, "tdpc_semiexp": 1300, "tdpc_lexicographical": 1600, "tdpc_knapsack": 1450,
        "tdpc_iwi": 1350, "tdpc_ball": 1600, "tdpc_target": 1200, "tdpc_cat": 1550,
        "tdpc_house": 1750, "tdpc_tree": 1650, "tdpc_string": 1750, "tdpc_eel": 1850,
        "tdpc_concatenation": 2050, "tdpc_graph": 1950, "tdpc_grid": 2200, "tdpc_fibonacci": 1950,
    }
    curated_anchors: dict[str, int] = {
        **edpc_modern_abc, **acl_modern_abc, **aalc_modern_abc, **tdpc_modern_abc,
    }

    # Declarative policy table for unrated/educational series (replaces ad-hoc if/elif chains).
    # Keys match exact series name or prefix (when ending with '*').
    # Minimal policy exceptions only: typical90 (author-assigned ★) and apg4b* (intro syntax tutorial).
    # All other unrated / dedicated contests (AWC, PAST, tessoku, TDPC, corporate, etc.) share the unified ABC300+ base_curve.
    series_policies: list[tuple[str, dict[str, Any]]] = [
        ("typical90", {"mode": "typical90_star", "calibrated": True}),
        ("apg4b*",    {"mode": "curve", "scale": 0.35, "min_cap": 20, "max_cap": 700, "calibrated": True}),
    ]

    def resolve_series_policy(series_name: str) -> dict[str, Any]:
        for pat, pol in series_policies:
            if pat.endswith("*") and series_name.startswith(pat[:-1]):
                return pol
            if series_name == pat:
                return pol
        return {"mode": "curve", "scale": 1.0, "min_cap": 0, "max_cap": 3800, "calibrated": False}

    def compute_cohort_offset(series_name: str, cid_name: str, max_solvers: int, rc: str, anchor_off: int | None) -> int:
        if anchor_off is not None:
            return anchor_off
        if series_name == "joi":
            cid_l = cid_name.lower()
            if "sp" in cid_l or "sc" in cid_l:
                return 1500
            if "ho" in cid_l:
                return 850
            return 100 if ("joig" in cid_l or "yo1" in cid_l) else 350
        rc_l = rc.lower()
        if "all" in rc_l:
            return 1100
        if "2799" in rc:
            return 750
        if series_name == "abc":
            return 0
        if "1999" in rc:
            return 100
        # No ad-hoc max_solvers penalty (conflates contest age/AWC with elite strength);
        # specialized contest floors are inferred directly from problem content via ml_prior_map (Model A).
        return 0

    # Precompute within-star median log10(solver_count) for typical90 so book attrition doesn't inflate ★ tiers
    t90_star_logs: dict[int, list[float]] = defaultdict(list)
    for x in by_contest.get("typical90", []):
        m_st = re.search(r"★(\d)", x.get("title") or "")
        if m_st and x["solver_count"] > 0:
            t90_star_logs[int(m_st.group(1))].append(math.log10(x["solver_count"]))
    t90_star_med_log = {k: statistics.median(v) for k, v in t90_star_logs.items() if v}

    # 2. Compute per-contest cohort offset, standalone time-pressure adjustment, and era adjustment
    for cid, plist in by_contest.items():
        cinfo = contests_map.get(cid.lower()) or {}
        ts = int(cinfo.get("start_epoch_second") or 0)
        yr = datetime.fromtimestamp(ts, timezone.utc).year if ts > 0 else 2024
        rate_change = str(cinfo.get("rate_change") or "").strip()
        max_s = max((x["solver_count"] for x in plist), default=0)

        anchor_gaps = []
        if max_s >= 50:
            for x in plist:
                if x["difficulty"] is not None and x["solver_count"] >= 5:
                    anchor_gaps.append(int(x["difficulty"]) - base_curve(x["solver_count"] / max_s))
        contest_anchor_offset = int(round(statistics.median(anchor_gaps))) if anchor_gaps else None

        for p in plist:
            od = p["difficulty"]
            series = p["series"]
            solvers = p["solver_count"]
            pid_key = str(p.get("id") or "").lower()
            policy = resolve_series_policy(series)
            is_calibrated = bool(policy["calibrated"] or pid_key in curated_anchors)

            is_hard_adhoc_series = series in {"agc", "ahc"}
            if yr <= 2017:
                era_shift = -100 if is_hard_adhoc_series else -220
            elif yr <= 2019:
                era_shift = -70 if is_hard_adhoc_series else -150
            elif yr <= 2021:
                era_shift = -35 if is_hard_adhoc_series else -80
            elif yr == 2022:
                era_shift = -15 if is_hard_adhoc_series else -30
            else:
                era_shift = 0

            s_irt = standings_irt_probs.get(pid_key)
            if isinstance(s_irt, dict):
                p["standings_irt_info"] = s_irt
                if p.get("discrimination") is None and isinstance(s_irt.get("discrimination"), (int, float)):
                    p["discrimination"] = float(s_irt["discrimination"])

            # Stage A: Base difficulty (Official rated vs. Live-contest Standings 2PL-IRT vs. Unified unrated estimator)
            if od is not None:
                time_adj = 0
                if max_s >= 200 and solvers >= 10:
                    cohort_off = 0 if series == "abc" else (contest_anchor_offset or 0)
                    standalone_est = base_curve(solvers / max_s) + cohort_off
                    gap = standalone_est - od
                    if gap < -40:
                        time_adj = max(-320, int(round(gap * 0.45)))
                    elif gap > 120:
                        up_cap = 90 if (series == "abc" and yr >= 2025) else 140
                        time_adj = min(up_cap, int(round(gap * 0.25)))
                md = max(0, int(round(od + time_adj + era_shift)))
                mdk = "adj"
            elif isinstance(s_irt, dict) and isinstance(s_irt.get("irt_diff"), (int, float)):
                md = max(0, min(4200, int(round(s_irt["irt_diff"]))))
                mdk = "irt"
                idx_u = str(p.get("problem_index") or "").strip().upper()
                prev_fc = forecast_entries.get(pid_key)
                if prev_fc is None:
                    forecast_entries[pid_key] = {
                        "problem_id": str(p.get("id") or pid_key),
                        "contest_id": cid,
                        "series": series,
                        "problem_index": idx_u,
                        "contest_start_epoch": ts,
                        "initial_predicted_diff": int(md),
                        "initial_method": "standings_irt",
                        "predicted_diff": int(md),
                        "predicted_method": "standings_irt",
                        "solver_count": solvers,
                        "contest_max_solvers": max_s,
                        "predicted_at": now_iso_jst,
                        "updated_at": now_iso_jst,
                        "official_diff": None,
                        "error": None,
                        "abs_error": None,
                        "resolved_at": None,
                    }
                    forecast_dirty = True
                elif prev_fc.get("official_diff") is None and (
                    prev_fc.get("predicted_diff") != int(md)
                    or prev_fc.get("predicted_method") != "standings_irt"
                ):
                    prev_fc["predicted_diff"] = int(md)
                    prev_fc["predicted_method"] = "standings_irt"
                    prev_fc["updated_at"] = now_iso_jst
                    forecast_dirty = True
            else:
                md = None
                mdk = "none"
                if pid_key in curated_anchors:
                    base_anc = curated_anchors[pid_key]
                    if max_s >= 20 and solvers > 0:
                        raw_r = base_curve(solvers / max_s) * float(policy.get("scale", 1.0))
                        md = max(15, min(3600, int(round(base_anc * 0.85 + raw_r * 0.15))))
                    else:
                        md = int(base_anc)
                    mdk = "est"
                elif policy["mode"] == "typical90_star":
                    m_star = re.search(r"★(\d)", p.get("title") or "")
                    st_num = int(m_star.group(1)) if m_star else None
                    star_d = star_map.get(st_num) if st_num is not None else None
                    if star_d is not None:
                        delta = 0
                        if solvers > 0 and st_num in t90_star_med_log:
                            diff_log = t90_star_med_log[st_num] - math.log10(solvers)
                            delta = max(-150, min(150, int(round(diff_log * 350))))
                        md = max(50, star_d + delta)
                        mdk = "est"
                    elif max_s >= 50 and solvers > 0:
                        md = max(50, base_curve(solvers / max_s))
                        mdk = "est"
                else:
                    idx_u = str(p.get("problem_index") or "").strip().upper()
                    idx_med = series_index_medians.get((series, idx_u))
                    is_rated_contest = (series in {"abc", "arc", "agc"}) or (
                        rate_change not in ("", "-", "None")
                    )
                    pred_method: str | None = None
                    if max_s >= 20 and solvers > 0:
                        ratio_cur = max(1e-4, min(1.0, solvers / float(max_s)))
                        scale = float(policy.get("scale", 1.0))
                        # Smooth attrition damping for large permanent textbook sets (>30 problems) without series-name branching
                        if not is_calibrated and len(plist) > 30:
                            scale *= (30.0 / float(len(plist))) ** 0.30
                        cohort_off = 0 if is_calibrated else compute_cohort_offset(series, cid, max_s, rate_change, contest_anchor_offset)
                        curve_val = base_curve(ratio_cur) * scale + cohort_off
                        if is_rated_contest and max_s < 200 and idx_med is not None:
                            w_early = min(1.0, float(max_s) / 200.0)
                            raw_val = curve_val * w_early + float(idx_med) * (1.0 - w_early)
                            pred_method = "blend_early"
                        else:
                            raw_val = curve_val
                            pred_method = "solver_curve"
                        md = max(int(policy.get("min_cap", 0)), min(int(policy.get("max_cap", 3800)), int(round(raw_val))))
                        mdk = "pre" if (is_rated_contest and yr >= 2024) else "est"
                    elif is_rated_contest and max_s >= 20 and solvers == 0:
                        scale = float(policy.get("scale", 1.0))
                        cohort_off = 0 if is_calibrated else compute_cohort_offset(series, cid, max_s, rate_change, contest_anchor_offset)
                        curve_floor = base_curve(1.0 / float(max_s)) * scale + cohort_off
                        raw_val = max(curve_floor, float(idx_med)) if idx_med is not None else curve_floor
                        md = max(int(policy.get("min_cap", 0)), min(int(policy.get("max_cap", 3800)), int(round(raw_val))))
                        mdk = "pre" if yr >= 2024 else "est"
                        pred_method = "solver_zero_floor"
                    elif idx_med is not None:
                        md = max(0, min(3800, int(idx_med)))
                        mdk = "pre" if (is_rated_contest and yr >= 2024) else "est"
                        pred_method = "series_index_median"

                    if md is not None and mdk == "pre" and series in forecast_series_bias:
                        md = max(0, min(3800, md + forecast_series_bias[series]))

                    if md is not None and mdk == "pre" and pred_method:
                        prev_fc = forecast_entries.get(pid_key)
                        if prev_fc is None:
                            forecast_entries[pid_key] = {
                                "problem_id": str(p.get("id") or pid_key),
                                "contest_id": cid,
                                "series": series,
                                "problem_index": idx_u,
                                "contest_start_epoch": ts,
                                "initial_predicted_diff": int(md),
                                "initial_method": pred_method,
                                "predicted_diff": int(md),
                                "predicted_method": pred_method,
                                "solver_count": solvers,
                                "contest_max_solvers": max_s,
                                "predicted_at": now_iso_jst,
                                "updated_at": now_iso_jst,
                                "official_diff": None,
                                "error": None,
                                "abs_error": None,
                                "resolved_at": None,
                            }
                            forecast_dirty = True
                        elif prev_fc.get("official_diff") is None:
                            if (
                                prev_fc.get("predicted_diff") != int(md)
                                or int(prev_fc.get("contest_max_solvers") or 0) < max_s
                                or prev_fc.get("predicted_method") != pred_method
                            ):
                                prev_fc["predicted_diff"] = int(md)
                                prev_fc["predicted_method"] = pred_method
                                prev_fc["solver_count"] = solvers
                                prev_fc["contest_max_solvers"] = max_s
                                prev_fc["updated_at"] = now_iso_jst
                                forecast_dirty = True

            # Automatic official-diff backfill for previously forecasted problems (model learning feedback)
            if od is not None and pid_key in forecast_entries:
                fc_rec = forecast_entries[pid_key]
                if isinstance(fc_rec, dict) and fc_rec.get("official_diff") is None:
                    off_int = int(od)
                    pred_int = int(fc_rec.get("predicted_diff") or 0)
                    init_int = int(fc_rec.get("initial_predicted_diff", pred_int))
                    fc_rec["official_diff"] = off_int
                    fc_rec["error"] = pred_int - off_int
                    fc_rec["abs_error"] = abs(pred_int - off_int)
                    fc_rec["initial_error"] = init_int - off_int
                    fc_rec["resolved_at"] = now_iso_jst
                    forecast_dirty = True

            base_md = md
            if md is not None and mdk in {"est", "pre"} and series in learned_series_bias:
                md = max(0, min(3800, md + learned_series_bias[series]))

            # Stage B: Explicit v2+ AI diff cache override (legacy unversioned entries are auto-ignored)
            ai_rec = ai_cache_map.get(pid_key)
            if (
                isinstance(ai_rec, dict)
                and int(ai_rec.get("schema_version") or 0) >= 2
                and isinstance(ai_rec.get("modern_abc_diff"), (int, float))
            ):
                ai_val = max(0, min(3800, int(round(ai_rec["modern_abc_diff"]))))
                known_floor = aalc_modern_abc.get(pid_key) or acl_modern_abc.get(pid_key)
                if known_floor is not None and ai_val < known_floor - 150:
                    ai_val = known_floor
                md = ai_val
                mdk = "ai"
                p["ai_diff_info"] = {
                    "k": ai_rec.get("knowledge"),
                    "i": ai_rec.get("insight"),
                    "m": ai_rec.get("impl"),
                    "r": str(ai_rec.get("reason") or "")[:80],
                }

            # Stage C: Model E AI-deflation reassessment strictly for rated ABC/ARC (schema_version >= 2, is_deflated=True)
            if od is not None and series in {"abc", "arc"} and mdk != "ai":
                ml_rec = ml_prior_map.get(pid_key)
                if (
                    isinstance(ml_rec, dict)
                    and int(ml_rec.get("schema_version") or 0) >= 2
                    and bool(ml_rec.get("is_deflated"))
                    and isinstance(ml_rec.get("prior_mean"), (int, float))
                ):
                    md = max(0, min(3800, int(round(float(ml_rec["prior_mean"])))))
                    mdk = "ai"
                    p["ai_diff_info"] = {
                        "k": None,
                        "i": None,
                        "m": None,
                        "r": f"AI暴落検知 (Model E再査定: 公式{od}→{md})",
                    }

            prior_std_est = 180.0 if mdk in {"official", "irt", "adj"} else (260.0 if mdk == "ai" else 350.0)

            # Stage D: User manual diff feedback
            fb_rec = feedback_map.get(pid_key)
            if isinstance(fb_rec, dict) and isinstance(fb_rec.get("felt_diff"), (int, float)):
                user_d = max(0, min(3800, int(round(fb_rec["felt_diff"]))))
                if str(fb_rec.get("mode") or "") == "exact" or md is None:
                    md = user_d
                    mdk = "fb"
                else:
                    b_res = bayesian_update_diff(float(md), prior_std_est, float(user_d), user_std=220.0)
                    md = b_res["posterior"]
                    mdk = "fb"
                    p["bayes_diff_info"] = b_res

            p["modern_diff_base"] = base_md
            p["modern_diff"] = md
            p["modern_diff_kind"] = mdk
            p["modern_color"] = diff_color_label(md) if md is not None else "未設定"

    # 2nd pass: fill brand-new unrated contests (solvers == 0, no ML content yet) from recent estimated same-(series, index) medians
    _unrated_peers: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)
    for _p in catalog.values():
        if _p.get("modern_diff") is not None:
            _k = (str(_p.get("series") or ""), str(_p.get("problem_index") or "").strip().upper())
            _unrated_peers[_k].append((int(_p.get("contest_num") or 0), int(_p["modern_diff"])))
    _unrated_meds: dict[tuple[str, str], int] = {}
    for _k, _vals in _unrated_peers.items():
        _vals.sort(key=lambda t: -t[0])
        _rec = [v for _, v in _vals[:30]]
        if _rec:
            _unrated_meds[_k] = int(round(statistics.median(_rec)))
    for _p in catalog.values():
        if _p.get("modern_diff") is None:
            _k = (str(_p.get("series") or ""), str(_p.get("problem_index") or "").strip().upper())
            _fb = _unrated_meds.get(_k)
            if _fb is not None:
                _p["modern_diff_base"] = _fb
                _p["modern_diff"] = _fb
                _p["modern_diff_kind"] = "est"
                _p["modern_color"] = diff_color_label(_fb)

    if data_dir is not None and forecast_dirty:
        try:
            cal_info["forecast_stats"] = save_diff_forecast_log(data_dir, forecast_entries)
        except Exception:
            cal_info["forecast_stats"] = summarize_diff_forecast_log(forecast_entries)
    else:
        cal_info["forecast_stats"] = summarize_diff_forecast_log(forecast_entries)
    return cal_info


def analyze_submissions(
    submissions: list[dict[str, Any]],
) -> dict[str, Any]:
    ac_problems: dict[str, int] = {}  # problem_id -> earliest AC epoch_second
    attempted_all: set[str] = set()
    ac_submissions: list[dict[str, Any]] = []
    lang_unique_ac: dict[str, set[str]] = defaultdict(set)

    for s in submissions:
        pid = str(s["problem_id"])
        attempted_all.add(pid)
        if s.get("result") == "AC":
            ac_submissions.append(s)
            ep = int(s["epoch_second"])
            if pid not in ac_problems or ep < ac_problems[pid]:
                ac_problems[pid] = ep
            lang = normalize_language(str(s.get("language") or "Unknown"))
            lang_unique_ac[lang].add(pid)

    attempted_only = attempted_all - set(ac_problems.keys())
    return {
        "ac_problems": ac_problems,
        "attempted_only": attempted_only,
        "ac_submissions": ac_submissions,
        "lang_unique_ac": {k: len(v) for k, v in lang_unique_ac.items()},
    }


def normalize_language(lang: str) -> str:
    low = lang.lower()
    if low.startswith("c++") or "gcc" in low and "c++" in low:
        return "C++"
    if low.startswith("pypy") or low.startswith("python"):
        return "Python"
    if low.startswith("c ") or low == "c" or low.startswith("c("):
        return "C"
    if low.startswith("java"):
        return "Java"
    if low.startswith("rust"):
        return "Rust"
    return lang.split()[0] if lang else "Unknown"


def compute_streaks(ac_dates_jst: set[datetime.date]) -> tuple[int, int, str | None]:
    if not ac_dates_jst:
        return 0, 0, None

    sorted_dates = sorted(ac_dates_jst)
    longest = 1
    run = 1
    for i in range(1, len(sorted_dates)):
        if (sorted_dates[i] - sorted_dates[i - 1]).days == 1:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1

    last_date = sorted_dates[-1]
    today_jst = datetime.now(JST).date()
    if (today_jst - last_date).days <= 1:
        current = 1
        cur = last_date
        while (cur - timedelta(days=1)) in ac_dates_jst:
            current += 1
            cur -= timedelta(days=1)
    else:
        current = 0

    return current, longest, last_date.isoformat()


def build_sync_summary(
    user: str,
    catalog: dict[str, dict[str, Any]],
    submissions: list[dict[str, Any]],
    added_submissions: int,
) -> dict[str, Any]:
    stats = analyze_submissions(submissions)
    ac_problems: dict[str, int] = stats["ac_problems"]
    attempted_only: set[str] = stats["attempted_only"]
    ac_submissions: list[dict[str, Any]] = stats["ac_submissions"]

    # Color breakdown across all known problems in catalog
    bucket_totals: Counter[str] = Counter()
    bucket_ac: Counter[str] = Counter()
    bucket_attempted: Counter[str] = Counter()
    for pid, p in catalog.items():
        b = p["bucket"]
        bucket_totals[b] += 1
        if pid in ac_problems:
            bucket_ac[b] += 1
        elif pid in attempted_only:
            bucket_attempted[b] += 1

    # Also account for any AC problem IDs not present in problems.json
    extra_ac = [pid for pid in ac_problems if pid not in catalog]
    if extra_ac:
        bucket_ac["unrated"] += len(extra_ac)
        bucket_totals["unrated"] += len(extra_ac)

    color_summary = []
    for key, label, _lo, _hi in DIFF_BUCKETS:
        total = bucket_totals[key]
        ac = bucket_ac[key]
        unsolved = max(0, total - ac)
        att = bucket_attempted[key]
        rate = round((ac / total * 100.0), 1) if total else 0.0
        color_summary.append(
            {
                "key": key,
                "label": label,
                "ac": ac,
                "unsolved": unsolved,
                "attempted": att,
                "total": total,
                "rate_pct": rate,
            }
        )
    unrated_ac = bucket_ac["unrated"]
    unrated_total = bucket_totals["unrated"]
    color_summary.append(
        {
            "key": "unrated",
            "label": "未設定/その他",
            "ac": unrated_ac,
            "unsolved": max(0, unrated_total - unrated_ac),
            "attempted": bucket_attempted["unrated"],
            "total": unrated_total,
            "rate_pct": round((unrated_ac / unrated_total * 100.0), 1) if unrated_total else 0.0,
        }
    )

    # Pace metrics (in JST)
    now_jst = datetime.now(JST)
    ac_dates = {datetime.fromtimestamp(int(s["epoch_second"]), JST).date() for s in ac_submissions}
    current_streak, longest_streak, last_ac_date = compute_streaks(ac_dates)

    pace: dict[str, dict[str, int]] = {}
    for days in (7, 30, 90):
        cutoff_dt = now_jst - timedelta(days=days)
        cutoff_epoch = int(cutoff_dt.timestamp())
        recent_ac_subs = [s for s in ac_submissions if int(s["epoch_second"]) >= cutoff_epoch]
        recent_days = {
            datetime.fromtimestamp(int(s["epoch_second"]), JST).date() for s in recent_ac_subs
        }
        distinct_recent = {str(s["problem_id"]) for s in recent_ac_subs}
        new_unique = sum(1 for _pid, ep in ac_problems.items() if ep >= cutoff_epoch)
        pace[f"last_{days}d"] = {
            "active_days": len(recent_days),
            "ac_submissions": len(recent_ac_subs),
            "distinct_ac_problems": len(distinct_recent),
            "new_unique_ac": new_unique,
        }

    # Recent ABC (latest 25 numbered ABCs) unsolved D-F
    abc_problems = [p for p in catalog.values() if p["series"] == "abc" and p["contest_num"] > 0]
    abc_nums = sorted({p["contest_num"] for p in abc_problems}, reverse=True)[:25]
    abc_num_set = set(abc_nums)
    recent_abc_unsolved_df = []
    for p in sorted(
        (
            p
            for p in abc_problems
            if p["contest_num"] in abc_num_set and p["problem_index"] in {"D", "E", "F"}
        ),
        key=lambda x: (-x["contest_num"], index_rank(x["problem_index"]) or 99),
    ):
        if p["id"] not in ac_problems:
            recent_abc_unsolved_df.append(
                {
                    "id": p["id"],
                    "contest_id": p["contest_id"],
                    "index": p["problem_index"],
                    "title": p["title"],
                    "difficulty": p["difficulty"],
                    "color": p["color"],
                    "status": "Attempted" if p["id"] in attempted_only else "Unsolved",
                    "url": p["url"],
                }
            )

    top_langs = sorted(stats["lang_unique_ac"].items(), key=lambda x: -x[1])[:5]

    return {
        "user": user,
        "synced_at_jst": now_jst.strftime("%Y-%m-%d %H:%M:%S JST"),
        "total_submissions": len(submissions),
        "added_submissions": added_submissions,
        "total_ac_submissions": len(ac_submissions),
        "unique_ac": len(ac_problems),
        "attempted_unsolved": len(attempted_only),
        "current_streak_days": current_streak,
        "longest_streak_days": longest_streak,
        "active_days_total": len(ac_dates),
        "last_ac_date": last_ac_date,
        "languages_unique_ac": [{"language": k, "unique_ac": v} for k, v in top_langs],
        "difficulty_summary": color_summary,
        "pace": pace,
        "recent_abc_range": f"ABC{min(abc_nums)}–ABC{max(abc_nums)}" if abc_nums else "N/A",
        "recent_abc_unsolved_df": recent_abc_unsolved_df,
    }


def render_sync_markdown(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"# AtCoder Sync Report (`{summary['user']}`)")
    lines.append(f"- **同期日時**: {summary['synced_at_jst']}")
    lines.append(
        f"- **Unique AC**: `{summary['unique_ac']}` 問 / **総AC提出**: `{summary['total_ac_submissions']}` 件 "
        f"/ **総提出**: `{summary['total_submissions']}` 件（今回差分 `+{summary['added_submissions']}` 件）"
    )
    lines.append(
        f"- **Attempted（未AC挑戦中）**: `{summary['attempted_unsolved']}` 問"
    )
    lines.append(
        f"- **Streak**: 現在 `{summary['current_streak_days']}` 日 / 最長 `{summary['longest_streak_days']}` 日 "
        f"/ 累計活動 `{summary['active_days_total']}` 日（最終AC: `{summary['last_ac_date']}`）"
    )
    langs = ", ".join(
        f"{x['language']} (`{x['unique_ac']}`)" for x in summary["languages_unique_ac"]
    )
    lines.append(f"- **主要言語（Unique AC）**: {langs}")
    lines.append("")

    lines.append("## 色別（Difficulty別）AC・未AC集計")
    lines.append("| Difficulty帯 | AC | 未AC | Attempted | 総数 | 消化率 |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for row in summary["difficulty_summary"]:
        lines.append(
            f"| {row['label']} | {row['ac']} | {row['unsolved']} | {row['attempted']} "
            f"| {row['total']} | {row['rate_pct']:.1f}% |"
        )
    lines.append("")

    lines.append("## 直近の精進ペース")
    lines.append("| 期間 | 活動日数 | AC提出数 | AC問題数(期間内重複除去) | 新規Unique AC |")
    lines.append("|---|---:|---:|---:|---:|")
    for label, key in [("直近7日", "last_7d"), ("直近30日", "last_30d"), ("直近90日", "last_90d")]:
        p = summary["pace"][key]
        lines.append(
            f"| {label} | {p['active_days']}日 | {p['ac_submissions']} | "
            f"{p['distinct_ac_problems']} | +{p['new_unique_ac']} |"
        )
    lines.append("")

    lines.append(f"## 直近ABC（{summary['recent_abc_range']}）の未AC問題（D〜F）")
    unsolved_df = summary["recent_abc_unsolved_df"]
    if not unsolved_df:
        lines.append("- 未ACのD〜F問題はありません。")
    else:
        lines.append("| 問題ID | タイトル | Diff | 状態 | URL |")
        lines.append("|---|---|---:|---|---|")
        for item in unsolved_df:
            diff_str = f"{item['difficulty']} ({item['color']})" if item["difficulty"] is not None else "未設定"
            lines.append(
                f"| `{item['id']}` | {item['title']} | {diff_str} | {item['status']} | {item['url']} |"
            )
    lines.append("")
    return "\n".join(lines)


PRIORITY_INITIAL_PROBLEMS = [
    ("abc487_d", "直近ABCのD取りこぼし。本番で詰まった/解けなかった原因を確認"),
    ("abc487_f", "提出あり未AC。WA/TLE箇所または方針ミスを検証"),
    ("abc482_f", "提出あり未AC。黄Diff帯の考察・実装ギャップを切り分け"),
    ("abc478_e", "提出あり未AC。水DiffのEでの詰まりパターンを特定"),
    ("abc474_e", "提出あり未AC。緑Diff帯の取りこぼし原因を最優先で解消"),
    ("abc470_e", "E未AC（黄Diff回）。初見での着眼点と計算量見積もりを確認"),
    ("abc469_d", "D取りこぼし（緑Diff）。下振れ防止のため最優先で確認"),
    ("abc467_e", "E未AC（青Diff下位）。苦手分野に該当するか確認"),
]


DEFAULT_LIBRARY_TASKS = [
    {"id": "lib-s1", "priority": "S", "text": "既存テンプレートの安全化（rle空チェック・dist2シャドーイング解消・powmod __int128化）", "done": False},
    {"id": "lib-s2", "priority": "S", "text": "座標圧縮ヘルパー (Compress<T>) の整備", "done": False},
    {"id": "lib-s3", "priority": "S", "text": "lazy_segtree 定番モノイド・スニペット集（区間加算和/min/代入/アフィン）", "done": False},
    {"id": "lib-s4", "priority": "S", "text": "LCA / ダブリング（木上k個先祖先・距離・パス集約）", "done": False},
    {"id": "lib-s5", "priority": "S", "text": "強連結成分分解（ACL scc_graph）＋ 縮約DAGラッパー", "done": False},
    {"id": "lib-s6", "priority": "S", "text": "最短経路テンプレート（Dijkstra / 01-BFS / 経路復元）", "done": False},
    {"id": "lib-a1", "priority": "A", "text": "行列累乗 (Matrix<T>) テンプレート", "done": False},
    {"id": "lib-a2", "priority": "A", "text": "ACL 文字列（z_algorithm / suffix_array / lcp_array）スニペット", "done": False},
    {"id": "lib-a3", "priority": "A", "text": "オイラーツアー（部分木区間 [in[v], out[v])）ヘルパー", "done": False},
    {"id": "lib-a4", "priority": "A", "text": "高速素因数分解（SPF / エラトステネス）＆ 約数列挙", "done": False},
    {"id": "lib-a5", "priority": "A", "text": "ACL フロー・2-SAT（mf_graph / mcf_graph / two_sat）典型集", "done": False},
    {"id": "lib-b1", "priority": "B", "text": "重軽分解（HLD）＆ 全方位木DP（Rerooting）テンプレート", "done": False},
    {"id": "lib-b2", "priority": "B", "text": "XOR基底（Linear Basis）＆ 凸包（Andrew's Monotone Chain）", "done": False},
    {"id": "lib-b3", "priority": "B", "text": "Mo's Algorithm / CHT（Li Chao Tree）", "done": False},
    {"id": "lib-b4", "priority": "B", "text": "ACL convolution（NTT）＆ 最小FPS（多項式操作）", "done": False},
]


def build_default_dashboard_state(
    user: str, catalog: dict[str, dict[str, Any]], stats: dict[str, Any]
) -> dict[str, Any]:
    ac_set = set(stats["ac_problems"].keys())
    attempted_set = stats["attempted_only"]
    today = datetime.now(JST).date().isoformat()

    weekly_tasks: list[dict[str, Any]] = []
    for idx, (pid, note) in enumerate(PRIORITY_INITIAL_PROBLEMS, start=1):
        p = catalog.get(pid)
        title = p["title"] if p else pid
        diff = p["difficulty"] if p else None
        col = p["color"] if p else "未設定"
        url = p["url"] if p else problem_url(pid.split("_")[0], pid)
        diff_label = f" (Diff {diff} {col})" if diff is not None else ""
        weekly_tasks.append(
            {
                "id": f"task-abc-{idx}",
                "group": "直近ABC未AC回収",
                "problem_id": pid,
                "text": f"{pid} {title}{diff_label}",
                "note": note,
                "url": url,
                "done": pid in ac_set,
            }
        )

    weekly_tasks.extend(
        [
            {
                "id": "task-routine-1",
                "group": "週次ルーティン",
                "problem_id": None,
                "text": "土曜ABC本番参加 ＋ 終了後24時間以内に未AC1〜2問を復習・/review実施",
                "note": "本番下振れ要因の即時言語化",
                "url": "https://atcoder.jp/contests/",
                "done": False,
            },
            {
                "id": "task-routine-2",
                "group": "週次ルーティン",
                "problem_id": None,
                "text": "週1回バーチャルコンテスト（ABC D〜Fスピード＆ノーペナ訓練）",
                "note": "A〜Eの事故率ゼロを目指す",
                "url": "https://kenkoooo.com/atcoder#/contest/recent",
                "done": False,
            },
            {
                "id": "task-routine-3",
                "group": "週次ルーティン",
                "problem_id": None,
                "text": "緑・水Diff未ACの穴埋め演習（週5〜8問）",
                "note": "Attempted優先で苦手ジャンルを潰す",
                "url": None,
                "done": False,
            },
            {
                "id": "task-routine-4",
                "group": "週次ルーティン",
                "problem_id": None,
                "text": "青Diff（1600–1999）演習（週4〜6問）＆ テンプレート安全化（rle空チェック等）",
                "note": "年度内入青に向けた主戦場強化",
                "url": None,
                "done": False,
            },
        ]
    )

    weakness_logs: list[dict[str, Any]] = []
    for idx, (pid, memo) in enumerate(PRIORITY_INITIAL_PROBLEMS, start=1):
        p = catalog.get(pid)
        st = "AC済" if pid in ac_set else ("Attempted" if pid in attempted_set else "Unsolved")
        weakness_logs.append(
            {
                "id": f"wl-init-{idx}",
                "date": today,
                "problem_id": pid,
                "title": p["title"] if p else pid,
                "difficulty": p["difficulty"] if p else None,
                "color": p["color"] if p else "未設定",
                "url": p["url"] if p else problem_url(pid.split("_")[0], pid),
                "status": st,
                "tags": ["未分析"],
                "memo": memo,
                "prevention": "",
            }
        )

    roadmap = [
        {
            "id": "phase-1",
            "phase": "Phase 1",
            "period": "2026年12月 〜 2027年1月",
            "title": "大崩れ撲滅 & 土台穴埋め",
            "target": "Rate 1550+ 安定 / Perf下限 1350〜1400+",
            "status": "active",
            "items": [
                "直近ABC（467〜487）未AC D〜Fを全回収し敗因をカルテ化",
                "緑・水Diff（800〜1599）の苦手ジャンルを集中穴埋め",
                "テンプレート安全化＋座標圧縮・lazy_segtree定番モノイド整備",
            ],
        },
        {
            "id": "phase-2",
            "phase": "Phase 2",
            "period": "2027年2月 〜 2027年3月末",
            "title": "年度内入青（Rate 1600）達成",
            "target": "Rate 1600（青色）到達 / ABC-F 再現性確立",
            "status": "upcoming",
            "items": [
                "青Diff（1600〜1850）を主戦場にF問題35〜45分完答の型を構築",
                "LCA/ダブリング・SCC縮約DAG・最短経路テンプレを実戦投入",
                "週1〜2回バチャ＋/similar で頻出弱点を3〜5問ずつ潰し込み",
            ],
        },
        {
            "id": "phase-3",
            "phase": "Phase 3",
            "period": "2027年4月 〜 2027年8月",
            "title": "青定着 & 青Diff上位（1750〜1999）完全定着",
            "target": "Rate 1800+ / 青Diff消化率 75%+",
            "status": "upcoming",
            "items": [
                "青Diff上位（1750〜1999）の複合典型を高速処理",
                "ARC-B/Cでアドホック考察力強化・ABC-G下位（1900〜2100）着手",
                "行列累乗・オイラーツアー・ACL文字列/フロー/2-SAT整備",
            ],
        },
        {
            "id": "phase-4",
            "phase": "Phase 4",
            "period": "2027年9月 〜 2027年12月末",
            "title": "入黄（Rate 2000）達成",
            "target": "Rate 2000（黄色）到達 / 安定 Perf 1900〜2150",
            "status": "upcoming",
            "items": [
                "黄Diff（2000〜2300）・ABC-G / ARC-C, D の実戦演習",
                "A〜Eを30分以内ノーペナで抜けてF/Gに70分残す時間配分",
                "HLD・全方位木DP・CHT・NTT/FPSなど上級ライブラリ整備",
            ],
        },
    ]

    return {
        "profile": {
            "user": user,
            "current_rating": 1469,
            "highest_rating": 1562,
            "weekly_hours_target_min": 15,
            "weekly_hours_target_max": 20,
            "weekly_hours_logged": 0.0,
            "week_label": "2026-12-09 〜 2026-12-15",
            "goal_blue_date": "2027-03-31",
            "goal_blue_rating": 1600,
            "goal_yellow_date": "2027-12-31",
            "goal_yellow_rating": 2000,
        },
        "roadmap": roadmap,
        "weekly_tasks": weekly_tasks,
        "library_tasks": [dict(x) for x in DEFAULT_LIBRARY_TASKS],
        "weakness_logs": weakness_logs,
        "updated_at_jst": datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST"),
    }


def load_or_init_dashboard_state(
    data_dir: Path,
    user: str,
    catalog: dict[str, dict[str, Any]],
    stats: dict[str, Any],
) -> dict[str, Any]:
    state_path = data_dir / "dashboard_state.json"
    ac_set = set(stats["ac_problems"].keys())
    attempted_set = stats["attempted_only"]

    if state_path.exists():
        state = load_json(state_path)
    else:
        state = build_default_dashboard_state(user, catalog, stats)

    # Auto-reconcile AC status and problem metadata without overwriting user notes
    changed = not state_path.exists()
    if "library_tasks" not in state or not isinstance(state.get("library_tasks"), list):
        state["library_tasks"] = [dict(x) for x in DEFAULT_LIBRARY_TASKS]
        changed = True
    for task in state.get("weekly_tasks", []):
        pid = task.get("problem_id")
        if pid:
            if pid in ac_set and not task.get("done"):
                task["done"] = True
                changed = True
            if pid in catalog and not task.get("url"):
                task["url"] = catalog[pid]["url"]
                changed = True

    for entry in state.get("weakness_logs", []):
        pid = entry.get("problem_id")
        if pid and pid in catalog:
            p = catalog[pid]
            if not entry.get("title") or entry.get("title") == pid:
                entry["title"] = p["title"]
                changed = True
            if entry.get("difficulty") is None and p["difficulty"] is not None:
                entry["difficulty"] = p["difficulty"]
                entry["color"] = p["color"]
                changed = True
            if not entry.get("url"):
                entry["url"] = p["url"]
                changed = True
        if pid and pid in ac_set and entry.get("status") != "AC済":
            entry["status"] = "AC済"
            changed = True
        elif pid and pid in attempted_set and entry.get("status") == "Unsolved":
            entry["status"] = "Attempted"
            changed = True

    if changed:
        state["updated_at_jst"] = datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST")
        save_json(state_path, state)
    return state

def build_blue_to_yellow_roadmap(current_rating: int, highest_rating: int) -> list[dict[str, Any]]:
    """青(1600)→黄(2000) 専用4段階ロードマップ。現在レートに応じてstatusを自動判定する。"""
    r = max(0, int(current_rating or 0))
    h = max(r, int(highest_rating or 0))

    def st(lo: int, hi: int) -> str:
        if r >= hi:
            return "completed"
        if h >= 1600 and r >= lo:
            return "active"
        if h < 1600 and lo == 1600:
            return "upcoming"
        return "upcoming"

    # Ensure exactly one active stage when rating >= 1600 and < 2000
    s1 = "completed" if r >= 1700 else ("active" if h >= 1600 else "upcoming")
    s2 = "completed" if r >= 1850 else ("active" if (h >= 1600 and 1700 <= r < 1850) else "upcoming")
    s3 = "completed" if r >= 1950 else ("active" if (h >= 1600 and 1850 <= r < 1950) else "upcoming")
    s4 = "completed" if r >= 2000 else ("active" if (h >= 1600 and 1950 <= r < 2000) else "upcoming")

    return [
        {
            "id": "y-stage-1",
            "phase": "Stage 1",
            "period": "Rate 1600 〜 1700",
            "title": "青定着 & A〜E 30分ノーペナ安定化",
            "target": "下限 Perf 1600+ / ABC-Eまで30分以内・青下位(1600–1750)即解",
            "status": s1,
            "items": [
                "A〜Eの実装ミス・コーナーケースWAをゼロにし、F/Gに65分以上残す時間配分を定着",
                "青下位Diff（1600〜1750）の典型（遅延セグ木・木DP・最短路拡張・二部探索×判定）を15〜25分で完答",
                "ARC-A/Bの貪欲・構築・偶奇/不変量考察を週2〜3問こなし、初見考察の初速を上げる",
            ],
        },
        {
            "id": "y-stage-2",
            "phase": "Stage 2",
            "period": "Rate 1700 〜 1850",
            "title": "青上位（1750〜1999）複合典型とARC-B/C突破",
            "target": "安定 Perf 1750〜1900 / ABC-F 再現率70%+",
            "status": s2,
            "items": [
                "青上位Diff（1750〜1999）を主戦場に、データ構造×DP・グラフ縮約（SCC/2-SAT）・オイラーツアーを自在に運用",
                "全方位木DP・行列累乗・包除原理・寄与分解（主客転倒）をノーヒントで立てる訓練",
                "バチャ模擬戦（入青〜入黄セット＋自作初見問題）で初見の複合問題への対応力を鍛える",
            ],
        },
        {
            "id": "y-stage-3",
            "phase": "Stage 3",
            "period": "Rate 1850 〜 1950",
            "title": "黄入門（2000〜2150）& ABC-G / ARC-C 攻略",
            "target": "Perf 1950〜2100 連発 / ABC-G下位・ARC-C完答",
            "status": s3,
            "items": [
                "ABC-G下位（1900〜2150）とARC-Cを重点演習し、状態削減・単調性・フロー/燃やす埋める帰着を習得",
                "HLD（重軽分解）・Convex Hull Trick・Z-algorithm/Suffix Array・Mo's Algorithm を実戦投入",
                "本番で「15分詰まったら別アプローチへ切り替える」撤退・言い換え判断を徹底",
            ],
        },
        {
            "id": "y-stage-4",
            "phase": "Stage 4",
            "period": "Rate 1950 〜 2000+",
            "title": "入黄（Rate 2000）達成 & 黄コーダー定着",
            "target": "Rate 2000（黄色）到達 / 安定 Perf 2000+",
            "status": s4,
            "items": [
                "黄Diff（2000〜2300）の演習＋FPS/NTT・Alien DP・連結成分DPなど上級典型をカバー",
                "ABC 6完早解き（〜55分）＋G問題45分集中で安定して黄Perf（2000〜2200）を出す型を完成",
                "全コンテスト振り返り＆自作初見バチャで弱点ジャンルを完全にゼロ化",
            ],
        },
    ]


def sync_profile_rating_from_history(
    state: dict[str, Any],
    user: str,
    cache_dir: Path,
    data_dir: Path,
    explicit_new_rating: int | None = None,
) -> bool:
    """history_<user>.json の最新Ratedコンテスト結果から profile.current_rating / highest_rating とロードマップ進捗を自動更新する。"""
    prof = state.setdefault("profile", {})
    changed = False

    history_path = cache_dir / f"history_{user}.json"
    hist_list = load_json(history_path) if history_path.exists() else []
    rated_entries = [
        h for h in (hist_list if isinstance(hist_list, list) else [])
        if isinstance(h, dict) and h.get("IsRated") and h.get("NewRating") is not None
    ]

    latest_rate: int | None = None
    max_rate: int | None = None
    latest_cname = ""
    latest_delta: int | None = None

    if rated_entries:
        try:
            # Sort by EndTime if present, preserving list order otherwise
            last_h = rated_entries[-1]
            latest_rate = int(last_h["NewRating"])
            old_r = int(last_h.get("OldRating") or latest_rate)
            latest_delta = latest_rate - old_r
            latest_cname = str(last_h.get("ContestName") or last_h.get("ContestScreenName") or "")
            max_rate = max(int(h["NewRating"]) for h in rated_entries)
        except Exception:
            latest_rate = None

    if explicit_new_rating is not None and int(explicit_new_rating) > 0:
        exp_r = int(explicit_new_rating)
        if latest_rate is None or exp_r != latest_rate:
            latest_rate = exp_r
        max_rate = max(int(max_rate or 0), exp_r)

    if latest_rate is not None and latest_rate > 0:
        if int(prof.get("current_rating") or 0) != latest_rate:
            prof["current_rating"] = latest_rate
            changed = True
        new_high = max(int(prof.get("highest_rating") or 0), int(max_rate or latest_rate), latest_rate)
        if int(prof.get("highest_rating") or 0) != new_high:
            prof["highest_rating"] = new_high
            changed = True
        if latest_cname and prof.get("latest_contest_name") != latest_cname:
            prof["latest_contest_name"] = latest_cname
            changed = True
        if latest_delta is not None and prof.get("latest_rating_delta") != latest_delta:
            prof["latest_rating_delta"] = latest_delta
            changed = True

    cur_r = int(prof.get("current_rating") or 0)
    high_r = max(cur_r, int(prof.get("highest_rating") or 0))

    # Dynamically update overall roadmap statuses based on rating
    roadmap = state.get("roadmap")
    if isinstance(roadmap, list) and len(roadmap) >= 4:
        if cur_r >= 2000:
            new_statuses = ["completed", "completed", "completed", "completed"]
        elif cur_r >= 1800:
            new_statuses = ["completed", "completed", "completed", "active"]
        elif high_r >= 1600 or cur_r >= 1600:
            new_statuses = ["completed", "completed", "active", "upcoming"]
        elif cur_r >= 1550:
            new_statuses = ["completed", "active", "upcoming", "upcoming"]
        else:
            new_statuses = ["active", "upcoming", "upcoming", "upcoming"]
        for idx, st_val in enumerate(new_statuses):
            if roadmap[idx].get("status") != st_val:
                roadmap[idx]["status"] = st_val
                changed = True

    # Attach/refresh Blue->Yellow dedicated roadmap
    new_yellow_rm = build_blue_to_yellow_roadmap(cur_r, high_r)
    if state.get("roadmap_yellow") != new_yellow_rm:
        state["roadmap_yellow"] = new_yellow_rm
        changed = True

    if changed:
        state["updated_at_jst"] = datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST")
        save_json(data_dir / "dashboard_state.json", state)
    return changed



def fetch_or_load_contests(
    cache_dir: Path, force_refresh: bool = False, offline: bool = False
) -> list[dict[str, Any]]:
    contests_path = cache_dir / "contests.json"
    if offline:
        return load_json(contests_path) if contests_path.exists() else []


def fetch_or_load_user_history(
    user: str, cache_dir: Path, force_refresh: bool = False, offline: bool = False
) -> list[dict[str, Any]]:
    history_path = cache_dir / f"history_{user}.json"
    if offline:
        return load_json(history_path) if history_path.exists() else []
    if force_refresh or not is_cache_fresh(history_path, 900):
        url = f"https://atcoder.jp/users/{quote(user)}/history/json"
        print(f"[sync] Fetching AtCoder user history ({user}) ...", file=sys.stderr)
        try:
            req = Request(url, headers={"User-Agent": "AtCoderCoach/2.27.0 (+https://github.com/kuro00128/atcoder-coach)"})
            with urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, list):
                save_json(history_path, data)
                return data
        except Exception as exc:
            print(f"[warn] Failed to fetch AtCoder user history ({exc}); using cache.", file=sys.stderr)
    return load_json(history_path) if history_path.exists() else []


def compute_bayesian_practice_profile(
    catalog: dict[str, dict[str, Any]],
    stats: dict[str, Any],
    data_dir: Path | None = None,
    tag_map: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """階層ベイズ（正規-正規共役更新）で、
    (A) コンテスト本番中の自力戦績（時間外Upsolveを完全除外）と
    (B) このコーチシステム内で解いている問題の解かれ具合（バチャ・今日のプラン・レビュー・体感投票・苦手カルテ）
    の2つの純粋な自力実戦データを主軸に、コンテスト系列別(ABC/ARC/AGC/他)＆分野別(6分野)の
    最適出題オフセットを算出する。査定Diff自体は一切変更しない。
    符号規約: 正(+)=得意なので高めDiffを出題 / 負(-)=苦手なので低めDiffで無理なく練習。
    """
    ac_map = stats.get("ac_problems") or {}
    att_set = stats.get("attempted_only") or set()
    ddir = data_dir or (REPO_ROOT / "data")
    cdir = ddir / "cache"
    tmap = tag_map if tag_map is not None else load_merged_problem_tags(ddir)
    topic_keys = ("dp", "ds", "graph", "math", "adhoc", "special")

    def _p75(vals: list[int]) -> float | None:
        if not vals:
            return None
        sv = sorted(vals)
        idx = min(len(sv) - 1, int(round(0.75 * (len(sv) - 1))))
        return float(sv[idx])

    def _pid_series(pid_l: str, fallback: str | None = None) -> str:
        s = (catalog.get(pid_l) or {}).get("series") or fallback or ""
        s = str(s).strip().lower()
        if s in {"abc", "arc", "agc"}:
            return s
        if pid_l.startswith("abc"):
            return "abc"
        if pid_l.startswith("arc"):
            return "arc"
        if pid_l.startswith("agc"):
            return "agc"
        return "other"

    def _pid_topics(pid_l: str) -> list[str]:
        return [fk for fk in topic_keys if problem_matches_focus(pid_l, fk, tmap)]

    # --- Extract strictly In-Contest (non-Upsolve) performance from contests.json + submissions_*.json ---
    in_contest_ac: dict[str, int] = {}
    in_contest_fail: dict[str, int] = {}
    contest_ac_set: dict[str, set[str]] = defaultdict(set)
    contest_att_set: dict[str, set[str]] = defaultdict(set)
    contest_start: dict[str, int] = {}
    try:
        c_path = cdir / "contests.json"
        sub_files = sorted(cdir.glob("submissions_*.json"))
        if c_path.exists() and sub_files:
            contests_raw = load_json(c_path)
            cmap = {
                str(c["id"]): (int(c.get("start_epoch_second") or 0), int(c.get("duration_second") or 0))
                for c in (contests_raw if isinstance(contests_raw, list) else [])
                if isinstance(c, dict) and c.get("id")
            }
            subs_raw = load_json(sub_files[0])
            for s in (subs_raw if isinstance(subs_raw, list) else []):
                if not isinstance(s, dict):
                    continue
                cid = str(s.get("contest_id") or "")
                pid_l = str(s.get("problem_id") or "").lower()
                ep = int(s.get("epoch_second") or 0)
                res = str(s.get("result") or "")
                if cid in cmap and pid_l:
                    st_ep, dur_sec = cmap[cid]
                    if st_ep > 0 and dur_sec > 0 and st_ep <= ep <= st_ep + dur_sec:
                        contest_start[cid] = st_ep
                        contest_att_set[cid].add(pid_l)
                        if res == "AC":
                            if pid_l not in in_contest_ac or ep < in_contest_ac[pid_l]:
                                in_contest_ac[pid_l] = ep
                            contest_ac_set[cid].add(pid_l)
            for cid, pids in contest_att_set.items():
                st_ep = contest_start.get(cid, 0)
                for pid_l in pids:
                    if pid_l not in in_contest_ac:
                        if pid_l not in in_contest_fail or st_ep > in_contest_fail[pid_l]:
                            in_contest_fail[pid_l] = st_ep
    except Exception:
        pass

    # Compute recent ABC in-contest reference ceiling (average of top solved diff over last 20 rated/participated ABCs)
    recent_abc_cids = sorted([c for c in contest_start if c.startswith("abc")], key=lambda c: contest_start[c], reverse=True)[:20]
    abc_contest_maxes = []
    for cid in recent_abc_cids:
        ds = [int(catalog[p]["difficulty"]) for p in contest_ac_set[cid] if p in catalog and catalog[p].get("difficulty") is not None]
        if ds:
            abc_contest_maxes.append(max(ds))
    abc_in_contest_ref = (sum(abc_contest_maxes) / len(abc_contest_maxes)) if abc_contest_maxes else 1300.0

    # --- Layer 1: Weak Prior (strictly conservative on ARC/AGC; gently zero-centered on topics) ---
    tagged_ac_diffs = [
        int(catalog[pid]["difficulty"])
        for pid in ac_map
        if pid in catalog
        and catalog[pid].get("difficulty") is not None
        and any(problem_matches_focus(pid, fk, tmap) for fk in topic_keys)
    ]
    tagged_ref = _p75(tagged_ac_diffs) or 1650.0

    # --- Layer 2: Pure Self-Solve Evidence (In-Contest + Coach-System Live Data; NO Upsolve inflation) ---
    ser_wy: dict[str, float] = defaultdict(float)
    ser_w: dict[str, float] = defaultdict(float)
    ser_n: dict[str, int] = defaultdict(int)
    top_wy: dict[str, float] = defaultdict(float)
    top_w: dict[str, float] = defaultdict(float)
    top_n: dict[str, int] = defaultdict(int)
    source_counts: dict[str, int] = {
        "vcon": 0,
        "daily_plan": 0,
        "diff_feedback": 0,
        "review_queue": 0,
        "contest_reviews": 0,
        "weakness_logs": 0,
        "weekly_tasks": 0,
        "in_contest": 0,
    }

    def _add_obs(pid_l: str, y_val: float, weight: float, source_key: str, extra_topics: list[str] | None = None, ser_hint: str | None = None) -> None:
        if weight <= 0.0:
            return
        y_c = max(-350.0, min(260.0, float(y_val)))
        ser = _pid_series(pid_l, ser_hint)
        ser_wy[ser] += weight * y_c
        ser_w[ser] += weight
        ser_n[ser] += 1
        topics = _pid_topics(pid_l)
        if extra_topics:
            for et in extra_topics:
                if et in topic_keys and et not in topics:
                    topics.append(et)
        for fk in topics:
            top_wy[fk] += weight * y_c
            top_w[fk] += weight
            top_n[fk] += 1
        source_counts[source_key] = source_counts.get(source_key, 0) + 1

    def _add_series_only_obs(ser: str, y_val: float, weight: float, source_key: str) -> None:
        if weight <= 0.0:
            return
        y_c = max(-350.0, min(260.0, float(y_val)))
        ser_wy[ser] += weight * y_c
        ser_w[ser] += weight
        ser_n[ser] += 1
        source_counts[source_key] = source_counts.get(source_key, 0) + 1

    # 2a. Virtual Contest history (data/vcon_history.json) — primary coach self-solve data
    try:
        vh_path = ddir / "vcon_history.json"
        if vh_path.exists():
            vh_list = load_json(vh_path)
            if isinstance(vh_list, list):
                for idx, entry in enumerate(vh_list[:30]):
                    if not isinstance(entry, dict):
                        continue
                    decay = 0.88 ** idx
                    for pr in (entry.get("problems") or []):
                        if not isinstance(pr, dict):
                            continue
                        pid_l = str(pr.get("id") or pr.get("problem_id") or "").lower()
                        if not pid_l:
                            continue
                        res = str(pr.get("result") or "").upper()
                        wa = int(pr.get("wa") or 0)
                        was_ac = bool(pr.get("was_already_ac"))
                        w_base = (0.55 if was_ac else 1.6) * decay
                        if res == "AC":
                            if wa == 0:
                                _add_obs(pid_l, 135.0, w_base, "vcon")
                            elif wa == 1:
                                _add_obs(pid_l, 20.0, w_base * 0.85, "vcon")
                            else:
                                _add_obs(pid_l, -65.0, w_base * 0.9, "vcon")
                        elif res in {"WA", "TLE", "RE", "未AC", "UNSOLVED", "ATTEMPTED", "FAIL"}:
                            _add_obs(pid_l, -185.0, w_base, "vcon")
    except Exception:
        pass

    # 2b. Difficulty felt feedback (data/diff_feedback.json)
    try:
        fb_map = load_diff_feedback(ddir)
        for pid_k, fb_v in (fb_map.items() if isinstance(fb_map, dict) else []):
            if not isinstance(fb_v, dict):
                continue
            pid_l = str(pid_k).lower()
            felt = fb_v.get("felt_diff")
            base = fb_v.get("base_diff")
            if base is None and pid_l in catalog:
                base = catalog[pid_l].get("difficulty")
            if felt is not None and base is not None:
                felt_delta = float(base) - float(felt)
                _add_obs(pid_l, felt_delta, 1.35, "diff_feedback", ser_hint=fb_v.get("series"))
    except Exception:
        pass

    # 2c. Review queue (data/review_queue.json)
    try:
        rq_path = ddir / "review_queue.json"
        if rq_path.exists():
            rq_list = load_json(rq_path)
            if isinstance(rq_list, list):
                for idx, item in enumerate(rq_list[:40]):
                    if not isinstance(item, dict):
                        continue
                    pid_l = str(item.get("problem_id") or "").lower()
                    if not pid_l:
                        continue
                    cat = str(item.get("category") or "")
                    done_mult = 0.45 if str(item.get("status") or "") == "done" else 1.0
                    decay = 0.94 ** idx
                    if cat == "未AC":
                        _add_obs(pid_l, -135.0, 1.0 * done_mult * decay, "review_queue")
                    elif cat == "苦戦AC":
                        _add_obs(pid_l, -65.0, 0.8 * done_mult * decay, "review_queue")
                    elif cat == "時間超過AC":
                        _add_obs(pid_l, -45.0, 0.7 * done_mult * decay, "review_queue")
    except Exception:
        pass

    # 2d. Contest AI code reviews (data/contest_reviews.json)
    try:
        cr_path = ddir / "contest_reviews.json"
        if cr_path.exists():
            cr_obj = load_json(cr_path)
            for _cid_k, cval in (cr_obj.items() if isinstance(cr_obj, dict) else []):
                if not isinstance(cval, dict):
                    continue
                pr_map = cval.get("problem_reviews") or {}
                for pid_k, r in (pr_map.items() if isinstance(pr_map, dict) else []):
                    if not isinstance(r, dict):
                        continue
                    pid_l = str(pid_k).lower()
                    ctags = [str(t) for t in (r.get("cause_tags") or [])]
                    extra_t = ["adhoc"] if "考察漏れ" in ctags else []
                    if r.get("verdict") == "AC" and "特に無し" in ctags and not r.get("wa_to_ac"):
                        _add_obs(pid_l, 115.0, 1.2, "contest_reviews")
                    elif r.get("wa_to_ac"):
                        _add_obs(pid_l, -60.0, 1.0, "contest_reviews", extra_topics=extra_t)
                    elif any(t in ctags for t in ("考察漏れ", "実装バグ", "コーナーケース")):
                        _add_obs(pid_l, -140.0, 1.25, "contest_reviews", extra_topics=extra_t)
    except Exception:
        pass

    # 2e. Coach dashboard state (weakness_logs + weekly_tasks)
    try:
        st_path = ddir / "dashboard_state.json"
        if st_path.exists():
            st_obj = load_json(st_path)
            for idx, wl in enumerate((st_obj.get("weakness_logs") or [])[:45]):
                if not isinstance(wl, dict):
                    continue
                pid_l = str(wl.get("problem_id") or "").lower()
                if not pid_l:
                    continue
                tags = [str(t) for t in (wl.get("tags") or [])]
                st_txt = str(wl.get("status") or "")
                decay = 0.94 ** idx
                extra_t = ["adhoc"] if "考察漏れ" in tags else []
                if "未AC" in st_txt:
                    _add_obs(pid_l, -125.0, 0.95 * decay, "weakness_logs", extra_topics=extra_t)
                else:
                    _add_obs(pid_l, -50.0, 0.65 * decay, "weakness_logs", extra_topics=extra_t)
            for wt in (st_obj.get("weekly_tasks") or []):
                if not isinstance(wt, dict) or not wt.get("done"):
                    continue
                pid_l = str(wt.get("problem_id") or "").lower()
                if pid_l:
                    _add_obs(pid_l, 80.0, 0.85, "weekly_tasks")
    except Exception:
        pass

    # 2f. Daily Plan completion & SR ratings (data/daily_plan.json: plans[date].items)
    try:
        dp_path = ddir / "daily_plan.json"
        if dp_path.exists():
            dp_obj = load_json(dp_path)
            plans_dict = (dp_obj.get("plans") or {}) if isinstance(dp_obj, dict) else {}
            plan_dates = sorted(plans_dict.keys(), reverse=True)[:14]
            seen_dp_pids: set[str] = set()
            for d_idx, d_key in enumerate(plan_dates):
                day_plan = plans_dict.get(d_key) or {}
                if not isinstance(day_plan, dict):
                    continue
                decay = 0.90 ** d_idx
                for it in (day_plan.get("items") or []):
                    if not isinstance(it, dict):
                        continue
                    pid_l = str(it.get("problem_id") or it.get("id") or "").lower()
                    if not pid_l or pid_l in seen_dp_pids:
                        continue
                    sr = str(it.get("sr_rating") or "").strip().lower()
                    is_done = bool(it.get("done"))
                    is_reac = str(it.get("kind") or "") == "reac"
                    w_mult = 0.7 if is_reac else 1.15
                    if sr == "easy":
                        _add_obs(pid_l, 145.0, 1.25 * w_mult * decay, "daily_plan")
                        seen_dp_pids.add(pid_l)
                    elif sr == "good":
                        _add_obs(pid_l, 85.0, 1.0 * w_mult * decay, "daily_plan")
                        seen_dp_pids.add(pid_l)
                    elif sr == "hard":
                        _add_obs(pid_l, -75.0, 1.1 * w_mult * decay, "daily_plan")
                        seen_dp_pids.add(pid_l)
                    elif sr == "again":
                        _add_obs(pid_l, -155.0, 1.25 * w_mult * decay, "daily_plan")
                        seen_dp_pids.add(pid_l)
                    elif is_done:
                        _add_obs(pid_l, 90.0, 0.95 * w_mult * decay, "daily_plan")
                        seen_dp_pids.add(pid_l)
                    elif pid_l in att_set:
                        _add_obs(pid_l, -125.0, 1.05 * decay, "daily_plan")
                        seen_dp_pids.add(pid_l)
    except Exception:
        pass

    # 2g. Strictly In-Contest performance (NO Upsolve!): recent in-contest ACs, in-contest fails, and 0-AC contests
    try:
        # Recent in-contest ACs (top 20 most recent with Diff >= 1000)
        ic_ac_sorted = sorted(
            [(ep, pid_l, int(catalog[pid_l]["difficulty"])) for pid_l, ep in in_contest_ac.items() if pid_l in catalog and catalog[pid_l].get("difficulty") is not None and int(catalog[pid_l]["difficulty"]) >= 1000],
            reverse=True,
        )[:20]
        for idx, (_ep, pid_l, diff_v) in enumerate(ic_ac_sorted):
            decay = 0.92 ** idx
            # Relative to recent ABC in-contest reference
            rel_y = max(-100.0, min(160.0, (diff_v - abc_in_contest_ref) * 0.45 + 65.0))
            _add_obs(pid_l, rel_y, 0.75 * decay, "in_contest")

        # Recent in-contest failures (submitted during contest but failed to AC)
        ic_fail_sorted = sorted(
            [(ep, pid_l) for pid_l, ep in in_contest_fail.items() if pid_l in catalog],
            reverse=True,
        )[:20]
        for idx, (_ep, pid_l) in enumerate(ic_fail_sorted):
            decay = 0.92 ** idx
            _add_obs(pid_l, -150.0, 0.85 * decay, "in_contest")

        # Explicit 0-AC contest penalty (especially impactful for ARC/AGC where 0-AC occurs)
        for ser_k in ("arc", "agc", "abc"):
            ser_cids = sorted([c for c in contest_start if c.startswith(ser_k)], key=lambda c: contest_start[c], reverse=True)[:10]
            for idx, cid in enumerate(ser_cids):
                if len(contest_ac_set[cid]) == 0:
                    decay = 0.88 ** idx
                    _add_series_only_obs(ser_k, -320.0, 1.5 * decay, "in_contest")
    except Exception:
        pass

    # --- Posterior Computation: Series (ABC / ARC / AGC / other) ---
    # Conservative ad-hoc priors for ARC (-250) and AGC (-400) until in-contest/coach self-solves prove otherwise
    series_cfg = {
        "abc": (0.0, 10.0, -75, 100),
        "arc": (-250.0, 4.5, -450, 100),
        "agc": (-400.0, 4.0, -500, 50),
        "other": (-150.0, 4.5, -300, 150),
    }
    series_deltas: dict[str, int] = {}
    series_meta: dict[str, dict[str, Any]] = {}
    for ser_k, (prior_mu, coach_tau, lo_b, hi_b) in series_cfg.items():
        if ser_k == "other":
            s_ic_ac = [
                int(catalog[pid]["difficulty"])
                for pid in in_contest_ac
                if pid in catalog and catalog[pid].get("series") not in {"abc", "arc", "agc"} and catalog[pid].get("difficulty") is not None
            ]
            s_ic_fail = sum(1 for pid in in_contest_fail if pid in catalog and catalog[pid].get("series") not in {"abc", "arc", "agc"})
        else:
            s_ic_ac = [
                int(catalog[pid]["difficulty"])
                for pid in in_contest_ac
                if pid in catalog and catalog[pid].get("series") == ser_k and catalog[pid].get("difficulty") is not None
            ]
            s_ic_fail = sum(1 for pid in in_contest_fail if pid in catalog and catalog[pid].get("series") == ser_k)

        cw = ser_w.get(ser_k, 0.0)
        cwy = ser_wy.get(ser_k, 0.0)
        post_mean = (coach_tau * prior_mu + cwy) / (coach_tau + cw)
        val = int(round(post_mean))
        val = max(lo_b, min(hi_b, val))
        series_deltas[ser_k] = val
        series_meta[ser_k] = {
            "delta": val,
            "prior_delta": int(round(prior_mu)),
            "coach_samples": ser_n.get(ser_k, 0),
            "coach_weight": round(cw, 2),
            "coach_mean": round(cwy / cw, 1) if cw > 0 else None,
            "in_contest_ac": len(s_ic_ac),
            "in_contest_fail": s_ic_fail,
            "in_contest_p75": round(_p75(s_ic_ac)) if s_ic_ac else None,
        }

    # --- Posterior Computation: 6 Genres (very weak prior + pure self-solve/coach Bayesian update) ---
    topic_deltas: dict[str, int] = {}
    topic_meta: dict[str, dict[str, Any]] = {}
    coach_tau_t = 3.5
    hist_tau_t = 35.0  # weak prior so Upsolve history never dominates coach self-solve results
    for fk in topic_keys:
        t_ac = [
            int(catalog[pid]["difficulty"])
            for pid in ac_map
            if pid in catalog and catalog[pid].get("difficulty") is not None and problem_matches_focus(pid, fk, tmap)
        ]
        t_ic_ac = sum(1 for pid in in_contest_ac if pid in catalog and problem_matches_focus(pid, fk, tmap))
        t_ic_fail = sum(1 for pid in in_contest_fail if pid in catalog and problem_matches_focus(pid, fk, tmap))
        t_p75 = _p75(t_ac)
        n_t = len(t_ac)
        if t_p75 is not None and n_t >= 3:
            emp_delta = float(t_p75 - tagged_ref)
            prior_mu = (hist_tau_t * 0.0 + n_t * emp_delta) / (hist_tau_t + n_t)
            prior_mu = max(-75.0, min(75.0, prior_mu))
        else:
            prior_mu = 0.0

        cw = top_w.get(fk, 0.0)
        cwy = top_wy.get(fk, 0.0)
        post_mean = (coach_tau_t * prior_mu + cwy) / (coach_tau_t + cw)
        val = int(round(post_mean))
        val = max(-250, min(225, val))
        topic_deltas[fk] = val
        topic_meta[fk] = {
            "label": FOCUS_MODES[fk]["short_label"],
            "delta": val,
            "prior_delta": int(round(prior_mu)),
            "coach_samples": top_n.get(fk, 0),
            "coach_weight": round(cw, 2),
            "coach_mean": round(cwy / cw, 1) if cw > 0 else None,
            "in_contest_ac": t_ic_ac,
            "in_contest_fail": t_ic_fail,
            "p75_diff": round(t_p75) if t_p75 is not None else None,
        }

    total_coach_events = sum(source_counts.values())
    return {
        "series_deltas": series_deltas,
        "topic_deltas": topic_deltas,
        "series_meta": series_meta,
        "topic_meta": topic_meta,
        "abc_in_contest_ref": round(abc_in_contest_ref),
        "tagged_p75_diff": round(tagged_ref),
        "coach_total_events": total_coach_events,
        "coach_sources": source_counts,
        # Backward-compatible summary keys (positive magnitude of downward cushion)
        "arc": max(0, -series_deltas.get("arc", -250)),
        "agc": max(0, -series_deltas.get("agc", -400)),
    }


def compute_adaptive_adhoc_offsets(
    catalog: dict[str, dict[str, Any]],
    stats: dict[str, Any],
    data_dir: Path | None = None,
    tag_map: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Backward-compatible alias returning the full Bayesian practice profile."""
    return compute_bayesian_practice_profile(catalog, stats, data_dir=data_dir, tag_map=tag_map)


def _problem_bayesian_diff_delta(
    p: dict[str, Any],
    tag_map: dict[str, list[str]] | None = None,
    bayes_profile: dict[str, Any] | None = None,
) -> int:
    """問題ごとの階層ベイズ出題シフト量（+なら高めを出題、-なら低めを出題）。査定Diff自体は変えない。"""
    if not bayes_profile:
        s = str(p.get("series") or "").strip().lower()
        return -200 if s == "arc" else (-350 if s == "agc" else 0)
    ser = str(p.get("series") or "").strip().lower()
    s_key = ser if ser in {"abc", "arc", "agc"} else "other"
    s_delta = int((bayes_profile.get("series_deltas") or {}).get(s_key, 0))

    t_deltas_map = bayes_profile.get("topic_deltas") or {}
    t_vals: list[int] = []
    if tag_map:
        pid_l = str(p.get("id") or "").lower()
        for fk in ("dp", "ds", "graph", "math", "adhoc", "special"):
            if problem_matches_focus(pid_l, fk, tag_map) and fk in t_deltas_map:
                t_vals.append(int(t_deltas_map[fk]))
    t_delta = int(round(sum(t_vals) / len(t_vals))) if t_vals else 0
    return max(-500, min(300, s_delta + t_delta))


FOCUS_MODES: dict[str, dict[str, Any]] = {
    "balanced": {
        "id": "balanced",
        "label": "バランス（通常）",
        "short_label": "バランス",
        "tags": [],
    },
    "dp": {
        "id": "dp",
        "label": "DP特化",
        "short_label": "DP",
        "tags": ["DP", "区間DP", "bitDP", "木DP", "期待値DP", "桁DP", "挿入DP", "高速化DP"],
    },
    "ds": {
        "id": "ds",
        "label": "データ構造・クエリ特化",
        "short_label": "データ構造",
        "tags": ["データ構造", "セグ木", "遅延セグ木", "BIT", "座標圧縮", "オフラインクエリ"],
    },
    "graph": {
        "id": "graph",
        "label": "グラフ・木・フロー特化",
        "short_label": "グラフ・木",
        "tags": ["グラフ", "木", "最短経路", "SCC", "LCA", "オイラーツアー", "フロー", "UnionFind"],
    },
    "math": {
        "id": "math",
        "label": "数え上げ・数学特化",
        "short_label": "数え上げ・数学",
        "tags": ["数え上げ", "数学", "組み合わせ", "包除原理", "主客転倒", "期待値", "整数論"],
    },
    "adhoc": {
        "id": "adhoc",
        "label": "考察・貪欲・構築特化",
        "short_label": "考察・構築",
        "tags": ["考察", "貪欲", "構築", "二分探索", "逆順操作", "ゲーム"],
    },
    "special": {
        "id": "special",
        "label": "文字列・ビット・幾何特化",
        "short_label": "文字列・ビット・幾何",
        "tags": ["文字列", "Trie", "RollingHash", "ビット演算", "XOR", "幾何"],
    },
}


def normalize_focus_mode(focus: str | None) -> str:
    key = str(focus or "balanced").strip().lower()
    return key if key in FOCUS_MODES else "balanced"


def load_problem_tags(data_dir: Path) -> dict[str, list[str]]:
    path = data_dir / "problem_tags.json"
    if not path.exists():
        return {}
    try:
        data = load_json(path)
        if isinstance(data, dict):
            return {str(k).lower(): [str(t) for t in v] for k, v in data.items() if isinstance(v, list)}
    except Exception:
        pass
    return {}


def load_merged_problem_tags(data_dir: Path) -> dict[str, list[str]]:
    """Merge data/problem_tags.json with problem_ids+tags from data/pattern_book.json."""
    merged: dict[str, list[str]] = {}
    for pid, tags in load_problem_tags(data_dir).items():
        merged[pid] = list(dict.fromkeys(str(t).strip() for t in tags if str(t).strip()))

    pat_path = data_dir / "pattern_book.json"
    if pat_path.exists():
        try:
            pats = load_json(pat_path)
            if isinstance(pats, list):
                for entry in pats:
                    ptags = [str(t).strip() for t in (entry.get("tags") or []) if str(t).strip()]
                    if not ptags:
                        continue
                    for raw_pid in entry.get("problem_ids") or []:
                        pid = str(raw_pid).strip().lower()
                        if not pid:
                            continue
                        cur = merged.setdefault(pid, [])
                        for t in ptags:
                            if t not in cur:
                                cur.append(t)
        except Exception:
            pass
    return merged



def toggle_problem_tag(data_dir: Path, problem_id: str, tag: str) -> tuple[list[str], dict[str, list[str]]]:
    """Toggle a single tag on problem_id in data/problem_tags.json and return (updated_tags, merged_map)."""
    pid = str(problem_id or "").strip().lower()
    t = str(tag or "").strip()
    if pid and t:
        raw_map = load_problem_tags(data_dir)
        cur = list(raw_map.get(pid) or [])
        if t in cur:
            cur = [x for x in cur if x != t]
        else:
            cur.append(t)
        if cur:
            raw_map[pid] = cur
        else:
            raw_map.pop(pid, None)
        save_json(data_dir / "problem_tags.json", dict(sorted(raw_map.items())))
    merged = load_merged_problem_tags(data_dir)
    return merged.get(pid, []), merged


def upsert_problem_tags(data_dir: Path, problem_id: str, new_tags: list[str]) -> dict[str, list[str]]:
    """Persist new genre tags for problem_id into data/problem_tags.json and return merged map."""
    pid = str(problem_id or "").strip().lower()
    cleaned = [str(t).strip() for t in (new_tags or []) if str(t).strip()]
    if pid and cleaned:
        raw_map = load_problem_tags(data_dir)
        cur = raw_map.setdefault(pid, [])
        changed = False
        for t in cleaned:
            if t not in cur:
                cur.append(t)
                changed = True
        if changed:
            save_json(data_dir / "problem_tags.json", dict(sorted(raw_map.items())))
    return load_merged_problem_tags(data_dir)


def problem_matches_focus(problem_id: str, focus: str, tag_map: dict[str, list[str]]) -> list[str]:
    fk = normalize_focus_mode(focus)
    if fk == "balanced":
        return []
    target_tags = set(FOCUS_MODES[fk]["tags"])
    ptags = tag_map.get(str(problem_id or "").lower(), [])
    return [t for t in ptags if t in target_tags]


DEFAULT_PATTERN_BOOK: list[dict[str, Any]] = [
    {
        "id": "pat-slope-median",
        "trigger": "Σ|x - a_i| の最小化・動的な中央値クエリ",
        "pattern": "中央値（偶数時は左側）で最小。2本の priority_queue（Slope Trick）または座圧＋ACL segtree::max_right(ラムダ版) で O(Q log Q)",
        "tags": ["データ構造", "貪欲", "二分探索"],
        "problem_ids": ["abc127_f"],
        "created_at": "2026-12-09",
    },
    {
        "id": "pat-manhattan-xy",
        "trigger": "グリッド上の全ペアのマンハッタン距離総和・独立したx,yコスト",
        "pattern": "x座標とy座標を完全に独立分解し、距離 d のペア数 × 残りマスの組合せ nCr を1次元和で O(N+M) 計算",
        "tags": ["数学", "数え上げ", "組み合わせ"],
        "problem_ids": ["abc127_e"],
        "created_at": "2026-12-09",
    },
    {
        "id": "pat-euler-tour-depth",
        "trigger": "木の部分木クエリ＋深さ条件（根からの距離 d にある頂点数）",
        "pattern": "オイラーツアー（in[v], out[v]）で部分木を連続区間に変換し、深さごとの in 時刻配列を二分探索して O(log N) で回答",
        "tags": ["木", "オイラーツアー", "二分探索"],
        "problem_ids": ["abc202_e"],
        "created_at": "2026-12-09",
    },
    {
        "id": "pat-xor-construct",
        "trigger": "0〜2^M-1 の順列・2個ずつのペアで区間XORがすべて K になる構築",
        "pattern": "0〜2^M-1 の全要素XORは M>=2 で 0。K を挟んで対称配置 `[rest, K, rev(rest), K]` で構築（M=0,1 のコーナーケースを先に分岐）",
        "tags": ["構築", "ビット演算", "コーナーケース"],
        "problem_ids": ["abc126_f"],
        "created_at": "2026-12-09",
    },
    {
        "id": "pat-trie-lcp",
        "trigger": "複数文字列の共通接頭辞（LCP）最大値・辞書順ペア",
        "pattern": "文字列ソート後の隣接ペアでLCP最大（または Trie 木に挿入して通過回数>=2 の最深ノードを探索）で O(Σ|S|)",
        "tags": ["文字列", "Trie", "ソート"],
        "problem_ids": ["abc487_e"],
        "created_at": "2026-12-09",
    },
    {
        "id": "pat-bsearch-ans",
        "trigger": "最小値の最大化・最大値の最小化・K番目に小さい値",
        "pattern": "「答えを X 以上/以下にできるか」の単調判定に言い換え、テンプレートのめぐる式 `bsearch(ok, ng, check)` で境界バグゼロ実装",
        "tags": ["二分探索", "典型"],
        "problem_ids": ["abc478_e"],
        "created_at": "2026-12-09",
    },
    {
        "id": "pat-weighted-uf",
        "trigger": "2変数間の差 x_v - x_u = w の整合性判定・ポテンシャル付き連結成分",
        "pattern": "テンプレートの重み付き `UnionFind<ll>` を使用。`issame(u, v)` 時は `diff(u, v) == w` で矛盾チェック",
        "tags": ["グラフ", "UnionFind", "ポテンシャル"],
        "problem_ids": ["abc487_f"],
        "created_at": "2026-12-09",
    },
    {
        "id": "pat-reverse-op",
        "trigger": "辺の削除・上書きスタンプ操作（最後に塗った色が残る）",
        "pattern": "操作を逆順に見て「追加のみ（DSU）」や「確定済みマスをスキップ（BFS/Queue）」に変換して計算量を落とす",
        "tags": ["逆順操作", "グラフ", "貪欲"],
        "problem_ids": ["abc487_d"],
        "created_at": "2026-12-09",
    },
]


def load_pattern_book(data_dir: Path) -> list[dict[str, Any]]:
    path = data_dir / "pattern_book.json"
    if path.exists():
        data = load_json(path)
        if isinstance(data, list):
            today_iso = datetime.now(JST).date().isoformat()
            for item in data:
                if isinstance(item, dict):
                    item.setdefault("review_stage", 0)
                    if not item.get("next_review_date"):
                        item["next_review_date"] = today_iso
            return data
    today_iso = datetime.now(JST).date().isoformat()
    seeded = [dict(x, review_stage=0, next_review_date=today_iso) for x in DEFAULT_PATTERN_BOOK]
    save_json(path, seeded)
    return seeded


def save_pattern_book(data_dir: Path, items: list[dict[str, Any]]) -> None:
    save_json(data_dir / "pattern_book.json", items)


def load_daily_plan_store(data_dir: Path) -> dict[str, Any]:
    path = data_dir / "daily_plan.json"
    if path.exists():
        data = load_json(path)
        if isinstance(data, dict):
            data.setdefault("plans", {})
            data.setdefault("sr_schedule", {})
            data.setdefault("flash_drill_logs", [])
            # Auto-upgrade any legacy non-blind anti_overfit slots in cached daily plans
            for _d, _plan in (data.get("plans") or {}).items():
                if not isinstance(_plan, dict) or not isinstance(_plan.get("items"), list):
                    continue
                for _it in _plan["items"]:
                    if isinstance(_it, dict) and _it.get("kind") == "anti_overfit":
                        _diff = int(_it.get("difficulty") or 1600)
                        _it["site"] = "自作初見"
                        _it["role"] = "過学習防止・自作初見枠"
                        _it["title"] = f"初見オリジナル演習（Diff {_diff}相当）"
                        _it["url"] = ""
                        _it["color"] = "自作初見"
                        _it["band"] = "自作初見"
                        _it["tags"] = ["自作初見", "過学習防止"]
                        _it["reason"] = "元ネタ・サイト名完全非公開のブラインド自作初見枠（AC後に着想元を公開・ローカルC++ジャッジでAC判定）"
                        _it["ai_reason"] = sanitize_blind_reason(str(_it.get("ai_reason") or ""), _diff)
            return data
    store = {"plans": {}, "sr_schedule": {}, "flash_drill_logs": []}
    save_json(path, store)
    return store


def save_daily_plan_store(data_dir: Path, store: dict[str, Any]) -> None:
    save_json(data_dir / "daily_plan.json", store)


def load_pending_requests(data_dir: Path) -> list[dict[str, Any]]:
    path = data_dir / "pending_requests.json"
    if path.exists():
        data = load_json(path)
        if isinstance(data, list):
            return data
    save_json(path, [])
    return []


def save_pending_requests(data_dir: Path, items: list[dict[str, Any]]) -> None:
    save_json(data_dir / "pending_requests.json", items)


def add_pending_request(data_dir: Path, req: dict[str, Any]) -> dict[str, Any]:
    items = load_pending_requests(data_dir)
    req_id = str(req.get("id") or "").strip()
    if req_id:
        existing = next((x for x in items if isinstance(x, dict) and x.get("id") == req_id), None)
        if existing is not None:
            return existing
    now_str = datetime.now(JST).strftime("%Y-%m-%d %H:%M JST")
    entry = {
        "id": str(req.get("id") or f"req-{int(datetime.now().timestamp() * 1000)}"),
        "created_at": str(req.get("created_at") or now_str),
        "status": "pending",
        "request_type": str(req.get("request_type") or "review").strip(),
        "problem_id": str(req.get("problem_id") or "").strip().lower(),
        "problem_url": str(req.get("problem_url") or "").strip(),
        "hint_level": str(req.get("hint_level") or "").strip(),
        "symptom": str(req.get("symptom") or "").strip(),
        "user_note": str(req.get("user_note") or "").strip(),
        "code_snippet": str(req.get("code_snippet") or "")[:12000],
        "elapsed_sec": int(req.get("elapsed_sec") or 0),
    }
    items.insert(0, entry)
    save_pending_requests(data_dir, items[:100])
    return entry


def resolve_pending_request(
    data_dir: Path,
    req_id: str,
    status: str = "done",
    resolution_note: str = "",
) -> list[dict[str, Any]]:
    items = load_pending_requests(data_dir)
    now_str = datetime.now(JST).strftime("%Y-%m-%d %H:%M JST")
    if status == "delete":
        items = [x for x in items if x.get("id") != req_id]
    else:
        for x in items:
            if x.get("id") == req_id:
                x["status"] = status
                x["resolved_at"] = now_str
                if resolution_note:
                    x["resolution_note"] = resolution_note
                break
    save_pending_requests(data_dir, items)
    return items


def auto_complete_weekly_tasks(data_dir: Path, stats: dict[str, Any]) -> list[str]:
    state_path = data_dir / "dashboard_state.json"
    if not state_path.exists():
        return []
    state = load_json(state_path)
    if not isinstance(state, dict):
        return []
    ac_set = set((stats.get("ac_problems") or {}).keys())
    completed_pids: list[str] = []
    changed = False
    for t in state.get("weekly_tasks") or []:
        if not isinstance(t, dict):
            continue
        pid = str(t.get("problem_id") or "").strip().lower()
        if pid and pid in ac_set and not t.get("done"):
            t["done"] = True
            changed = True
            completed_pids.append(pid)
    if changed:
        state["updated_at_jst"] = datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST")
        save_json(state_path, state)
    return completed_pids


WEEKDAY_THEMES: dict[int, dict[str, Any]] = {
    0: {
        "weekday_ja": "月",
        "title": "週末復習・苦戦回収デー",
        "desc": "土曜ABCの取りこぼし回収と、過去苦戦した既AC問題の再定着を最優先",
        "unsolved_focus": [
            {"role": "直近取りこぼし/Attempted回収", "min_diff": 1100, "max_diff": 1850, "prefer_recent": True, "target_min": 30},
            {"role": "水〜青下位 補強（全コンテスト）", "min_diff": 1350, "max_diff": 1750, "series": "all", "prefer_recent": False, "target_min": 25},
        ],
    },
    1: {
        "weekday_ja": "火",
        "title": "青Diff主戦場デー（1600〜1900）",
        "desc": "年度内入青（Rate 1600）に向けた青下位〜中位（ABC-E/F・ARC-B/C）の集中突破",
        "unsolved_focus": [
            {"role": "青Diff 主戦場（ABC-E/F）", "min_diff": 1600, "max_diff": 1850, "series": "abc", "target_min": 35},
            {"role": "青上位 ストレッチ（全コンテスト）", "min_diff": 1750, "max_diff": 1999, "series": "all", "target_min": 40},
        ],
    },
    2: {
        "weekday_ja": "水",
        "title": "D〜F 実戦スピード強化デー",
        "desc": "大崩れ防止のため D 15分・E 20分・F 35分 の本番ペース感覚を養う",
        "unsolved_focus": [
            {"role": "D問題スピード演習（目安15m）", "min_diff": 1150, "max_diff": 1450, "series": "abc", "target_min": 15},
            {"role": "E問題実戦演習（目安20m）", "min_diff": 1450, "max_diff": 1750, "series": "abc", "target_min": 25},
            {"role": "F問題挑戦（目安35m）", "min_diff": 1650, "max_diff": 1999, "series": "abc", "target_min": 35},
        ],
    },
    3: {
        "weekday_ja": "木",
        "title": "緑〜水 穴埋め・下限底上げデー",
        "desc": "3回に1回の事故を根絶するため、未ACで残っている緑〜水Diff（Attempted優先）を潰す",
        "unsolved_focus": [
            {"role": "緑Diff 穴埋め（ノーペナ目標）", "min_diff": 800, "max_diff": 1199, "series": "abc_arc", "target_min": 15},
            {"role": "水Diff 穴埋め（全コンテスト・Attempted優先）", "min_diff": 1200, "max_diff": 1599, "series": "all", "target_min": 25},
        ],
    },
    4: {
        "weekday_ja": "金",
        "title": "本番前 ノーペナ調整デー",
        "desc": "土曜ABC前日の負荷調整。重すぎない問題で「1発AC・境界確認」の精度を仕上げる",
        "unsolved_focus": [
            {"role": "1発AC確認（緑〜水下位）", "min_diff": 900, "max_diff": 1350, "series": "abc", "target_min": 15},
            {"role": "本番想定 E 枠（水上位〜青入門）", "min_diff": 1400, "max_diff": 1680, "series": "abc", "target_min": 25},
        ],
    },
    5: {
        "weekday_ja": "土",
        "title": "ABC本番 ＆ 即日1問復習デー",
        "desc": "本番前の5分脳慣らし＋本番終了後の熱が冷めないうちにD〜F未ACを1問回収",
        "unsolved_focus": [
            {"role": "本番前ウォームアップ（茶〜緑）", "min_diff": 600, "max_diff": 1050, "series": "abc", "target_min": 10},
            {"role": "直近ABC D〜F 回収", "min_diff": 1200, "max_diff": 1850, "prefer_recent": True, "target_min": 30},
        ],
    },
    6: {
        "weekday_ja": "日",
        "title": "ARC・青上位〜黄入門 考察デー",
        "desc": "まとまった時間を活かして ARC / 青上位(1750–2100) で考察力と発想の幅を広げる",
        "unsolved_focus": [
            {"role": "ARC 考察トレーニング", "min_diff": 1500, "max_diff": 1950, "series": "arc", "target_min": 40},
            {"role": "青上位〜黄入門チャレンジ（全コンテスト）", "min_diff": 1800, "max_diff": 2120, "series": "all", "target_min": 45},
        ],
    },
}

DAILY_MODES: dict[str, dict[str, Any]] = {
    "light": {"label": "ライト (1h)", "target_min": 60, "reac_count": 1, "unsolved_count": 1},
    "standard": {"label": "標準 (2h)", "target_min": 120, "reac_count": 1, "unsolved_count": 2},
    "heavy": {"label": "ガッツリ (3.5h)", "target_min": 210, "reac_count": 2, "unsolved_count": 4},
}


def collect_beneficial_reac_candidates(
    catalog: dict[str, dict[str, Any]],
    submissions: list[dict[str, Any]],
    stats: dict[str, Any],
    weakness_logs: list[dict[str, Any]],
    review_queue: list[dict[str, Any]],
    sr_schedule: dict[str, dict[str, Any]],
    today_date: str | None = None,
) -> list[dict[str, Any]]:
    """Score already-AC problems to surface genuinely beneficial review candidates."""
    today_dt = datetime.now(JST).date() if not today_date else datetime.strptime(today_date, "%Y-%m-%d").date()
    today_iso = today_dt.isoformat()

    wl_pids = {str(x.get("problem_id") or "").lower() for x in (weakness_logs or []) if x.get("problem_id")}
    rq_map: dict[str, dict[str, Any]] = {}
    for x in review_queue or []:
        pid = str(x.get("problem_id") or "").lower()
        if pid and pid not in rq_map:
            rq_map[pid] = x

    subs_by_pid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in submissions:
        subs_by_pid[str(s.get("problem_id") or "")].append(s)

    candidates: list[dict[str, Any]] = []
    ac_map: dict[str, int] = stats.get("ac_problems", {})

    for pid in ac_map:
        p = catalog.get(pid)
        if not p:
            continue
        diff = p.get("difficulty")
        sr_entry = sr_schedule.get(pid)
        is_sr_due = False
        if sr_entry and sr_entry.get("next_due_date"):
            due_str = str(sr_entry["next_due_date"])
            if today_iso < due_str:
                continue
            is_sr_due = True

        pid_subs = sorted(subs_by_pid.get(pid, []), key=lambda x: (int(x["epoch_second"]), int(x["id"])))
        ac_subs = [s for s in pid_subs if s.get("result") == "AC"]
        if not ac_subs:
            continue
        latest_ac_ep = int(ac_subs[-1]["epoch_second"])
        last_ac_date = datetime.fromtimestamp(latest_ac_ep, JST).date()
        days_since_ac = (today_dt - last_ac_date).days

        first_ac_ts = int(ac_subs[0]["epoch_second"])
        non_ac_before = [
            s for s in pid_subs
            if int(s["epoch_second"]) <= first_ac_ts and s.get("result") not in {"AC", "CE"}
        ]
        session_subs = [
            s for s in pid_subs
            if first_ac_ts - 6 * 3600 <= int(s["epoch_second"]) <= first_ac_ts
        ]
        elapsed_to_ac = max(0, first_ac_ts - int(session_subs[0]["epoch_second"])) if session_subs else 0
        wa_count = len(non_ac_before)

        score = 0
        reasons: list[str] = []

        if is_sr_due:
            score += 55
            reasons.append(f"復習期日到来({sr_entry.get('next_due_date')})")

        if pid.lower() in wl_pids:
            score += 35
            reasons.append("弱点カルテ記載")

        rq_item = rq_map.get(pid.lower())
        if rq_item and rq_item.get("category") in {"苦戦AC", "高難度AC", "本番取りこぼし"}:
            score += 28
            reasons.append(f"レビュー対象({rq_item['category']})")

        if wa_count >= 2:
            score += 25 + min(15, (wa_count - 2) * 5)
            reasons.append(f"初回ACまで{wa_count}WA")

        if elapsed_to_ac >= 25 * 60:
            score += 22
            reasons.append(f"初回AC所要{elapsed_to_ac // 60}分")

        if diff is not None and 800 <= diff <= 2050 and days_since_ac >= 14:
            age_bonus = 15
            if days_since_ac >= 30:
                age_bonus += 6
            if 1500 <= diff <= 1999:
                age_bonus += 8
            score += age_bonus
            reasons.append(f"最終ACから{days_since_ac}日経過")

        if score < 22:
            continue
        if not is_sr_due and days_since_ac < 7:
            continue
        if diff is not None and (diff < 600 or diff > 2250):
            if not is_sr_due and pid.lower() not in wl_pids:
                continue

        candidates.append(
            {
                "problem_id": pid,
                "title": p["title"],
                "difficulty": diff,
                "color": p["color"],
                "band": p["band"],
                "url": p["url"],
                "score": score,
                "reason": " / ".join(reasons[:3]),
                "days_since_ac": days_since_ac,
                "wa_before_ac": wa_count,
                "elapsed_min": elapsed_to_ac // 60,
                "is_sr_due": is_sr_due,
            }
        )

    candidates.sort(key=lambda x: (-x["score"], -(x["difficulty"] or 0), -x["days_since_ac"]))
    return candidates


def compute_feedback_practice_profile(
    data_dir: Path,
    state: dict[str, Any],
    review_queue: list[dict[str, Any]],
) -> dict[str, Any]:
    """Subtly model future practice preferences from contest retrospectives, weakness logs, and felt-diff feedback."""
    tag_counts: Counter[str] = Counter()
    for wl in (state.get("weakness_logs") or [])[:30]:
        if not isinstance(wl, dict):
            continue
        for t in wl.get("tags") or []:
            ts = str(t).strip()
            if ts and ts not in {"特に無し", "未分析"}:
                tag_counts[ts] += 1

    # Also scan recent contest review memos/AI summaries for recurring algorithm/mistake themes
    cr_path = data_dir / "contest_reviews.json"
    if cr_path.exists():
        try:
            cr_map = json.loads(cr_path.read_text(encoding="utf-8"))
            if isinstance(cr_map, dict):
                recent_crs = sorted(
                    cr_map.values(),
                    key=lambda x: str((x or {}).get("updated_at") or ""),
                    reverse=True,
                )[:10]
                theme_kws = [
                    ("DP", ["dp", "動的計画", "期待値"]),
                    ("グラフ", ["グラフ", "最短路", "bfs", "dfs", "木", "tree", "scc", "フロー"]),
                    ("二分探索", ["二分探索", "単調性", "めぐる式"]),
                    ("整数・数学", ["素数", "mod", "数学", "数え上げ", "組合せ", "gcd", "xor"]),
                    ("データ構造", ["セグ木", "segtree", "union-find", "dsu", "bit", "heap"]),
                    ("コーナーケース", ["コーナーケース", "オーバーフロー", "境界", "制約"]),
                    ("考察漏れ", ["考察", "言い換え", "実験", "法則"]),
                ]
                for cr in recent_crs:
                    if not isinstance(cr, dict):
                        continue
                    blob = (str(cr.get("memo") or "") + " " + str(cr.get("ai_summary") or "")).lower()
                    if not blob.strip():
                        continue
                    for label, kws in theme_kws:
                        if any(kw in blob for kw in kws):
                            tag_counts[label] += 1
        except Exception:
            pass

    top_weak_tags = [t for t, _ in tag_counts.most_common(5)]

    # Gentle difficulty comfort shift from user felt-diff feedback (clamped to [-120, +120])
    diff_bias = 0
    fb_map = load_diff_feedback(data_dir)
    if fb_map:
        deltas: list[float] = []
        for rec in fb_map.values():
            if not isinstance(rec, dict):
                continue
            felt = rec.get("felt_diff")
            base = rec.get("base_diff")
            if isinstance(felt, (int, float)) and isinstance(base, (int, float)):
                deltas.append(float(felt) - float(base))
        if len(deltas) >= 3:
            avg_delta = sum(deltas) / len(deltas)
            # If user feels problems are harder (+delta), slightly soften target window (-shift)
            diff_bias = max(-120, min(120, int(round(-0.35 * avg_delta))))

    parts: list[str] = []
    if top_weak_tags:
        parts.append(f"弱点補強: {'・'.join(top_weak_tags[:3])}")
    if diff_bias != 0:
        parts.append(f"体感Diff微調整: {diff_bias:+d}")
    return {
        "weak_tags": top_weak_tags,
        "diff_bias": diff_bias,
        "feedback_count": len(fb_map),
        "summary_note": " / ".join(parts) if parts else "標準バランス（フィードバック蓄積で自動微調整）",
    }


def _pick_daily_unsolved(
    catalog: dict[str, dict[str, Any]],
    stats: dict[str, Any],
    spec: dict[str, Any],
    exclude_ids: set[str],
    review_queue: list[dict[str, Any]],
    focus: str = "balanced",
    tag_map: dict[str, list[str]] | None = None,
    practice_profile: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    ac_set = set(stats["ac_problems"].keys())
    att_set = stats["attempted_only"]
    bias = int((practice_profile or {}).get("diff_bias") or 0)
    weak_tags_set = {str(t).lower() for t in ((practice_profile or {}).get("weak_tags") or [])}
    lo = max(0, int(spec.get("min_diff", 1200)) + bias)
    hi = min(3800, max(lo + 200, int(spec.get("max_diff", 1850)) + bias))
    series = str(spec.get("series") or "abc_arc")
    prefer_recent = bool(spec.get("prefer_recent", False))
    fk = normalize_focus_mode(focus)
    focus_label = FOCUS_MODES[fk]["label"]
    tmap = tag_map or {}

    if fk != "balanced":
        def collect_focus(d_lo: int, d_hi: int, allow_unrated: bool = False) -> list[tuple[dict[str, Any], list[str]]]:
            out = []
            for pid, p in catalog.items():
                if pid in ac_set or pid in exclude_ids:
                    continue
                matched = problem_matches_focus(pid, fk, tmap)
                if not matched:
                    continue
                d = p.get("modern_diff") if p.get("modern_diff") is not None else p["difficulty"]
                if d is None:
                    if not allow_unrated:
                        continue
                elif d < d_lo or d > d_hi:
                    continue
                out.append((p, matched))
            return out

        fpool = collect_focus(lo, hi, allow_unrated=False)
        if not fpool:
            fpool = collect_focus(max(0, lo - 250), hi + 250, allow_unrated=False)
        if not fpool:
            fpool = collect_focus(600, 2250, allow_unrated=True)
        if fpool:
            att_fp = [x for x in fpool if x[0]["id"] in att_set]
            if att_fp and random.random() < 0.72:
                chosen, matched = random.choice(att_fp)
                tag_s = "/".join(matched[:3])
                reason = f"【{focus_label}】({tag_s}) Attempted未回収を優先消化"
            else:
                fpool.sort(key=lambda x: (0 if (x[0].get("modern_diff") is not None or x[0]["difficulty"] is not None) else 1, -x[0]["contest_num"]))
                chosen, matched = random.choice(fpool[: min(24, len(fpool))])
                tag_s = "/".join(matched[:3])
                eff_d = chosen.get("modern_diff") if chosen.get("modern_diff") is not None else chosen["difficulty"]
                eff_col = chosen.get("modern_color") if chosen.get("modern_diff") is not None else chosen["color"]
                d_label = f"Diff {eff_d} {eff_col}" if eff_d is not None else "典型/演習枠"
                reason = f"【{focus_label}】({tag_s}) {spec.get('role', '未AC演習')}（{d_label}）"
            return {
                "problem_id": chosen["id"],
                "title": chosen["title"],
                "difficulty": eff_d if eff_d is not None else chosen["difficulty"],
                "color": eff_col if eff_d is not None else chosen["color"],
                "band": chosen["band"],
                "url": chosen["url"],
                "reason": reason,
                "tags": tmap.get(chosen["id"].lower(), []),
                "target_min": int(spec.get("target_min", 25)),
            }

    if prefer_recent:
        rq_cands = []
        for r in review_queue or []:
            pid = str(r.get("problem_id") or "")
            if pid and pid not in ac_set and pid not in exclude_ids and pid in catalog:
                p = catalog[pid]
                is_actually_recent = (
                    (p["series"] == "abc" and p["contest_num"] >= 460)
                    or (p["series"] == "arc" and p["contest_num"] >= 170)
                )
                if not is_actually_recent:
                    continue
                if p["difficulty"] is None or lo - 150 <= p["difficulty"] <= hi + 200:
                    rq_cands.append((p, r.get("category") or "未回収"))
        rq_cands.sort(key=lambda x: -x[0]["contest_num"])
        if rq_cands:
            p, cat = rq_cands[0]
            return {
                "problem_id": p["id"],
                "title": p["title"],
                "difficulty": p["difficulty"],
                "color": p["color"],
                "band": p["band"],
                "url": p["url"],
                "reason": f"直近の{cat}（未AC優先回収）",
                "tags": tmap.get(p["id"].lower(), []),
                "target_min": int(spec.get("target_min", 25)),
            }

    adaptive_offsets = compute_bayesian_practice_profile(catalog, stats, data_dir=None, tag_map=tmap)
    def collect(d_lo: int, d_hi: int, sc: str) -> list[dict[str, Any]]:
        out = []
        for pid, p in catalog.items():
            if pid in ac_set or pid in exclude_ids:
                continue
            d = p.get("modern_diff") if p.get("modern_diff") is not None else p["difficulty"]
            b_delta = _problem_bayesian_diff_delta(p, tmap, adaptive_offsets)
            eff_lo = max(0, d_lo + b_delta)
            eff_hi = max(200, d_hi + b_delta)
            if d is None or d < eff_lo or d > eff_hi:
                continue
            if sc == "abc" and p["series"] != "abc":
                continue
            if sc == "arc" and p["series"] != "arc":
                continue
            if sc == "abc_arc" and p["series"] not in {"abc", "arc"}:
                continue
            out.append(p)
        return out

    pool = collect(lo, hi, series)
    if not pool and series != "all":
        pool = collect(lo, hi, "all")
    if not pool:
        pool = collect(max(0, lo - 150), hi + 150, "all")
    if not pool:
        return None

    att_pool = [p for p in pool if p["id"] in att_set]
    recent_pool = [p for p in pool if p["series"] == "abc" and p["contest_num"] >= 460]
    if att_pool and random.random() < 0.72:
        chosen = random.choice(att_pool[:20])
        reason = f"Attempted未回収の優先消化（{spec.get('role', '演習')}）"
    elif prefer_recent and recent_pool:
        chosen = random.choice(recent_pool[:12])
        reason = f"直近ABC（{chosen['contest_id'].upper()}）の未AC回収"
    else:
        pool.sort(key=lambda x: -x["contest_num"])
        top_cands = pool[: min(45, len(pool))]
        if weak_tags_set:
            scored = []
            for cand in top_cands:
                ctags = {str(t).lower() for t in tmap.get(cand["id"].lower(), [])}
                ov = [t for t in ctags if any(wt in t or t in wt for wt in weak_tags_set)]
                scored.append((len(ov), cand, ov))
            scored.sort(key=lambda x: -x[0])
            if scored and scored[0][0] > 0:
                matched_top = [x for x in scored if x[0] > 0][:10]
                _, chosen, ov_tags = random.choice(matched_top)
                reason = f"フィードバック補強({'/'.join(ov_tags[:2])})×『{spec.get('role', '未AC演習')}』（Diff {chosen.get('modern_diff') or chosen['difficulty']} {chosen.get('modern_color') or chosen['color']}）"
            else:
                chosen = random.choice(top_cands)
                reason = f"今日のテーマ『{spec.get('role', '未AC演習')}』（Diff {chosen.get('modern_diff') or chosen['difficulty']} {chosen.get('modern_color') or chosen['color']}）"
        else:
            chosen = random.choice(top_cands)
            reason = f"今日のテーマ『{spec.get('role', '未AC演習')}』（Diff {chosen.get('modern_diff') or chosen['difficulty']} {chosen.get('modern_color') or chosen['color']}）"

    return {
        "problem_id": chosen["id"],
        "title": chosen["title"],
        "difficulty": chosen["difficulty"],
        "color": chosen["color"],
        "band": chosen["band"],
        "url": chosen["url"],
        "reason": reason,
        "tags": tmap.get(chosen["id"].lower(), []),
        "target_min": int(spec.get("target_min", 25)),
    }


def generate_daily_plan(
    data_dir: Path,
    catalog: dict[str, dict[str, Any]],
    submissions: list[dict[str, Any]],
    stats: dict[str, Any],
    state: dict[str, Any],
    review_queue: list[dict[str, Any]],
    mode: str = "standard",
    focus: str = "balanced",
    date_str: str | None = None,
    force_regenerate: bool = False,
) -> dict[str, Any]:
    """Build or retrieve today's JST daily mission plan (re-AC + unsolved + optional focus)."""
    if mode not in DAILY_MODES:
        mode = "standard"
    fk = normalize_focus_mode(focus)
    focus_label = FOCUS_MODES[fk]["label"]
    now_jst = datetime.now(JST)
    today_iso = date_str or now_jst.date().isoformat()
    today_dt = datetime.strptime(today_iso, "%Y-%m-%d").date()

    today_start_epoch = int(datetime.strptime(today_iso, "%Y-%m-%d").replace(tzinfo=JST).timestamp())
    today_ac_pids = {
        str(s.get("problem_id") or "")
        for s in submissions
        if s.get("result") == "AC" and int(s.get("epoch_second") or 0) >= today_start_epoch
    }

    store = load_daily_plan_store(data_dir)
    existing = store.get("plans", {}).get(today_iso)
    if (
        isinstance(existing, dict)
        and isinstance(existing.get("items"), list)
        and not force_regenerate
        and existing.get("mode") == mode
        and normalize_focus_mode(existing.get("focus")) == fk
    ):
        auto_changed = False
        if "focus" not in existing:
            existing["focus"] = fk
            existing["focus_label"] = focus_label
            auto_changed = True
        if "practice_profile" not in existing:
            existing["practice_profile"] = compute_feedback_practice_profile(data_dir, state, review_queue)
            auto_changed = True
        for it in existing.get("items", []):
            if it.get("problem_id") in today_ac_pids and not it.get("done"):
                it["done"] = True
                auto_changed = True
        if auto_changed:
            save_daily_plan_store(data_dir, store)
        return {
            "today": existing,
            "sr_schedule": store.get("sr_schedule", {}),
            "flash_drill_logs": store.get("flash_drill_logs", [])[:30],
            "modes": DAILY_MODES,
            "focus_modes": list(FOCUS_MODES.values()),
        }

    tag_map = load_merged_problem_tags(data_dir)
    weekday = today_dt.weekday()
    theme = WEEKDAY_THEMES[weekday]
    m_cfg = DAILY_MODES[mode]

    reac_cands = collect_beneficial_reac_candidates(
        catalog=catalog,
        submissions=submissions,
        stats=stats,
        weakness_logs=state.get("weakness_logs", []),
        review_queue=review_queue,
        sr_schedule=store.get("sr_schedule", {}),
        today_date=today_iso,
    )

    items: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    slot_idx = 0

    if fk != "balanced":
        focused_reac = [c for c in reac_cands if problem_matches_focus(c["problem_id"], fk, tag_map)]
        fallback_reac = [c for c in reac_cands if not problem_matches_focus(c["problem_id"], fk, tag_map)]
    else:
        focused_reac = []
        fallback_reac = reac_cands[: max(12, m_cfg["reac_count"] * 4)]

    for _i in range(m_cfg["reac_count"]):
        f_avail = [c for c in focused_reac if c["problem_id"] not in used_ids]
        if f_avail:
            due_only = [c for c in f_avail if c["is_sr_due"]]
            chosen = due_only[0] if due_only else random.choice(f_avail[: min(8, len(f_avail))])
            matched = problem_matches_focus(chosen["problem_id"], fk, tag_map)
            reason = f"【{focus_label}】({'/'.join(matched[:2])}) {chosen['reason']}"
        else:
            avail = [c for c in fallback_reac if c["problem_id"] not in used_ids]
            if not avail:
                break
            due_only = [c for c in avail if c["is_sr_due"]]
            chosen = due_only[0] if due_only else random.choice(avail[: min(6, len(avail))])
            reason = chosen["reason"]
        used_ids.add(chosen["problem_id"])
        items.append(
            {
                "slot_id": f"dm-{slot_idx}",
                "kind": "reac",
                "role": "有益な既AC復習（SR対象）",
                "problem_id": chosen["problem_id"],
                "title": chosen["title"],
                "difficulty": chosen["difficulty"],
                "color": chosen["color"],
                "band": chosen["band"],
                "url": chosen["url"],
                "reason": reason,
                "tags": tag_map.get(chosen["problem_id"].lower(), []),
                "target_min": 20 if (chosen["difficulty"] or 0) < 1600 else 25,
                "done": False,
                "sr_rating": None,
                "next_due_date": None,
                "slot_spec": {"kind": "reac", "focus": fk},
            }
        )
        slot_idx += 1

    practice_profile = compute_feedback_practice_profile(data_dir, state, review_queue)
    ac_set_for_retry = set(stats.get("ac_problems", set()))
    due_unsolved_retries: list[tuple[int, str, str, dict[str, Any]]] = []
    for r_pid, r_entry in (store.get("sr_schedule", {}) or {}).items():
        if not isinstance(r_entry, dict):
            continue
        if r_pid in used_ids or r_pid in ac_set_for_retry or r_pid not in catalog:
            continue
        is_retry_rec = (r_entry.get("kind") in {"unsolved_retry", "unsolved_stuck"}) or (r_entry.get("rating") == "unsolved")
        due_str = str(r_entry.get("next_due_date") or "")
        if not is_retry_rec or not due_str or due_str > today_iso:
            continue
        focus_priority = 0 if (fk == "balanced" or problem_matches_focus(r_pid, fk, tag_map)) else 1
        due_unsolved_retries.append((focus_priority, due_str, r_pid, r_entry))
    due_unsolved_retries.sort(key=lambda x: (x[0], x[1], x[2]))

    focus_specs = theme["unsolved_focus"]
    for i in range(m_cfg["unsolved_count"]):
        spec = focus_specs[i % len(focus_specs)]
        retry_pick = None
        while due_unsolved_retries:
            _, r_due, r_pid, r_entry = due_unsolved_retries.pop(0)
            if r_pid in used_ids or r_pid in ac_set_for_retry or r_pid not in catalog:
                continue
            p_cat = catalog[r_pid]
            last_d = str(r_entry.get("last_rated_date") or "")
            retry_reason = (
                f"未ACリベンジ（前回 {last_d} にギブアップ / 期日 {r_due} 到来・再挑戦のチャンス）"
                if last_d
                else f"未ACリベンジ（期日 {r_due} 到来・再挑戦のチャンス）"
            )
            retry_pick = {
                "problem_id": p_cat["id"],
                "title": p_cat["title"],
                "difficulty": p_cat["difficulty"],
                "color": p_cat["color"],
                "band": p_cat["band"],
                "url": p_cat["url"],
                "reason": retry_reason,
                "tags": tag_map.get(p_cat["id"].lower(), []),
                "target_min": int(spec.get("target_min", 25)),
                "is_retry": True,
                "retry_from_date": last_d or None,
            }
            break

        if retry_pick:
            used_ids.add(retry_pick["problem_id"])
            items.append(
                {
                    "slot_id": f"dm-{slot_idx}",
                    "kind": "unsolved",
                    "is_retry": True,
                    "retry_from_date": retry_pick.get("retry_from_date"),
                    "role": "未AC再挑戦（リベンジ枠）",
                    "problem_id": retry_pick["problem_id"],
                    "title": retry_pick["title"],
                    "difficulty": retry_pick["difficulty"],
                    "color": retry_pick["color"],
                    "band": retry_pick["band"],
                    "url": retry_pick["url"],
                    "reason": retry_pick["reason"],
                    "tags": retry_pick.get("tags", []),
                    "target_min": retry_pick["target_min"],
                    "done": False,
                    "sr_rating": None,
                    "next_due_date": None,
                    "slot_spec": {"kind": "unsolved", "focus": fk, **spec},
                }
            )
            slot_idx += 1
            continue

        picked = _pick_daily_unsolved(
            catalog, stats, spec, used_ids, review_queue, focus=fk, tag_map=tag_map, practice_profile=practice_profile
        )
        if not picked:
            continue
        used_ids.add(picked["problem_id"])
        items.append(
            {
                "slot_id": f"dm-{slot_idx}",
                "kind": "unsolved",
                "role": spec.get("role", "テーマ未AC演習"),
                "problem_id": picked["problem_id"],
                "title": picked["title"],
                "difficulty": picked["difficulty"],
                "color": picked["color"],
                "band": picked["band"],
                "url": picked["url"],
                "reason": picked["reason"],
                "tags": picked.get("tags", []),
                "target_min": picked["target_min"],
                "done": False,
                "sr_rating": None,
                "next_due_date": None,
                "slot_spec": {"kind": "unsolved", "focus": fk, **spec},
            }
        )
        slot_idx += 1

    # Anti-overfitting unseen slot: match user's current rating (+50 + Bayesian bias, within +-200)
    manual_done = set(str(x) for x in (state.get("curriculum_done") or []))
    _prof = state.get("profile") if isinstance(state, dict) else {}
    _cur_rate = int((_prof or {}).get("current_rating") or (_prof or {}).get("highest_rating") or 1600)
    _ext_target = max(800, min(2800, _cur_rate + 50 + int((practice_profile or {}).get("diff_bias") or 0)))
    ext_pick = pick_random_external_seed(
        done_ids=manual_done,
        target_diff=_ext_target,
        exclude_ids=used_ids,
        data_dir=data_dir,
    )
    if ext_pick:
        used_ids.add(ext_pick["id"])
        items.append(
            {
                "slot_id": f"dm-{slot_idx}",
                "kind": "anti_overfit",
                "site": "自作初見",
                "role": "過学習防止・自作初見枠",
                "problem_id": ext_pick["id"],
                "title": f"初見オリジナル演習（Diff {int(ext_pick.get('diff') or 1600)}相当）",
                "difficulty": int(ext_pick.get("diff") or 1600),
                "diff_label": f"AI査定 {int(ext_pick.get('diff') or 1600)}",
                "ai_reason": sanitize_blind_reason(str(ext_pick.get("reason") or ""), int(ext_pick.get("diff") or 1600)),
                "color": "自作初見",
                "band": "自作初見",
                "url": "",
                "reason": "元ネタ・サイト名完全非公開のブラインド自作初見枠（AC後に着想元を公開・ローカルC++ジャッジでAC判定）",
                "tags": ["自作初見", "過学習防止"],
                "target_min": 25,
                "done": False,
                "sr_rating": None,
                "next_due_date": None,
                "slot_spec": {"kind": "anti_overfit", "focus": fk},
            }
        )
        slot_idx += 1

    plan = {
        "date": today_iso,
        "weekday": weekday,
        "weekday_ja": theme["weekday_ja"],
        "theme_title": theme["title"],
        "theme_desc": theme["desc"],
        "mode": mode,
        "mode_label": m_cfg["label"],
        "focus": fk,
        "focus_label": focus_label,
        "total_target_min": sum(int(x.get("target_min") or 20) for x in items),
        "generated_at_jst": now_jst.strftime("%Y-%m-%d %H:%M JST"),
        "practice_profile": practice_profile,
        "items": items,
    }
    store["selected_focus"] = fk
    store.setdefault("plans", {})[today_iso] = plan
    all_dates = sorted(store["plans"].keys())
    if len(all_dates) > 30:
        for old_d in all_dates[:-30]:
            store["plans"].pop(old_d, None)
    save_daily_plan_store(data_dir, store)

    return {
        "today": plan,
        "sr_schedule": store.get("sr_schedule", {}),
        "flash_drill_logs": store.get("flash_drill_logs", [])[:30],
        "modes": DAILY_MODES,
        "focus_modes": list(FOCUS_MODES.values()),
    }


def reroll_daily_slot(
    data_dir: Path,
    catalog: dict[str, dict[str, Any]],
    submissions: list[dict[str, Any]],
    stats: dict[str, Any],
    state: dict[str, Any],
    review_queue: list[dict[str, Any]],
    slot_id: str,
    date_str: str | None = None,
) -> dict[str, Any]:
    today_iso = date_str or datetime.now(JST).date().isoformat()
    store = load_daily_plan_store(data_dir)
    plan = store.get("plans", {}).get(today_iso)
    if not plan:
        raise ValueError("本日のプランが見つかりません。")
    items = plan.get("items", [])
    if not isinstance(items, list):
        raise ValueError("本日のプラン形式が不正です。再編成を実行してください。")
    idx = next((i for i, x in enumerate(items) if isinstance(x, dict) and x.get("slot_id") == slot_id), -1)
    if idx < 0:
        raise ValueError(f"指定枠が見つかりません: {slot_id}")

    cur = items[idx]
    used_ids = {str(x.get("problem_id") or "") for x in items if isinstance(x, dict) and x.get("problem_id")}
    raw_spec = cur.get("slot_spec")
    spec = raw_spec if isinstance(raw_spec, dict) else {"kind": cur.get("kind", "unsolved")}
    fk = normalize_focus_mode(plan.get("focus"))
    focus_label = FOCUS_MODES[fk]["label"]
    tag_map = load_merged_problem_tags(data_dir)

    if cur.get("kind") == "anti_overfit":
        manual_done = set(str(x) for x in (state.get("curriculum_done") or []))
        _prof = state.get("profile") if isinstance(state, dict) else {}
        _cur_rate = int((_prof or {}).get("current_rating") or (_prof or {}).get("highest_rating") or 1600)
        _ext_target = max(800, min(2800, _cur_rate + 50 + int((practice_profile or {}).get("diff_bias") or 0)))
        ext_pick = pick_random_external_seed(
            done_ids=manual_done,
            target_diff=_ext_target,
            exclude_ids=used_ids,
            data_dir=data_dir,
        )
        if not ext_pick:
            raise ValueError("差し替え可能な外部良問候補が見つかりませんでした。")
        items[idx] = {
            **cur,
            "site": "自作初見",
            "role": "過学習防止・自作初見枠",
            "problem_id": ext_pick["id"],
            "title": f"初見オリジナル演習（Diff {int(ext_pick.get('diff') or 1600)}相当）",
            "difficulty": int(ext_pick.get("diff") or 1600),
            "diff_label": f"AI査定 {int(ext_pick.get('diff') or 1600)}",
            "ai_reason": sanitize_blind_reason(str(ext_pick.get("reason") or ""), int(ext_pick.get("diff") or 1600)),
            "color": "自作初見",
            "band": "自作初見",
            "url": "",
            "reason": "元ネタ・サイト名完全非公開のブラインド自作初見枠（AC後に着想元を公開・ローカルC++ジャッジでAC判定）",
            "tags": ["自作初見", "過学習防止"],
            "done": False,
        }
    elif cur.get("kind") == "reac":
        cands = collect_beneficial_reac_candidates(
            catalog=catalog,
            submissions=submissions,
            stats=stats,
            weakness_logs=state.get("weakness_logs", []),
            review_queue=review_queue,
            sr_schedule=store.get("sr_schedule", {}),
            today_date=today_iso,
        )
        avail = [c for c in cands if c["problem_id"] not in used_ids]
        if fk != "balanced":
            f_avail = [c for c in avail if problem_matches_focus(c["problem_id"], fk, tag_map)]
            if f_avail:
                avail = f_avail
        if not avail:
            raise ValueError("差し替え可能な有益既AC候補が見つかりませんでした。")
        chosen = random.choice(avail[: min(15, len(avail))])
        matched = problem_matches_focus(chosen["problem_id"], fk, tag_map)
        reason = f"【{focus_label}】({'/'.join(matched[:2])}) {chosen['reason']}" if matched else chosen["reason"]
        items[idx] = {
            **cur,
            "problem_id": chosen["problem_id"],
            "title": chosen["title"],
            "difficulty": chosen["difficulty"],
            "color": chosen["color"],
            "band": chosen["band"],
            "url": chosen["url"],
            "reason": reason,
            "tags": tag_map.get(chosen["problem_id"].lower(), []),
            "done": False,
            "sr_rating": None,
            "next_due_date": None,
        }
    else:
        picked = _pick_daily_unsolved(
            catalog, stats, spec, used_ids, review_queue, focus=fk, tag_map=tag_map
        )
        if not picked:
            raise ValueError("差し替え可能な未AC問題が見つかりませんでした。")
        items[idx] = {
            **cur,
            "problem_id": picked["problem_id"],
            "title": picked["title"],
            "difficulty": picked["difficulty"],
            "color": picked["color"],
            "band": picked["band"],
            "url": picked["url"],
            "reason": picked["reason"],
            "tags": picked.get("tags", []),
            "done": False,
        }

    save_daily_plan_store(data_dir, store)
    return {
        "today": plan,
        "sr_schedule": store.get("sr_schedule", {}),
        "flash_drill_logs": store.get("flash_drill_logs", [])[:30],
        "modes": DAILY_MODES,
        "focus_modes": list(FOCUS_MODES.values()),
    }


def record_problem_activity(
    data_dir: Path,
    user: str,
    cache_dir: Path,
    problem_id: str,
    elapsed_sec: int = 0,
    mark_daily_done: bool = True,
    add_weekly_hours: bool = True,
) -> dict[str, Any]:
    """Sync a solved/completed problem across Today's Mission and Weekly Goal/Tasks."""
    pid = (problem_id or "").strip().lower()
    if not pid:
        return {"updated_daily": False, "updated_weekly": False}

    today_iso = datetime.now(JST).date().isoformat()
    updated_daily = False
    target_min = 20

    store = load_daily_plan_store(data_dir)
    plan = store.get("plans", {}).get(today_iso)
    if not plan:
        try:
            cat_init, stats_init, subs_init, _ = load_cached_full_state(user, cache_dir)
            st_init = load_or_init_dashboard_state(data_dir, user, cat_init, stats_init)
            rq_init = load_review_queue(data_dir)
            cur_focus = normalize_focus_mode(st_init.get("daily_focus"))
            built_dp = get_or_build_today_mission(
                data_dir, cat_init, subs_init, stats_init, st_init, rq_init,
                mode="standard", focus=cur_focus, date_str=today_iso,
            )
            store = load_daily_plan_store(data_dir)
            plan = store.get("plans", {}).get(today_iso) or (built_dp.get("today") if isinstance(built_dp, dict) else None)
        except Exception:
            plan = store.get("plans", {}).get(today_iso)
    if plan and isinstance(plan.get("items"), list):
        for it in plan["items"]:
            if str(it.get("problem_id") or "").lower() == pid:
                target_min = int(it.get("target_min") or 20)
                if mark_daily_done and not it.get("done"):
                    it["done"] = True
                    updated_daily = True
        if updated_daily:
            save_daily_plan_store(data_dir, store)

    catalog, stats = load_cached_state(user, cache_dir)
    state = load_or_init_dashboard_state(data_dir, user, catalog, stats)
    weekly = state.setdefault("weekly", {})
    logged_map = weekly.setdefault("auto_logged_dates", {})
    today_logged = set(logged_map.get(today_iso) or [])

    updated_weekly = False
    if add_weekly_hours and pid not in today_logged:
        add_hours = (elapsed_sec / 3600.0) if elapsed_sec > 0 else (target_min / 60.0)
        add_hours = round(max(0.1, min(3.0, add_hours)), 1)
        weekly["hours_logged"] = round(float(weekly.get("hours_logged") or 0.0) + add_hours, 1)
        state.setdefault("profile", {})["weekly_hours_logged"] = weekly["hours_logged"]
        today_logged.add(pid)
        logged_map[today_iso] = sorted(today_logged)
        # Keep only last 14 days in auto_logged_dates
        for old_k in sorted(logged_map.keys())[:-14]:
            logged_map.pop(old_k, None)
        updated_weekly = True

    for t in weekly.get("tasks") or []:
        if isinstance(t, dict) and not t.get("done") and pid in str(t.get("text") or "").lower():
            t["done"] = True
            updated_weekly = True

    if updated_weekly:
        save_json(data_dir / "dashboard_state.json", state)

    return {
        "updated_daily": updated_daily,
        "updated_weekly": updated_weekly,
        "weekly": weekly,
        "daily_plan": {
            "today": plan,
            "sr_schedule": store.get("sr_schedule", {}),
            "flash_drill_logs": store.get("flash_drill_logs", [])[:30],
            "modes": DAILY_MODES,
            "focus_modes": list(FOCUS_MODES.values()),
        } if plan else None,
    }


def update_daily_item_status(
    data_dir: Path,
    slot_id: str,
    done: bool | None = None,
    sr_rating: str | None = None,
    date_str: str | None = None,
) -> dict[str, Any]:
    today_iso = date_str or datetime.now(JST).date().isoformat()
    today_dt = datetime.strptime(today_iso, "%Y-%m-%d").date()
    store = load_daily_plan_store(data_dir)
    plan = store.get("plans", {}).get(today_iso)
    if not plan:
        raise ValueError("本日のプランが見つかりません。")
    target = next((x for x in plan.get("items", []) if x.get("slot_id") == slot_id), None)
    if not target:
        raise ValueError(f"指定枠が見つかりません: {slot_id}")

    sr_days_map = {"easy": 90, "slightly_stuck": 21, "unsolved": 7}
    pid = str(target.get("problem_id") or "")
    sr_sched = store.setdefault("sr_schedule", {})

    if done is not None:
        target["done"] = bool(done)
        if sr_rating not in sr_days_map:
            if not target["done"]:
                target["sr_rating"] = None
                target["next_due_date"] = None
                prev_entry = sr_sched.get(pid)
                if (
                    isinstance(prev_entry, dict)
                    and prev_entry.get("last_rated_date") == today_iso
                ):
                    sr_sched.pop(pid, None)

    if sr_rating in sr_days_map:
        days = sr_days_map[sr_rating]
        due = (today_dt + timedelta(days=days)).isoformat()
        target["done"] = True
        target["sr_rating"] = sr_rating
        target["next_due_date"] = due
        prev = sr_sched.get(pid, {})
        slot_kind = str(target.get("kind") or "")
        if slot_kind == "unsolved":
            entry_kind = "unsolved_retry" if sr_rating == "unsolved" else ("unsolved_stuck" if sr_rating == "slightly_stuck" else "reac_sr")
        elif slot_kind == "anti_overfit":
            entry_kind = "anti_overfit_sr"
        else:
            entry_kind = "reac_sr"
        same_day = isinstance(prev, dict) and prev.get("last_rated_date") == today_iso
        sr_sched[pid] = {
            "last_rated_date": today_iso,
            "rating": sr_rating,
            "kind": entry_kind,
            "interval_days": days,
            "next_due_date": due,
            "review_count": int(prev.get("review_count") or 0) + (0 if same_day else 1),
        }

    save_daily_plan_store(data_dir, store)
    return {
        "today": plan,
        "sr_schedule": store.get("sr_schedule", {}),
        "flash_drill_logs": store.get("flash_drill_logs", [])[:30],
        "modes": DAILY_MODES,
        "focus_modes": list(FOCUS_MODES.values()),
    }


def schedule_unsolved_retry(
    data_dir: Path,
    problem_id: str,
    days: int = 7,
    date_str: str | None = None,
) -> dict[str, Any]:
    """Schedule a +N day retry for an unsolved/give-up problem and sync today's mission slot if present."""
    pid = str(problem_id or "").strip().lower()
    if not pid:
        return {"retry_scheduled": False, "retry_due_date": None, "updated_daily": False}
    today_iso = date_str or datetime.now(JST).date().isoformat()
    today_dt = datetime.strptime(today_iso, "%Y-%m-%d").date()
    interval = max(1, int(days or 7))
    due = (today_dt + timedelta(days=interval)).isoformat()

    store = load_daily_plan_store(data_dir)
    sr_sched = store.setdefault("sr_schedule", {})
    prev = sr_sched.get(pid, {}) if isinstance(sr_sched.get(pid), dict) else {}
    same_day_retry = (prev.get("kind") == "unsolved_retry" and prev.get("last_rated_date") == today_iso)
    sr_sched[pid] = {
        "last_rated_date": today_iso,
        "rating": "unsolved",
        "kind": "unsolved_retry",
        "interval_days": interval,
        "next_due_date": due,
        "review_count": int(prev.get("review_count") or 0) + (0 if same_day_retry else 1),
    }

    updated_daily = False
    plan = (store.get("plans") or {}).get(today_iso)
    if isinstance(plan, dict) and isinstance(plan.get("items"), list):
        for it in plan["items"]:
            if not isinstance(it, dict):
                continue
            if str(it.get("problem_id") or "").strip().lower() == pid and it.get("kind") == "unsolved":
                if not it.get("done") or it.get("sr_rating") == "unsolved":
                    it["done"] = True
                    it["sr_rating"] = "unsolved"
                    it["next_due_date"] = due
                    updated_daily = True

    save_daily_plan_store(data_dir, store)
    return {
        "retry_scheduled": True,
        "retry_due_date": due,
        "updated_daily": updated_daily,
    }


BUG_DNA_BUCKETS: list[dict[str, Any]] = [
    {
        "key": "boundary",
        "label": "境界・添字・二分探索",
        "keywords": ["境界", "添字", "index", "size()", "bsearch", "二分探索", "端", "範囲", "配列外", "re", "max_right"],
        "tip": "提出前15秒チェック：size()-1・bsearchのok/ng初期値・配列サイズ動的確保",
    },
    {
        "key": "overflow",
        "label": "オーバーフロー・型・mod",
        "keywords": ["オーバーフロー", "overflow", "1ll", "0ll", "accumulate", "mod", "modint", "精度", "誤差", "setprecision", "pow("],
        "tip": "合計は0LL・シフトは1LL<<x・整数累乗はipow・modは問題文(998 vs 1e9+7)確認",
    },
    {
        "key": "corner",
        "label": "コーナーケース・初期値",
        "keywords": ["コーナー", "n=1", "空配列", "同値", "初期値", "inf", "負数", "m=0", "m=1", "rle", "0のケース"],
        "tip": "N=1 / 答え0 / 同値連続 / 空入力の4パターンを必ず手元テスト",
    },
    {
        "key": "algo",
        "label": "考察・アルゴリズム・貪欲ミス",
        "keywords": ["考察", "貪欲", "greedy", "dp", "解説ac", "発想", "言い換え", "嘘", "グラフ", "木", "構築", "見落とし"],
        "tip": "実装前に「反例が作れないか」を小さいケース(N=3,4)で30秒検証",
    },
    {
        "key": "tle",
        "label": "TLE・計算量・定数倍",
        "keywords": ["tle", "計算量", "定数倍", "unordered_map", "lower_bound", "endl", "set<", "遅い", "mle"],
        "tip": "定数倍注意：setのlower_boundはメンバ関数・座圧はsort+unique・出力は'\\n'",
    },
    {
        "key": "time",
        "label": "時間配分・見切り遅れ",
        "keywords": ["時間配分", "25分", "15分", "20分", "溶かし", "撤退", "見切り", "取りこぼし", "未提出", "詰まり"],
        "tip": "Dは15分・Eは20分で方針が立たなければ一旦別問題を読む（大崩れ防止）",
    },
]


def compute_bug_dna(
    review_queue: list[dict[str, Any]],
    weakness_logs: list[dict[str, Any]],
    submissions: list[dict[str, Any]],
) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    samples: dict[str, list[str]] = defaultdict(list)

    def _kw_match(kw: str, low_text: str) -> bool:
        kl = kw.lower()
        if re.fullmatch(r"[a-z0-9_]+", kl):
            return bool(re.search(rf"(?<![a-z0-9_]){re.escape(kl)}(?![a-z0-9_])", low_text))
        return kl in low_text

    def scan_text(text: str, pid: str, weight: int = 2) -> None:
        low = text.lower()
        for b in BUG_DNA_BUCKETS:
            if any(_kw_match(k, low) for k in b["keywords"]):
                counts[b["key"]] += weight
                if pid and pid not in samples[b["key"]] and len(samples[b["key"]]) < 4:
                    samples[b["key"]].append(pid)

    for wl in weakness_logs or []:
        pid = str(wl.get("problem_id") or "")
        blob = " ".join(
            [
                " ".join(wl.get("tags") or []),
                str(wl.get("memo") or ""),
                str(wl.get("prevention") or ""),
            ]
        )
        scan_text(blob, pid, weight=3)

    for rq in review_queue or []:
        pid = str(rq.get("problem_id") or "")
        fb = rq.get("feedback") or {}
        blob = " ".join(
            [
                str(rq.get("category") or ""),
                " ".join(rq.get("reasons") or []),
                " ".join(str(c) for c in (rq.get("user_comments") or [])),
                " ".join(fb.get("cause_tags") or []),
                str(fb.get("comment_reply") or ""),
                str(fb.get("why_wa_tle") or ""),
                str(fb.get("one_line_lesson") or ""),
            ]
        )
        scan_text(blob, pid, weight=3)

    cutoff_90 = int((datetime.now(JST) - timedelta(days=90)).timestamp())
    tle_pids: set[str] = set()
    re_pids: set[str] = set()
    for s in submissions:
        if int(s.get("epoch_second") or 0) < cutoff_90:
            continue
        res = str(s.get("result") or "")
        pid = str(s.get("problem_id") or "")
        if res == "TLE" and pid not in tle_pids:
            tle_pids.add(pid)
            counts["tle"] += 1
            if pid not in samples["tle"] and len(samples["tle"]) < 4:
                samples["tle"].append(pid)
        elif res == "RE" and pid not in re_pids:
            re_pids.add(pid)
            counts["boundary"] += 1
            if pid not in samples["boundary"] and len(samples["boundary"]) < 4:
                samples["boundary"].append(pid)

    total = sum(counts.values())
    ranked = []
    for b in BUG_DNA_BUCKETS:
        c = counts[b["key"]]
        ranked.append(
            {
                "key": b["key"],
                "label": b["label"],
                "count": c,
                "pct": round((c / total) * 100.0, 1) if total > 0 else 0.0,
                "tip": b["tip"],
                "sample_problems": samples[b["key"]],
            }
        )
    ranked.sort(key=lambda x: (-x["count"], x["key"]))
    top5 = ranked[:5]
    return {
        "total_signals": total,
        "top5": top5,
        "top3": top5[:3],
    }


def compute_contest_time_loss(
    submissions: list[dict[str, Any]],
    contests: list[dict[str, Any]],
    catalog: dict[str, dict[str, Any]],
    limit: int = 10,
) -> dict[str, Any]:
    """Analyze last N participated live ABCs: think+impl time vs WA debug time vs missed D/E."""
    abc_contests: dict[str, dict[str, Any]] = {}
    for c in contests or []:
        cid = str(c.get("id") or "")
        if re.match(r"^abc\d+$", cid) and c.get("start_epoch_second") and c.get("duration_second"):
            abc_contests[cid] = c

    subs_by_cid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in submissions:
        cid = str(s.get("contest_id") or "")
        if cid in abc_contests:
            c = abc_contests[cid]
            st = int(c["start_epoch_second"])
            ed = st + int(c["duration_second"])
            ep = int(s["epoch_second"])
            if st <= ep <= ed:
                subs_by_cid[cid].append(s)

    participated = [
        (int(abc_contests[cid]["start_epoch_second"]), cid)
        for cid in subs_by_cid
    ]
    participated.sort(reverse=True)
    recent_cids = [cid for _st, cid in participated[:limit]]

    contest_rows: list[dict[str, Any]] = []
    d_think_secs: list[int] = []
    e_think_secs: list[int] = []
    debug_totals: list[int] = []
    missed_d = 0
    missed_e = 0
    loss_by_slot: Counter[str] = Counter()

    for cid in recent_cids:
        c = abc_contests[cid]
        st = int(c["start_epoch_second"])
        live_subs = sorted(subs_by_cid[cid], key=lambda x: (int(x["epoch_second"]), int(x["id"])))

        by_pid: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for s in live_subs:
            by_pid[str(s["problem_id"])].append(s)

        ac_times = sorted(
            int(min(int(x["epoch_second"]) for x in psubs if x.get("result") == "AC"))
            for psubs in by_pid.values()
            if any(x.get("result") == "AC" for x in psubs)
        )

        prob_breakdown: list[dict[str, Any]] = []
        total_debug_sec = 0
        total_wa = 0
        ac_count = 0
        missed_de: list[str] = []

        for idx_ch in ("a", "b", "c", "d", "e", "f", "g"):
            pid = f"{cid}_{idx_ch}"
            psubs = by_pid.get(pid)
            label = idx_ch.upper()
            if not psubs:
                if label in {"D", "E"} and pid in catalog:
                    missed_de.append(label)
                    if label == "D":
                        missed_d += 1
                    else:
                        missed_e += 1
                    loss_by_slot[label] += 20
                    prob_breakdown.append(
                        {
                            "slot": label,
                            "problem_id": pid,
                            "status": "未提出",
                            "think_min": 0,
                            "debug_min": 0,
                            "wa": 0,
                        }
                    )
                continue

            first_sub = int(psubs[0]["epoch_second"])
            ac_sub = next((x for x in psubs if x.get("result") == "AC"), None)
            prev_acs = [t for t in ac_times if t < first_sub]
            prev_other_subs = [
                int(x["epoch_second"])
                for x in live_subs
                if str(x["problem_id"]) != pid and int(x["epoch_second"]) < first_sub
            ]
            base_candidates = [st]
            if prev_acs:
                base_candidates.append(prev_acs[-1])
            if prev_other_subs:
                base_candidates.append(prev_other_subs[-1])
            base_ep = max(base_candidates)
            think_sec = max(0, first_sub - base_ep)

            if ac_sub:
                ac_ep = int(ac_sub["epoch_second"])
                wa_cnt = sum(
                    1 for x in psubs
                    if int(x["epoch_second"]) <= ac_ep and x.get("result") not in {"AC", "CE"}
                )
                debug_sec = max(0, ac_ep - first_sub)
                ac_count += 1
                status = "AC"
            else:
                wa_cnt = sum(1 for x in psubs if x.get("result") not in {"AC", "CE"})
                debug_sec = max(0, int(psubs[-1]["epoch_second"]) - first_sub)
                status = "未AC"
                if label in {"D", "E"}:
                    missed_de.append(label)
                    if label == "D":
                        missed_d += 1
                    else:
                        missed_e += 1

            total_wa += wa_cnt
            total_debug_sec += debug_sec
            if label == "D" and status == "AC":
                d_think_secs.append(think_sec)
            if label == "E" and status == "AC":
                e_think_secs.append(think_sec)
            if debug_sec >= 180 or status != "AC":
                loss_by_slot[label] += max(5, debug_sec // 60)

            prob_breakdown.append(
                {
                    "slot": label,
                    "problem_id": pid,
                    "status": status,
                    "think_min": round(think_sec / 60.0, 1),
                    "debug_min": round(debug_sec / 60.0, 1),
                    "wa": wa_cnt,
                }
            )

        debug_totals.append(total_debug_sec)
        contest_rows.append(
            {
                "contest_id": cid,
                "date": datetime.fromtimestamp(st, JST).strftime("%Y-%m-%d"),
                "ac_count": ac_count,
                "total_wa": total_wa,
                "total_debug_min": round(total_debug_sec / 60.0, 1),
                "missed_de": missed_de,
                "problems": prob_breakdown,
            }
        )

    biggest_slot = loss_by_slot.most_common(1)[0][0] if loss_by_slot else "-"
    return {
        "contests": contest_rows,
        "summary": {
            "contest_count": len(contest_rows),
            "avg_debug_min": round((sum(debug_totals) / len(debug_totals)) / 60.0, 1) if debug_totals else 0.0,
            "avg_d_think_min": round((sum(d_think_secs) / len(d_think_secs)) / 60.0, 1) if d_think_secs else None,
            "avg_e_think_min": round((sum(e_think_secs) / len(e_think_secs)) / 60.0, 1) if e_think_secs else None,
            "missed_d_count": missed_d,
            "missed_e_count": missed_e,
            "biggest_loss_slot": biggest_slot,
        },
    }


def build_warmup_pool(catalog: dict[str, dict[str, Any]], stats: dict[str, Any], limit: int = 40) -> list[dict[str, Any]]:
    """Short-implementation Brown-Green problems for Pre-Contest 5-minute brain warmup."""
    ac_set = set(stats["ac_problems"].keys())
    pool = []
    for pid, p in catalog.items():
        d = p.get("difficulty")
        if d is None or not (450 <= d <= 1050):
            continue
        if p.get("series") != "abc" or p.get("problem_index") not in {"B", "C", "D"}:
            continue
        pool.append(
            {
                "id": pid,
                "title": p["title"],
                "difficulty": d,
                "color": p["color"],
                "band": p["band"],
                "url": p["url"],
                "ac": pid in ac_set,
                "n": p["contest_num"],
            }
        )
    pool.sort(key=lambda x: (0 if not x["ac"] else 1, -x["n"]))
    return pool[:limit]


def load_cached_full_state(
    user: str, cache_dir: Path
) -> tuple[dict[str, dict[str, Any]], dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    problems, models = fetch_or_load_metadata(cache_dir, offline=True)
    contests = fetch_or_load_contests(cache_dir, offline=True)
    merged_by_id = fetch_or_load_merged_problems(cache_dir, offline=True)
    submissions, _ = sync_submissions(user, cache_dir, offline=True)
    catalog = build_problem_catalog(problems, models)
    annotate_modern_difficulties(catalog, contests=contests, merged_by_id=merged_by_id, data_dir=cache_dir.parent)
    stats = analyze_submissions(submissions)
    return catalog, stats, submissions, contests


VCON_PRESETS: dict[str, dict[str, Any]] = {
    "abc_100": {
        "id": "abc_100",
        "name": "本番想定 100分セット（A〜F / 6問）",
        "duration_min": 100,
        "description": "A(灰) / B(灰〜茶) / C(茶〜緑) / D(緑〜水) / E(水〜青下位) / F(水上位〜青) を各1問ずつ選出（D 15分 / E 20分アラート）",
        "slots": [
            {"label": "A", "min_diff": 0, "max_diff": 399, "fallback_max": 799, "target_min": 5, "alert_min": 0, "alert25": False},
            {"label": "B", "min_diff": 200, "max_diff": 799, "fallback_max": 999, "target_min": 10, "alert_min": 0, "alert25": False},
            {"label": "C", "min_diff": 500, "max_diff": 1199, "fallback_max": 1350, "target_min": 15, "alert_min": 0, "alert25": False},
            {"label": "D", "min_diff": 800, "max_diff": 1599, "fallback_max": 1699, "target_min": 15, "alert_min": 15, "alert25": True},
            {"label": "E", "min_diff": 1200, "max_diff": 1750, "fallback_max": 1850, "target_min": 20, "alert_min": 20, "alert25": True},
            {"label": "F", "min_diff": 1500, "max_diff": 1999, "fallback_max": 2100, "target_min": 35, "alert_min": 0, "alert25": False},
        ],
    },
    "df_75": {
        "id": "df_75",
        "name": "実戦強化 D〜F集中 75分セット（3問）",
        "duration_min": 75,
        "description": "レート直結の D(1200-1450) / E(1450-1750) / F(1650-1999) 集中演習（アラート: D 15m / E 20m / F 35m目安）",
        "slots": [
            {"label": "D", "min_diff": 1200, "max_diff": 1450, "fallback_max": 1550, "target_min": 15, "alert_min": 15, "alert25": True},
            {"label": "E", "min_diff": 1450, "max_diff": 1750, "fallback_max": 1850, "target_min": 20, "alert_min": 20, "alert25": True},
            {"label": "F", "min_diff": 1650, "max_diff": 1999, "fallback_max": 2100, "target_min": 35, "alert_min": 0, "alert25": False},
        ],
    },
    "gc_60": {
        "id": "gc_60",
        "name": "大崩れ防止 緑〜水穴埋めセット（4問 / 60分）",
        "duration_min": 60,
        "description": "未ACの緑Diff(800-1199) 2問 ＋ 水Diff(1200-1599) 2問で下限パフォーマンスを底上げ（水Diff 20分アラート）",
        "slots": [
            {"label": "G1", "min_diff": 800, "max_diff": 1199, "fallback_max": 1299, "target_min": 12, "alert_min": 0, "alert25": False},
            {"label": "G2", "min_diff": 800, "max_diff": 1199, "fallback_max": 1299, "target_min": 12, "alert_min": 0, "alert25": False},
            {"label": "C1", "min_diff": 1200, "max_diff": 1599, "fallback_max": 1699, "target_min": 18, "alert_min": 20, "alert25": True},
            {"label": "C2", "min_diff": 1200, "max_diff": 1599, "fallback_max": 1699, "target_min": 18, "alert_min": 20, "alert25": True},
        ],
    },
    "by_90": {
        "id": "by_90",
        "name": "入青〜入黄チャレンジセット（3問 / 90分）",
        "duration_min": 90,
        "description": "青上位(1750-1999) 2問 ＋ 黄入門(2000-2150) 1問で高難度への突破力を養成",
        "slots": [
            {"label": "B1", "min_diff": 1750, "max_diff": 1999, "fallback_max": 2050, "target_min": 25, "alert_min": 0, "alert25": False},
            {"label": "B2", "min_diff": 1750, "max_diff": 1999, "fallback_max": 2050, "target_min": 30, "alert_min": 0, "alert25": False},
            {"label": "Y1", "min_diff": 2000, "max_diff": 2150, "fallback_max": 2250, "target_min": 35, "alert_min": 0, "alert25": False},
        ],
    },
}


def _pick_custom_vcon_slot(
    slot_spec: dict[str, Any],
    exclude_ids: set[str],
    data_dir: Path | None = None,
    ac_mode: str = "mix",
) -> dict[str, Any]:
    lo = int(slot_spec["min_diff"])
    hi = int(slot_spec["max_diff"])
    target_diff = int((lo + hi) // 2)
    ddir = data_dir or (REPO_ROOT / "data")

    # 1. Prefer spoiler-free unseen stock pool strictly within [lo, hi] (pops & consumes 1 stock!)
    stock_items = load_custom_stock(ddir)
    stock_cands: list[tuple[int, int, int, int]] = []
    for idx, sp in enumerate(stock_items):
        sid = str(sp.get("id") or "")
        if not sid or sid in exclude_ids:
            continue
        sdiff = int(round(float(sp.get("difficulty") or sp.get("estimated_diff") or target_diff)))
        if lo <= sdiff <= hi:
            stock_cands.append((abs(sdiff - target_diff), -idx, idx, sdiff))
    if stock_cands:
        stock_cands.sort()
        _, _, pick_idx, cdiff = stock_cands[0]
        cp = stock_items.pop(pick_idx)
        cp["drawn_from_stock_at"] = datetime.now(JST).strftime("%Y-%m-%d %H:%M JST")
        save_custom_stock(ddir, stock_items)
        saved_all = load_custom_problems(ddir)
        saved_all.insert(0, cp)
        save_custom_problems(ddir, saved_all[:1000])
        return {
            "slot": slot_spec["label"],
            "target_min": slot_spec.get("target_min"),
            "alert_min": int(slot_spec.get("alert_min") or (25 if slot_spec.get("alert25") else 0)),
            "alert25": bool(slot_spec.get("alert25", False)),
            "min_diff": lo,
            "max_diff": hi,
            "id": str(cp["id"]),
            "contest_id": "custom",
            "band": f"ストック初見 ({cp.get('topic') or 'オリジナル'})",
            "title": str(cp.get("title") or cp["id"]),
            "difficulty": cdiff,
            "color": diff_color_label(cdiff),
            "status": "ストック初見",
            "url": "",
            "tags": [str(cp.get("topic") or "自作問題")],
            "focus_matched": True,
            "is_custom": True,
            "custom_generated": True,
            "custom_problem_id": str(cp["id"]),
            "seed_id": str(cp.get("source_item_id") or ""),
            "was_already_ac": False,
            "drawn_from_stock": True,
        }

    # 2. Next prefer saved active custom problems strictly within [lo, hi]
    saved = load_custom_problems(ddir)
    saved_cands = []
    for cp in saved:
        cid = str(cp.get("id") or "")
        if not cid or cid in exclude_ids:
            continue
        is_ac = str(cp.get("status") or "") == "AC"
        if ac_mode == "unsolved" and is_ac:
            continue
        cdiff = int(round(float(cp.get("difficulty") or cp.get("estimated_diff") or target_diff)))
        if lo <= cdiff <= hi:
            saved_cands.append((cp, cdiff, is_ac))
    if saved_cands:
        unac_saved = [x for x in saved_cands if not x[2]]
        cp, cdiff, is_ac = random.choice(unac_saved if unac_saved else saved_cands)
        return {
            "slot": slot_spec["label"],
            "target_min": slot_spec.get("target_min"),
            "alert_min": int(slot_spec.get("alert_min") or (25 if slot_spec.get("alert25") else 0)),
            "alert25": bool(slot_spec.get("alert25", False)),
            "min_diff": lo,
            "max_diff": hi,
            "id": str(cp["id"]),
            "contest_id": "custom",
            "band": f"自作問題 ({cp.get('topic') or 'オリジナル'})",
            "title": str(cp.get("title") or cp["id"]),
            "difficulty": cdiff,
            "color": diff_color_label(cdiff),
            "status": "既AC(自作)" if is_ac else "自作初見",
            "url": "",
            "tags": [str(cp.get("topic") or "自作問題")],
            "focus_matched": True,
            "is_custom": True,
            "custom_generated": True,
            "custom_problem_id": str(cp["id"]),
            "seed_id": str(cp.get("source_item_id") or ""),
            "was_already_ac": is_ac,
        }

    # 3. Otherwise create an on-demand slot strictly clamped to [lo, hi]
    #    (Only attach an external seed if that seed's diff also fits [lo, hi], so A-slots stay A-level!)
    seed_excl = {x.replace("custom_seed_", "", 1) for x in exclude_ids if str(x).startswith("custom_seed_")} | exclude_ids
    seed = pick_random_external_seed(target_diff=target_diff, exclude_ids=seed_excl, data_dir=ddir)
    if seed:
        raw_sdiff = int(seed.get("diff") or target_diff)
        if not (lo <= raw_sdiff <= hi):
            seed = None
    seed_id = str(seed["id"]) if seed else f"orig_{slot_spec['label'].lower()}_{random.randint(1000, 9999)}"
    sdiff = int(seed.get("diff") or target_diff) if seed else target_diff
    sdiff = max(lo, min(hi, sdiff))
    return {
        "slot": slot_spec["label"],
        "target_min": slot_spec.get("target_min"),
        "alert_min": int(slot_spec.get("alert_min") or (25 if slot_spec.get("alert25") else 0)),
        "alert25": bool(slot_spec.get("alert25", False)),
        "min_diff": lo,
        "max_diff": hi,
        "id": f"custom_seed_{seed_id}",
        "contest_id": "custom",
        "band": "自作初見（競技画面でAI生成）",
        "title": f"オリジナル初見問題（{slot_spec['label']}枠）",
        "difficulty": sdiff,
        "color": diff_color_label(sdiff),
        "status": "自作初見(未生成)",
        "url": "",
        "tags": ["自作初見"],
        "focus_matched": True,
        "is_custom": True,
        "custom_generated": False,
        "custom_problem_id": "",
        "seed_id": str(seed["id"]) if seed else "",
        "was_already_ac": False,
    }


def _pick_slot_problem(
    catalog: dict[str, dict[str, Any]],
    ac_set: set[str],
    attempted_set: set[str],
    slot_spec: dict[str, Any],
    exclude_ids: set[str],
    attempted_mode: str = "include",
    contest_scope: str = "abc_arc",
    focus: str = "balanced",
    tag_map: dict[str, list[str]] | None = None,
    ac_mode: str = "unsolved",
    adaptive_offsets: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    lo = int(slot_spec["min_diff"])
    hi = int(slot_spec["max_diff"])
    fb_hi = int(slot_spec.get("fallback_max", hi + 200))
    fk = normalize_focus_mode(focus)
    tmap = tag_map or {}
    norm_ac_mode = str(ac_mode or "unsolved").strip().lower()
    if norm_ac_mode not in {"unsolved", "mix", "all"}:
        norm_ac_mode = "unsolved"

    def collect(
        min_d: int,
        max_d: int,
        scope: str,
        allow_ac_fallback: bool = False,
        ac_only: bool = False,
        focus_only: bool = False,
        allow_unrated_focus: bool = False,
    ) -> list[dict[str, Any]]:
        out = []
        for pid, p in catalog.items():
            if pid in exclude_ids:
                continue
            in_ac = pid in ac_set
            if ac_only:
                if not in_ac:
                    continue
            elif not allow_ac_fallback and in_ac:
                continue
            if focus_only and not problem_matches_focus(pid, fk, tmap):
                continue
            d = p["difficulty"]
            b_delta = _problem_bayesian_diff_delta(p, tmap, adaptive_offsets)
            eff_lo = max(0, min_d + b_delta)
            eff_hi = max(200, max_d + b_delta)
            if d is None:
                if not (focus_only and allow_unrated_focus):
                    continue
            elif d < eff_lo or d > eff_hi:
                continue
            is_att = pid in attempted_set
            if not ac_only and attempted_mode == "exclude" and is_att:
                continue
            if scope == "abc" and p["series"] != "abc":
                continue
            if scope == "abc_arc" and p["series"] not in {"abc", "arc"}:
                continue
            out.append(p)
        return out

    allow_ac_main = norm_ac_mode == "all"
    want_mix_ac = norm_ac_mode == "mix" and random.random() < 0.35

    pool: list[dict[str, Any]] = []
    if want_mix_ac:
        if fk != "balanced":
            pool = collect(lo, hi, contest_scope, ac_only=True, focus_only=True)
            if not pool and contest_scope != "all":
                pool = collect(lo, hi, "all", ac_only=True, focus_only=True)
        if not pool:
            pool = collect(lo, hi, contest_scope, ac_only=True)
        if not pool and contest_scope != "all":
            pool = collect(lo, hi, "all", ac_only=True)

    if not pool and fk != "balanced":
        pool = collect(lo, hi, contest_scope, allow_ac_fallback=allow_ac_main, focus_only=True)
        if not pool and contest_scope != "all":
            pool = collect(lo, hi, "all", allow_ac_fallback=allow_ac_main, focus_only=True)
        if not pool:
            pool = collect(max(0, lo - 150), fb_hi, "all", allow_ac_fallback=allow_ac_main, focus_only=True, allow_unrated_focus=True)
        if not pool:
            pool = collect(max(0, lo - 300), fb_hi + 200, "all", allow_ac_fallback=allow_ac_main, focus_only=True, allow_unrated_focus=True)

    if not pool:
        pool = collect(lo, hi, contest_scope, allow_ac_fallback=allow_ac_main)
    if not pool and contest_scope != "all":
        pool = collect(lo, hi, "all", allow_ac_fallback=allow_ac_main)
    if not pool:
        pool = collect(max(0, lo - 100), fb_hi, "all", allow_ac_fallback=allow_ac_main)
    if not pool:
        pool = collect(lo, hi, "abc_arc", allow_ac_fallback=True)
    if not pool:
        return None

    if attempted_mode == "prefer" and not want_mix_ac:
        att_pool = [p for p in pool if p["id"] in attempted_set]
        if att_pool:
            if random.random() < 0.7 or len(att_pool) == len(pool):
                pool = att_pool

    chosen = random.choice(pool)
    is_att = chosen["id"] in attempted_set
    is_ac_fb = chosen["id"] in ac_set
    matched_tags = problem_matches_focus(chosen["id"], fk, tmap)
    if is_ac_fb:
        st_label = "既AC(復習)" if norm_ac_mode != "unsolved" else "AC済(補充)"
    elif is_att:
        st_label = "Attempted"
    else:
        st_label = "Unsolved"
    return {
        "slot": slot_spec["label"],
        "target_min": slot_spec.get("target_min"),
        "alert_min": int(slot_spec.get("alert_min") or (25 if slot_spec.get("alert25") else 0)),
        "alert25": bool(slot_spec.get("alert25", False)),
        "min_diff": lo,
        "max_diff": hi,
        "id": chosen["id"],
        "contest_id": chosen["contest_id"],
        "band": chosen["band"],
        "title": chosen["title"],
        "difficulty": chosen["difficulty"],
        "color": chosen["color"],
        "status": st_label,
        "was_already_ac": bool(is_ac_fb),
        "is_custom": False,
        "url": chosen["url"],
        "tags": tmap.get(chosen["id"].lower(), []),
        "focus_matched": bool(matched_tags),
    }


def generate_vcon_set(
    catalog: dict[str, dict[str, Any]],
    stats: dict[str, Any],
    preset_id: str,
    attempted_mode: str = "include",
    contest_scope: str = "abc_arc",
    exclude_ids: set[str] | None = None,
    focus: str = "balanced",
    tag_map: dict[str, list[str]] | None = None,
    ac_mode: str = "unsolved",
    custom_count: int | str = 0,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    if preset_id not in VCON_PRESETS:
        raise ValueError(f"Unknown vcon preset: {preset_id}")
    fk = normalize_focus_mode(focus)
    preset = VCON_PRESETS[preset_id]
    ac_set = set(stats["ac_problems"].keys())
    attempted_set = stats["attempted_only"]
    used = set(exclude_ids or set())
    slots = preset["slots"]
    adaptive_offsets = compute_bayesian_practice_profile(catalog, stats, data_dir=data_dir, tag_map=tag_map)
    raw_cc = str(custom_count if custom_count is not None else "0").strip().lower()

    # Pick which slot indices become original custom problems
    custom_indices: set[int] = set()
    if raw_cc == "all":
        custom_indices = set(range(len(slots)))
    elif raw_cc == "random":
        custom_indices = {i for i in range(len(slots)) if random.random() < 0.4}
    else:
        try:
            n_req = max(0, min(int(raw_cc), len(slots)))
        except Exception:
            n_req = 0
        if n_req > 0:
            custom_indices = set(random.sample(range(len(slots)), n_req))
    c_cnt = len(custom_indices)

    picked: list[dict[str, Any]] = []
    for idx, spec in enumerate(slots):
        if idx in custom_indices:
            item = _pick_custom_vcon_slot(spec, used, data_dir=data_dir, ac_mode=ac_mode)
        else:
            item = _pick_slot_problem(
                catalog,
                ac_set,
                attempted_set,
                spec,
                used,
                attempted_mode,
                contest_scope,
                focus=fk,
                tag_map=tag_map,
                ac_mode=ac_mode,
                adaptive_offsets=adaptive_offsets,
            )
        if item is not None:
            used.add(item["id"])
            if item.get("seed_id"):
                used.add(str(item["seed_id"]))
            picked.append(item)

    return {
        "preset_id": preset["id"],
        "preset_name": preset["name"],
        "duration_min": preset["duration_min"],
        "description": preset["description"],
        "attempted_mode": attempted_mode,
        "contest_scope": contest_scope,
        "ac_mode": ac_mode,
        "custom_count": c_cnt,
        "focus": fk,
        "focus_label": FOCUS_MODES[fk]["label"],
        "adaptive_adhoc_offsets": adaptive_offsets,
        "problems": picked,
    }


def reroll_vcon_slot(
    catalog: dict[str, dict[str, Any]],
    stats: dict[str, Any],
    preset_id: str,
    slot_index: int,
    attempted_mode: str = "include",
    contest_scope: str = "abc_arc",
    exclude_ids: set[str] | None = None,
    focus: str = "balanced",
    tag_map: dict[str, list[str]] | None = None,
    ac_mode: str = "unsolved",
    is_custom: bool = False,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    if preset_id not in VCON_PRESETS:
        raise ValueError(f"Unknown vcon preset: {preset_id}")
    slots = VCON_PRESETS[preset_id]["slots"]
    if slot_index < 0 or slot_index >= len(slots):
        raise ValueError(f"Invalid slot_index: {slot_index}")
    if is_custom:
        return _pick_custom_vcon_slot(slots[slot_index], set(exclude_ids or set()), data_dir=data_dir, ac_mode=ac_mode)
    fk = normalize_focus_mode(focus)
    ac_set = set(stats["ac_problems"].keys())
    attempted_set = stats["attempted_only"]
    adaptive_offsets = compute_bayesian_practice_profile(catalog, stats, data_dir=data_dir, tag_map=tag_map)
    item = _pick_slot_problem(
        catalog,
        ac_set,
        attempted_set,
        slots[slot_index],
        set(exclude_ids or set()),
        attempted_mode,
        contest_scope,
        focus=fk,
        tag_map=tag_map,
        ac_mode=ac_mode,
        adaptive_offsets=adaptive_offsets,
    )
    if item is None:
        raise ValueError("該当条件で差し替え可能な候補が見つかりませんでした。")
    return item


def sync_check_vcon(
    user: str,
    cache_dir: Path,
    started_at_epoch: int,
    duration_sec: int,
    problem_ids: list[str],
    offline: bool = False,
) -> dict[str, Any]:
    atcoder_pids = [pid for pid in problem_ids if not str(pid).startswith("custom_")]
    submissions, added = sync_submissions(user, cache_dir, full=False, offline=offline)
    end_epoch = started_at_epoch + duration_sec
    pid_set = set(atcoder_pids)
    per_prob: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in submissions:
        pid = str(s["problem_id"])
        ep = int(s["epoch_second"])
        if pid in pid_set and started_at_epoch <= ep <= end_epoch:
            per_prob[pid].append(s)

    results: dict[str, dict[str, Any]] = {}
    for pid in atcoder_pids:
        subs = sorted(per_prob.get(pid, []), key=lambda x: (int(x["epoch_second"]), int(x["id"])))
        wa_before_ac = 0
        ac_lap: int | None = None
        for s in subs:
            res = str(s.get("result") or "")
            if res == "AC":
                ac_lap = int(s["epoch_second"]) - started_at_epoch
                break
            if res != "CE":
                wa_before_ac += 1
        if ac_lap is not None:
            results[pid] = {"result": "AC", "lap_sec": ac_lap, "wa": wa_before_ac}
        elif subs:
            results[pid] = {"result": "WA", "lap_sec": None, "wa": wa_before_ac}
        else:
            results[pid] = {"result": "未着手", "lap_sec": None, "wa": 0}

    return {
        "added_submissions": added,
        "checked_at_jst": datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST"),
        "results": results,
    }


def load_vcon_history(data_dir: Path) -> list[dict[str, Any]]:
    path = data_dir / "vcon_history.json"
    if not path.exists():
        return []
    data = load_json(path)
    return data if isinstance(data, list) else []


def load_review_queue(data_dir: Path) -> list[dict[str, Any]]:
    path = data_dir / "review_queue.json"
    if not path.exists():
        return []
    data = load_json(path)
    if not isinstance(data, list):
        return []
    cutoff_epoch = int(time.time()) - 14 * 86400
    changed = False
    for item in data:
        if isinstance(item, dict) and item.get("status") == "pending":
            ep = int(item.get("submitted_epoch") or 0)
            if ep > 0 and ep < cutoff_epoch:
                item["status"] = "archived"
                changed = True
    if changed:
        try:
            save_json(path, data)
        except Exception:
            pass
    return data


def save_review_queue(data_dir: Path, queue: list[dict[str, Any]]) -> None:
    save_json(data_dir / "review_queue.json", queue)


def update_review_queue(
    data_dir: Path,
    catalog: dict[str, dict[str, Any]],
    submissions: list[dict[str, Any]],
    stats: dict[str, Any],
    contests: list[dict[str, Any]] | None = None,
    lookback_days: int = 14,
) -> tuple[list[dict[str, Any]], int]:
    """Detect struggled AC / Attempted / High-Diff AC / Live ABC missed D-F into data/review_queue.json."""
    existing = load_review_queue(data_dir)
    ac_problems: dict[str, int] = stats["ac_problems"]

    # Track already-registered or reviewed submission IDs and reviewed problem epochs (fixes H-1 respawn bug)
    seen_anchor_ids: set[int] = set()
    seen_item_ids: set[str] = set()
    reviewed_sub_ids: set[int] = set()
    reviewed_problem_until: dict[str, int] = {}
    pending_pids: set[str] = set()

    for item in existing:
        if item.get("id"):
            seen_item_ids.add(str(item["id"]))
        pid_ex = str(item.get("problem_id") or "")
        if item.get("status") == "pending" and pid_ex:
            pending_pids.add(pid_ex)
        for key in ("anchor_submission_id", "ac_submission_id", "latest_non_ac_submission_id"):
            val = item.get(key)
            if isinstance(val, int):
                if key == "anchor_submission_id":
                    seen_anchor_ids.add(val)
                if item.get("status") == "reviewed":
                    reviewed_sub_ids.add(val)
        if item.get("status") == "reviewed" and pid_ex:
            ep_ex = int(item.get("submitted_epoch") or 0) + 60
            rev_at_str = str(item.get("reviewed_at") or "").replace(" JST", "").strip()
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                try:
                    dt_rev = datetime.strptime(rev_at_str, fmt).replace(tzinfo=JST)
                    ep_ex = max(ep_ex, int(dt_rev.timestamp()))
                    break
                except ValueError:
                    pass
            reviewed_problem_until[pid_ex] = max(reviewed_problem_until.get(pid_ex, 0), ep_ex)

    now_jst = datetime.now(JST)
    cutoff_epoch = int((now_jst - timedelta(days=lookback_days)).timestamp())
    session_gap_sec = 6 * 3600  # 6 hours splits distinct solving sessions

    by_problem: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in submissions:
        if int(s["epoch_second"]) >= cutoff_epoch:
            by_problem[str(s["problem_id"])].append(s)

    new_entries: list[dict[str, Any]] = []
    upgraded_pids: set[str] = set()

    for pid, recent_subs in by_problem.items():
        recent_subs.sort(key=lambda x: (int(x["epoch_second"]), int(x["id"])))
        sessions: list[list[dict[str, Any]]] = []
        for s in recent_subs:
            if not sessions or (int(s["epoch_second"]) - int(sessions[-1][-1]["epoch_second"])) > session_gap_sec:
                sessions.append([s])
            else:
                sessions[-1].append(s)

        p = catalog.get(pid)
        title = p["title"] if p else pid
        diff = p["difficulty"] if p else None
        col = p["color"] if p else "未設定"
        p_url = p["url"] if p else problem_url(str(recent_subs[-1]["contest_id"]), pid)

        is_currently_ac = pid in ac_problems
        candidate: dict[str, Any] | None = None

        if not is_currently_ac:
            sess = sessions[-1]
            non_ac_subs = [s for s in sess if s.get("result") not in {"AC", "CE"}]
            latest_non_ac = non_ac_subs[-1] if non_ac_subs else sess[-1]
            wa_count = len(non_ac_subs)
            elapsed_sec = max(0, int(sess[-1]["epoch_second"]) - int(sess[0]["epoch_second"]))
            anchor_id = int(latest_non_ac["id"])
            sub_ep = int(latest_non_ac["epoch_second"])
            if (
                anchor_id not in seen_anchor_ids
                and anchor_id not in reviewed_sub_ids
                and sub_ep > reviewed_problem_until.get(pid, 0)
            ):
                candidate = {
                    "id": f"rq-{pid}-{anchor_id}",
                    "detected_at": now_jst.strftime("%Y-%m-%d %H:%M JST"),
                    "submitted_at": datetime.fromtimestamp(sub_ep, JST).strftime("%Y-%m-%d %H:%M JST"),
                    "submitted_epoch": sub_ep,
                    "problem_id": pid,
                    "title": title,
                    "difficulty": diff,
                    "color": col,
                    "problem_url": p_url,
                    "category": "未AC",
                    "reasons": [f"未AC (Attempted / 非AC {wa_count}回)"],
                    "wa_count": wa_count,
                    "elapsed_sec": elapsed_sec,
                    "anchor_submission_id": anchor_id,
                    "latest_non_ac_submission_id": anchor_id,
                    "latest_non_ac_url": submission_url(str(latest_non_ac["contest_id"]), anchor_id),
                    "ac_submission_id": None,
                    "ac_url": None,
                    "status": "pending",
                    "reviewed_at": None,
                    "user_comments": [],
                    "feedback": None,
                }
        else:
            first_ac_epoch = ac_problems[pid]
            target_sess: list[dict[str, Any]] | None = None
            target_ac_sub: dict[str, Any] | None = None
            for sess in sessions:
                acs = [s for s in sess if s.get("result") == "AC"]
                if acs:
                    if any(int(s["epoch_second"]) == first_ac_epoch for s in acs):
                        target_sess = sess
                        target_ac_sub = next(s for s in acs if int(s["epoch_second"]) == first_ac_epoch)
                        break
                    target_sess = sess
                    target_ac_sub = acs[0]

            if target_sess is not None and target_ac_sub is not None:
                ac_id = int(target_ac_sub["id"])
                ac_ep = int(target_ac_sub["epoch_second"])
                non_ac_before = [
                    s
                    for s in target_sess
                    if (int(s["epoch_second"]), int(s["id"])) < (ac_ep, ac_id)
                    and s.get("result") not in {"AC", "CE"}
                ]
                wa_count = len(non_ac_before)
                elapsed_sec = max(0, ac_ep - int(target_sess[0]["epoch_second"]))

                is_struggle = wa_count >= 2 or elapsed_sec >= 25 * 60
                is_new_unique = first_ac_epoch >= cutoff_epoch and ac_ep == first_ac_epoch
                is_high_diff = is_new_unique and diff is not None and diff >= 1600

                if (
                    (is_struggle or is_high_diff)
                    and ac_id not in seen_anchor_ids
                    and ac_id not in reviewed_sub_ids
                    and ac_ep > reviewed_problem_until.get(pid, 0)
                ):
                    reasons: list[str] = []
                    if is_struggle:
                        parts = []
                        if wa_count >= 2:
                            parts.append(f"非AC {wa_count}回")
                        if elapsed_sec >= 25 * 60:
                            parts.append(f"所要 {elapsed_sec // 60}分")
                        reasons.append(f"苦戦AC ({' / '.join(parts)})")
                    if is_high_diff:
                        reasons.append(f"高難度AC (Diff {diff} {col})")

                    latest_non_ac = non_ac_before[-1] if non_ac_before else None
                    candidate = {
                        "id": f"rq-{pid}-{ac_id}",
                        "detected_at": now_jst.strftime("%Y-%m-%d %H:%M JST"),
                        "submitted_at": datetime.fromtimestamp(ac_ep, JST).strftime("%Y-%m-%d %H:%M JST"),
                        "submitted_epoch": ac_ep,
                        "problem_id": pid,
                        "title": title,
                        "difficulty": diff,
                        "color": col,
                        "problem_url": p_url,
                        "category": "苦戦AC" if is_struggle else "高難度AC",
                        "reasons": reasons,
                        "wa_count": wa_count,
                        "elapsed_sec": elapsed_sec,
                        "anchor_submission_id": ac_id,
                        "latest_non_ac_submission_id": int(latest_non_ac["id"]) if latest_non_ac else None,
                        "latest_non_ac_url": (
                            submission_url(str(latest_non_ac["contest_id"]), int(latest_non_ac["id"]))
                            if latest_non_ac
                            else None
                        ),
                        "ac_submission_id": ac_id,
                        "ac_url": submission_url(str(target_ac_sub["contest_id"]), ac_id),
                        "status": "pending",
                        "reviewed_at": None,
                        "user_comments": [],
                        "feedback": None,
                    }
                    upgraded_pids.add(pid)

        if candidate is not None:
            new_entries.append(candidate)

    # H-4: Live ABC contest missed D/E/F detection (including 0-submission withdrawals!)
    if contests:
        contest_lookback_epoch = int((now_jst - timedelta(days=30)).timestamp())
        new_pids = {ne["problem_id"] for ne in new_entries}
        for c in contests:
            cid = str(c.get("id") or "").lower()
            series, cnum = parse_contest_series(cid)
            if series != "abc" or cnum <= 0:
                continue
            start_ep = int(c.get("start_epoch_second") or 0)
            dur_sec = int(c.get("duration_second") or 6000)
            end_ep = start_ep + dur_sec
            if start_ep < contest_lookback_epoch or start_ep > int(now_jst.timestamp()):
                continue

            live_subs = [
                s
                for s in submissions
                if str(s.get("contest_id") or "").lower() == cid
                and start_ep <= int(s["epoch_second"]) <= end_ep
            ]
            if not live_subs:
                continue

            live_ac_pids = {str(s["problem_id"]) for s in live_subs if s.get("result") == "AC"}
            for letter in ("d", "e", "f"):
                pid = f"{cid}_{letter}"
                if pid in live_ac_pids or pid in ac_problems:
                    continue
                if pid in new_pids or pid in pending_pids:
                    continue
                if end_ep <= reviewed_problem_until.get(pid, 0):
                    continue
                rq_id = f"rq-live-{pid}"
                if rq_id in seen_item_ids:
                    continue
                p = catalog.get(pid)
                if not p:
                    continue
                prob_live_subs = [s for s in live_subs if str(s.get("problem_id")) == pid and s.get("result") not in {"AC", "CE"}]
                latest_non_ac = prob_live_subs[-1] if prob_live_subs else None
                new_entries.append(
                    {
                        "id": rq_id,
                        "detected_at": now_jst.strftime("%Y-%m-%d %H:%M JST"),
                        "submitted_at": datetime.fromtimestamp(end_ep, JST).strftime("%Y-%m-%d %H:%M JST"),
                        "submitted_epoch": end_ep,
                        "problem_id": pid,
                        "title": p["title"],
                        "difficulty": p["difficulty"],
                        "color": p["color"],
                        "problem_url": p["url"],
                        "category": "本番取りこぼし",
                        "reasons": [
                            f"本番ABC({cid.upper()})時間内未AC"
                            + (f" / 非AC {len(prob_live_subs)}回" if prob_live_subs else " / 未提出撤退")
                        ],
                        "wa_count": len(prob_live_subs),
                        "elapsed_sec": 0,
                        "anchor_submission_id": int(latest_non_ac["id"]) if latest_non_ac else None,
                        "latest_non_ac_submission_id": int(latest_non_ac["id"]) if latest_non_ac else None,
                        "latest_non_ac_url": (
                            submission_url(cid, int(latest_non_ac["id"])) if latest_non_ac else None
                        ),
                        "ac_submission_id": None,
                        "ac_url": None,
                        "status": "pending",
                        "reviewed_at": None,
                        "user_comments": [],
                        "feedback": None,
                    }
                )
                new_pids.add(pid)

    # Remove stale pending "未AC" / "本番取りこぼし" items if the problem is now AC'd (or upgraded)
    cleaned_existing = []
    for item in existing:
        pid = item.get("problem_id")
        if item.get("status") == "pending" and item.get("category") in {"未AC", "本番取りこぼし"}:
            if pid in ac_problems or pid in upgraded_pids:
                continue
            if any(ne["problem_id"] == pid and ne["category"] in {"未AC", "本番取りこぼし"} for ne in new_entries):
                continue
        cleaned_existing.append(item)

    merged = new_entries + cleaned_existing
    merged.sort(
        key=lambda x: (
            0 if x.get("status") == "pending" else 1,
            -int(x.get("submitted_epoch") or 0),
        )
    )
    save_review_queue(data_dir, merged)
    return merged, len(new_entries)


def save_vcon_history(data_dir: Path, history: list[dict[str, Any]]) -> None:
    save_json(data_dir / "vcon_history.json", history)


def compute_vcon_analytics(history: list[dict[str, Any]]) -> dict[str, Any]:
    de_laps_all: list[int] = []
    de_trend: list[dict[str, Any]] = []
    f_total = 0
    f_ac = 0
    unsolved_review_targets: list[dict[str, Any]] = []

    # Chronological order for trend chart
    for sess in reversed(history):
        sess_de_laps: list[int] = []
        for p in sess.get("problems", []):
            slot = str(p.get("slot") or "").upper()
            res = p.get("result")
            lap = p.get("lap_sec")
            wa = int(p.get("wa") or 0)
            is_de = slot in {"D", "E", "C1", "C2"}
            is_f = slot == "F"
            if is_de and res == "AC" and isinstance(lap, (int, float)):
                de_laps_all.append(int(lap))
                sess_de_laps.append(int(lap))
            if is_f:
                f_total += 1
                if res == "AC":
                    f_ac += 1
            if res != "AC" or wa >= 2:
                unsolved_review_targets.append(
                    {
                        "session_date": sess.get("date"),
                        "preset_name": sess.get("preset_name"),
                        "slot": slot,
                        "id": p.get("id"),
                        "title": p.get("title"),
                        "difficulty": p.get("difficulty"),
                        "color": p.get("color"),
                        "result": res,
                        "wa": wa,
                        "url": p.get("url"),
                    }
                )
        if sess_de_laps:
            avg_sec = round(sum(sess_de_laps) / len(sess_de_laps))
            de_trend.append(
                {
                    "date": str(sess.get("date") or "")[:10],
                    "preset": sess.get("preset_id"),
                    "avg_sec": avg_sec,
                    "avg_min": round(avg_sec / 60.0, 1),
                    "count": len(sess_de_laps),
                }
            )

    de_avg_sec = round(sum(de_laps_all) / len(de_laps_all)) if de_laps_all else None
    f_rate = round((f_ac / f_total) * 100.0, 1) if f_total > 0 else None
    unsolved_review_targets.reverse()

    return {
        "total_sessions": len(history),
        "de_avg_sec": de_avg_sec,
        "de_avg_min": round(de_avg_sec / 60.0, 1) if de_avg_sec is not None else None,
        "de_ac_count": len(de_laps_all),
        "de_trend": de_trend[-12:],
        "f_ac": f_ac,
        "f_total": f_total,
        "f_solve_rate_pct": f_rate,
        "review_targets": unsolved_review_targets[:20],
    }



def build_recent_ac_problems(
    submissions: list[dict[str, Any]],
    catalog: dict[str, dict[str, Any]],
    limit: int = 30,
) -> list[dict[str, Any]]:
    """Build list of recently AC'd unique problems (newest first) with AC/non-AC links."""
    by_pid: dict[str, dict[str, Any]] = {}
    ordered = sorted(
        submissions,
        key=lambda s: int(s.get("epoch_second") or 0),
        reverse=True,
    )
    for sub in ordered:
        pid = str(sub.get("problem_id") or "").strip().lower()
        if not pid:
            continue
        res = str(sub.get("result") or "")
        ep = int(sub.get("epoch_second") or 0)
        cid = str(sub.get("contest_id") or (pid.split("_")[0] if "_" in pid else ""))
        sid = sub.get("id")
        sub_url = f"https://atcoder.jp/contests/{cid}/submissions/{sid}" if cid and sid else ""

        if res == "AC":
            if pid not in by_pid:
                meta = catalog.get(pid) or {}
                diff = meta.get("difficulty")
                by_pid[pid] = {
                    "problem_id": pid,
                    "title": meta.get("title") or pid,
                    "difficulty": diff,
                    "color": diff_color_label(diff),
                    "problem_url": meta.get("url") or (f"https://atcoder.jp/contests/{cid}/tasks/{pid}" if cid else ""),
                    "ac_submission_id": sid,
                    "ac_url": sub_url,
                    "latest_non_ac_url": "",
                    "wa_count": 0,
                    "language": str(sub.get("language") or ""),
                    "submitted_epoch": ep,
                    "submitted_at": datetime.fromtimestamp(ep, JST).strftime("%Y-%m-%d %H:%M JST") if ep else "",
                }
        else:
            if pid in by_pid:
                by_pid[pid]["wa_count"] += 1
                if not by_pid[pid]["latest_non_ac_url"] and sub_url:
                    by_pid[pid]["latest_non_ac_url"] = sub_url

    items = sorted(by_pid.values(), key=lambda x: int(x.get("submitted_epoch") or 0), reverse=True)
    return items[:limit]



# =============================================================================
# Structured Curriculum (AtCoder + External High-Signal Sites) & Local C++ Judge
# =============================================================================

CURRICULUM_MODULES: list[dict[str, Any]] = [
    {
        "id": "dp_advanced",
        "title": "1. DP高速化・高度なDP",
        "target": "青〜黄の要（状態設計・遷移高速化）",
        "items": [
            {
                "id": "dp_q",
                "site": "AtCoder",
                "title": "EDPC Q - Flowers",
                "diff": 1150,
                "url": "https://atcoder.jp/contests/dp/tasks/dp_q"
            },
            {
                "id": "abc207_e",
                "site": "AtCoder",
                "title": "ABC207 E - Mod i",
                "diff": 1650,
                "url": "https://atcoder.jp/contests/abc207/tasks/abc207_e"
            },
            {
                "id": "dp_w",
                "site": "AtCoder",
                "title": "EDPC W - Intervals",
                "diff": 1650,
                "url": "https://atcoder.jp/contests/dp/tasks/dp_w"
            },
            {
                "id": "dp_z",
                "site": "AtCoder",
                "title": "EDPC Z - Frog 3",
                "diff": 1600,
                "url": "https://atcoder.jp/contests/dp/tasks/dp_z"
            },
            {
                "id": "ext_cses_1140",
                "site": "CSES",
                "title": "CSES 1140 - Projects",
                "diff": 1500,
                "url": "https://cses.fi/problemset/task/1140"
            },
            {
                "id": "ext_cses_1748",
                "site": "CSES",
                "title": "CSES 1748 - Increasing Subsequence II",
                "diff": 1550,
                "url": "https://cses.fi/problemset/task/1748"
            },
            {
                "id": "ext_cf_1083e",
                "site": "Codeforces",
                "title": "CF 1083E - The Fair Nut and Rectangles",
                "diff": 1950,
                "url": "https://codeforces.com/problemset/problem/1083/E"
            },
            {
                "id": "ext_cses_1653",
                "site": "CSES",
                "title": "CSES 1653 - Elevator Rides",
                "diff": 1550,
                "url": "https://cses.fi/problemset/task/1653"
            },
            {
                "id": "ext_cses_2181",
                "site": "CSES",
                "title": "CSES 2181 - Counting Tilings",
                "diff": 1700,
                "url": "https://cses.fi/problemset/task/2181"
            },
            {
                "id": "ext_usaco_2018_teamwork",
                "site": "USACO",
                "title": "USACO Gold - Teamwork",
                "diff": 1350,
                "url": "https://usaco.org/index.php?page=viewproblem2&cpid=863"
            }
        ]
    },
    {
        "id": "graph_tree_flow",
        "title": "2. 木・グラフ・フロー",
        "target": "青安定の土台（木クエリ・連結性・ネットワーク）",
        "items": [
            {
                "id": "abc202_e",
                "site": "AtCoder",
                "title": "ABC202 E - Count Descendants",
                "diff": 1480,
                "url": "https://atcoder.jp/contests/abc202/tasks/abc202_e"
            },
            {
                "id": "abc214_d",
                "site": "AtCoder",
                "title": "ABC214 D - Sum of Maximum Weights",
                "diff": 1160,
                "url": "https://atcoder.jp/contests/abc214/tasks/abc214_d"
            },
            {
                "id": "abc235_e",
                "site": "AtCoder",
                "title": "ABC235 E - MST + 1",
                "diff": 1270,
                "url": "https://atcoder.jp/contests/abc235/tasks/abc235_e"
            },
            {
                "id": "practice2_d",
                "site": "AtCoder",
                "title": "ACL Practice D - Maxflow",
                "diff": 1200,
                "url": "https://atcoder.jp/contests/practice2/tasks/practice2_d"
            },
            {
                "id": "ext_cses_1133",
                "site": "CSES",
                "title": "CSES 1133 - Tree Distances II",
                "diff": 1500,
                "url": "https://cses.fi/problemset/task/1133"
            },
            {
                "id": "ext_cses_1139",
                "site": "CSES",
                "title": "CSES 1139 - Distinct Colors",
                "diff": 1650,
                "url": "https://cses.fi/problemset/task/1139"
            },
            {
                "id": "ext_yosupo_lca",
                "site": "Library Checker",
                "title": "Lowest Common Ancestor",
                "diff": 1550,
                "url": "https://judge.yosupo.jp/problem/lca"
            },
            {
                "id": "ext_cses_1195",
                "site": "CSES",
                "title": "CSES 1195 - Flight Discount",
                "diff": 1400,
                "url": "https://cses.fi/problemset/task/1195"
            },
            {
                "id": "ext_cses_1686",
                "site": "CSES",
                "title": "CSES 1686 - Coin Collector",
                "diff": 1650,
                "url": "https://cses.fi/problemset/task/1686"
            },
            {
                "id": "ext_cses_1695",
                "site": "CSES",
                "title": "CSES 1695 - Police Chase",
                "diff": 1700,
                "url": "https://cses.fi/problemset/task/1695"
            }
        ]
    },
    {
        "id": "data_structures",
        "title": "3. データ構造・クエリ処理",
        "target": "区間更新・オフライン処理の即実装力",
        "items": [
            {
                "id": "practice2_l",
                "site": "AtCoder",
                "title": "ACL Practice L - Lazy Segment Tree",
                "diff": 1450,
                "url": "https://atcoder.jp/contests/practice2/tasks/practice2_l"
            },
            {
                "id": "abc242_g",
                "site": "AtCoder",
                "title": "ABC242 G - Range Pairing Query",
                "diff": 1730,
                "url": "https://atcoder.jp/contests/abc242/tasks/abc242_g"
            },
            {
                "id": "abc332_f",
                "site": "AtCoder",
                "title": "ABC332 F - Random Update Query",
                "diff": 1680,
                "url": "https://atcoder.jp/contests/abc332/tasks/abc332_f"
            },
            {
                "id": "ext_cses_1735",
                "site": "CSES",
                "title": "CSES 1735 - Range Updates and Sums",
                "diff": 1700,
                "url": "https://cses.fi/problemset/task/1735"
            },
            {
                "id": "ext_yosupo_affine",
                "site": "Library Checker",
                "title": "Range Affine Range Sum",
                "diff": 1650,
                "url": "https://judge.yosupo.jp/problem/range_affine_range_sum"
            },
            {
                "id": "ext_cf_617e",
                "site": "Codeforces",
                "title": "CF 617E - XOR and Favorite Number",
                "diff": 1900,
                "url": "https://codeforces.com/problemset/problem/617/E"
            },
            {
                "id": "ext_cses_1143",
                "site": "CSES",
                "title": "CSES 1143 - Hotel Queries",
                "diff": 1400,
                "url": "https://cses.fi/problemset/task/1143"
            },
            {
                "id": "ext_cses_1734",
                "site": "CSES",
                "title": "CSES 1734 - Distinct Values Queries",
                "diff": 1500,
                "url": "https://cses.fi/problemset/task/1734"
            },
            {
                "id": "ext_cses_1190",
                "site": "CSES",
                "title": "CSES 1190 - Subarray Sum Queries",
                "diff": 1550,
                "url": "https://cses.fi/problemset/task/1190"
            }
        ]
    },
    {
        "id": "math_counting",
        "title": "4. 数え上げ・数学・期待値",
        "target": "ABC-F / ARC の数え上げ・整数論突破",
        "items": [
            {
                "id": "abc172_e",
                "site": "AtCoder",
                "title": "ABC172 E - NEQ",
                "diff": 1670,
                "url": "https://atcoder.jp/contests/abc172/tasks/abc172_e"
            },
            {
                "id": "abc231_f",
                "site": "AtCoder",
                "title": "ABC231 F - Jealous Two",
                "diff": 1590,
                "url": "https://atcoder.jp/contests/abc231/tasks/abc231_f"
            },
            {
                "id": "abc248_f",
                "site": "AtCoder",
                "title": "ABC248 F - Keep Connect",
                "diff": 1790,
                "url": "https://atcoder.jp/contests/abc248/tasks/abc248_f"
            },
            {
                "id": "ext_cses_2187",
                "site": "CSES",
                "title": "CSES 2187 - Bracket Sequences II",
                "diff": 1700,
                "url": "https://cses.fi/problemset/task/2187"
            },
            {
                "id": "ext_cses_2417",
                "site": "CSES",
                "title": "CSES 2417 - Counting Coprime Pairs",
                "diff": 1700,
                "url": "https://cses.fi/problemset/task/2417"
            },
            {
                "id": "ext_cf_1349a",
                "site": "Codeforces",
                "title": "CF 1349A - Orac and LCM",
                "diff": 1500,
                "url": "https://codeforces.com/problemset/problem/1349/A"
            },
            {
                "id": "ext_cses_1717",
                "site": "CSES",
                "title": "CSES 1717 - Christmas Party",
                "diff": 1350,
                "url": "https://cses.fi/problemset/task/1717"
            },
            {
                "id": "ext_cses_1725",
                "site": "CSES",
                "title": "CSES 1725 - Dice Probability (mod期待値版)",
                "diff": 1450,
                "url": "https://cses.fi/problemset/task/1725"
            },
            {
                "id": "ext_cf_559c",
                "site": "Codeforces",
                "title": "CF 559C - Gerald and Giant Chess",
                "diff": 1750,
                "url": "https://codeforces.com/problemset/problem/559/C"
            }
        ]
    },
    {
        "id": "adhoc_thinking",
        "title": "5. 考察・構築・ゲーム",
        "target": "黄への壁を越える発想力（ARC・CF Div.2 D/E）",
        "items": [
            {
                "id": "arc112_c",
                "site": "AtCoder",
                "title": "ARC112 C - DFS Game",
                "diff": 1730,
                "url": "https://atcoder.jp/contests/arc112/tasks/arc112_c"
            },
            {
                "id": "abc250_e",
                "site": "AtCoder",
                "title": "ABC250 E - Prefix Equality",
                "diff": 1350,
                "url": "https://atcoder.jp/contests/abc250/tasks/abc250_e"
            },
            {
                "id": "abc279_f",
                "site": "AtCoder",
                "title": "ABC279 F - BOX",
                "diff": 1830,
                "url": "https://atcoder.jp/contests/abc279/tasks/abc279_f"
            },
            {
                "id": "ext_cses_2428",
                "site": "CSES",
                "title": "CSES 2428 - Subarray Distinct Values",
                "diff": 1300,
                "url": "https://cses.fi/problemset/task/2428"
            },
            {
                "id": "ext_cf_1474c",
                "site": "Codeforces",
                "title": "CF 1474C - Array Destruction",
                "diff": 1650,
                "url": "https://codeforces.com/problemset/problem/1474/C"
            },
            {
                "id": "ext_cf_1515d",
                "site": "Codeforces",
                "title": "CF 1515D - Phoenix and Socks",
                "diff": 1450,
                "url": "https://codeforces.com/problemset/problem/1515/D"
            },
            {
                "id": "ext_cf_1365d",
                "site": "Codeforces",
                "title": "CF 1365D - Solve The Maze",
                "diff": 1450,
                "url": "https://codeforces.com/problemset/problem/1365/D"
            },
            {
                "id": "ext_cf_1398c",
                "site": "Codeforces",
                "title": "CF 1398C - Good Subarrays",
                "diff": 1350,
                "url": "https://codeforces.com/problemset/problem/1398/C"
            },
            {
                "id": "ext_cf_1462e2",
                "site": "Codeforces",
                "title": "CF 1462E2 - Close Tuples",
                "diff": 1500,
                "url": "https://codeforces.com/problemset/problem/1462/E2"
            }
        ]
    },
    {
        "id": "bug_dna_drill",
        "title": "6. Bug DNA 特訓（TLE・境界・コーナーケース根絶）",
        "target": "あなたの失点トップ3（計算量21.5% / 境界20.1% / コーナー20.1%）を潰す",
        "items": [
            {
                "id": "abc247_e",
                "site": "AtCoder",
                "title": "ABC247 E - Max Min",
                "diff": 1230,
                "url": "https://atcoder.jp/contests/abc247/tasks/abc247_e"
            },
            {
                "id": "abc265_e",
                "site": "AtCoder",
                "title": "ABC265 E - Warp",
                "diff": 1290,
                "url": "https://atcoder.jp/contests/abc265/tasks/abc265_e"
            },
            {
                "id": "abc285_e",
                "site": "AtCoder",
                "title": "ABC285 E - Work or Rest",
                "diff": 1460,
                "url": "https://atcoder.jp/contests/abc285/tasks/abc285_e"
            },
            {
                "id": "ext_cses_1076",
                "site": "CSES",
                "title": "CSES 1076 - Sliding Window Median",
                "diff": 1600,
                "url": "https://cses.fi/problemset/task/1076"
            },
            {
                "id": "ext_yosupo_rmq",
                "site": "Library Checker",
                "title": "Static RMQ",
                "diff": 1450,
                "url": "https://judge.yosupo.jp/problem/staticrmq"
            },
            {
                "id": "ext_cses_1620",
                "site": "CSES",
                "title": "CSES 1620 - Factory Machines",
                "diff": 1300,
                "url": "https://cses.fi/problemset/task/1620"
            },
            {
                "id": "ext_cses_1085",
                "site": "CSES",
                "title": "CSES 1085 - Array Division",
                "diff": 1350,
                "url": "https://cses.fi/problemset/task/1085"
            },
            {
                "id": "ext_cf_1201c",
                "site": "Codeforces",
                "title": "CF 1201C - Maximum Median",
                "diff": 1350,
                "url": "https://codeforces.com/problemset/problem/1201/C"
            }
        ]
    }
]

EXTERNAL_SEED_ESSENCE: dict[str, dict[str, Any]] = {
    "ext_cses_1140": {
        "site": "CSES",
        "title": "CSES 1140 - Projects",
        "diff": 1500,
        "url": "https://cses.fi/problemset/task/1140",
        "mod": "dp_advanced",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:中 / 実装:中）。値の大きさへの前処理と遷移順序の整理が鍵で1500前後。",
        "essence": "重み付き区間スケジューリング（終了時刻ソート＋座標圧縮/二分探索DP）。1回だけ報酬倍率がかかる、または特定属性の連続禁止等のひねりを加えよ。"
    },
    "ext_cses_1748": {
        "site": "CSES",
        "title": "CSES 1748 - Increasing Subsequence II",
        "diff": 1550,
        "url": "https://cses.fi/problemset/task/1748",
        "mod": "dp_advanced",
        "reason": "現代ABC-E中位相当（知識:標準 / 考察:中 / 実装:中）。単純遷移の高速化と数え上げ重複管理で1550前後。",
        "essence": "狭義単調増加部分列の個数数え上げ（座標圧縮＋BIT/セグ木DP、mod 998244353）。長さ2以上や隣接差の下限K付き等のアレンジを加えよ。"
    },
    "ext_cf_1083e": {
        "site": "Codeforces",
        "title": "CF 1083E - The Fair Nut and Rectangles",
        "diff": 1950,
        "url": "https://codeforces.com/problemset/problem/1083/E",
        "mod": "dp_advanced",
        "reason": "現代ABC-F上位相当（知識:やや重 / 考察:高 / 実装:中）。幾何的な最適性条件と64bit管理で1950前後。",
        "essence": "単調性を持つ2次元要素選択とCHT/Li Chao TreeによるDP高速化。配送・広告・基地建設など別ストーリーに刷新してひねりを加えよ。"
    },
    "ext_cses_1653": {
        "site": "CSES",
        "title": "CSES 1653 - Elevator Rides",
        "diff": 1550,
        "url": "https://cses.fi/problemset/task/1653",
        "mod": "dp_advanced",
        "reason": "現代ABC-E中位相当（知識:標準 / 考察:中 / 実装:中）。状態ペアの持ち方次第で計算量が劇的に変わる設計力で1550前後。",
        "essence": "bitDPで(最小回数, 最終回の使用容量)のペアを値として持つ最小ビンパッキング。特定ペアの同乗禁止や優先荷物など自然なひねりを加えよ。"
    },
    "ext_cses_2181": {
        "site": "CSES",
        "title": "CSES 2181 - Counting Tilings",
        "diff": 1700,
        "url": "https://cses.fi/problemset/task/2181",
        "mod": "dp_advanced",
        "reason": "現代ABC-F入門相当（知識:中 / 考察:中 / 実装:やや重）。細長い盤面の境界状態圧縮と遷移整理で1700前後。",
        "essence": "連結性・プロファイルbitDP（グリッド敷き詰め数え上げ）。障害物マスや1x1タイル個数制限などのアレンジを加えた日本語問題にせよ。"
    },
    "ext_usaco_2018_teamwork": {
        "site": "USACO",
        "title": "USACO Gold - Teamwork",
        "diff": 1350,
        "url": "https://usaco.org/index.php?page=viewproblem2&cpid=863",
        "mod": "dp_advanced",
        "reason": "現代ABC-D上位〜E入門相当（知識:標準 / 考察:中 / 実装:軽）。区間分割の評価関数整理で1350前後。",
        "essence": "長さK以下の連続区間分割DP（各区間のスコアが最大値×長さ）。区間ごとに固定コストや最小値ペナルティを引く等のひねりを加えよ。"
    },
    "ext_cses_2220": {
        "site": "CSES",
        "title": "CSES 2220 - Counting Numbers",
        "diff": 1450,
        "url": "https://cses.fi/problemset/task/2220",
        "mod": "dp_advanced",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:中 / 実装:中）。先頭ゼロと境界値の丁寧な処理で1450前後。",
        "essence": "桁DP（隣接桁条件＋leading zero処理）。『隣接桁の差がD以下』『特定桁の出現回数偶奇』など自然なアレンジを加えよ。"
    },
    "ext_cf_321e": {
        "site": "Codeforces",
        "title": "CF 321E - Ciel and Gondolas",
        "diff": 2000,
        "url": "https://codeforces.com/problemset/problem/321/E",
        "mod": "dp_advanced",
        "reason": "現代ABC-F上位〜G入門相当（知識:やや重 / 考察:高 / 実装:中）。最適分割点の単調性を見抜く力で2000前後。",
        "essence": "Divide & Conquer DP Optimization（2次元累積和＋Monge性を持つK分割最小コスト）。制約をC++で0.1秒以内に収まるN<=800等に調整し別題材にせよ。"
    },
    "ext_cf_455a": {
        "site": "Codeforces",
        "title": "CF 455A - Boredom (拡張版)",
        "diff": 1350,
        "url": "https://codeforces.com/problemset/problem/455/A",
        "mod": "dp_advanced",
        "reason": "現代ABC-D上位相当（知識:低 / 考察:中 / 実装:軽）。値域軸への言い換えと選択制約の整理で1350前後。",
        "essence": "値域上の非隣接選択DP。距離2以内禁止・最大K回まで選択可能・座標圧縮が必要な巨大値域などのひねりを加えて中級問題化せよ。"
    },
    "ext_cf_868f": {
        "site": "Codeforces",
        "title": "CF 868F - Yet Another Minimization Problem",
        "diff": 2050,
        "url": "https://codeforces.com/problemset/problem/868/F",
        "mod": "dp_advanced",
        "reason": "現代ABC-G入門相当（知識:やや重 / 考察:高 / 実装:中）。区間コストの尺取り更新と分割最適化の融合で2050前後。",
        "essence": "区間内の同値ペア数をコストとするK分割最小化（D&C DP＋尺取りコスト計算）。別ストーリー（イベント分割・サーバ配置等）にアレンジせよ。"
    },
    "ext_usaco_2020_time": {
        "site": "USACO",
        "title": "USACO Gold - Time is Mooney",
        "diff": 1400,
        "url": "https://usaco.org/index.php?page=viewproblem2&cpid=993",
        "mod": "dp_advanced",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:中 / 実装:軽）。2次コストから上界を見積もる発想で1400前後。",
        "essence": "有向グラフ上の歩数DP（時間tに対してコストC*t^2がかかるため有効ステップ数に上界がある）。別設定で上界見積もりを問う問題にせよ。"
    },
    "ext_cf_1175e": {
        "site": "Codeforces",
        "title": "CF 1175E - Minimal Segment Cover",
        "diff": 1800,
        "url": "https://codeforces.com/problemset/problem/1175/E",
        "mod": "dp_advanced",
        "reason": "現代ABC-F中位相当（知識:中 / 考察:中 / 実装:中）。貪欲な最遠到達点とダブリングの組合せで1800前後。",
        "essence": "区間被覆の最小個数クエリ（貪欲前計算＋ダブリング）。特定区間を1本無料で使える・重み付きカバーなどのアレンジを加えよ。"
    },
    "ext_cses_1133": {
        "site": "CSES",
        "title": "CSES 1133 - Tree Distances II",
        "diff": 1500,
        "url": "https://cses.fi/problemset/task/1133",
        "mod": "graph_tree_flow",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:中 / 実装:中）。木上の集約を全頂点分まとめて求める設計力で1500前後。",
        "essence": "全方位木DP（全頂点からの距離総和）。頂点重み付き・距離の2乗和・特定色頂点への距離和などにアレンジせよ。"
    },
    "ext_cses_1139": {
        "site": "CSES",
        "title": "CSES 1139 - Distinct Colors",
        "diff": 1650,
        "url": "https://cses.fi/problemset/task/1139",
        "mod": "graph_tree_flow",
        "reason": "現代ABC-E上位〜F入門相当（知識:中 / 考察:中 / 実装:中）。部分木ごとの種類数クエリをO(N log N)級に落とす工夫で1650前後。",
        "essence": "部分木ごとの種類数クエリ（マージテク / DSU on tree / オイラーツアー＋BIT）。最頻色やK回以上出現する色数等にアレンジせよ。"
    },
    "ext_yosupo_lca": {
        "site": "Library Checker",
        "title": "Lowest Common Ancestor",
        "diff": 1550,
        "url": "https://judge.yosupo.jp/problem/lca",
        "mod": "graph_tree_flow",
        "reason": "現代ABC-E中位相当（知識:中 / 考察:低 / 実装:中）。典型知識の正確な実装と大規模入力の定数倍で1550前後。",
        "essence": "LCA（ダブリング/HLD）応用の高速パス情報クエリ。パス上の重み最大値・3頂点の中央頂点・距離条件判定等にアレンジせよ。"
    },
    "ext_cses_1195": {
        "site": "CSES",
        "title": "CSES 1195 - Flight Discount",
        "diff": 1400,
        "url": "https://cses.fi/problemset/task/1195",
        "mod": "graph_tree_flow",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:中 / 実装:中）。状態拡張グラフでの最短路設計で1400前後。",
        "essence": "拡張ダイクストラ（最大K回まで辺コスト割引/無料化）。割引と追加ペナルティの組合せや特定種別の辺のみ割引可等にアレンジせよ。"
    },
    "ext_cses_1686": {
        "site": "CSES",
        "title": "CSES 1686 - Coin Collector",
        "diff": 1650,
        "url": "https://cses.fi/problemset/task/1686",
        "mod": "graph_tree_flow",
        "reason": "現代ABC-E上位〜F入門相当（知識:中 / 考察:中 / 実装:中）。有向グラフのサイクル縮約とDAG上DPで1650前後。",
        "essence": "強連結成分分解（SCC）＋DAG上最長路DP。成分サイズに応じたボーナスや始点・終点制約を加えた日本語オリジナル問題にせよ。"
    },
    "ext_cses_1695": {
        "site": "CSES",
        "title": "CSES 1695 - Police Chase",
        "diff": 1700,
        "url": "https://cses.fi/problemset/task/1695",
        "mod": "graph_tree_flow",
        "reason": "現代ABC-F入門相当（知識:中 / 考察:中 / 実装:中）。最小カットのモデル化と容量設計で1700前後。",
        "essence": "最大流・最小カット（Dinic法）によるグラフ遮断・プロジェクト選択問題。頂点コスト付き遮断や二択選択コスト最小化にアレンジせよ。"
    },
    "ext_cses_1202": {
        "site": "CSES",
        "title": "CSES 1202 - Investigation",
        "diff": 1500,
        "url": "https://cses.fi/problemset/task/1202",
        "mod": "graph_tree_flow",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:中 / 実装:中）。最短路DAG上での複数統計量の同時更新で1500前後。",
        "essence": "最短経路の本数・最小辺数・最大辺数を同時に求めるダイクストラDP。最短路+1以内の経路数や経由必須頂点などのひねりを加えよ。"
    },
    "ext_cf_118e": {
        "site": "Codeforces",
        "title": "CF 118E - Bertown roads",
        "diff": 1750,
        "url": "https://codeforces.com/problemset/problem/118/E",
        "mod": "graph_tree_flow",
        "reason": "現代ABC-F入門〜中位相当（知識:中 / 考察:高 / 実装:中）。無向グラフの橋判定とDFS木の構造理解で1750前後。",
        "essence": "橋（Lowlink）検出と二辺連結成分分解。橋を最小本数の辺追加で消す、または橋の本数・最大連結成分サイズを問う問題にアレンジせよ。"
    },
    "ext_cf_161d": {
        "site": "Codeforces",
        "title": "CF 161D - Distance in Tree",
        "diff": 1500,
        "url": "https://codeforces.com/problemset/problem/161/D",
        "mod": "graph_tree_flow",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:中 / 実装:中）。木上の距離Kペア数え上げの木DP設計で1500前後。",
        "essence": "木上の距離ちょうどK（またはK以下）の頂点対の数え上げ（木DPまたは重心分解）。頂点の色条件付きペア数え上げにアレンジせよ。"
    },
    "ext_yosupo_two_sat": {
        "site": "Library Checker",
        "title": "2-SAT (論理制約充足)",
        "diff": 1700,
        "url": "https://judge.yosupo.jp/problem/two_sat",
        "mod": "graph_tree_flow",
        "reason": "現代ABC-F入門相当（知識:中 / 考察:中 / 実装:中）。二択条件の有向辺への言い換え力で1700前後。",
        "essence": "2-SAT（SCC）による二択配置・スケジュール可能性判定。座標配置・スイッチ操作・試合割当など具体的なストーリーに落とし込め。"
    },
    "ext_usaco_2019_milkvisits": {
        "site": "USACO",
        "title": "USACO Gold - Milk Visits",
        "diff": 1650,
        "url": "https://usaco.org/index.php?page=viewproblem2&cpid=970",
        "mod": "graph_tree_flow",
        "reason": "現代ABC-E上位〜F入門相当（知識:中 / 考察:中 / 実装:中）。木パス上の色出現判定のオフライン処理で1650前後。",
        "essence": "木上のパス(u,v)に特定の色Cが存在するか判定するクエリ（DFSオフライン＋LCA/スタック）。色の出現回数偶奇や重み総和等にアレンジせよ。"
    },
    "ext_cf_1095f": {
        "site": "Codeforces",
        "title": "CF 1095F - Make It Connected",
        "diff": 1550,
        "url": "https://codeforces.com/problemset/problem/1095/F",
        "mod": "graph_tree_flow",
        "reason": "現代ABC-E中位相当（知識:標準 / 考察:中 / 実装:軽）。完全グラフの不要辺削減と最小全域木で1550前後。",
        "essence": "暗黙の完全グラフ（辺重み a_u + a_v）＋特別辺集合に対する最小全域木（最小a_v頂点への星型辺だけ残す考察）。別題材にアレンジせよ。"
    },
    "ext_cses_1735": {
        "site": "CSES",
        "title": "CSES 1735 - Range Updates and Sums",
        "diff": 1700,
        "url": "https://cses.fi/problemset/task/1735",
        "mod": "data_structures",
        "reason": "現代ABC-F入門相当（知識:中 / 考察:中 / 実装:やや重）。2種類の区間操作の合成順序と遅延伝播のバグ回避で1700前後。",
        "essence": "遅延評価セグ木での区間加算・区間代入・区間和クエリ。サーバ負荷や在庫管理など現実的な題材に載せ替えてアレンジせよ。"
    },
    "ext_yosupo_affine": {
        "site": "Library Checker",
        "title": "Range Affine Range Sum",
        "diff": 1650,
        "url": "https://judge.yosupo.jp/problem/range_affine_range_sum",
        "mod": "data_structures",
        "reason": "現代ABC-E上位〜F入門相当（知識:中 / 考察:低 / 実装:やや重）。区間作用素の合成とmod計算の精度で1650前後。",
        "essence": "遅延評価セグ木による区間アフィン変換(ax+b mod 998244353)と区間和。数値変換ルールとして自然な日本語ストーリーにアレンジせよ。"
    },
    "ext_cf_617e": {
        "site": "Codeforces",
        "title": "CF 617E - XOR and Favorite Number",
        "diff": 1900,
        "url": "https://codeforces.com/problemset/problem/617/E",
        "mod": "data_structures",
        "reason": "現代ABC-F上位相当（知識:中 / 考察:高 / 実装:中）。オフライン処理の計算量見積もりと配列サイズ管理で1900前後。",
        "essence": "累積XORとMo's Algorithmによる区間内ペア数え上げ。累積和mod MやXOR=Kの条件にひねりを加えたオリジナル問題にせよ。"
    },
    "ext_cses_1143": {
        "site": "CSES",
        "title": "CSES 1143 - Hotel Queries",
        "diff": 1400,
        "url": "https://cses.fi/problemset/task/1143",
        "mod": "data_structures",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:低 / 実装:中）。セグ木上の二分探索をバグなく書く実装力で1400前後。",
        "essence": "セグメント木上の二分探索（条件を満たす最左位置の高速検索＋一点更新）。サーバ割当・席予約・倉庫出荷等のストーリーにひねりを加えよ。"
    },
    "ext_cses_1734": {
        "site": "CSES",
        "title": "CSES 1734 - Distinct Values Queries",
        "diff": 1500,
        "url": "https://cses.fi/problemset/task/1734",
        "mod": "data_structures",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:中 / 実装:中）。右端ソート＋最終出現位置管理のオフライン処理で1500前後。",
        "essence": "区間内の異なる要素数クエリ（右端ソート＋BIT）。2回以上出現する要素数・重み付きユニーク和などのひねりを加えよ。"
    },
    "ext_cses_1190": {
        "site": "CSES",
        "title": "CSES 1190 - Subarray Sum Queries",
        "diff": 1550,
        "url": "https://cses.fi/problemset/task/1190",
        "mod": "data_structures",
        "reason": "現代ABC-E中位相当（知識:標準 / 考察:中 / 実装:中）。モノイドの4値設計（全体/左端/右端/最大）で1550前後。",
        "essence": "一点更新＋最大連続部分列和（モノイド設計セグ木）。空区間不可・区間クエリ[L,R]対応・値反転などのひねりを加えよ。"
    },
    "ext_cf_380c": {
        "site": "Codeforces",
        "title": "CF 380C - Sereja and Brackets",
        "diff": 1550,
        "url": "https://codeforces.com/problemset/problem/380/C",
        "mod": "data_structures",
        "reason": "現代ABC-E中位相当（知識:標準 / 考察:中 / 実装:中）。括弧列の合成則をモノイドに落とす発想で1550前後。",
        "essence": "区間内の最長整合括弧部分列（セグ木モノイド合成）。一点文字反転クエリ付きや別題材（入出庫ログ等）にアレンジせよ。"
    },
    "ext_cf_52c": {
        "site": "Codeforces",
        "title": "CF 52C - Circular RMQ",
        "diff": 1600,
        "url": "https://codeforces.com/problemset/problem/52/C",
        "mod": "data_structures",
        "reason": "現代ABC-E上位相当（知識:中 / 考察:低 / 実装:中）。円環区間の2分割と遅延セグ木の正確な実装で1600前後。",
        "essence": "円環配列に対する区間加算・区間最小値クエリ。円環の境界ラップアラウンド（l > r）を罠にしたオリジナル問題にせよ。"
    },
    "ext_cses_2134": {
        "site": "CSES",
        "title": "CSES 2134 - Path Queries II",
        "diff": 1850,
        "url": "https://cses.fi/problemset/task/2134",
        "mod": "data_structures",
        "reason": "現代ABC-F中〜上位相当（知識:やや重 / 考察:低 / 実装:重）。木パス上の一点更新＋区間集約を高速に捌く実装力で1850前後。",
        "essence": "HL分解（Heavy-Light Decomposition）＋セグ木による木パス上の最大値/和クエリ＋一点更新。通信経路のボトルネック監視等にアレンジせよ。"
    },
    "ext_cf_706d": {
        "site": "Codeforces",
        "title": "CF 706D - Vasiliy's Multiset",
        "diff": 1550,
        "url": "https://codeforces.com/problemset/problem/706/D",
        "mod": "data_structures",
        "reason": "現代ABC-E中位相当（知識:中 / 考察:中 / 実装:中）。上位ビットからの貪欲探索と削除管理で1550前後。",
        "essence": "Binary Trieによる要素追加・削除・最大XOR検索クエリ。最小XORや特定上限以下での最大XORなどのひねりを加えよ。"
    },
    "ext_yosupo_point_add_rect": {
        "site": "Library Checker",
        "title": "Rectangle Sum (2次元オフライン集計)",
        "diff": 1650,
        "url": "https://judge.yosupo.jp/problem/rectangle_sum",
        "mod": "data_structures",
        "reason": "現代ABC-E上位〜F入門相当（知識:中 / 考察:中 / 実装:中）。2次元平面走査と座標圧縮＋BITの定番設計で1650前後。",
        "essence": "2次元平面上の静的点群に対する矩形和クエリ（x座標走査＋y座標圧縮BIT）。地図上の施設集計やスコア帯集計等の題材にアレンジせよ。"
    },
    "ext_cses_2187": {
        "site": "CSES",
        "title": "CSES 2187 - Bracket Sequences II",
        "diff": 1700,
        "url": "https://cses.fi/problemset/task/2187",
        "mod": "math_counting",
        "reason": "現代ABC-F入門相当（知識:中 / 考察:高 / 実装:軽）。条件を満たす経路の言い換えと不正ケース引き算で1700前後。",
        "essence": "接頭辞固定の括弧列数え上げ（鏡像法・カタラン数一般化、mod 998244353）。在庫増減や歩数モデルに置き換え不正境界を罠にせよ。"
    },
    "ext_cses_2417": {
        "site": "CSES",
        "title": "CSES 2417 - Counting Coprime Pairs",
        "diff": 1700,
        "url": "https://cses.fi/problemset/task/2417",
        "mod": "math_counting",
        "reason": "現代ABC-F入門相当（知識:中 / 考察:高 / 実装:中）。約数ベースの重複除去をO(A log A)で組む発想で1700前後。",
        "essence": "互いに素なペア（またはGCD=Kのペア）数え上げ（メビウス反転/約数包除）。要素重み付き和や3つ組版などにアレンジせよ。"
    },
    "ext_cf_1349a": {
        "site": "Codeforces",
        "title": "CF 1349A - Orac and LCM",
        "diff": 1500,
        "url": "https://codeforces.com/problemset/problem/1349/A",
        "mod": "math_counting",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:中 / 実装:中）。素因数ごとの指数分解による考察力で1500前後。",
        "essence": "ペアLCM全体のGCDを素因数ごとの最小指数・2番目最小指数に分解して求める問題。トリプルやGCD/LCMの別組合せにアレンジせよ。"
    },
    "ext_cses_1717": {
        "site": "CSES",
        "title": "CSES 1717 - Christmas Party",
        "diff": 1350,
        "url": "https://cses.fi/problemset/task/1717",
        "mod": "math_counting",
        "reason": "現代ABC-D上位相当（知識:標準 / 考察:中 / 実装:軽）。包除原理または漸化式による順列数え上げで1350前後。",
        "essence": "攪乱順列（完全順列）の応用数え上げ（包除原理、mod 998244353）。ちょうどK人だけ一致・特定ペアのみNG等のひねりを加えよ。"
    },
    "ext_cses_1725": {
        "site": "CSES",
        "title": "CSES 1725 - Dice Probability (mod期待値版)",
        "diff": 1450,
        "url": "https://cses.fi/problemset/task/1725",
        "mod": "math_counting",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:中 / 実装:軽）。確率DPとmod逆元での厳密出力管理で1450前後。",
        "essence": "確率・期待値DPをmod 998244353の厳密整数で出力する問題（誤差なし）。状態遷移にリセットやボーナス枠などのひねりを加えよ。"
    },
    "ext_cf_559c": {
        "site": "Codeforces",
        "title": "CF 559C - Gerald and Giant Chess",
        "diff": 1750,
        "url": "https://codeforces.com/problemset/problem/559/C",
        "mod": "math_counting",
        "reason": "現代ABC-F入門〜中位相当（知識:中 / 考察:高 / 実装:中）。障害物点のみを状態に持つ余事象DPで1750前後。",
        "essence": "巨大グリッド上の障害物回避経路数え上げ（障害物ソート＋初めて踏む障害物で包除DP、mod 998244353）。特定ポイント通過必須等のひねりを加えよ。"
    },
    "ext_cf_1278d_math": {
        "site": "Codeforces",
        "title": "CF 1117D - Magic Gems",
        "diff": 1650,
        "url": "https://codeforces.com/problemset/problem/1117/D",
        "mod": "math_counting",
        "reason": "現代ABC-E上位〜F入門相当（知識:中 / 考察:中 / 実装:中）。線形漸化式の高速化と行列設計で1650前後。",
        "essence": "N<=10^18の線形漸化式（行列累乗、mod 998244353）。アイテム分解・ブロック敷き詰め等の設定に少しひねりを加えてオリジナル問題化せよ。"
    },
    "ext_cses_2209": {
        "site": "CSES",
        "title": "CSES 2209 - Counting Necklaces",
        "diff": 1650,
        "url": "https://cses.fi/problemset/task/2209",
        "mod": "math_counting",
        "reason": "現代ABC-E上位〜F入門相当（知識:中 / 考察:中 / 実装:軽）。回転対称性を除く群論的数え上げで1650前後。",
        "essence": "バーンサイドの補題（回転同一視の数え上げ、mod 998244353）。色制約や周期制限などの自然なアレンジを加えよ。"
    },
    "ext_cf_280c": {
        "site": "Codeforces",
        "title": "CF 280C - Game on Tree (mod期待値)",
        "diff": 1800,
        "url": "https://codeforces.com/problemset/problem/280/C",
        "mod": "math_counting",
        "reason": "現代ABC-F中位相当（知識:標準 / 考察:高 / 実装:軽）。期待値の線形性で各頂点の寄与に分解する発想で1800前後。",
        "essence": "期待値の線形性による寄与分解（ランダム操作で各要素が選ばれる確率を独立計算、mod 998244353出力）。木や順列操作の別題材にアレンジせよ。"
    },
    "ext_cf_1420d": {
        "site": "Codeforces",
        "title": "CF 1420D - Rescue Nibel!",
        "diff": 1500,
        "url": "https://codeforces.com/problemset/problem/1420/D",
        "mod": "math_counting",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:中 / 実装:中）。区間イベントソートと重複しない組合せ数え上げで1500前後。",
        "essence": "区間の重なりからちょうどK個選ぶ組合せ数え上げ（始点イベントでのみ新規確定分を加算、mod 998244353）。別ストーリーにアレンジせよ。"
    },
    "ext_cses_2428": {
        "site": "CSES",
        "title": "CSES 2428 - Subarray Distinct Values",
        "diff": 1300,
        "url": "https://cses.fi/problemset/task/2428",
        "mod": "adhoc_thinking",
        "reason": "現代ABC-D上位相当（知識:標準 / 考察:中 / 実装:中）。区間の伸縮と境界条件をノーバグで書き切る精度で1300前後。",
        "essence": "異なる要素数K以下（またはちょうどK）の連続部分列数え上げ（尺取り法＋頻度管理、64bit）。禁止要素やちょうどK種類等のひねりを加えよ。"
    },
    "ext_cf_1474c": {
        "site": "Codeforces",
        "title": "CF 1474C - Array Destruction",
        "diff": 1650,
        "url": "https://codeforces.com/problemset/problem/1474/C",
        "mod": "adhoc_thinking",
        "reason": "現代ABC-E上位〜F入門相当（知識:低 / 考察:高 / 実装:中）。初手の全探索と残りの一意貪欲シミュレーションで1650前後。",
        "essence": "最大要素の相手を全探索して残りをmultisetで一意に貪欲検証する問題。出力が一意になる（最小初期値や達成可能な初期値の個数等）よう設計せよ。"
    },
    "ext_cf_1515d": {
        "site": "Codeforces",
        "title": "CF 1515D - Phoenix and Socks",
        "diff": 1450,
        "url": "https://codeforces.com/problemset/problem/1515/D",
        "mod": "adhoc_thinking",
        "reason": "現代ABC-E下位相当（知識:低 / 考察:中 / 実装:中）。操作の優先順位と余り処理のケース分け精度で1450前後。",
        "essence": "左右の個数アンバランスと色一致コスト最小化の貪欲ケース分け。パーツやカード等の別題材に置き換えコスト比のひねりを加えよ。"
    },
    "ext_cf_1365d": {
        "site": "Codeforces",
        "title": "CF 1365D - Solve The Maze",
        "diff": 1450,
        "url": "https://codeforces.com/problemset/problem/1365/D",
        "mod": "adhoc_thinking",
        "reason": "現代ABC-E下位相当（知識:低 / 考察:中 / 実装:中）。必要十分条件の見抜きと逆方向BFSで1450前後。",
        "essence": "グリッド上の遮断構築・到達可能性判定（悪玉の隣接を全封鎖してゴールから逆BFS）。コーナーケース（悪玉0人・ゴール封鎖等）を罠にせよ。"
    },
    "ext_cf_1398c": {
        "site": "Codeforces",
        "title": "CF 1398C - Good Subarrays",
        "diff": 1350,
        "url": "https://codeforces.com/problemset/problem/1398/C",
        "mod": "adhoc_thinking",
        "reason": "現代ABC-D上位相当（知識:低 / 考察:中 / 実装:軽）。式変形で累積和の同値ペアに帰着させる考察力で1350前後。",
        "essence": "区間和=a*(区間長)+b等の条件を式変形して S[r]-a*r == S[l]-a*l+b に帰着する連想配列数え上げ。自然なひねりを加えよ。"
    },
    "ext_cf_1462e2": {
        "site": "Codeforces",
        "title": "CF 1462E2 - Close Tuples",
        "diff": 1500,
        "url": "https://codeforces.com/problemset/problem/1462/E2",
        "mod": "adhoc_thinking",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:中 / 実装:軽）。最小値固定＋二分探索と二項係数の組合せで1500前後。",
        "essence": "ソート後に最小要素を固定し、差がK以内の範囲からM-1個選ぶ組合せ数え上げ（mod 998244353）。特定条件付きタプル数え上げにアレンジせよ。"
    },
    "ext_cf_1553d": {
        "site": "Codeforces",
        "title": "CF 1553D - Backspace",
        "diff": 1350,
        "url": "https://codeforces.com/problemset/problem/1553/D",
        "mod": "adhoc_thinking",
        "reason": "現代ABC-D上位相当（知識:低 / 考察:中 / 実装:軽）。末尾から逆に貪欲マッチングする視点転換で1350前後。",
        "essence": "後ろから貪欲に走査すると一意に判定できる文字列変換・削除問題。スキップ幅の偶奇やコスト付きアレンジを加えよ。"
    },
    "ext_cf_1622c": {
        "site": "Codeforces",
        "title": "CF 1622C - Set or Decrease",
        "diff": 1500,
        "url": "https://codeforces.com/problemset/problem/1622/C",
        "mod": "adhoc_thinking",
        "reason": "現代ABC-E下位相当（知識:低 / 考察:中 / 実装:中）。操作順序の正規化と負数除算の切り上げ罠で1500前後。",
        "essence": "最小値デクリメントと上書き操作の最小回数（最小値への操作を先にまとめる考察＋floor/ceilの負数境界）。別設定にアレンジせよ。"
    },
    "ext_cf_1360f": {
        "site": "Codeforces",
        "title": "CF 1360F - Spy-string (判定・最小版)",
        "diff": 1550,
        "url": "https://codeforces.com/problemset/problem/1360/F",
        "mod": "adhoc_thinking",
        "reason": "現代ABC-E中位相当（知識:低 / 考察:中 / 実装:中）。基準要素からの差分探索で候補を絞り込む発想で1550前後。",
        "essence": "全文字列とのハミング距離が一定以下になる文字列のうち辞書順最小（または個数）を求める探索・考察問題。出力一意に設計せよ。"
    },
    "ext_cses_2217": {
        "site": "CSES",
        "title": "CSES 2217 - Collecting Numbers II",
        "diff": 1500,
        "url": "https://cses.fi/problemset/task/2217",
        "mod": "adhoc_thinking",
        "reason": "現代ABC-E下位相当（知識:低 / 考察:中 / 実装:やや重）。スワップに伴う局所差分更新と重複カウント防止で1500前後。",
        "essence": "順列のスワップクエリごとに隣接逆転の寄与をO(1)差分更新する問題。隣接値同士のスワップという典型バグを罠にせよ。"
    },
    "ext_cses_1076": {
        "site": "CSES",
        "title": "CSES 1076 - Sliding Window Median",
        "diff": 1600,
        "url": "https://cses.fi/problemset/task/1076",
        "mod": "bug_dna_drill",
        "reason": "現代ABC-E上位相当（知識:標準 / 考察:中 / 実装:やや重）。データ構造の平衡維持と重複要素・境界バグ回避で1600前後。",
        "essence": "長さKのスライディングウィンドウの中央値（または中央値までの絶対偏差和）を2つのmultiset等でO(N log K)で求める問題。重複・K=1・偶数Kを罠にせよ。"
    },
    "ext_yosupo_rmq": {
        "site": "Library Checker",
        "title": "Static RMQ",
        "diff": 1450,
        "url": "https://judge.yosupo.jp/problem/staticrmq",
        "mod": "bug_dna_drill",
        "reason": "現代ABC-E下位相当（知識:標準 / 考察:低 / 実装:中）。大量クエリを通す前処理計算量と定数倍・境界管理で1450前後。",
        "essence": "静的配列への大量区間最小/最大クエリ（Sparse Table / セグ木）。区間最大と最小の差や条件判定など応用クエリにアレンジせよ。"
    },
    "ext_cses_1620": {
        "site": "CSES",
        "title": "CSES 1620 - Factory Machines",
        "diff": 1300,
        "url": "https://cses.fi/problemset/task/1620",
        "mod": "bug_dna_drill",
        "reason": "現代ABC-D上位相当（知識:標準 / 考察:低 / 実装:中）。答えの二分探索における64bitオーバーフロー防止で1300前後。",
        "essence": "答えの二分探索（判定関数内の加算オーバーフロー・上界設定ミスを誘う設計）。マシンごとの初期遅延や最大稼働制限等のひねりを加えよ。"
    },
    "ext_cses_1085": {
        "site": "CSES",
        "title": "CSES 1085 - Array Division",
        "diff": 1350,
        "url": "https://cses.fi/problemset/task/1085",
        "mod": "bug_dna_drill",
        "reason": "現代ABC-D上位相当（知識:標準 / 考察:中 / 実装:中）。二分探索の下界(max A_i)と分割数の境界処理で1350前後。",
        "essence": "配列をK個以下の連続区間に分割し最大区間和を最小化する二分探索。各要素の下界・K=1・K=N・64bit和の境界ミスを鍛えるアレンジにせよ。"
    },
    "ext_cf_1201c": {
        "site": "Codeforces",
        "title": "CF 1201C - Maximum Median",
        "diff": 1350,
        "url": "https://codeforces.com/problemset/problem/1201/C",
        "mod": "bug_dna_drill",
        "reason": "現代ABC-D上位相当（知識:低 / 考察:中 / 実装:中）。中央値最大化の二分探索と32bit超過の罠で1350前後。",
        "essence": "最大K回の加算操作で配列の中央値（または上位M個の下限）を最大化する二分探索。K=10^9, A_i=10^9での64bit加算オーバーフローを罠にせよ。"
    },
    "ext_usaco_2016_angry": {
        "site": "USACO",
        "title": "USACO Silver - Angry Cows (拡張版)",
        "diff": 1350,
        "url": "https://usaco.org/index.php?page=viewproblem2&cpid=594",
        "mod": "bug_dna_drill",
        "reason": "現代ABC-D上位相当（知識:標準 / 考察:中 / 実装:中）。座標被覆の二分探索と閉区間境界の±1管理で1350前後。",
        "essence": "K個の半径Rの区間で全座標点を被覆できる最小Rを求める二分探索。重み付き点や2倍半径アイテム1個等のひねりを加えよ。"
    },
    "ext_cf_165c": {
        "site": "Codeforces",
        "title": "CF 165C - Another Problem on Strings",
        "diff": 1400,
        "url": "https://codeforces.com/problemset/problem/165/C",
        "mod": "bug_dna_drill",
        "reason": "現代ABC-E下位相当（知識:低 / 考察:中 / 実装:中）。K=0コーナーケースと64bit積の落とし穴で1400前後。",
        "essence": "特定条件を満たす要素をちょうどK個含む連続部分列の数え上げ。K=0のコーナーケース・全要素一致でのN(N+1)/2の64bit溢れを罠にせよ。"
    },
    "ext_cses_1645": {
        "site": "CSES",
        "title": "CSES 1645 - Nearest Smaller Values",
        "diff": 1350,
        "url": "https://cses.fi/problemset/task/1645",
        "mod": "bug_dna_drill",
        "reason": "現代ABC-D上位相当（知識:標準 / 考察:中 / 実装:中）。単調スタックの等号条件(< vs <=)管理で1350前後。",
        "essence": "単調スタックによる左右の直近最小値・ヒストグラム最大長方形・最小値の寄与総和（同値重複の二重カウント防止を罠にせよ）。"
    },
    "ext_cf_702c": {
        "site": "Codeforces",
        "title": "CF 702C - Cellular Network",
        "diff": 1300,
        "url": "https://codeforces.com/problemset/problem/702/C",
        "mod": "bug_dna_drill",
        "reason": "現代ABC-D上位相当（知識:低 / 考察:中 / 実装:中）。負座標・端イテレータ・lower_bound境界で1300前後。",
        "essence": "2つの座標集合間の最近接距離の最大値（負座標 -10^9〜10^9 での距離差分が32bit溢れ＋lower_bound端境界を罠にしたアレンジ問題）。"
    },
    "ext_cses_1661": {
        "site": "CSES",
        "title": "CSES 1661 - Subarray Sums II",
        "diff": 1350,
        "url": "https://cses.fi/problemset/task/1661",
        "mod": "bug_dna_drill",
        "reason": "現代ABC-D上位相当（知識:標準 / 考察:中 / 実装:中）。負数混在の累積和ハッシュ衝突・初期値0登録忘れの罠で1350前後。",
        "essence": "負数を含む配列で和がXになる連続部分列数え上げ（累積和＋map、空prefix=0登録・64bit・X=0コーナーケース＋長さ制限等のひねり）。"
    }
}


def load_external_seed_pool(data_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    d_dir = data_dir or (REPO_ROOT / "data")
    ext_path = d_dir / "external_catalog.json"
    if ext_path.exists():
        try:
            raw = json.loads(ext_path.read_text(encoding="utf-8-sig"))
            seeds = raw.get("seeds") if isinstance(raw, dict) else (raw if isinstance(raw, dict) else {})
            if isinstance(seeds, dict):
                for k, v in seeds.items():
                    if isinstance(v, dict) and v.get("title"):
                        merged[str(k)] = v
        except Exception:
            pass
    for k, v in EXTERNAL_SEED_ESSENCE.items():
        merged[k] = v
    return merged


def get_external_curriculum_seed(item_id: str, data_dir: Path | None = None) -> dict[str, Any] | None:
    key = str(item_id or "").strip()
    pool = load_external_seed_pool(data_dir)
    if key in pool:
        return {"id": key, **pool[key]}
    return None


def pick_random_external_seed(
    done_ids: set[str] | None = None,
    site_filter: str = "",
    target_diff: int | None = None,
    exclude_ids: set[str] | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any] | None:
    done_set = done_ids or set()
    excl = exclude_ids or set()
    sf = site_filter.strip().lower()
    full_pool = load_external_seed_pool(data_dir)
    pool = []
    for sid, info in full_pool.items():
        if sid in excl:
            continue
        if sf and sf not in str(info.get("site") or "").lower():
            continue
        pool.append({"id": sid, **info})
    if not pool:
        pool = [{"id": sid, **info} for sid, info in full_pool.items() if sid not in excl]
    if not pool:
        return None
    unsolved = [x for x in pool if x["id"] not in done_set]
    cands = unsolved if unsolved else pool
    if target_diff is not None:
        near = [x for x in cands if abs(int(x.get("diff") or 1600) - target_diff) <= 200]
        if not near:
            near = [x for x in cands if abs(int(x.get("diff") or 1600) - target_diff) <= 350]
        if not near:
            near = sorted(cands, key=lambda x: abs(int(x.get("diff") or 1600) - target_diff))[:10]
        if near:
            cands = near
    return random.choice(cands)


def sanitize_blind_reason(raw_reason: str, diff_val: int) -> str:
    txt = str(raw_reason or "").strip()
    leaked = ("codeforces", "cses", "yukicoder", "library checker", "usaco", "aoj", "cf ")
    if not txt or any(k in txt.lower() for k in leaked):
        return f"現代AtCoder換算の推定Diff {diff_val}前後。外部良問エッセンスをベースに完全初見アレンジで出題します（着想元はAC後に公開）。"
    return txt


def build_curriculum_state(stats: dict[str, Any], state: dict[str, Any], data_dir: Path | None = None) -> dict[str, Any]:
    ac_set = set(stats.get("ac_problems", set()))
    manual_done = set(str(x) for x in (state.get("curriculum_done") or []))
    ai_cache = load_ai_diff_cache(data_dir or (REPO_ROOT / "data"))
    modules_out: list[dict[str, Any]] = []
    total_items = 0
    done_items = 0
    for mod in CURRICULUM_MODULES:
        items_out = []
        m_done = 0
        blind_idx = 0
        for it in mod["items"]:
            is_atc = (it["site"] == "AtCoder")
            is_ac = (it["id"] in ac_set) if is_atc else (it["id"] in manual_done)
            if is_ac:
                m_done += 1
            seed_meta = EXTERNAL_SEED_ESSENCE.get(it["id"]) or {}
            ai_entry = ai_cache.get(it["id"]) if isinstance(ai_cache, dict) else None
            eff_diff = int(ai_entry["diff"]) if (isinstance(ai_entry, dict) and ai_entry.get("diff") is not None) else int(it["diff"])
            eff_reason = ""
            if isinstance(ai_entry, dict) and ai_entry.get("reason"):
                eff_reason = str(ai_entry["reason"])
            elif seed_meta.get("reason"):
                eff_reason = str(seed_meta["reason"])
            if not is_atc:
                blind_idx += 1
                items_out.append({
                    "id": it["id"],
                    "site": "自作初見",
                    "title": f"初見オリジナル演習 #{blind_idx}",
                    "url": "",
                    "diff": eff_diff,
                    "diff_source": "ai",
                    "ai_reason": sanitize_blind_reason(eff_reason, eff_diff),
                    "done": is_ac,
                    "auto_tracked": False,
                    "blind": True,
                })
            else:
                items_out.append({
                    **it,
                    "diff": eff_diff,
                    "diff_source": "ai" if ai_entry else "modern",
                    "ai_reason": eff_reason,
                    "done": is_ac,
                    "auto_tracked": True,
                    "blind": False,
                })
        total_items += len(items_out)
        done_items += m_done
        modules_out.append({
            "id": mod["id"],
            "title": mod["title"],
            "target": mod["target"],
            "done_count": m_done,
            "total_count": len(items_out),
            "pct": round(100.0 * m_done / len(items_out), 1) if items_out else 0.0,
            "items": items_out,
        })
    return {
        "done_count": done_items,
        "total_count": total_items,
        "pct": round(100.0 * done_items / total_items, 1) if total_items else 0.0,
        "external_pool_count": len(load_external_seed_pool(data_dir)),
        "modules": modules_out,
    }


def load_custom_problems(data_dir: Path) -> list[dict[str, Any]]:
    path = data_dir / "custom_problems.json"
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(raw, list):
            return [x for x in raw if isinstance(x, dict)]
    except Exception:
        pass
    return []


def save_custom_problems(data_dir: Path, items: list[dict[str, Any]]) -> Path:
    path = data_dir / "custom_problems.json"
    save_json(path, items)
    return path


CUSTOM_STOCK_FILENAME = "custom_stock.json"

CURRICULUM_MOD_TO_CATEGORY: dict[str, str] = {
    "dp_advanced": "dp",
    "graph_tree_flow": "graph",
    "data_structures": "ds",
    "math_counting": "math",
    "adhoc_thinking": "adhoc",
    "bug_dna_drill": "bug_dna",
}

STOCK_CATEGORY_LABELS: dict[str, str] = {
    "dp": "DP",
    "graph": "木・グラフ",
    "ds": "データ構造",
    "math": "数学・数え上げ",
    "adhoc": "考察・構築",
    "bug_dna": "Bug DNA",
    "external": "外部良問",
}


def load_custom_stock(data_dir: Path) -> list[dict[str, Any]]:
    path = data_dir / CUSTOM_STOCK_FILENAME
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(raw, list):
            return [x for x in raw if isinstance(x, dict)]
    except Exception:
        pass
    return []


def save_custom_stock(data_dir: Path, items: list[dict[str, Any]]) -> Path:
    path = data_dir / CUSTOM_STOCK_FILENAME
    save_json(path, items)
    return path


def infer_cp_category(topic: str = "", module_id: str = "", tags: list[str] | None = None) -> str:
    """Map a problem's topic/module_id/tags into one of the canonical stock categories."""
    mid = str(module_id or "").strip()
    if mid in CURRICULUM_MOD_TO_CATEGORY:
        return CURRICULUM_MOD_TO_CATEGORY[mid]
    t = str(topic or "").lower()
    if "bug dna" in t or "境界" in t or "tle" in t or "オーバーフロー" in t:
        return "bug_dna"
    if "dp" in t or "動的計画" in t:
        return "dp"
    if "データ構造" in t or "セグ木" in t or "クエリ" in t or "segtree" in t or "fenwick" in t:
        return "ds"
    if "グラフ" in t or "木・" in t or "最短経路" in t or "dsu" in t or "フロー" in t or "graph" in t or "tree" in t:
        return "graph"
    if "数え上げ" in t or "数学" in t or "包除" in t or "期待値" in t or "確率" in t or "math" in t:
        return "math"
    if "考察" in t or "構築" in t or "貪欲" in t or "ゲーム" in t or "adhoc" in t:
        return "adhoc"
    if tags:
        joined = " ".join(str(x).lower() for x in tags)
        for kw, cat in [
            ("dp", "dp"),
            ("graph", "graph"),
            ("tree", "graph"),
            ("flow", "graph"),
            ("data structure", "ds"),
            ("segment", "ds"),
            ("math", "math"),
            ("combinatorics", "math"),
            ("greedy", "adhoc"),
            ("constructive", "adhoc"),
            ("game", "adhoc"),
        ]:
            if kw in joined:
                return cat
    return "external"


def infer_requested_stock_filter(topic: str = "") -> dict[str, str]:
    """Classify a user's requested topic into curriculum / category / any stock matching mode."""
    raw = str(topic or "").strip()
    if not raw or raw.startswith("カリキュラム連動"):
        return {"mode": "curriculum", "category": ""}
    if raw.startswith("外部良問アレンジ") or raw.startswith("完全おまかせ"):
        return {"mode": "any", "category": ""}
    cat = infer_cp_category(topic=raw)
    if cat in ("dp", "graph", "ds", "math", "adhoc", "bug_dna"):
        return {"mode": "category", "category": cat}
    return {"mode": "any", "category": ""}


def summarize_custom_stock(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Return a strictly spoiler-free summary of stocked problems (counts only; no titles/statements)."""
    bands = {"~1599": 0, "1600-1799": 0, "1800-1999": 0, "2000+": 0}
    by_cat: dict[str, int] = {}
    by_mod: dict[str, int] = {}
    for it in items:
        try:
            d = int(round(float(it.get("difficulty") or it.get("target_diff") or 1700)))
        except Exception:
            d = 1700
        if d < 1600:
            bands["~1599"] += 1
        elif d < 1800:
            bands["1600-1799"] += 1
        elif d < 2000:
            bands["1800-1999"] += 1
        else:
            bands["2000+"] += 1
        cat = str(it.get("stock_category") or infer_cp_category(str(it.get("topic") or ""), str(it.get("curriculum_module_id") or "")))
        by_cat[cat] = by_cat.get(cat, 0) + 1
        mid = str(it.get("curriculum_module_id") or "").strip()
        if mid:
            by_mod[mid] = by_mod.get(mid, 0) + 1
    return {
        "total": len(items),
        "by_band": bands,
        "by_category": by_cat,
        "by_module": by_mod,
        "category_labels": STOCK_CATEGORY_LABELS,
    }



def classify_dojo_tags(
    topic: str = "",
    editorial: str = "",
    statement: str = "",
    module_id: str = "",
) -> dict[str, Any]:
    """Classify whether a custom problem belongs in the DP/Math Dojo (excluding geometry & false positives)."""
    t = str(topic or "")
    ed = str(editorial or "")
    st = str(statement or "")
    combined = f"{t}\n{ed}\n{st}"
    low_ed = ed.lower()
    low_all = combined.lower()

    geom_kw = ("凸包", "偏角ソート", "外積", "線分交差", "座標幾何", "幾何", "円と直線", "多角形の面積", "convex hull", "geometry")
    is_geom = any(k in low_all for k in geom_kw)

    dp_kw = (
        "dp[", "動的計画", "漸化式", "木dp", "全方位木dp", "二乗の木dp", "区間dp", "bitdp", "桁dp",
        "期待値dp", "確率dp", "戻すdp", "連結成分dp", "端っこdp", "挿入dp", "耳dp",
        "convex hull trick", "cht", "slope trick", "alien dp", "wqs", "monge", "インラインdp",
        "配るdp", "貰うdp", "メモ化再帰", "セグ木dp", "遅延セグ木dp", "スライド最小値",
    )
    math_kw = (
        "期待値", "確率", "数え上げ", "包除", "二項係数", "組合せ", "組み合わせ", "形式的冪級数",
        "fps", "ntt", "fft", "整数論", "合同式", "フェルマー", "中国剰余", "crt", "オイラー",
        "素因数", "約数", "不変量", "主客転倒", "母関数", "漸化式", "行列累乗", "カタラン",
    )

    has_dp_ed = any(k in low_ed for k in dp_kw) or ("dp" in low_ed and ("遷移" in ed or "状態" in ed))
    has_math_ed = any(k in low_ed for k in math_kw)

    base_cat = infer_cp_category(topic=t, module_id=module_id)
    dojo_tags: list[str] = []
    dojo_override = ""

    if is_geom:
        # Geometry is explicitly excluded from Math/DP Dojo
        dojo_override = "exclude"
        if base_cat == "math":
            base_cat = "adhoc"
    else:
        if ed.strip():
            if has_dp_ed:
                dojo_tags.append("dp")
            if has_math_ed:
                dojo_tags.append("math")
            # False-positive guard: if labeled DP/Math but editorial has neither DP nor Math
            if base_cat == "dp" and not has_dp_ed:
                base_cat = "math" if has_math_ed else "adhoc"
                if not dojo_tags:
                    dojo_override = "exclude"
            elif base_cat == "math" and not has_math_ed:
                base_cat = "dp" if has_dp_ed else "adhoc"
                if not dojo_tags:
                    dojo_override = "exclude"
        else:
            if base_cat in ("dp", "math"):
                dojo_tags.append(base_cat)

    return {
        "stock_category": base_cat,
        "dojo_tags": dojo_tags,
        "dojo_override": dojo_override,
    }


def match_custom_stock(
    items: list[dict[str, Any]],
    target_diff: int,
    topic: str = "",
    pending_module_ids: list[str] | None = None,
    diff_tol: int = 150,
) -> int | None:
    """Select the best matching index from custom_stock.json for instant 0-second draw."""
    if not items:
        return None
    tp_low = str(topic or "").strip().lower()
    if tp_low in ("dojo_mix", "dp・数学", "dp+数学", "dp_math", "dp+math"):
        import random
        mix_cands: list[int] = []
        for idx, it in enumerate(items):
            try:
                d = int(round(float(it.get("difficulty") or it.get("target_diff") or 1700)))
            except Exception:
                d = 1700
            if abs(d - int(target_diff)) > diff_tol:
                continue
            ov = str(it.get("dojo_override") or "").strip().lower()
            if ov == "exclude":
                continue
            cat = str(it.get("stock_category") or infer_cp_category(str(it.get("topic") or ""), str(it.get("curriculum_module_id") or "")))
            dtags = [str(x).lower() for x in (it.get("dojo_tags") or [])]
            if ov in ("dp", "math") or cat in ("dp", "math") or "dp" in dtags or "math" in dtags:
                mix_cands.append(idx)
        return random.choice(mix_cands) if mix_cands else None
    flt = infer_requested_stock_filter(topic)
    mode = flt["mode"]
    req_cat = flt["category"]
    pend_mods = [str(m) for m in (pending_module_ids or []) if str(m)]
    pend_cats = [CURRICULUM_MOD_TO_CATEGORY[m] for m in pend_mods if m in CURRICULUM_MOD_TO_CATEGORY]

    scored: list[tuple[int, int, int, int]] = []
    for idx, it in enumerate(items):
        try:
            d = int(round(float(it.get("difficulty") or it.get("target_diff") or 1700)))
        except Exception:
            d = 1700
        delta = abs(d - int(target_diff))
        if delta > diff_tol:
            continue
        cat = str(it.get("stock_category") or infer_cp_category(str(it.get("topic") or ""), str(it.get("curriculum_module_id") or "")))
        mid = str(it.get("curriculum_module_id") or "").strip()

        ov = str(it.get("dojo_override") or "").strip().lower()
        dtags = [str(x).lower() for x in (it.get("dojo_tags") or [])]
        if mode == "category":
            if req_cat in ("dp", "math"):
                if ov == "exclude":
                    continue
                if ov in ("dp", "math"):
                    if ov != req_cat:
                        continue
                elif cat != req_cat and req_cat not in dtags:
                    continue
            elif cat != req_cat:
                continue
            tier = 0
        elif mode == "curriculum":
            if mid and mid in pend_mods:
                tier = pend_mods.index(mid)
            elif cat in pend_cats:
                tier = 10 + pend_cats.index(cat)
            else:
                continue
        else:
            # Today's Mission / External / Any: any stock within ±diff_tol matches!
            tier = 0

        # Oldest-first rotation (items are newest-first, so -idx prefers older stocked items)
        scored.append((tier, delta, -idx, idx))

    if not scored:
        return None
    if diff_tol >= 5000:
        import random
        best_tier = min(x[0] for x in scored)
        top_cands = [x[3] for x in scored if x[0] == best_tier]
        return random.choice(top_cands) if top_cands else scored[0][3]
    scored.sort()
    return scored[0][3]


def save_custom_problem_tests(data_dir: Path, problem_id: str, hidden_tests: list[dict[str, Any]]) -> Path:
    """Persist full hidden test payloads (including large cases) separately from custom_problems.json."""
    tests_dir = data_dir / "custom_tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    safe_pid = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(problem_id or "custom"))
    path = tests_dir / f"{safe_pid}.json"
    save_json(path, hidden_tests)
    return path


def load_custom_problem_tests(data_dir: Path, problem: dict[str, Any]) -> list[dict[str, Any]]:
    """Load full hidden tests from data/custom_tests/<pid>.json, falling back to inline hidden_tests."""
    pid = str(problem.get("id") or "").strip()
    if pid:
        safe_pid = re.sub(r"[^A-Za-z0-9_.-]+", "_", pid)
        path = data_dir / "custom_tests" / f"{safe_pid}.json"
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, list) and raw:
                    return [x for x in raw if isinstance(x, dict)]
            except Exception:
                pass
    return [x for x in (problem.get("hidden_tests") or []) if isinstance(x, dict) and x.get("input") is not None]


def delete_custom_problem_tests(data_dir: Path, problem_id: str) -> None:
    pid = str(problem_id or "").strip()
    if not pid:
        return
    safe_pid = re.sub(r"[^A-Za-z0-9_.-]+", "_", pid)
    path = data_dir / "custom_tests" / f"{safe_pid}.json"
    try:
        if path.exists():
            path.unlink()
    except Exception:
        pass


PRIVATE_CUSTOM_FIELDS = (
    "editorial",
    "reference_cpp",
    "trap_intent",
    "inspiration_note",
    "source_title",
    "source_site",
    "generator_py",
    "validator_py",
    "brute_cpp",
    "checker_cpp",
    "interactor_cpp",
    "diff_reason",
)


def save_custom_problem_private(data_dir: Path, problem_id: str, private_data: dict[str, Any]) -> Path:
    """Seal spoiler-sensitive custom problem fields under data/custom_private/<pid>.json."""
    priv_dir = data_dir / "custom_private"
    priv_dir.mkdir(parents=True, exist_ok=True)
    safe_pid = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(problem_id or "custom"))
    path = priv_dir / f"{safe_pid}.json"
    clean = {k: private_data.get(k) for k in PRIVATE_CUSTOM_FIELDS if private_data.get(k) not in (None, "")}
    save_json(path, clean)
    return path







def load_custom_problem_history(data_dir: Path) -> list[dict[str, Any]]:
    path = data_dir / "custom_problem_history.json"
    if path.exists():
        try:
            raw = load_json(path)
            if isinstance(raw, list):
                return [x for x in raw if isinstance(x, dict)]
        except Exception:
            pass
    return []


def append_custom_problem_history(data_dir: Path, probs: list[dict[str, Any]]) -> None:
    if not probs:
        return
    hist = load_custom_problem_history(data_dir)
    by_id = {str(x.get("id") or ""): x for x in hist if str(x.get("id") or "")}
    now_str = datetime.now(JST).strftime("%Y-%m-%d %H:%M JST")
    for p in probs:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("id") or "").strip()
        if not pid:
            continue
        by_id[pid] = {
            "id": pid,
            "title": str(p.get("title") or ""),
            "topic": str(p.get("topic") or "その他"),
            "difficulty": p.get("difficulty"),
            "estimated_diff": p.get("estimated_diff"),
            "user_diff": p.get("user_diff"),
            "status": str(p.get("status") or ""),
            "solve_sec": p.get("solve_sec"),
            "editorial_unlocked": bool(p.get("editorial_unlocked")),
            "solved_at": p.get("solved_at") or "",
            "discarded_at": now_str,
        }
    save_json(data_dir / "custom_problem_history.json", list(by_id.values())[-5000:])


def load_custom_problems_with_history(data_dir: Path) -> list[dict[str, Any]]:
    active = load_custom_problems(data_dir)
    hist = load_custom_problem_history(data_dir)
    seen = {str(x.get("id") or "") for x in active if isinstance(x, dict) and str(x.get("id") or "")}
    merged = list(active)
    for h in hist:
        hid = str(h.get("id") or "")
        if hid and hid not in seen:
            merged.append(h)
            seen.add(hid)
    return merged


def fit_personal_custom_diff_model(data_dir: Path) -> dict[str, Any]:
    """Learn a personal Diff calibration model from user's custom problem ratings & solve outcomes.
    Uses 80/20 deterministic holdout validation to avoid overfitting; activates when >= 8 samples exist
    and holdout MAE improves (or ties).
    """
    cps = load_custom_problems_with_history(data_dir)
    samples: list[tuple[str, str, float, float, float]] = []
    # (pid, topic, raw_ai_diff, observed_target_diff, weight)
    for cp in cps:
        if not isinstance(cp, dict):
            continue
        pid = str(cp.get("id") or "").strip()
        topic = str(cp.get("topic") or "その他").strip() or "その他"
        raw_ai = cp.get("estimated_diff")
        if raw_ai is None:
            raw_ai = cp.get("difficulty")
        if not isinstance(raw_ai, (int, float)):
            continue
        ai_val = float(raw_ai)
        if cp.get("user_diff") is not None:
            try:
                u_val = float(cp["user_diff"])
                samples.append((pid, topic, ai_val, u_val, 1.0))
                continue
            except Exception:
                pass
        # Implicit signal from solve outcome when no explicit user_diff was entered
        status = str(cp.get("status") or "")
        solve_sec = cp.get("solve_sec")
        if status == "AC" and isinstance(solve_sec, (int, float)) and solve_sec > 0:
            # Fast AC (<8m) suggests easier than AI estimate; slow AC (>35m) suggests harder
            if solve_sec <= 480:
                samples.append((pid, topic, ai_val, max(400.0, ai_val - 120.0), 0.35))
            elif solve_sec >= 2100:
                samples.append((pid, topic, ai_val, min(3600.0, ai_val + 140.0), 0.35))
        elif status != "AC" and cp.get("editorial_unlocked"):
            samples.append((pid, topic, ai_val, min(3600.0, ai_val + 180.0), 0.35))

    explicit_count = sum(1 for _, _, _, _, w in samples if w >= 0.99)
    res: dict[str, Any] = {
        "sample_count": len(samples),
        "explicit_count": explicit_count,
        "min_samples_required": 8,
        "holdout_active": False,
        "global_bias": 0,
        "topic_bias": {},
        "holdout_mae_before": None,
        "holdout_mae_after": None,
    }
    if len(samples) < 8:
        return res

    train: list[tuple[str, str, float, float, float]] = []
    test: list[tuple[str, str, float, float, float]] = []
    for row in samples:
        h = sum(ord(ch) * (i + 1) for i, ch in enumerate(row[0])) % 5
        if h == 0:
            test.append(row)
        else:
            train.append(row)
    if not train or not test:
        return res

    w_sum = sum(r[4] for r in train)
    raw_global = sum((r[3] - r[2]) * r[4] for r in train) / max(1e-9, w_sum)
    # Damped global bias (shrinkage 0.7, capped to [-350, +350])
    cand_global = int(round(max(-350.0, min(350.0, raw_global * 0.7))))

    by_topic: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for _, tp, ai_v, tgt_v, wt in train:
        by_topic[tp].append(((tgt_v - ai_v) - cand_global, wt))

    cand_topic: dict[str, int] = {}
    for tp, pairs in by_topic.items():
        tp_w = sum(w for _, w in pairs)
        if tp_w >= 2.5:
            mean_res = sum(err * w for err, w in pairs) / tp_w
            cand_topic[tp] = int(round(max(-200.0, min(200.0, mean_res * 0.5))))

    def _w_mae(rows: list[tuple[str, str, float, float, float]], use_model: bool) -> float:
        tw = sum(r[4] for r in rows)
        tot = 0.0
        for _, tp, ai_v, tgt_v, wt in rows:
            pred = ai_v + (cand_global + cand_topic.get(tp, 0) if use_model else 0.0)
            tot += abs(tgt_v - pred) * wt
        return tot / max(1e-9, tw)

    mae_before = _w_mae(test, False)
    mae_after = _w_mae(test, True)
    res["holdout_mae_before"] = round(mae_before, 1)
    res["holdout_mae_after"] = round(mae_after, 1)
    if mae_after <= mae_before and (cand_global != 0 or cand_topic):
        res["holdout_active"] = True
        res["global_bias"] = cand_global
        res["topic_bias"] = cand_topic
    return res


def apply_personal_custom_diff_model(raw_diff: int, topic: str, model: dict[str, Any] | None) -> tuple[int, str]:
    """Apply active personal diff calibration model to a raw AI diff estimate."""
    d = int(raw_diff)
    if not isinstance(model, dict) or not model.get("holdout_active"):
        return d, ""
    g_b = int(model.get("global_bias") or 0)
    t_b = int((model.get("topic_bias") or {}).get(topic, 0))
    adj = g_b + t_b
    if adj == 0:
        return d, ""
    cal = max(400, min(3600, d + adj))
    sign = "+" if adj > 0 else ""
    return cal, f"personal_cal({sign}{adj})"


def load_custom_vcon_history(data_dir: Path) -> list[dict[str, Any]]:
    path = data_dir / "custom_vcon_history.json"
    if path.exists():
        try:
            raw = load_json(path)
            if isinstance(raw, list):
                return [x for x in raw if isinstance(x, dict)]
        except Exception:
            pass
    return []


def save_custom_vcon_history(data_dir: Path, items: list[dict[str, Any]]) -> None:
    save_json(data_dir / "custom_vcon_history.json", items[:200])


def build_coach_profile_snapshot(data_dir: Path) -> dict[str, Any]:
    """Build a spoiler-free learning profile snapshot for Gemini auto-generation feedback."""
    cps = load_custom_problems_with_history(data_dir)
    bands = {
        "800-1199": {"total": 0, "ac": 0, "solve_secs": []},
        "1200-1599": {"total": 0, "ac": 0, "solve_secs": []},
        "1600-1999": {"total": 0, "ac": 0, "solve_secs": []},
        "2000+": {"total": 0, "ac": 0, "solve_secs": []},
    }
    topic_stats: dict[str, dict[str, int]] = {}
    diff_biases: list[int] = []
    for p in cps:
        try:
            d = int(p.get("difficulty") or p.get("estimated_diff") or 1600)
        except Exception:
            d = 1600
        bk = "800-1199" if d < 1200 else ("1200-1599" if d < 1600 else ("1600-1999" if d < 2000 else "2000+"))
        bands[bk]["total"] += 1
        is_ac = str(p.get("status") or "") == "AC"
        if is_ac:
            bands[bk]["ac"] += 1
            if isinstance(p.get("solve_sec"), (int, float)) and p["solve_sec"] > 0:
                bands[bk]["solve_secs"].append(int(p["solve_sec"]))
        tp = str(p.get("topic") or "その他").strip() or "その他"
        ts = topic_stats.setdefault(tp, {"total": 0, "ac": 0, "giveup": 0})
        ts["total"] += 1
        if is_ac:
            ts["ac"] += 1
        elif p.get("editorial_unlocked"):
            ts["giveup"] += 1
        if p.get("user_diff") is not None and p.get("estimated_diff") is not None:
            try:
                diff_biases.append(int(p["user_diff"]) - int(p["estimated_diff"]))
            except Exception:
                pass

    ac_stats_by_diff_band = {}
    for bk, st in bands.items():
        avg_sec = round(sum(st["solve_secs"]) / len(st["solve_secs"])) if st["solve_secs"] else None
        ac_stats_by_diff_band[bk] = {
            "total": st["total"],
            "ac": st["ac"],
            "ac_rate": round(st["ac"] / st["total"], 3) if st["total"] else None,
            "avg_solve_sec": avg_sec,
        }

    weak_genres = sorted(
        [
            {"topic": tp, **st, "ac_rate": round(st["ac"] / st["total"], 3) if st["total"] else 0.0}
            for tp, st in topic_stats.items()
            if st["total"] >= 1
        ],
        key=lambda x: (x["ac_rate"], -x["giveup"], -x["total"]),
    )[:8]

    cause_counts: dict[str, int] = {}
    state_path = data_dir / "dashboard_state.json"
    if state_path.exists():
        try:
            st_obj = load_json(state_path)
            for wl in (st_obj.get("weakness_logs") or [])[:80]:
                if isinstance(wl, dict):
                    for ct in (wl.get("cause_tags") or []):
                        c_str = str(ct or "").strip()
                        if c_str and c_str != "特に無し":
                            cause_counts[c_str] = cause_counts.get(c_str, 0) + 1
        except Exception:
            pass

    patterns = load_pattern_book(data_dir)
    review_takeaways = []
    for pat in patterns[:20]:
        if not isinstance(pat, dict):
            continue
        trig = str(pat.get("trigger") or "").strip()
        sol = str(pat.get("pattern") or "").strip()
        if trig or sol:
            review_takeaways.append({
                "trigger": trig[:180],
                "pattern": sol[:220],
                "tags": [str(t) for t in (pat.get("tags") or [])[:5]],
                "created_at": str(pat.get("created_at") or ""),
            })

    vcons = load_custom_vcon_history(data_dir)[:5]
    recent_vcons = [
        {
            "preset": str(v.get("preset_label") or v.get("preset") or ""),
            "ac_count": int(v.get("ac_count") or 0),
            "total_count": int(v.get("total_count") or len(v.get("slots") or [])),
            "duration_min": int(v.get("duration_min") or 0),
            "finished_at": str(v.get("finished_at") or v.get("started_at") or ""),
        }
        for v in vcons
    ]

    stock_items = load_custom_stock(data_dir)
    stock_bands = {
        "green_800_1199": 0,
        "cyan_1200_1599": 0,
        "blue_1600_1999": 0,
        "yellow_2000_plus": 0,
    }
    for sp in stock_items:
        try:
            sd = int(sp.get("difficulty") or sp.get("estimated_diff") or 1600)
        except Exception:
            sd = 1600
        if sd < 1200:
            stock_bands["green_800_1199"] += 1
        elif sd < 1600:
            stock_bands["cyan_1200_1599"] += 1
        elif sd < 2000:
            stock_bands["blue_1600_1999"] += 1
        else:
            stock_bands["yellow_2000_plus"] += 1
    avg_band = (sum(stock_bands.values()) / 4.0) if stock_items else 0.0
    underrepresented_bands = [
        k for k, v in sorted(stock_bands.items(), key=lambda kv: kv[1])
        if stock_items and v < avg_band * 0.75
    ]

    return {
        "schema": "CPPROFILE_V1",
        "updated_at": datetime.now(JST).isoformat(timespec="seconds"),
        "custom_total_tried": len(cps),
        "stock_total": len(stock_items),
        "stock_diff_distribution": stock_bands,
        "underrepresented_diff_bands": underrepresented_bands,
        "ac_stats_by_diff_band": ac_stats_by_diff_band,
        "felt_diff_bias": {
            "count": len(diff_biases),
            "avg_user_minus_ai": round(sum(diff_biases) / len(diff_biases), 1) if diff_biases else None,
        },
        "weakness_causes": dict(sorted(cause_counts.items(), key=lambda kv: -kv[1])[:8]),
        "weak_genres": weak_genres,
        "review_takeaways": review_takeaways,
        "recent_vcons": recent_vcons,
        "personal_diff_model": fit_personal_custom_diff_model(data_dir),
    }


def _try_rebuild_pocket_data() -> None:
    """Safely invoke scripts/build_pocket_data.py without affecting existing flows."""
    try:
        import build_pocket_data  # type: ignore
        build_pocket_data.build_pocket_reviews(REPO_ROOT)
    except Exception:
        try:
            import importlib.util as _ilu
            bp_path = REPO_ROOT / "scripts" / "build_pocket_data.py"
            if bp_path.is_file():
                spec = _ilu.spec_from_file_location("build_pocket_data", bp_path)
                if spec and spec.loader:
                    mod = _ilu.module_from_spec(spec)
                    spec.loader.exec_module(mod)  # type: ignore[union-attr]
                    mod.build_pocket_reviews(REPO_ROOT)
        except Exception:
            pass


def export_coach_profile(data_dir: Path, inbox_dir: str = "") -> dict[str, Any]:
    """Save coach_profile.json locally and mirror to Google Drive inbox as coach_profile.cpprofile."""
    snap = build_coach_profile_snapshot(data_dir)
    save_json(data_dir / "coach_profile.json", snap)
    synced_path = ""
    if inbox_dir:
        p_dir = Path(inbox_dir)
        if p_dir.is_dir():
            try:
                out_p = p_dir / "coach_profile.cpprofile"
                out_p.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
                synced_path = str(out_p)
            except Exception:
                synced_path = ""
    _try_rebuild_pocket_data()
    return {"snapshot": snap, "synced_path": synced_path}


def load_custom_problem_private(data_dir: Path, problem_id: str) -> dict[str, Any]:
    """Load sealed private fields for server-side coaching, judging, or after explicit unlock."""
    pid = str(problem_id or "").strip()
    if not pid:
        return {}
    safe_pid = re.sub(r"[^A-Za-z0-9_.-]+", "_", pid)
    path = data_dir / "custom_private" / f"{safe_pid}.json"
    if path.exists():
        try:
            obj = load_json(path)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return {}


def delete_custom_problem_private(data_dir: Path, problem_id: str) -> None:
    pid = str(problem_id or "").strip()
    if not pid:
        return
    safe_pid = re.sub(r"[^A-Za-z0-9_.-]+", "_", pid)
    path = data_dir / "custom_private" / f"{safe_pid}.json"
    try:
        if path.exists():
            path.unlink()
    except Exception:
        pass


def strip_custom_problem_for_public(problem: dict[str, Any], data_dir: Path | None = None) -> dict[str, Any]:
    """Return public DTO for UI/bundle: hide spoiler fields while editorial_unlocked is False."""
    out = dict(problem)
    pid = str(out.get("id") or "").strip()
    unlocked = out.get("editorial_unlocked")
    if unlocked is False:
        for k in PRIVATE_CUSTOM_FIELDS:
            out.pop(k, None)
        out["has_private_editorial"] = True
        return out
    # Unlocked (True or legacy pre-v2.32.0 problem): merge sealed private fields for display
    if data_dir is not None and pid:
        priv = load_custom_problem_private(data_dir, pid)
        for k in ("editorial", "reference_cpp", "trap_intent", "inspiration_note", "source_title", "source_site"):
            if not out.get(k) and priv.get(k):
                out[k] = priv[k]
    return out


def serialize_custom_problems_public(data_dir: Path, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [strip_custom_problem_for_public(x, data_dir) for x in items if isinstance(x, dict)]


def strip_custom_tests_for_metadata(hidden_tests: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return lightweight metadata entries so custom_problems.json and dashboard bundles stay fast."""
    out: list[dict[str, Any]] = []
    for i, h in enumerate(hidden_tests, 1):
        if not isinstance(h, dict):
            continue
        out.append({
            "name": str(h.get("name") or f"Hidden {i}"),
            "kind": "hidden",
            "category": str(h.get("category") or "hidden"),
            "size_bytes": len(str(h.get("input") or "").encode("utf-8")),
        })
    return out


def _normalize_judge_tokens(s: str) -> list[str]:
    return str(s or "").strip().split()


def _find_acl_include_dirs(use_wsl: bool) -> list[str]:
    """Locate AtCoder Library (ac-library) include directories (bundled first, then local env/home)."""
    candidates: list[Path] = [REPO_ROOT / "ac-library"]
    env_acl = os.environ.get("ATCODER_ACL_DIR", "").strip()
    if env_acl:
        candidates.append(Path(env_acl))
    env_cplus = os.environ.get("CPLUS_INCLUDE_PATH", "").strip()
    if env_cplus:
        for seg in env_cplus.split(os.pathsep):
            if seg.strip():
                candidates.append(Path(seg.strip()))
    home = Path.home()
    candidates.extend([
        home / "ac-library",
        home / "atcoder" / "ac-library",
        REPO_ROOT.parent / "ac-library",
    ])
    found: list[str] = []
    seen: set[str] = set()
    for c in candidates:
        try:
            if (c / "atcoder").is_dir():
                inc = _windows_to_wsl_path(c) if use_wsl else str(c.resolve())
                if inc not in seen:
                    seen.add(inc)
                    found.append(inc)
        except Exception:
            continue
    return found


def _tokens_match_with_tolerance(actual: str, expected: str, float_tolerance: float | None = None) -> bool:
    """Compare token streams, allowing relative/absolute numeric error when float_tolerance is set."""
    tok_a = _normalize_judge_tokens(actual)
    tok_b = _normalize_judge_tokens(expected)
    if len(tok_a) != len(tok_b):
        return False
    if float_tolerance is None or float_tolerance <= 0:
        return tok_a == tok_b
    tol = float(float_tolerance)
    for a, b in zip(tok_a, tok_b):
        if a == b:
            continue
        try:
            fa = float(a)
            fb = float(b)
            if math.isnan(fa) or math.isnan(fb) or math.isinf(fa) or math.isinf(fb):
                return False
            if abs(fa - fb) > tol * max(1.0, abs(fb)):
                return False
        except Exception:
            return False
    return True


def _get_win_proc_peak_mem_kb(pid: int) -> int:
    """Return peak memory usage (KiB) of a Windows process via psapi/kernel32, or 0 on failure."""
    if os.name != "nt":
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return 0
        try:
            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(pmc)
            ok = ctypes.windll.psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb)
            if ok:
                peak_b = max(int(pmc.PeakWorkingSetSize), int(pmc.PeakPagefileUsage))
                return peak_b // 1024
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
    except Exception:
        pass
    return 0


def _make_posix_mem_preexec(memory_limit_mb: int):
    """Return preexec_fn setting RLIMIT_AS on POSIX/Linux so huge allocations trigger MLE safely."""
    if os.name == "nt":
        return None
    try:
        import resource
    except Exception:
        return None
    lim_bytes = max(128, int(memory_limit_mb) + 128) * 1024 * 1024

    def _set_lim():
        try:
            soft, hard = resource.getrlimit(resource.RLIMIT_AS)
            target = lim_bytes if hard == resource.RLIM_INFINITY else min(lim_bytes, hard)
            resource.setrlimit(resource.RLIMIT_AS, (target, hard))
        except Exception:
            pass

    return _set_lim


def _run_native_cmd_monitored(
    cmd: list[str],
    input_text: str,
    timeout_sec: float,
    memory_limit_mb: int = 1024,
    creationflags: int = 0,
) -> dict[str, Any]:
    """Run a binary with stdin, enforcing time_limit and memory_limit (AtCoder-style TLE/MLE/RE)."""
    import threading
    import time as _time

    mem_lim_kb = max(16, int(memory_limit_mb or 1024)) * 1024
    kw: dict[str, Any] = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
    }
    if creationflags and os.name == "nt":
        kw["creationflags"] = creationflags
    preexec = _make_posix_mem_preexec(memory_limit_mb)
    if preexec is not None:
        kw["preexec_fn"] = preexec

    t0 = _time.perf_counter()
    proc = subprocess.Popen(cmd, **kw)

    in_bytes = str(input_text or "").encode("utf-8")
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []

    def _feed():
        try:
            if proc.stdin:
                proc.stdin.write(in_bytes)
                proc.stdin.close()
        except Exception:
            pass

    def _read_pipe(stream, sink: list[bytes]):
        try:
            if stream:
                sink.append(stream.read())
        except Exception:
            pass

    t_in = threading.Thread(target=_feed, daemon=True)
    t_out = threading.Thread(target=_read_pipe, args=(proc.stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_read_pipe, args=(proc.stderr, err_chunks), daemon=True)
    t_in.start()
    t_out.start()
    t_err.start()

    deadline = t0 + max(0.5, float(timeout_sec))
    peak_kb = 0
    timed_out = False
    mle_killed = False
    rc: int | None = None

    if os.name != "nt":
        while True:
            try:
                wpid, status, rusage = os.wait4(proc.pid, os.WNOHANG)
            except ChildProcessError:
                wpid = proc.pid
                status = 0
                rusage = None
            if wpid != 0:
                if rusage is not None:
                    # On Linux ru_maxrss is in KiB
                    peak_kb = max(peak_kb, int(getattr(rusage, "ru_maxrss", 0) or 0))
                if os.WIFEXITED(status):
                    rc = os.WEXITSTATUS(status)
                elif os.WIFSIGNALED(status):
                    rc = -os.WTERMSIG(status)
                else:
                    rc = -1
                proc.returncode = rc
                break
            if _time.perf_counter() > deadline:
                timed_out = True
                break
            _time.sleep(0.005)
    else:
        while True:
            peak_kb = max(peak_kb, _get_win_proc_peak_mem_kb(proc.pid))
            if peak_kb > mem_lim_kb:
                mle_killed = True
                break
            pol = proc.poll()
            if pol is not None:
                rc = pol
                break
            if _time.perf_counter() > deadline:
                timed_out = True
                break
            _time.sleep(0.01)

    elapsed_ms = int(round((_time.perf_counter() - t0) * 1000))
    if timed_out or mle_killed:
        try:
            proc.kill()
        except Exception:
            pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass
    t_out.join(timeout=1.0)
    t_err.join(timeout=1.0)
    t_in.join(timeout=0.5)

    stdout_s = b"".join(out_chunks).decode("utf-8", errors="replace")
    stderr_s = b"".join(err_chunks).decode("utf-8", errors="replace")

    if timed_out:
        return {"status": "TLE", "returncode": -1, "stdout": "", "stderr": "", "time_ms": int(round(timeout_sec * 1000)), "memory_kb": peak_kb}
    if mle_killed or peak_kb > mem_lim_kb or ("bad_alloc" in stderr_s and rc != 0):
        return {
            "status": "MLE",
            "returncode": rc if rc is not None else -1,
            "stdout": "",
            "stderr": f"メモリ制限超過 ({peak_kb // 1024} MB / 制限 {memory_limit_mb} MB)" if peak_kb > mem_lim_kb else f"メモリ確保失敗 (bad_alloc / 制限 {memory_limit_mb} MB)",
            "time_ms": elapsed_ms,
            "memory_kb": max(peak_kb, mem_lim_kb) if mle_killed else peak_kb,
        }
    return {
        "status": "OK" if rc == 0 else "RE",
        "returncode": rc if rc is not None else -1,
        "stdout": stdout_s,
        "stderr": stderr_s.strip()[:300],
        "time_ms": elapsed_ms,
        "memory_kb": peak_kb,
    }


def _run_interactive_pair(
    user_cmd: list[str],
    interactor_cmd: list[str],
    timeout_sec: float,
    memory_limit_mb: int = 1024,
    creationflags: int = 0,
) -> dict[str, Any]:
    """Run user binary and interactor binary connected via bidirectional OS pipes with strict TLE/MLE monitoring."""
    import time as _time

    mem_lim_kb = max(16, int(memory_limit_mb or 1024)) * 1024
    u2i_r, u2i_w = os.pipe()
    i2u_r, i2u_w = os.pipe()
    user_proc = None
    inter_proc = None
    t0 = _time.perf_counter()
    try:
        kw_common: dict[str, Any] = {}
        if creationflags and os.name == "nt":
            kw_common["creationflags"] = creationflags
        inter_proc = subprocess.Popen(
            interactor_cmd,
            stdin=u2i_r,
            stdout=i2u_w,
            stderr=subprocess.PIPE,
            **kw_common,
        )
        kw_user = dict(kw_common)
        preexec = _make_posix_mem_preexec(memory_limit_mb)
        if preexec is not None:
            kw_user["preexec_fn"] = preexec
        user_proc = subprocess.Popen(
            user_cmd,
            stdin=i2u_r,
            stdout=u2i_w,
            stderr=subprocess.PIPE,
            **kw_user,
        )
    finally:
        for fd in (u2i_r, u2i_w, i2u_r, i2u_w):
            try:
                os.close(fd)
            except OSError:
                pass

    deadline = t0 + max(0.5, float(timeout_sec))
    timed_out = False
    mle_killed = False
    peak_kb = 0
    u_rc: int | None = None
    i_rc: int | None = None

    while True:
        if os.name == "nt":
            peak_kb = max(peak_kb, _get_win_proc_peak_mem_kb(user_proc.pid))
            if peak_kb > mem_lim_kb:
                mle_killed = True
                break
            if u_rc is None:
                u_rc = user_proc.poll()
            if i_rc is None:
                i_rc = inter_proc.poll()
        else:
            if u_rc is None:
                try:
                    wpid, st, ru = os.wait4(user_proc.pid, os.WNOHANG)
                    if wpid != 0:
                        if ru is not None:
                            peak_kb = max(peak_kb, int(getattr(ru, "ru_maxrss", 0) or 0))
                        u_rc = os.WEXITSTATUS(st) if os.WIFEXITED(st) else (-os.WTERMSIG(st) if os.WIFSIGNALED(st) else -1)
                        user_proc.returncode = u_rc
                except ChildProcessError:
                    u_rc = user_proc.poll()
            if i_rc is None:
                i_rc = inter_proc.poll()
        if u_rc is not None and i_rc is not None:
            break
        if _time.perf_counter() > deadline:
            timed_out = True
            break
        _time.sleep(0.01)

    elapsed_ms = int(round((_time.perf_counter() - t0) * 1000))
    if timed_out or mle_killed:
        for p in (user_proc, inter_proc):
            try:
                p.kill()
            except Exception:
                pass
        for p in (user_proc, inter_proc):
            try:
                p.wait(timeout=1.0)
            except Exception:
                pass
        if mle_killed:
            return {"status": "MLE", "time_ms": elapsed_ms, "memory_kb": max(peak_kb, mem_lim_kb), "detail": f"メモリ制限超過 ({peak_kb // 1024} MB / 制限 {memory_limit_mb} MB)"}
        return {"status": "TLE", "time_ms": int(round(timeout_sec * 1000)), "memory_kb": peak_kb, "detail": "インタラクティブ実行が制限時間を超過しました。"}

    try:
        _, u_err_b = user_proc.communicate(timeout=1.0)
    except Exception:
        u_err_b = b""
    try:
        _, i_err_b = inter_proc.communicate(timeout=1.0)
    except Exception:
        i_err_b = b""

    u_rc = u_rc if u_rc is not None else -1
    i_rc = i_rc if i_rc is not None else -1
    i_err = i_err_b.decode("utf-8", errors="replace").strip()[:300]
    u_err = u_err_b.decode("utf-8", errors="replace").strip()[:300]

    if peak_kb > mem_lim_kb or ("bad_alloc" in u_err and u_rc != 0):
        return {"status": "MLE", "time_ms": elapsed_ms, "memory_kb": peak_kb, "detail": f"メモリ制限超過 ({peak_kb // 1024} MB / 制限 {memory_limit_mb} MB)"}
    if i_rc == 0 and u_rc == 0:
        return {"status": "AC", "time_ms": elapsed_ms, "memory_kb": peak_kb, "detail": i_err}
    if i_rc != 0:
        return {"status": "WA", "time_ms": elapsed_ms, "memory_kb": peak_kb, "detail": i_err or f"interactor exit code {i_rc}"}
    return {"status": "RE", "time_ms": elapsed_ms, "memory_kb": peak_kb, "detail": u_err or f"exit code {u_rc}"}


def _run_wsl_cpp_batch(
    src_file: Path,
    tmp_path: Path,
    acl_flags: list[str],
    cases_payload: list[dict[str, Any]],
    timeout_sec: float,
    creationflags: int,
    *,
    memory_limit_mb: int = 1024,
    judge_type: str = "exact",
    checker_file: Path | None = None,
    interactor_file: Path | None = None,
) -> dict[str, Any]:
    """Compile into WSL native /tmp and run all test cases (exact / special / interactive + MLE) inside a single WSL Python process."""
    import uuid

    wsl_src = _windows_to_wsl_path(src_file)
    wsl_checker = _windows_to_wsl_path(checker_file) if checker_file else ""
    wsl_interactor = _windows_to_wsl_path(interactor_file) if interactor_file else ""
    req_file = tmp_path / "wsl_req.json"
    res_file = tmp_path / "wsl_res.json"
    runner_file = tmp_path / "wsl_runner.py"
    req_file.write_text(
        json.dumps(
            {
                "src": wsl_src,
                "judge_type": judge_type,
                "checker_src": wsl_checker,
                "interactor_src": wsl_interactor,
                "acl_flags": acl_flags,
                "cases": cases_payload,
                "timeout_sec": timeout_sec,
                "memory_limit_mb": int(memory_limit_mb or 1024),
                "work_tag": uuid.uuid4().hex[:10],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    runner_src = (
        "import json, os, resource, shutil, subprocess, sys, threading, time\n"
        "req = json.loads(open(sys.argv[1], encoding='utf-8').read())\n"
        "work_dir = '/tmp/ac_judge_' + str(req['work_tag'])\n"
        "os.makedirs(work_dir, exist_ok=True)\n"
        "bin_path = os.path.join(work_dir, 'main_bin')\n"
        "chk_path = os.path.join(work_dir, 'checker_bin')\n"
        "int_path = os.path.join(work_dir, 'interactor_bin')\n"
        "jtype = str(req.get('judge_type') or 'exact')\n"
        "mem_mb = max(16, int(req.get('memory_limit_mb') or 1024))\n"
        "mem_kb_lim = mem_mb * 1024\n"
        "acl = list(req.get('acl_flags') or [])\n"
        "out = {'ok': True, 'compile_error': '', 'results': []}\n"
        "def mk_pre():\n"
        "    lim = (mem_mb + 128) * 1024 * 1024\n"
        "    def _f():\n"
        "        try:\n"
        "            s, h = resource.getrlimit(resource.RLIMIT_AS)\n"
        "            resource.setrlimit(resource.RLIMIT_AS, (lim if h == resource.RLIM_INFINITY else min(lim, h), h))\n"
        "        except Exception: pass\n"
        "    return _f\n"
        "def run_one(cmd, inp_s, t_sec):\n"
        "    t0 = time.perf_counter()\n"
        "    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=mk_pre())\n"
        "    oc, ec = [], []\n"
        "    def _w():\n"
        "        try: p.stdin.write(inp_s.encode('utf-8')); p.stdin.close()\n"
        "        except Exception: pass\n"
        "    def _r(st, sk):\n"
        "        try: sk.append(st.read())\n"
        "        except Exception: pass\n"
        "    tw=threading.Thread(target=_w,daemon=True); to=threading.Thread(target=_r,args=(p.stdout,oc),daemon=True); te=threading.Thread(target=_r,args=(p.stderr,ec),daemon=True)\n"
        "    tw.start(); to.start(); te.start()\n"
        "    dl = t0 + max(0.5, t_sec); peak = 0; timed = False; rc = -1\n"
        "    while True:\n"
        "        wp, st, ru = os.wait4(p.pid, os.WNOHANG)\n"
        "        if wp != 0:\n"
        "            peak = max(peak, int(getattr(ru, 'ru_maxrss', 0) or 0))\n"
        "            rc = os.WEXITSTATUS(st) if os.WIFEXITED(st) else (-os.WTERMSIG(st) if os.WIFSIGNALED(st) else -1)\n"
        "            p.returncode = rc; break\n"
        "        if time.perf_counter() > dl: timed = True; break\n"
        "        time.sleep(0.005)\n"
        "    ms = int(round((time.perf_counter() - t0) * 1000))\n"
        "    if timed:\n"
        "        try: p.kill(); p.wait(timeout=1)\n"
        "        except Exception: pass\n"
        "    to.join(timeout=1); te.join(timeout=1)\n"
        "    so = b''.join(oc).decode('utf-8', errors='replace'); se = b''.join(ec).decode('utf-8', errors='replace')\n"
        "    if timed: return {'status':'TLE','returncode':-1,'stdout':'','stderr':'','time_ms':int(round(t_sec*1000)),'memory_kb':peak}\n"
        "    if peak > mem_kb_lim or ('bad_alloc' in se and rc != 0): return {'status':'MLE','returncode':rc,'stdout':'','stderr':f'メモリ制限超過 ({peak//1024} MB / 制限 {mem_mb} MB)','time_ms':ms,'memory_kb':peak}\n"
        "    return {'status':'OK' if rc==0 else 'RE','returncode':rc,'stdout':so,'stderr':se.strip()[:300],'time_ms':ms,'memory_kb':peak}\n"
        "try:\n"
        "    comp = subprocess.run(['g++', '-std=gnu++20', '-O2', '-pipe'] + acl + [req['src'], '-o', bin_path], capture_output=True, text=True, timeout=30)\n"
        "    if comp.returncode != 0:\n"
        "        out['compile_error'] = (comp.stderr or comp.stdout or 'Compilation Error').strip()[:3000]\n"
        "    else:\n"
        "        aux_err = ''\n"
        "        if jtype == 'special' and req.get('checker_src'):\n"
        "            c2 = subprocess.run(['g++', '-std=gnu++20', '-O2', '-pipe'] + acl + [req['checker_src'], '-o', chk_path], capture_output=True, text=True, timeout=30)\n"
        "            if c2.returncode != 0: aux_err = 'チェッカーのコンパイルに失敗: ' + (c2.stderr or c2.stdout or '').strip()[:1500]\n"
        "        elif jtype == 'interactive' and req.get('interactor_src'):\n"
        "            c2 = subprocess.run(['g++', '-std=gnu++20', '-O2', '-pipe'] + acl + [req['interactor_src'], '-o', int_path], capture_output=True, text=True, timeout=30)\n"
        "            if c2.returncode != 0: aux_err = 'インタラクタのコンパイルに失敗: ' + (c2.stderr or c2.stdout or '').strip()[:1500]\n"
        "        if aux_err:\n"
        "            out['compile_error'] = aux_err\n"
        "        else:\n"
        "            t_sec = float(req.get('timeout_sec') or 2.0)\n"
        "            for idx, tc in enumerate(req.get('cases') or []):\n"
        "                inp_s = str(tc.get('input') or '')\n"
        "                exp_s = str(tc.get('output') or '')\n"
        "                in_f = os.path.join(work_dir, f'in_{idx}.txt')\n"
        "                open(in_f, 'w', encoding='utf-8').write(inp_s)\n"
        "                if jtype == 'interactive' and os.path.exists(int_path):\n"
        "                    u2i_r, u2i_w = os.pipe(); i2u_r, i2u_w = os.pipe()\n"
        "                    t0 = time.perf_counter()\n"
        "                    ip = subprocess.Popen([int_path, in_f], stdin=u2i_r, stdout=i2u_w, stderr=subprocess.PIPE)\n"
        "                    up = subprocess.Popen([bin_path], stdin=i2u_r, stdout=u2i_w, stderr=subprocess.PIPE, preexec_fn=mk_pre())\n"
        "                    for fd in (u2i_r, u2i_w, i2u_r, i2u_w):\n"
        "                        try: os.close(fd)\n"
        "                        except OSError: pass\n"
        "                    dl = t0 + max(0.5, t_sec); to = False; peak = 0; u_rc = None; i_rc = None\n"
        "                    while True:\n"
        "                        if u_rc is None:\n"
        "                            wp, st, ru = os.wait4(up.pid, os.WNOHANG)\n"
        "                            if wp != 0:\n"
        "                                peak = max(peak, int(getattr(ru, 'ru_maxrss', 0) or 0))\n"
        "                                u_rc = os.WEXITSTATUS(st) if os.WIFEXITED(st) else (-os.WTERMSIG(st) if os.WIFSIGNALED(st) else -1)\n"
        "                                up.returncode = u_rc\n"
        "                        if i_rc is None: i_rc = ip.poll()\n"
        "                        if u_rc is not None and i_rc is not None: break\n"
        "                        if time.perf_counter() > dl: to = True; break\n"
        "                        time.sleep(0.01)\n"
        "                    ms = int(round((time.perf_counter() - t0) * 1000))\n"
        "                    if to:\n"
        "                        for p in (up, ip):\n"
        "                            try: p.kill(); p.wait(timeout=1)\n"
        "                            except Exception: pass\n"
        "                        out['results'].append({'status': 'TLE', 'returncode': -1, 'stdout': '', 'stderr': '', 'time_ms': int(round(t_sec * 1000)), 'memory_kb': peak})\n"
        "                    else:\n"
        "                        _, ue = up.communicate(timeout=1); _, ie = ip.communicate(timeout=1)\n"
        "                        ies = ie.decode('utf-8', errors='replace').strip()[:300]\n"
        "                        ues = ue.decode('utf-8', errors='replace').strip()[:300]\n"
        "                        if peak > mem_kb_lim or ('bad_alloc' in ues and u_rc != 0):\n"
        "                            out['results'].append({'status': 'MLE', 'returncode': u_rc, 'stdout': '', 'stderr': f'メモリ制限超過 ({peak//1024} MB / 制限 {mem_mb} MB)', 'time_ms': ms, 'memory_kb': peak})\n"
        "                        elif i_rc == 0 and u_rc == 0:\n"
        "                            out['results'].append({'status': 'AC', 'returncode': 0, 'stdout': '', 'stderr': ies, 'time_ms': ms, 'memory_kb': peak})\n"
        "                        elif i_rc != 0:\n"
        "                            out['results'].append({'status': 'WA', 'returncode': i_rc, 'stdout': '', 'stderr': ies or f'interactor exit {i_rc}', 'time_ms': ms, 'memory_kb': peak})\n"
        "                        else:\n"
        "                            out['results'].append({'status': 'RE', 'returncode': u_rc, 'stdout': '', 'stderr': ues or f'exit {u_rc}', 'time_ms': ms, 'memory_kb': peak})\n"
        "                else:\n"
        "                    r1 = run_one([bin_path], inp_s, t_sec)\n"
        "                    if r1['status'] != 'OK':\n"
        "                        out['results'].append(r1)\n"
        "                    elif jtype == 'special' and os.path.exists(chk_path):\n"
        "                        out_f = os.path.join(work_dir, f'out_{idx}.txt'); exp_f = os.path.join(work_dir, f'exp_{idx}.txt')\n"
        "                        open(out_f, 'w', encoding='utf-8').write(r1['stdout'])\n"
        "                        open(exp_f, 'w', encoding='utf-8').write(exp_s)\n"
        "                        cr = subprocess.run([chk_path, in_f, out_f, exp_f], capture_output=True, text=True, timeout=10)\n"
        "                        cerr = (cr.stderr or cr.stdout or '').strip()[:300]\n"
        "                        out['results'].append({'status': 'AC' if cr.returncode == 0 else 'WA', 'returncode': cr.returncode, 'stdout': r1['stdout'], 'stderr': cerr, 'time_ms': r1['time_ms'], 'memory_kb': r1['memory_kb']})\n"
        "                    else:\n"
        "                        out['results'].append(r1)\n"
        "except subprocess.TimeoutExpired:\n"
        "    out['compile_error'] = 'コンパイルがタイムアウトしました。'\n"
        "except Exception as exc:\n"
        "    out['compile_error'] = str(exc)\n"
        "finally:\n"
        "    shutil.rmtree(work_dir, ignore_errors=True)\n"
        "open(sys.argv[2], 'w', encoding='utf-8').write(json.dumps(out, ensure_ascii=False))\n"
    )
    runner_file.write_text(runner_src, encoding="utf-8")

    wsl_runner = _windows_to_wsl_path(runner_file)
    wsl_req = _windows_to_wsl_path(req_file)
    wsl_res = _windows_to_wsl_path(res_file)
    total_timeout = max(40.0, 35.0 + len(cases_payload) * (timeout_sec + 1.0))
    proc = subprocess.run(
        ["wsl", "python3", wsl_runner, wsl_req, wsl_res],
        capture_output=True,
        text=True,
        timeout=total_timeout,
        creationflags=creationflags,
    )
    if proc.returncode == 0 and res_file.exists():
        return json.loads(res_file.read_text(encoding="utf-8"))
    return {"ok": False, "compile_error": (proc.stderr or proc.stdout or "WSL runner failed").strip()[:1000], "results": []}


def judge_cpp_submission(
    code: str,
    test_cases: list[dict[str, Any]],
    time_limit_ms: int = 2000,
    *,
    memory_limit_mb: int = 1024,
    judge_type: str = "exact",
    checker_cpp: str = "",
    interactor_cpp: str = "",
    float_tolerance: float | None = None,
) -> dict[str, Any]:
    """Compile and judge C++ code against sample + hidden test cases (AC/WA/TLE/MLE/RE/CE; exact, float_tolerance, special checker_cpp, interactive interactor_cpp)."""
    import shutil
    import tempfile

    code_text = str(code or "").strip()
    if not code_text:
        return {"ok": False, "verdict": "CE", "compile_error": "コードが空です。", "passed": 0, "total": len(test_cases), "max_time_ms": 0, "max_memory_kb": 0, "cases": []}

    jtype = str(judge_type or "exact").strip().lower()
    checker_src = str(checker_cpp or "").strip()
    interactor_src = str(interactor_cpp or "").strip()
    if jtype == "interactive" and not interactor_src:
        jtype = "exact"
    elif jtype == "special" and not checker_src:
        jtype = "exact"
    elif jtype not in ("exact", "special", "interactive"):
        jtype = "interactive" if interactor_src else ("special" if checker_src else "exact")

    mem_lim_mb = max(16, int(memory_limit_mb or 1024))

    native_gpp = shutil.which("g++")
    use_wsl = False
    if not native_gpp and os.name == "nt" and shutil.which("wsl"):
        use_wsl = True
    if not native_gpp and not use_wsl:
        return {
            "ok": False,
            "verdict": "CE",
            "compile_error": "g++ が見つかりません（WSL Ubuntu に g++ を入れるか PATH を通してください）。",
            "passed": 0,
            "total": len(test_cases),
            "max_time_ms": 0,
            "max_memory_kb": 0,
            "cases": [],
        }

    acl_dirs = _find_acl_include_dirs(use_wsl=use_wsl)
    acl_flags: list[str] = []
    for d in acl_dirs:
        acl_flags.extend(["-I", d])
    acl_suffix = ", ACL" if acl_dirs else ""
    mode_suffix = " · Special Judge" if jtype == "special" else (" · Interactive" if jtype == "interactive" else (f" · tol={float_tolerance:g}" if float_tolerance else ""))

    timeout_sec = max(0.5, min(10.0, float(time_limit_ms or 2000) / 1000.0))
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

    with tempfile.TemporaryDirectory(prefix="ac_judge_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        src_file = tmp_path / "main.cpp"
        src_file.write_text(code_text, encoding="utf-8")
        chk_file = None
        int_file = None
        if jtype == "special" and checker_src:
            chk_file = tmp_path / "checker.cpp"
            chk_file.write_text(checker_src, encoding="utf-8")
        elif jtype == "interactive" and interactor_src:
            int_file = tmp_path / "interactor.cpp"
            int_file.write_text(interactor_src, encoding="utf-8")

        if use_wsl:
            compiler_label = f"WSL g++ (-std=gnu++20 -O2{acl_suffix}){mode_suffix}"
            try:
                batch_res = _run_wsl_cpp_batch(
                    src_file=src_file,
                    tmp_path=tmp_path,
                    acl_flags=acl_flags,
                    cases_payload=[{"input": str(tc.get("input") or ""), "output": str(tc.get("output") or "")} for tc in test_cases],
                    timeout_sec=timeout_sec,
                    creationflags=creationflags,
                    memory_limit_mb=mem_lim_mb,
                    judge_type=jtype,
                    checker_file=chk_file,
                    interactor_file=int_file,
                )
            except Exception as exc:
                batch_res = {"ok": False, "compile_error": str(exc), "results": []}
            if batch_res.get("ok"):
                if batch_res.get("compile_error"):
                    return {
                        "ok": True,
                        "verdict": "CE",
                        "judge_type": jtype,
                        "compiler": compiler_label,
                        "compile_error": str(batch_res["compile_error"]),
                        "passed": 0,
                        "total": len(test_cases),
                        "max_time_ms": 0,
                        "max_memory_kb": 0,
                        "cases": [],
                    }
                cases_out_w: list[dict[str, Any]] = []
                passed_w = 0
                max_time_ms_w = 0
                max_mem_kb_w = 0
                overall_w = "AC"
                for idx, (tc, r) in enumerate(zip(test_cases, batch_res.get("results") or []), 1):
                    tc_name = str(tc.get("name") or f"Case {idx}")
                    tc_kind = str(tc.get("kind") or "hidden")
                    tc_cat = str(tc.get("category") or tc_kind)
                    tc_exp = str(tc.get("output") or "")
                    elapsed_ms = int(r.get("time_ms") or 0)
                    mem_kb = int(r.get("memory_kb") or 0)
                    max_time_ms_w = max(max_time_ms_w, elapsed_ms)
                    max_mem_kb_w = max(max_mem_kb_w, mem_kb)
                    st_raw = str(r.get("status") or "RE")
                    detail_msg = str(r.get("stderr") or "").strip()
                    if st_raw in ("TLE", "MLE"):
                        if overall_w == "AC":
                            overall_w = st_raw
                        item_lim: dict[str, Any] = {"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": st_raw, "time_ms": elapsed_ms, "memory_kb": mem_kb}
                        if detail_msg:
                            item_lim["detail"] = detail_msg
                        cases_out_w.append(item_lim)
                    elif st_raw == "AC":
                        passed_w += 1
                        cases_out_w.append({"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": "AC", "time_ms": elapsed_ms, "memory_kb": mem_kb})
                    elif st_raw == "WA":
                        if overall_w == "AC":
                            overall_w = "WA"
                        item_res_w: dict[str, Any] = {"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": "WA", "time_ms": elapsed_ms, "memory_kb": mem_kb}
                        if detail_msg:
                            item_res_w["detail"] = detail_msg
                        if tc_kind == "sample" and jtype != "interactive":
                            item_res_w["expected"] = tc_exp.strip()[:400]
                            item_res_w["actual"] = str(r.get("stdout") or "").strip()[:400]
                        cases_out_w.append(item_res_w)
                    elif st_raw != "OK":
                        if overall_w == "AC":
                            overall_w = "RE"
                        cases_out_w.append({
                            "name": tc_name,
                            "kind": tc_kind,
                            "category": tc_cat,
                            "status": "RE",
                            "time_ms": elapsed_ms,
                            "memory_kb": mem_kb,
                            "detail": detail_msg or f"exit code {r.get('returncode')}",
                        })
                    else:
                        actual_out = str(r.get("stdout") or "")
                        if _tokens_match_with_tolerance(actual_out, tc_exp, float_tolerance):
                            passed_w += 1
                            cases_out_w.append({"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": "AC", "time_ms": elapsed_ms, "memory_kb": mem_kb})
                        else:
                            if overall_w == "AC":
                                overall_w = "WA"
                            item_res_w = {"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": "WA", "time_ms": elapsed_ms, "memory_kb": mem_kb}
                            if tc_kind == "sample":
                                item_res_w["expected"] = tc_exp.strip()[:400]
                                item_res_w["actual"] = actual_out.strip()[:400]
                            cases_out_w.append(item_res_w)
                return {
                    "ok": True,
                    "verdict": overall_w,
                    "judge_type": jtype,
                    "compiler": compiler_label,
                    "compile_error": "",
                    "passed": passed_w,
                    "total": len(test_cases),
                    "max_time_ms": max_time_ms_w,
                    "max_memory_kb": max_mem_kb_w,
                    "cases": cases_out_w,
                }
            return {
                "ok": True,
                "verdict": "CE",
                "judge_type": jtype,
                "compiler": compiler_label,
                "compile_error": str(batch_res.get("compile_error") or "WSL実行に失敗しました。"),
                "passed": 0,
                "total": len(test_cases),
                "max_time_ms": 0,
                "max_memory_kb": 0,
                "cases": [],
            }

        # Native g++ path
        exe_ext = ".exe" if os.name == "nt" else ""
        bin_file = tmp_path / f"main_bin{exe_ext}"
        compile_cmd = [native_gpp, "-std=gnu++20", "-O2", "-pipe", *acl_flags, str(src_file), "-o", str(bin_file)]
        run_cmd = [str(bin_file)]
        compiler_label = f"g++ (-std=gnu++20 -O2{acl_suffix}){mode_suffix}"

        try:
            comp = subprocess.run(
                compile_cmd,
                capture_output=True,
                text=True,
                timeout=30,
                creationflags=creationflags,
            )
        except subprocess.TimeoutExpired:
            return {"ok": True, "verdict": "CE", "judge_type": jtype, "compiler": compiler_label, "compile_error": "コンパイルがタイムアウトしました。", "passed": 0, "total": len(test_cases), "max_time_ms": 0, "max_memory_kb": 0, "cases": []}
        except Exception as exc:
            return {"ok": True, "verdict": "CE", "judge_type": jtype, "compiler": compiler_label, "compile_error": str(exc), "passed": 0, "total": len(test_cases), "max_time_ms": 0, "max_memory_kb": 0, "cases": []}

        if comp.returncode != 0:
            err_msg = (comp.stderr or comp.stdout or "Compilation Error").strip()[:3000]
            return {
                "ok": True,
                "verdict": "CE",
                "judge_type": jtype,
                "compiler": compiler_label,
                "compile_error": err_msg,
                "passed": 0,
                "total": len(test_cases),
                "max_time_ms": 0,
                "max_memory_kb": 0,
                "cases": [],
            }

        chk_bin = None
        int_bin = None
        if jtype == "special" and chk_file is not None:
            chk_bin = tmp_path / f"checker_bin{exe_ext}"
            c_chk = subprocess.run(
                [native_gpp, "-std=gnu++20", "-O2", "-pipe", *acl_flags, str(chk_file), "-o", str(chk_bin)],
                capture_output=True, text=True, timeout=30, creationflags=creationflags,
            )
            if c_chk.returncode != 0:
                return {"ok": True, "verdict": "CE", "judge_type": jtype, "compiler": compiler_label, "compile_error": "チェッカーのコンパイルに失敗: " + (c_chk.stderr or c_chk.stdout or "").strip()[:1500], "passed": 0, "total": len(test_cases), "max_time_ms": 0, "max_memory_kb": 0, "cases": []}
        elif jtype == "interactive" and int_file is not None:
            int_bin = tmp_path / f"interactor_bin{exe_ext}"
            c_int = subprocess.run(
                [native_gpp, "-std=gnu++20", "-O2", "-pipe", *acl_flags, str(int_file), "-o", str(int_bin)],
                capture_output=True, text=True, timeout=30, creationflags=creationflags,
            )
            if c_int.returncode != 0:
                return {"ok": True, "verdict": "CE", "judge_type": jtype, "compiler": compiler_label, "compile_error": "インタラクタのコンパイルに失敗: " + (c_int.stderr or c_int.stdout or "").strip()[:1500], "passed": 0, "total": len(test_cases), "max_time_ms": 0, "max_memory_kb": 0, "cases": []}

        cases_out: list[dict[str, Any]] = []
        passed = 0
        max_time_ms = 0
        max_mem_kb = 0
        overall = "AC"

        for idx, tc in enumerate(test_cases, 1):
            tc_name = str(tc.get("name") or f"Case {idx}")
            tc_kind = str(tc.get("kind") or "hidden")
            tc_cat = str(tc.get("category") or tc_kind)
            tc_in = str(tc.get("input") or "")
            tc_exp = str(tc.get("output") or "")
            in_file = tmp_path / f"in_{idx}.txt"
            in_file.write_text(tc_in, encoding="utf-8")

            if jtype == "interactive" and int_bin is not None:
                ires = _run_interactive_pair(
                    user_cmd=run_cmd,
                    interactor_cmd=[str(int_bin), str(in_file)],
                    timeout_sec=timeout_sec,
                    memory_limit_mb=mem_lim_mb,
                    creationflags=creationflags,
                )
                elapsed_ms = int(ires.get("time_ms") or 0)
                mem_kb = int(ires.get("memory_kb") or 0)
                max_time_ms = max(max_time_ms, elapsed_ms)
                max_mem_kb = max(max_mem_kb, mem_kb)
                st = str(ires.get("status") or "RE")
                if st == "AC":
                    passed += 1
                    cases_out.append({"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": "AC", "time_ms": elapsed_ms, "memory_kb": mem_kb})
                else:
                    if overall == "AC":
                        overall = st
                    item_res: dict[str, Any] = {"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": st, "time_ms": elapsed_ms, "memory_kb": mem_kb}
                    if ires.get("detail"):
                        item_res["detail"] = str(ires["detail"])
                    cases_out.append(item_res)
                continue

            mres = _run_native_cmd_monitored(
                cmd=run_cmd,
                input_text=tc_in,
                timeout_sec=timeout_sec,
                memory_limit_mb=mem_lim_mb,
                creationflags=creationflags,
            )
            elapsed_ms = int(mres.get("time_ms") or 0)
            mem_kb = int(mres.get("memory_kb") or 0)
            max_time_ms = max(max_time_ms, elapsed_ms)
            max_mem_kb = max(max_mem_kb, mem_kb)
            st_raw = str(mres.get("status") or "RE")
            if st_raw in ("TLE", "MLE"):
                if overall == "AC":
                    overall = st_raw
                item_lim = {"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": st_raw, "time_ms": elapsed_ms, "memory_kb": mem_kb}
                if mres.get("stderr"):
                    item_lim["detail"] = str(mres["stderr"])
                cases_out.append(item_lim)
            elif st_raw != "OK":
                if overall == "AC":
                    overall = "RE"
                cases_out.append({
                    "name": tc_name,
                    "kind": tc_kind,
                    "category": tc_cat,
                    "status": "RE",
                    "time_ms": elapsed_ms,
                    "memory_kb": mem_kb,
                    "detail": str(mres.get("stderr") or f"exit code {mres.get('returncode')}"),
                })
            else:
                actual_out = str(mres.get("stdout") or "")
                if jtype == "special" and chk_bin is not None:
                    out_file = tmp_path / f"out_{idx}.txt"
                    exp_file = tmp_path / f"exp_{idx}.txt"
                    out_file.write_text(actual_out, encoding="utf-8")
                    exp_file.write_text(tc_exp, encoding="utf-8")
                    try:
                        chk_proc = subprocess.run(
                            [str(chk_bin), str(in_file), str(out_file), str(exp_file)],
                            capture_output=True,
                            text=True,
                            timeout=10,
                            creationflags=creationflags,
                        )
                        if chk_proc.returncode == 0:
                            passed += 1
                            cases_out.append({"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": "AC", "time_ms": elapsed_ms, "memory_kb": mem_kb})
                        else:
                            if overall == "AC":
                                overall = "WA"
                            item_res = {"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": "WA", "time_ms": elapsed_ms, "memory_kb": mem_kb}
                            cerr = (chk_proc.stderr or chk_proc.stdout or "").strip()[:300]
                            if cerr:
                                item_res["detail"] = cerr
                            if tc_kind == "sample":
                                item_res["expected"] = tc_exp.strip()[:400]
                                item_res["actual"] = actual_out.strip()[:400]
                            cases_out.append(item_res)
                    except subprocess.TimeoutExpired:
                        if overall == "AC":
                            overall = "WA"
                        cases_out.append({"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": "WA", "time_ms": elapsed_ms, "memory_kb": mem_kb, "detail": "チェッカーがタイムアウトしました。"})
                elif _tokens_match_with_tolerance(actual_out, tc_exp, float_tolerance):
                    passed += 1
                    cases_out.append({"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": "AC", "time_ms": elapsed_ms, "memory_kb": mem_kb})
                else:
                    if overall == "AC":
                        overall = "WA"
                    item_res = {"name": tc_name, "kind": tc_kind, "category": tc_cat, "status": "WA", "time_ms": elapsed_ms, "memory_kb": mem_kb}
                    if tc_kind == "sample":
                        item_res["expected"] = tc_exp.strip()[:400]
                        item_res["actual"] = actual_out.strip()[:400]
                    cases_out.append(item_res)

        return {
            "ok": True,
            "verdict": overall,
            "judge_type": jtype,
            "compiler": compiler_label,
            "compile_error": "",
            "passed": passed,
            "total": len(test_cases),
            "max_time_ms": max_time_ms,
            "max_memory_kb": max_mem_kb,
            "cases": cases_out,
        }

def compute_reference_outputs(
    ref_cpp: str,
    test_cases: list[dict[str, Any]],
    time_limit_ms: int = 3000,
) -> dict[str, Any]:
    """Compile reference_cpp once (with ACL) and compute exact ground-truth outputs for all test cases."""
    import shutil
    import tempfile
    import time as _time

    code_text = str(ref_cpp or "").strip()
    if not code_text or not test_cases:
        return {"ok": False, "compile_error": "empty", "results": []}

    native_gpp = shutil.which("g++")
    use_wsl = False
    if not native_gpp and os.name == "nt" and shutil.which("wsl"):
        use_wsl = True
    if not native_gpp and not use_wsl:
        return {"ok": False, "compile_error": "g++ not found", "results": []}

    acl_dirs = _find_acl_include_dirs(use_wsl=use_wsl)
    acl_flags: list[str] = []
    for d in acl_dirs:
        acl_flags.extend(["-I", d])

    timeout_sec = max(1.0, min(10.0, float(time_limit_ms or 3000) / 1000.0))
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

    with tempfile.TemporaryDirectory(prefix="ac_ref_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        src_file = tmp_path / "ref.cpp"
        src_file.write_text(code_text, encoding="utf-8")

        if use_wsl:
            try:
                batch_res = _run_wsl_cpp_batch(
                    src_file=src_file,
                    tmp_path=tmp_path,
                    acl_flags=acl_flags,
                    cases_payload=[{"input": str(tc.get("input") or "")} for tc in test_cases],
                    timeout_sec=timeout_sec,
                    creationflags=creationflags,
                )
                if batch_res.get("ok"):
                    if batch_res.get("compile_error"):
                        return {"ok": False, "compile_error": str(batch_res["compile_error"])[:1000], "results": []}
                    results_w: list[dict[str, Any]] = []
                    for r in (batch_res.get("results") or []):
                        out_s = str(r.get("stdout") or "")
                        if r.get("status") == "OK" and out_s.strip() != "":
                            if not out_s.endswith("\n"):
                                out_s += "\n"
                            results_w.append({"ok": True, "output": out_s, "time_ms": int(r.get("time_ms") or 0)})
                        else:
                            results_w.append({"ok": False, "status": str(r.get("status") or "RE"), "time_ms": int(r.get("time_ms") or 0)})
                    return {"ok": True, "compile_error": "", "results": results_w}
            except Exception:
                pass
            wsl_src = _windows_to_wsl_path(src_file)
            wsl_bin = _windows_to_wsl_path(tmp_path / "ref_bin")
            compile_cmd = ["wsl", "g++", "-std=gnu++20", "-O2", "-pipe", *acl_flags, wsl_src, "-o", wsl_bin]
            run_cmd = ["wsl", wsl_bin]
        else:
            bin_file = tmp_path / ("ref.exe" if os.name == "nt" else "ref")
            compile_cmd = [native_gpp, "-std=gnu++20", "-O2", "-pipe", *acl_flags, str(src_file), "-o", str(bin_file)]
            run_cmd = [str(bin_file)]

        try:
            comp = subprocess.run(compile_cmd, capture_output=True, text=True, timeout=30, creationflags=creationflags)
        except Exception as exc:
            return {"ok": False, "compile_error": str(exc), "results": []}

        if comp.returncode != 0:
            return {"ok": False, "compile_error": (comp.stderr or comp.stdout or "CE").strip()[:1000], "results": []}

        results: list[dict[str, Any]] = []
        for tc in test_cases:
            tc_in = str(tc.get("input") or "")
            t0 = _time.perf_counter()
            try:
                proc = subprocess.run(
                    run_cmd,
                    input=tc_in,
                    capture_output=True,
                    text=True,
                    timeout=timeout_sec,
                    creationflags=creationflags,
                )
                elapsed_ms = int(round((_time.perf_counter() - t0) * 1000))
                if proc.returncode == 0 and (proc.stdout or "").strip() != "":
                    out_str = proc.stdout
                    if not out_str.endswith("\n"):
                        out_str += "\n"
                    results.append({"ok": True, "output": out_str, "time_ms": elapsed_ms})
                else:
                    results.append({"ok": False, "status": "RE", "time_ms": elapsed_ms})
            except subprocess.TimeoutExpired:
                results.append({"ok": False, "status": "TLE", "time_ms": int(round(timeout_sec * 1000))})
        return {"ok": True, "compile_error": "", "results": results}


def run_custom_test_generator(
    generator_py: str,
    max_cases: int = 36,
    timeout_sec: float = 15.0,
    max_input_bytes: int = 2_500_000,
    max_total_bytes: int = 20_000_000,
) -> tuple[list[dict[str, Any]], str]:
    """Execute LLM-generated generator_py in an isolated subprocess to produce diverse medium/large test cases."""
    import tempfile

    src = str(generator_py or "").strip()
    if not src:
        return [], ""

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    runner_code = """import contextlib, importlib.util, io, json, sys
from pathlib import Path

buf = io.StringIO()
spec = importlib.util.spec_from_file_location("gen_mod", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
with contextlib.redirect_stdout(buf):
    spec.loader.exec_module(mod)
fn = getattr(mod, "generate_cases", None)
if callable(fn):
    raw = fn()
else:
    printed = buf.getvalue().strip()
    if not printed:
        raise RuntimeError("generate_cases() not found")
    raw = json.loads(printed)
out = []
for idx, item in enumerate(raw or [], 1):
    if isinstance(item, dict):
        name = str(item.get("name") or f"Gen {idx}")
        cat = str(item.get("category") or "generated")
        inp = item.get("input")
    elif isinstance(item, (list, tuple)) and len(item) >= 2:
        name = str(item[0] or f"Gen {idx}")
        cat = "generated"
        inp = item[1]
    elif isinstance(item, str):
        name = f"Gen {idx}"
        cat = "generated"
        inp = item
    else:
        continue
    if inp is None:
        continue
    inp_s = str(inp)
    if not inp_s.strip():
        continue
    if not inp_s.endswith("\\n"):
        inp_s += "\\n"
    out.append({"name": name, "category": cat, "input": inp_s})
Path(sys.argv[2]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
"""
    with tempfile.TemporaryDirectory(prefix="ac_gen_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        gen_file = tmp_path / "gen.py"
        runner_file = tmp_path / "runner.py"
        out_file = tmp_path / "cases.json"
        gen_file.write_text(src, encoding="utf-8")
        runner_file.write_text(runner_code, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, str(runner_file), str(gen_file), str(out_file)],
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                creationflags=creationflags,
            )
        except subprocess.TimeoutExpired:
            return [], "generator_py timed out"
        except Exception as exc:
            return [], str(exc)

        if proc.returncode != 0 or not out_file.exists():
            return [], (proc.stderr or proc.stdout or "generator_py failed").strip()[:300]

        try:
            raw_list = json.loads(out_file.read_text(encoding="utf-8"))
        except Exception as exc:
            return [], f"invalid generator output: {exc}"

        accepted: list[dict[str, Any]] = []
        total_bytes = 0
        for item in raw_list:
            if len(accepted) >= max_cases:
                break
            if not isinstance(item, dict):
                continue
            inp_s = str(item.get("input") or "")
            b_len = len(inp_s.encode("utf-8"))
            if b_len == 0 or b_len > max_input_bytes:
                continue
            if total_bytes + b_len > max_total_bytes:
                continue
            total_bytes += b_len
            cat = str(item.get("category") or "generated").strip().lower()
            if cat not in ("small", "corner", "medium", "large", "stress", "random", "generated"):
                cat = "generated"
            accepted.append({
                "name": str(item.get("name") or f"Gen {len(accepted) + 1}"),
                "kind": "hidden",
                "category": cat,
                "input": inp_s,
                "output": "",
            })
        return accepted, ""


def build_dashboard_bundle(
    user: str,
    data_dir: Path,
    cache_dir: Path,
    summary: dict[str, Any],
    catalog: dict[str, dict[str, Any]],
    stats: dict[str, Any],
    submissions: list[dict[str, Any]] | None = None,
    contests: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    state = load_or_init_dashboard_state(data_dir, user, catalog, stats)
    sync_profile_rating_from_history(state, user, cache_dir, data_dir)
    ac_set = set(stats["ac_problems"].keys())
    attempted_set = stats["attempted_only"]

    if submissions is None:
        submissions, _ = sync_submissions(user, cache_dir, offline=True)
    if contests is None:
        contests = fetch_or_load_contests(cache_dir, offline=True)

    unsolved_problems: list[dict[str, Any]] = []
    for pid, p in catalog.items():
        if pid in ac_set:
            continue
        is_att = pid in attempted_set
        unsolved_problems.append(
            {
                "id": pid,
                "c": p["contest_id"],
                "i": p["problem_index"],
                "s": p["series"],
                "n": p["contest_num"],
                "b": p["band"],
                "t": p["title"],
                "d": p["difficulty"],
                "col": p["color"],
                "md": p.get("modern_diff"),
                "mdk": p.get("modern_diff_kind") or "none",
                "mcol": p.get("modern_color") or p["color"],
                "st": "Attempted" if is_att else "Unsolved",
                "u": p["url"],
                **({"si": {
                    "wa": p["standings_irt_info"].get("wa_rate"),
                    "gu": p["standings_irt_info"].get("giveup_rate"),
                    "dt": p["standings_irt_info"].get("median_delta_sec"),
                    "tr": p["standings_irt_info"].get("trap_score"),
                    "disc": p["standings_irt_info"].get("discrimination"),
                }} if isinstance(p.get("standings_irt_info"), dict) else {}),
            }
        )

    unsolved_problems.sort(
        key=lambda x: (-x["n"], x["c"], index_rank(x["i"]) or 99, -(x["d"] if x["d"] is not None else -1))
    )

    problem_index: dict[str, dict[str, Any]] = {}
    for pid, p in catalog.items():
        problem_index[pid] = {
            "c": p["contest_id"],
            "i": p["problem_index"],
            "s": p["series"],
            "n": p["contest_num"],
            "b": p["band"],
            "t": p["title"],
            "d": p["difficulty"],
            "col": p["color"],
            "md": p.get("modern_diff"),
            "mdk": p.get("modern_diff_kind") or "none",
            "mcol": p.get("modern_color") or p["color"],
            "u": p["url"],
            "ac": pid in ac_set,
            **({"aid": 1} if (p.get("ai_diff_info") and "AI暴落" in str(p["ai_diff_info"].get("r") or "")) else {}),
            **({"si": {
                "wa": p["standings_irt_info"].get("wa_rate"),
                "gu": p["standings_irt_info"].get("giveup_rate"),
                "dt": p["standings_irt_info"].get("median_delta_sec"),
                "tr": p["standings_irt_info"].get("trap_score"),
                "disc": p["standings_irt_info"].get("discrimination"),
            }} if isinstance(p.get("standings_irt_info"), dict) else {}),
        }

    vcon_history = load_vcon_history(data_dir)
    vcon_analytics = compute_vcon_analytics(vcon_history)
    review_queue = load_review_queue(data_dir)
    pending_requests = load_pending_requests(data_dir)
    try:
        contest_retrospectives = build_live_contest_retrospectives(user, cache_dir, data_dir, limit=30)
    except Exception:
        contest_retrospectives = []
    problem_tags = load_merged_problem_tags(data_dir)
    pattern_book = load_pattern_book(data_dir)
    daily_store = load_daily_plan_store(data_dir)
    today_iso = datetime.now(JST).date().isoformat()
    existing_today = daily_store.get("plans", {}).get(today_iso)
    cur_mode = (existing_today or {}).get("mode") or "standard"
    cur_focus = normalize_focus_mode((existing_today or {}).get("focus") or daily_store.get("selected_focus"))
    daily_plan = generate_daily_plan(
        data_dir=data_dir,
        catalog=catalog,
        submissions=submissions,
        stats=stats,
        state=state,
        review_queue=review_queue,
        mode=cur_mode,
        focus=cur_focus,
        date_str=today_iso,
        force_regenerate=False,
    )
    bug_dna = compute_bug_dna(review_queue, state.get("weakness_logs", []), submissions)
    contest_time_loss = compute_contest_time_loss(submissions, contests, catalog, limit=10)
    warmup_pool = build_warmup_pool(catalog, stats, limit=40)
    recent_ac_problems = build_recent_ac_problems(submissions, catalog, limit=30)

    curriculum = build_curriculum_state(stats, state)
    custom_problems = serialize_custom_problems_public(data_dir, load_custom_problems(data_dir))
    bundle = {
        "generated_at_jst": datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST"),
        "summary": summary,
        "state": state,
        "curriculum": curriculum,
        "custom_problems": custom_problems,
        "custom_stock_summary": summarize_custom_stock(load_custom_stock(data_dir)),
        "unsolved_problems": unsolved_problems,
        "problem_index": problem_index,
        "problem_tags": problem_tags,
        "focus_modes": list(FOCUS_MODES.values()),
        "pattern_book": pattern_book,
        "daily_plan": daily_plan,
        "bug_dna": bug_dna,
        "contest_time_loss": contest_time_loss,
        "warmup_pool": warmup_pool,
        "vcon_presets": list(VCON_PRESETS.values()),
        "vcon_history": vcon_history,
        "vcon_analytics": vcon_analytics,
        "adaptive_adhoc_offsets": compute_bayesian_practice_profile(catalog, stats, data_dir=data_dir, tag_map=problem_tags),
        "review_queue": review_queue,
        "recent_ac_problems": recent_ac_problems,
        "pending_requests": pending_requests,
        "contest_retrospectives": contest_retrospectives,
        "diff_feedbacks": load_diff_feedback(data_dir),
        "diff_forecast_summary": summarize_diff_forecast_log(load_diff_forecast_log(data_dir).get("entries") or {}),
    }
    save_json(cache_dir / "dashboard_data.json", bundle)
    build_standalone_dashboard_html(bundle, output_path=STANDALONE_DASHBOARD_PATH)
    build_github_pages_files(bundle)
    build_extension_files(bundle)
    return bundle


def build_github_pages_files(
    bundle: dict[str, Any],
    template_path: Path = WEB_INDEX_PATH,
    docs_index_path: Path = DOCS_INDEX_PATH,
    docs_data_path: Path = DOCS_DATA_PATH,
) -> Path | None:
    """Publish clean docs/index.html + separate docs/data.json to avoid 1.4MB HTML bloat in git."""
    if not template_path.exists():
        return None
    docs_index_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_html = docs_index_path.with_suffix(".html.tmp")
    tmp_html.write_bytes(template_path.read_bytes())
    tmp_html.replace(docs_index_path)

    compact_json = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"))
    tmp_data = docs_data_path.with_suffix(".json.tmp")
    tmp_data.write_text(compact_json, encoding="utf-8")
    tmp_data.replace(docs_data_path)

    nojekyll = docs_index_path.parent / ".nojekyll"
    if not nojekyll.exists():
        nojekyll.write_text("", encoding="utf-8")
    return docs_index_path


def build_extension_files(
    bundle: dict[str, Any],
    template_path: Path = WEB_INDEX_PATH,
    ext_dir: Path = EXTENSION_DIR,
) -> Path | None:
    """Generate Manifest V3 Chrome Extension files (Shadow DOM Content Script + Auto-Flush Background)."""
    if not template_path.exists():
        return None
    ext_dir.mkdir(parents=True, exist_ok=True)
    html_src = template_path.read_text(encoding="utf-8")
    m = re.search(r"<script>(.*)</script>", html_src, re.DOTALL)
    if not m:
        return None

    app_js = m.group(1).lstrip("\r\n")
    ext_html = html_src[: m.start()] + '<script src="app.js"></script>' + html_src[m.end() :]
    ext_html = re.sub(
        r'<a href="dojo\.html" class="btn btn-sm" id="btn-go-dojo" onclick="[^"]*"',
        '<a href="http://127.0.0.1:8000/dojo.html" class="btn btn-sm" id="btn-go-dojo"',
        ext_html,
    )
    # MV3 CSP compliance: swap external KaTeX CDN + inline onload= for bundled local assets
    ext_html = re.sub(
        r'<link\s+rel="stylesheet"\s+href="https://cdn\.jsdelivr\.net/npm/katex@[^"]+/dist/katex\.min\.css"[^>]*>',
        '<link rel="stylesheet" href="vendor/katex/katex.min.css">',
        ext_html,
    )
    ext_html = re.sub(
        r'<script\s+defer\s+src="https://cdn\.jsdelivr\.net/npm/katex@[^"]+/dist/katex\.min\.js"[^>]*></script>',
        '<script defer src="vendor/katex/katex.min.js"></script>',
        ext_html,
    )

    (ext_dir / "dashboard.html").write_text(ext_html, encoding="utf-8")
    (ext_dir / "app.js").write_text(app_js, encoding="utf-8")
    (ext_dir / "data.json").write_text(
        json.dumps(bundle, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    manifest = {
        "manifest_version": 3,
        "name": "AtCoder Coach Dashboard",
        "version": "2.38.40",
        "description": "AtCoder専属コーチ（ワンクリック「解いた！」蓄え・まとめ反映・Shadow DOMバー・即時AIフィードバック）",
        "icons": {
            "16": "icons/icon16.png",
            "48": "icons/icon48.png",
            "128": "icons/icon128.png",
        },
        "action": {
            "default_title": "AtCoder Coach を開く",
            "default_icon": {
                "16": "icons/icon16.png",
                "48": "icons/icon48.png",
                "128": "icons/icon128.png",
            },
        },
        "background": {
            "service_worker": "background.js",
        },
        "content_scripts": [
            {
                "matches": [
                    "https://atcoder.jp/contests/*/tasks/*",
                    "https://atcoder.jp/contests/*/submissions*",
                ],
                "js": ["content.js"],
                "run_at": "document_idle",
            }
        ],
        "permissions": ["storage", "tabs", "alarms", "contextMenus"],
        "host_permissions": [
            "http://127.0.0.1/*",
            "http://localhost/*",
        ],
    }
    (ext_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    bg_js = r"""async function openOrFocusDashboard() {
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
"""
    (ext_dir / "background.js").write_text(bg_js, encoding="utf-8")

    # Remove legacy content.css if present (now encapsulated inside Shadow DOM)
    old_css = ext_dir / "content.css"
    if old_css.exists():
        old_css.unlink()

    content_js = r"""(function () {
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
"""
    (ext_dir / "content.js").write_text(content_js, encoding="utf-8")
    return ext_dir

def build_standalone_dashboard_html(
    bundle: dict[str, Any],
    template_path: Path = WEB_INDEX_PATH,
    output_path: Path = STANDALONE_DASHBOARD_PATH,
) -> Path | None:
    if not template_path.exists():
        return None
    html = template_path.read_text(encoding="utf-8")
    if EMBEDDED_DATA_MARKER not in html:
        return None
    safe_json = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    rendered = html.replace(EMBEDDED_DATA_MARKER, safe_json, 1)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_path.with_suffix(".html.tmp")
    tmp.write_text(rendered, encoding="utf-8")
    tmp.replace(output_path)
    if output_path == DOCS_INDEX_PATH:
        nojekyll = output_path.parent / ".nojekyll"
        if not nojekyll.exists():
            nojekyll.write_text("", encoding="utf-8")
    return output_path


def _windows_to_wsl_path(path: Path) -> str:
    resolved = str(path.resolve())
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", resolved)
    if m:
        drive = m.group(1).lower()
        rest = m.group(2).replace("\\", "/")
        return f"/mnt/{drive}/{rest}"
    return resolved.replace("\\", "/")


def git_publish_dashboard(
    repo_root: Path = REPO_ROOT,
    commit_message: str = "chore: update dashboard",
) -> dict[str, Any]:
    """Stage docs/index.html and lightweight data files, commit if changed, and git push."""
    use_wsl = shutil.which("git") is None and shutil.which("wsl") is not None
    wsl_root = _windows_to_wsl_path(repo_root) if use_wsl else ""

    _cf_git = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

    def run_git(git_args: list[str]) -> subprocess.CompletedProcess[str]:
        if use_wsl:
            return subprocess.run(
                ["wsl", "git", "-C", wsl_root, *git_args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                creationflags=_cf_git,
            )
        return subprocess.run(
            ["git", *git_args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            creationflags=_cf_git,
        )

    check = run_git(["rev-parse", "--is-inside-work-tree"])
    if check.returncode != 0:
        return {
            "ok": False,
            "committed": False,
            "pushed": False,
            "message": "Gitリポジトリが初期化されていません（先に `git init` とリモート設定を行ってください）。",
            "stderr": check.stderr.strip(),
        }

    candidates = [
        "docs/index.html",
        "docs/data.json",
        "docs/.nojekyll",
        "data/dashboard_state.json",
        "data/vcon_history.json",
        "data/review_queue.json",
        "data/problem_tags.json",
        "data/daily_plan.json",
        "data/pattern_book.json",
        "data/curriculum.md",
        "data/weakness_log.md",
        "data/latest_sync.md",
    ]
    existing = [rel for rel in candidates if (repo_root / rel).exists()]
    if not existing:
        return {
            "ok": False,
            "committed": False,
            "pushed": False,
            "message": "公開対象ファイル（docs/index.html 等）が見つかりません。",
        }

    # H-1 / H-3: Safely sync with remote if GitHub Actions pushed while local was idle
    remote_check = run_git(["remote"])
    has_remote = remote_check.returncode == 0 and bool(remote_check.stdout.strip())
    if has_remote:
        run_git(["fetch", "origin"])
        ahead_res = run_git(["rev-list", "--count", "HEAD..@{u}"])
        if ahead_res.returncode == 0 and int(ahead_res.stdout.strip() or "0") > 0:
            # Snapshot freshly generated artifacts so local build always wins on generated-file conflicts
            regen_files = ("docs/index.html", "docs/data.json", "data/latest_sync.md")
            regen_snap = {
                rel: (repo_root / rel).read_bytes()
                for rel in regen_files
                if (repo_root / rel).exists()
            }
            # Stash ALL tracked dirty files (never -u, so untracked/secret files like ai_config.json stay untouched)
            stash_res = run_git(["stash", "push", "-m", "atcoder-coach-auto-publish"])
            if stash_res.returncode != 0:
                err_detail = (stash_res.stderr or stash_res.stdout or "").strip()
                return {
                    "ok": False,
                    "committed": False,
                    "pushed": False,
                    "stderr": err_detail,
                    "message": f"一時退避（git stash）に失敗しました: {err_detail[:180]}",
                }
            did_stash = "No local changes to save" not in (stash_res.stdout or "")
            rb = run_git(["pull", "--rebase"])
            if rb.returncode != 0:
                err_detail = (rb.stderr or rb.stdout or "").strip()
                run_git(["rebase", "--abort"])
                if did_stash:
                    run_git(["stash", "pop"])
                return {
                    "ok": False,
                    "committed": False,
                    "pushed": False,
                    "stderr": err_detail,
                    "message": f"リモート変更との同期（git pull --rebase）に失敗しました: {err_detail[:180]}",
                }
            if did_stash:
                pop = run_git(["stash", "pop"])
                if pop.returncode != 0:
                    for gen, raw_bytes in regen_snap.items():
                        (repo_root / gen).write_bytes(raw_bytes)
                        run_git(["add", "--", gen])
                    unmerged_res = run_git(["diff", "--name-only", "--diff-filter=U"])
                    unresolved = [f.strip() for f in (unmerged_res.stdout or "").splitlines() if f.strip()]
                    if unresolved:
                        return {
                            "ok": False,
                            "committed": False,
                            "pushed": False,
                            "conflicts": unresolved,
                            "message": f"未解決の競合があるため安全に中断しました（stashは保持済み）: {', '.join(unresolved)}",
                        }
                    run_git(["stash", "drop"])

    add_res = run_git(["add", "--", *existing])
    if add_res.returncode != 0:
        return {
            "ok": False,
            "committed": False,
            "pushed": False,
            "message": f"git add に失敗しました: {add_res.stderr.strip()}",
        }

    diff_res = run_git(["diff", "--cached", "--quiet"])
    if diff_res.returncode == 0:
        return {
            "ok": True,
            "committed": False,
            "pushed": False,
            "message": "変更がないためコミット・プッシュをスキップしました。",
        }

    commit_res = run_git(["commit", "-m", commit_message])
    if commit_res.returncode != 0:
        return {
            "ok": False,
            "committed": False,
            "pushed": False,
            "message": f"git commit に失敗しました: {(commit_res.stderr or commit_res.stdout).strip()}",
        }

    remote_res = run_git(["remote"])
    if remote_res.returncode != 0 or not remote_res.stdout.strip():
        return {
            "ok": False,
            "committed": True,
            "pushed": False,
            "message": "ローカルコミットは完了しましたが、Gitリモートが未設定のため push をスキップしました。",
        }

    push_res = run_git(["push"])
    if push_res.returncode != 0:
        return {
            "ok": False,
            "committed": True,
            "pushed": False,
            "message": f"git push に失敗しました: {(push_res.stderr or push_res.stdout).strip()}",
        }

    return {
        "ok": True,
        "committed": True,
        "pushed": True,
        "message": "docs/index.html と最新データを GitHub へコミット＆プッシュしました。",
        "stdout": push_res.stdout.strip(),
    }


def append_weakness_to_markdown(data_dir: Path, entry: dict[str, Any]) -> None:
    md_path = data_dir / "weakness_log.md"
    if not md_path.exists():
        return
    text = md_path.read_text(encoding="utf-8")
    pid = entry.get("problem_id") or "general"
    diff_str = f"Diff {entry['difficulty']} {entry['color']}" if entry.get("difficulty") is not None else "Diff 未設定"
    tags_str = " / ".join(entry.get("tags") or ["未分類"])
    date_str = entry.get("date") or datetime.now(JST).date().isoformat()
    memo = (entry.get("memo") or "").strip().replace("\n", " ")
    prevention = (entry.get("prevention") or "").strip().replace("\n", " ")

    block_lines = [
        f"### {date_str} | `{pid}`（{diff_str} / {tags_str}）",
        f"- **現象・原因**: {memo or '（記録なし）'}",
    ]
    if prevention:
        block_lines.append(f"- **再発防止策**: {prevention}")
    block = "\n".join(block_lines) + "\n\n"

    anchor = "## 3. セッション別ログ（新しいものを上に追記）"
    if anchor in text:
        head, tail = text.split(anchor, 1)
        # Insert after the HTML comment example if present
        comment_end = "-->"
        if comment_end in tail:
            before_c, after_c = tail.split(comment_end, 1)
            new_text = head + anchor + before_c + comment_end + "\n\n" + block + after_c.lstrip("\r\n")
        else:
            new_text = head + anchor + "\n\n" + block + tail.lstrip("\r\n")
    else:
        new_text = text.rstrip() + "\n\n" + block
    md_path.write_text(new_text, encoding="utf-8")


def run_sync_pipeline(
    user: str = DEFAULT_USER,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    data_dir: Path = DEFAULT_DATA_DIR,
    full: bool = False,
    force_meta: bool = False,
    offline: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    problems, models = fetch_or_load_metadata(
        cache_dir, force_refresh=force_meta, offline=offline
    )
    contests = fetch_or_load_contests(
        cache_dir, force_refresh=force_meta, offline=offline
    )
    fetch_or_load_user_history(user, cache_dir, force_refresh=force_meta, offline=offline)
    merged_by_id = fetch_or_load_merged_problems(
        cache_dir, force_refresh=force_meta, offline=offline
    )
    submissions, added = sync_submissions(
        user, cache_dir, full=full, offline=offline
    )
    catalog = build_problem_catalog(problems, models)
    annotate_modern_difficulties(catalog, contests=contests, merged_by_id=merged_by_id, data_dir=data_dir)
    stats = analyze_submissions(submissions)
    auto_complete_weekly_tasks(data_dir, stats)
    review_queue, added_reviews = update_review_queue(
        data_dir, catalog, submissions, stats, contests=contests
    )
    pending_reviews = [r for r in review_queue if r.get("status") == "pending"]
    summary = build_sync_summary(user, catalog, submissions, added)
    summary["review_queue_pending"] = len(pending_reviews)
    summary["review_queue_added"] = added_reviews

    summary_json_path = cache_dir / f"summary_{user}.json"
    save_json(summary_json_path, summary)

    md_text = render_sync_markdown(summary)
    summary_md_path = data_dir / "latest_sync.md"
    summary_md_path.parent.mkdir(parents=True, exist_ok=True)
    summary_md_path.write_text(md_text, encoding="utf-8")

    bundle = build_dashboard_bundle(
        user, data_dir, cache_dir, summary, catalog, stats, submissions=submissions, contests=contests
    )
    _try_rebuild_pocket_data()
    return summary, bundle


def cmd_sync(args: argparse.Namespace) -> int:
    cache_dir = Path(args.cache_dir)
    data_dir = Path(args.data_dir)
    summary, _bundle = run_sync_pipeline(
        user=args.user,
        cache_dir=cache_dir,
        data_dir=data_dir,
        full=args.full,
        force_meta=args.force_meta,
        offline=args.offline,
    )
    summary_json_path = cache_dir / f"summary_{args.user}.json"
    summary_md_path = data_dir / "latest_sync.md"
    md_text = render_sync_markdown(summary)

    if args.format == "json":
        payload: dict[str, Any] = dict(summary)
        if getattr(args, "push", False):
            payload["publish"] = git_publish_dashboard()
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        if getattr(args, "push", False) and not payload["publish"]["ok"]:
            return 1
        return 0

    print(md_text)
    print(f"[saved] JSON: {summary_json_path}", file=sys.stderr)
    print(f"[saved] Markdown: {summary_md_path}", file=sys.stderr)
    print(f"[saved] Dashboard JSON: {cache_dir / 'dashboard_data.json'}", file=sys.stderr)
    if STANDALONE_DASHBOARD_PATH.exists():
        print(f"[saved] Standalone HTML: {STANDALONE_DASHBOARD_PATH}", file=sys.stderr)
    if DOCS_INDEX_PATH.exists():
        print(f"[saved] GitHub Pages HTML: {DOCS_INDEX_PATH}", file=sys.stderr)
    pending_cnt = int(summary.get("review_queue_pending") or 0)
    added_rq = int(summary.get("review_queue_added") or 0)
    print(
        f"[review_queue] pending: {pending_cnt} 件 (今回新規検知: +{added_rq} 件) -> {data_dir / 'review_queue.json'}",
        file=sys.stderr,
    )

    if getattr(args, "push", False):
        pub = git_publish_dashboard()
        tag = "[push]" if pub["ok"] else "[push:error]"
        print(f"{tag} {pub['message']}", file=sys.stderr)
        if not pub["ok"]:
            return 1
    return 0


def load_cached_state(
    user: str, cache_dir: Path
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    problems_path = cache_dir / "problems.json"
    models_path = cache_dir / "problem-models.json"
    sub_path = cache_dir / f"submissions_{user}.json"
    missing = [p for p in (problems_path, models_path, sub_path) if not p.exists()]
    if missing:
        names = ", ".join(str(p) for p in missing)
        raise FileNotFoundError(
            f"Local cache files missing ({names}). Run `sync` first."
        )
    problems = load_json(problems_path)
    models = load_json(models_path)
    submissions = load_json(sub_path)
    catalog = build_problem_catalog(problems, models)
    stats = analyze_submissions(submissions)
    return catalog, stats


def cmd_unsolved(args: argparse.Namespace) -> int:
    catalog, stats = load_cached_state(args.user, Path(args.cache_dir))
    ac_set = set(stats["ac_problems"].keys())
    attempted_set = stats["attempted_only"]

    prefix = args.contest_prefix.lower() if args.contest_prefix else None
    allowed_indices = (
        {x.strip().upper() for x in args.problem_index.split(",") if x.strip()}
        if args.problem_index
        else None
    )

    candidates: list[dict[str, Any]] = []
    for pid, p in catalog.items():
        if pid in ac_set:
            continue
        is_attempted = pid in attempted_set
        if args.attempted_only and not is_attempted:
            continue
        if prefix and not p["contest_id"].lower().startswith(prefix):
            continue
        if allowed_indices and p["problem_index"] not in allowed_indices:
            continue

        diff = p["difficulty"]
        if diff is None:
            if not args.include_unrated:
                continue
        else:
            if diff < args.min_diff or diff > args.max_diff:
                continue

        item = dict(p)
        item["status"] = "Attempted" if is_attempted else "Unsolved"
        item["is_attempted"] = is_attempted
        candidates.append(item)

    def sort_key(x: dict[str, Any]) -> tuple[Any, ...]:
        att_rank = 0 if (args.attempted_first and x["is_attempted"]) else 1
        d = x["difficulty"] if x["difficulty"] is not None else -1
        if args.sort == "diff-asc":
            return (att_rank, d, -x["contest_num"], x["contest_id"], index_rank(x["problem_index"]) or 99)
        if args.sort == "diff-desc":
            return (att_rank, -d, -x["contest_num"], x["contest_id"], index_rank(x["problem_index"]) or 99)
        # default: newest
        return (att_rank, -x["contest_num"], x["contest_id"], index_rank(x["problem_index"]) or 99, -d)

    candidates.sort(key=sort_key)
    selected = candidates[: args.limit]

    if args.format == "json":
        print(json.dumps(selected, ensure_ascii=False, indent=2))
        return 0

    filter_desc = (
        f"Diff `{args.min_diff}–{args.max_diff}`"
        + (f", Prefix `{args.contest_prefix}`" if args.contest_prefix else "")
        + (f", Index `{args.problem_index}`" if args.problem_index else "")
        + (", Attempted優先" if args.attempted_first else "")
        + (", Attemptedのみ" if args.attempted_only else "")
    )
    print(f"## 未AC推奨問題 ({filter_desc}) — 全 {len(candidates)} 件中 上位 {len(selected)} 件\n")
    if not selected:
        print("条件に一致する未AC問題はありませんでした。")
        return 0

    print("| 問題ID | 帯 | タイトル | Diff | 状態 | URL |")
    print("|---|---|---|---:|---|---|")
    for x in selected:
        diff_str = f"{x['difficulty']} ({x['color']})" if x["difficulty"] is not None else "未設定"
        print(
            f"| `{x['id']}` | {x['band']} | {x['title']} | {diff_str} | {x['status']} | {x['url']} |"
        )
    return 0


def estimate_missing_difficulty(
    target: dict[str, Any], catalog: dict[str, dict[str, Any]]
) -> int | None:
    """Estimate target difficulty from median of recent 30 problems in same series+index."""
    peers = [
        p
        for p in catalog.values()
        if p["series"] == target["series"]
        and p["problem_index"] == target["problem_index"]
        and p["difficulty"] is not None
    ]
    peers.sort(key=lambda x: -x["contest_num"])
    diffs = sorted(int(p["difficulty"]) for p in peers[:30])
    if not diffs:
        return None
    mid = len(diffs) // 2
    return diffs[mid]


def find_similar_problems(
    catalog: dict[str, dict[str, Any]],
    stats: dict[str, Any],
    problem_id: str | None = None,
    target_diff: int | None = None,
    band_filter: str | None = None,
    diff_range: int = 150,
    limit: int = 10,
    all_contests: bool = False,
    attempted_first: bool = False,
    problem_tags: dict[str, list[str]] | None = None,
    tag_filter: str | None = None,
    include_ac: bool = False,
) -> dict[str, Any]:
    ac_set = set(stats["ac_problems"].keys())
    attempted_set = stats["attempted_only"]
    tags_map = problem_tags if problem_tags is not None else load_merged_problem_tags(DEFAULT_DATA_DIR)

    target: dict[str, Any] | None = None
    estimated = False
    ref_diff = target_diff
    target_idx_rank: int | None = None
    pid: str | None = None
    target_tags: set[str] = set()

    if problem_id:
        pid = problem_id.strip()
        if pid not in catalog:
            lower_map = {k.lower(): k for k in catalog}
            if pid.lower() in lower_map:
                pid = lower_map[pid.lower()]
            else:
                raise KeyError(f"Problem ID `{problem_id}` not found in local cache.")
        target = catalog[pid]
        target_tags = set(tags_map.get(pid.lower(), []))
        ref_diff = target["difficulty"]
        if ref_diff is None:
            ref_diff = estimate_missing_difficulty(target, catalog)
            estimated = True
        target_idx_rank = index_rank(target["problem_index"])

    if ref_diff is None:
        raise ValueError("Could not determine or estimate reference difficulty.")

    lo = ref_diff - diff_range
    hi = ref_diff + diff_range

    candidates: list[dict[str, Any]] = []
    for cid_pid, p in catalog.items():
        if cid_pid == pid or (not include_ac and cid_pid in ac_set):
            continue
        diff = p["difficulty"]
        if diff is None or diff < lo or diff > hi:
            continue

        cand_tags = tags_map.get(cid_pid.lower(), [])
        if tag_filter and tag_filter != "ALL" and tag_filter not in cand_tags:
            continue
        shared_tags = sorted(target_tags & set(cand_tags)) if target_tags else []

        if target is not None:
            same_series = p["series"] == target["series"]
            same_band = p["band"] == target["band"]
            p_idx_rank = index_rank(p["problem_index"])
            adjacent_index = (
                same_series
                and target_idx_rank is not None
                and p_idx_rank is not None
                and abs(p_idx_rank - target_idx_rank) <= 1
            )
            if not all_contests and not (same_band or adjacent_index or shared_tags):
                continue
            if same_series and p["problem_index"] == target["problem_index"]:
                tier = 0
            elif same_band:
                tier = 1
            elif adjacent_index:
                tier = 2
            else:
                tier = 3
        else:
            if band_filter and band_filter != "ALL":
                if band_filter in {"ABC", "ARC", "AGC"}:
                    if p["series"] != band_filter.lower():
                        continue
                elif p["band"] != band_filter:
                    continue
            tier = 0 if p["series"] in {"abc", "arc"} else 1

        is_ac = cid_pid in ac_set
        is_attempted = cid_pid in attempted_set
        item = dict(p)
        item["delta"] = diff - ref_diff
        item["abs_delta"] = abs(diff - ref_diff)
        item["tier"] = tier
        item["tags"] = cand_tags
        item["shared_tags"] = shared_tags
        item["is_attempted"] = is_attempted
        item["is_ac"] = is_ac
        item["status"] = "AC済" if is_ac else ("Attempted" if is_attempted else "Unsolved")
        candidates.append(item)

    if target is not None and not all_contests and len(candidates) < limit:
        existing_ids = {c["id"] for c in candidates}
        for cid_pid, p in catalog.items():
            if cid_pid == pid or (not include_ac and cid_pid in ac_set) or cid_pid in existing_ids:
                continue
            diff = p["difficulty"]
            if diff is None or diff < lo or diff > hi:
                continue
            cand_tags = tags_map.get(cid_pid.lower(), [])
            if tag_filter and tag_filter != "ALL" and tag_filter not in cand_tags:
                continue
            is_attempted = cid_pid in attempted_set
            item = dict(p)
            item["delta"] = diff - ref_diff
            item["abs_delta"] = abs(diff - ref_diff)
            item["tier"] = 3
            item["tags"] = cand_tags
            item["shared_tags"] = sorted(target_tags & set(cand_tags)) if target_tags else []
            item["is_attempted"] = is_attempted
            item["status"] = "Attempted" if is_attempted else "Unsolved"
            candidates.append(item)

    candidates.sort(
        key=lambda x: (
            -len(x["shared_tags"]),
            0 if (attempted_first and x["is_attempted"]) else 1,
            x["tier"],
            x["abs_delta"],
            -x["contest_num"],
            x["contest_id"],
        )
    )
    selected = candidates[:limit]
    return {
        "target": target,
        "target_tags": sorted(target_tags),
        "reference_difficulty": ref_diff,
        "difficulty_estimated": estimated,
        "range": diff_range,
        "band_filter": band_filter,
        "tag_filter": tag_filter,
        "candidates": selected,
    }


def cmd_similar(args: argparse.Namespace) -> int:
    catalog, stats = load_cached_state(args.user, Path(args.cache_dir))
    try:
        payload = find_similar_problems(
            catalog=catalog,
            stats=stats,
            problem_id=args.problem,
            diff_range=args.range,
            limit=args.limit,
            all_contests=args.all_contests,
            attempted_first=args.attempted_first,
        )
    except (KeyError, ValueError) as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    target = payload["target"]
    target_diff = payload["reference_difficulty"]
    estimated = payload["difficulty_estimated"]
    selected = payload["candidates"]
    lo = target_diff - args.range
    hi = target_diff + args.range

    est_note = "（難易度未設定のため同問題帯の直近中央値から推定）" if estimated else ""
    print(f"## 類似未AC候補（基準: `{target['id']}` — {target['title']}）")
    print(
        f"- **基準問題**: [{target['id']}]({target['url']}) / 帯: `{target['band']}` "
        f"/ Diff: `{target_diff}` ({diff_color_label(target_diff)}){est_note}"
    )
    print(f"- **探索範囲**: Diff `{lo}–{hi}` (±{args.range}) / 抽出 `{len(selected)}` 件\n")

    if not selected:
        print("該当する未ACの類似候補が見つかりませんでした。`--range` を広げて再実行してください。")
        return 0

    print("| 問題ID | 帯 | タイトル | Diff (差) | 状態 | URL |")
    print("|---|---|---|---:|---|---|")
    for x in selected:
        sign = "+" if x["delta"] >= 0 else ""
        print(
            f"| `{x['id']}` | {x['band']} | {x['title']} | "
            f"{x['difficulty']} ({sign}{x['delta']}) | {x['status']} | {x['url']} |"
        )
    return 0


def cmd_daily(args: argparse.Namespace) -> int:
    cache_dir = Path(args.cache_dir)
    data_dir = Path(args.data_dir)
    catalog, stats, submissions, _contests = load_cached_full_state(args.user, cache_dir)
    state = load_or_init_dashboard_state(data_dir, args.user, catalog, stats)
    review_queue = load_review_queue(data_dir)
    payload = generate_daily_plan(
        data_dir=data_dir,
        catalog=catalog,
        submissions=submissions,
        stats=stats,
        state=state,
        review_queue=review_queue,
        mode=args.mode,
        focus=args.focus,
        date_str=args.date,
        force_regenerate=args.regenerate,
    )
    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    plan = payload["today"]
    focus_badge = f" / フォーカス: `{plan.get('focus_label') or 'バランス（通常）'}`"
    print(f"# Today's Mission ({plan['date']} / {plan['weekday_ja']}曜) — {plan['theme_title']}")
    print(f"- **モード**: `{plan['mode_label']}`{focus_badge}（合計目安 `{plan['total_target_min']}分`）")
    print(f"- **テーマ方針**: {plan['theme_desc']}\n")
    print("| 枠 | 種別 | 問題ID | タイトル | Diff | 目安 | 選定理由 | 状態 | URL |")
    print("|---|---|---|---|---:|---:|---|---|---|")
    for it in plan.get("items", []):
        kind_ja = "既AC復習(SR)" if it.get("kind") == "reac" else "未AC演習"
        d_str = f"{it['difficulty']} ({it['color']})" if it.get("difficulty") is not None else "未設定"
        st_str = "完了" if it.get("done") else "未着手"
        print(
            f"| `{it['slot_id']}` | {kind_ja} | `{it['problem_id']}` | {it['title']} | "
            f"{d_str} | {it['target_min']}m | {it['reason']} | {st_str} | {it['url']} |"
        )
    return 0


def cmd_pending(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    if args.resolve:
        items = resolve_pending_request(data_dir, args.resolve, status="done", resolution_note=args.note or "")
        print(f"Resolved request `{args.resolve}`. Remaining pending: {sum(1 for x in items if x.get('status') == 'pending')}")
        return 0
    items = load_pending_requests(data_dir)
    pending = [x for x in items if x.get("status") == "pending"] if not args.all else items
    if args.format == "json":
        print(json.dumps(pending, ensure_ascii=False, indent=2))
        return 0
    if not pending:
        print("未処理のAI相談リクエストはありません (`data/pending_requests.json`)。")
        return 0
    print(f"# Pending AI Coach Requests ({len(pending)} 件)\n")
    for x in pending:
        print(f"- **[{x.get('id')}]** `{x.get('request_type')}` / `{x.get('problem_id') or '-'}` ({x.get('created_at')}) status={x.get('status')}")
        if x.get("hint_level") or x.get("symptom"):
            print(f"  - level={x.get('hint_level') or '-'} / symptom={x.get('symptom') or '-'}")
        if x.get("user_note"):
            print(f"  - note: {x.get('user_note')}")
        if x.get("code_snippet"):
            print(f"  - code_snippet: {len(x.get('code_snippet'))} chars")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="AtCoder Local Coach CLI (AtCoder Problems API + local cache)"
    )
    parser.add_argument("--user", default=DEFAULT_USER, help=f"AtCoder user ID (default: {DEFAULT_USER})")
    parser.add_argument("--cache-dir", default=str(DEFAULT_CACHE_DIR), help="Cache directory path")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR), help="Data output directory path")

    sub = parser.add_subparsers(dest="command", required=True)

    p_sync = sub.add_parser("sync", help="Fetch latest data (incremental) and summarize stats")
    p_sync.add_argument("--full", action="store_true", help="Re-fetch all submissions from scratch")
    p_sync.add_argument("--force-meta", action="store_true", help="Force refresh problems & models JSON")
    p_sync.add_argument("--offline", action="store_true", help="Recompute summary from local cache only")
    p_sync.add_argument("--push", action="store_true", help="Git add/commit/push docs/index.html after sync")
    p_sync.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p_sync.set_defaults(func=cmd_sync)

    p_unsolved = sub.add_parser("unsolved", help="List recommended unsolved problems")
    p_unsolved.add_argument("--min-diff", type=int, default=800, help="Minimum difficulty (default: 800)")
    p_unsolved.add_argument("--max-diff", type=int, default=1999, help="Maximum difficulty (default: 1999)")
    p_unsolved.add_argument("--limit", type=int, default=15, help="Max results (default: 15)")
    p_unsolved.add_argument("--contest-prefix", default=None, help="Filter by contest prefix (e.g. abc, arc)")
    p_unsolved.add_argument("--problem-index", default=None, help="Filter by problem index comma list (e.g. D,E,F)")
    p_unsolved.add_argument("--attempted-first", action="store_true", help="Prioritize Attempted (non-AC) problems")
    p_unsolved.add_argument("--attempted-only", action="store_true", help="Show only Attempted (non-AC) problems")
    p_unsolved.add_argument("--include-unrated", action="store_true", help="Include problems without difficulty rating")
    p_unsolved.add_argument("--sort", choices=["newest", "diff-asc", "diff-desc"], default="newest")
    p_unsolved.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p_unsolved.set_defaults(func=cmd_unsolved)

    p_similar = sub.add_parser("similar", help="Find unsolved problems similar to a given problem")
    p_similar.add_argument("--problem", required=True, help="Reference problem ID (e.g. abc487_d)")
    p_similar.add_argument("--range", type=int, default=150, help="Difficulty +/- range (default: 150)")
    p_similar.add_argument("--limit", type=int, default=10, help="Max results (default: 10)")
    p_similar.add_argument("--all-contests", action="store_true", help="Ignore contest band preference")
    p_similar.add_argument("--attempted-first", action="store_true", help="Prioritize Attempted problems")
    p_similar.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p_similar.set_defaults(func=cmd_similar)

    p_fetch = sub.add_parser(
        "fetch-code",
        help="Fetch AtCoder submission code and extract user comments outside #pragma region template",
    )
    p_fetch.add_argument("--url", default=None, help="AtCoder submission URL")
    p_fetch.add_argument("--contest", default=None, help="Contest ID (used with --id)")
    p_fetch.add_argument("--id", type=int, default=None, help="Submission ID (used with --contest)")
    p_fetch.add_argument("--file", default=None, help="Local C++ file path (offline extraction)")
    p_fetch.add_argument("--show-code", action="store_true", help="Also print user code in markdown output")
    p_fetch.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p_fetch.set_defaults(func=cmd_fetch_code)

    p_daily = sub.add_parser("daily", help="Generate or display today's daily mission plan (re-AC + unsolved)")
    p_daily.add_argument("--mode", choices=["light", "standard", "heavy"], default="standard", help="Time mode")
    p_daily.add_argument(
        "--focus",
        choices=list(FOCUS_MODES.keys()),
        default="balanced",
        help="Domain focus mode (balanced/dp/ds/graph/math/adhoc/special)",
    )
    p_daily.add_argument("--date", default=None, help="Target JST date (YYYY-MM-DD)")
    p_daily.add_argument("--regenerate", action="store_true", help="Force regenerate today's mission")
    p_daily.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p_daily.set_defaults(func=cmd_daily)

    p_pending = sub.add_parser("pending", help="List or resolve pending AI coach requests from Web UI")
    p_pending.add_argument("--all", action="store_true", help="Show resolved requests as well")
    p_pending.add_argument("--resolve", default=None, help="Mark request ID as done")
    p_pending.add_argument("--note", default="", help="Optional resolution note")
    p_pending.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p_pending.set_defaults(func=cmd_pending)

    return parser



def load_contest_reviews(data_dir: Path) -> dict[str, dict[str, Any]]:
    path = data_dir / "contest_reviews.json"
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_contest_reviews(data_dir: Path, reviews: dict[str, dict[str, Any]]) -> None:
    path = data_dir / "contest_reviews.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reviews, ensure_ascii=False, indent=2), encoding="utf-8")


def build_live_contest_retrospectives(
    user: str,
    cache_dir: Path,
    data_dir: Path,
    limit: int = 30,
) -> list[dict[str, Any]]:
    """
    Build live-contest retrospective records automatically from cached contests,
    submissions, merged-problems, problem-models, and user notes (data/contest_reviews.json).
    """
    contests_path = cache_dir / "contests.json"
    subs_path = cache_dir / f"submissions_{user}.json"
    merged_path = cache_dir / "merged-problems.json"
    models_path = cache_dir / "problem-models.json"
    if not (contests_path.exists() and subs_path.exists()):
        return []

    try:
        contests_raw = load_json(contests_path)
        subs_raw = load_json(subs_path)
        merged_raw = load_json(merged_path) if merged_path.exists() else []
        models_raw = load_json(models_path) if models_path.exists() else {}
    except Exception:
        return []

    prior_path = data_dir / "ml_diff_prior.json"
    ml_priors: dict[str, Any] = {}
    if prior_path.exists():
        try:
            mp = load_json(prior_path)
            if isinstance(mp, dict):
                ml_priors = mp
        except Exception:
            pass

    saved_reviews = load_contest_reviews(data_dir)
    ai_diff_cache_r = load_ai_diff_cache(data_dir)
    diff_fb_r = load_diff_feedback(data_dir)

    history_path = cache_dir / f"history_{user}.json"
    history_by_cid: dict[str, dict[str, Any]] = {}
    if history_path.exists():
        try:
            hist_raw = load_json(history_path)
            if isinstance(hist_raw, list):
                for h in hist_raw:
                    if not isinstance(h, dict):
                        continue
                    screen = str(h.get("ContestScreenName") or "")
                    h_cid = screen.split(".")[0].strip().lower()
                    if h_cid:
                        history_by_cid[h_cid] = h
        except Exception:
            pass

    def _parse_iso_epoch(ts: str) -> int:
        if not ts:
            return 0
        try:
            return int(datetime.fromisoformat(str(ts)).timestamp())
        except Exception:
            return 0

    contest_by_id: dict[str, dict[str, Any]] = {}
    for c in (contests_raw if isinstance(contests_raw, list) else []):
        cid = str(c.get("id") or "")
        if cid:
            contest_by_id[cid] = c

    def _infer_series_duration(cid_s: str) -> int:
        cl = cid_s.lower()
        if cl.startswith("abc"):
            return 6000
        if cl.startswith("arc"):
            return 7200
        if cl.startswith("agc"):
            return 9000
        if cl.startswith("awc"):
            return 3600
        return 6000

    for h_cid, h in history_by_cid.items():
        if h_cid not in contest_by_id:
            st_ep = _parse_iso_epoch(str(h.get("StartTime") or ""))
            en_ep = _parse_iso_epoch(str(h.get("EndTime") or ""))
            if st_ep > 0 and en_ep > st_ep:
                dur_s = max(60, en_ep - st_ep)
            elif en_ep > 0:
                dur_s = _infer_series_duration(h_cid)
                st_ep = en_ep - dur_s
            else:
                dur_s = _infer_series_duration(h_cid)
            if st_ep > 0:
                contest_by_id[h_cid] = {
                    "id": h_cid,
                    "title": str(h.get("ContestName") or h_cid.upper()),
                    "start_epoch_second": st_ep,
                    "duration_second": dur_s,
                }

    probs_by_contest: dict[str, list[dict[str, Any]]] = {}
    for p in (merged_raw if isinstance(merged_raw, list) else []):
        cid = str(p.get("contest_id") or "")
        if cid:
            probs_by_contest.setdefault(cid, []).append(p)

    # Group all submissions by contest_id and identify live-participated contests
    subs_by_contest: dict[str, list[dict[str, Any]]] = {}
    live_contests: set[str] = set()
    for s in (subs_raw if isinstance(subs_raw, list) else []):
        cid = str(s.get("contest_id") or "")
        if not cid or cid not in contest_by_id:
            continue
        subs_by_contest.setdefault(cid, []).append(s)
        cinfo = contest_by_id[cid]
        st = int(cinfo.get("start_epoch_second") or 0)
        dur = int(cinfo.get("duration_second") or 0)
        ep = int(s.get("epoch_second") or 0)
        if st > 0 and dur > 0 and st <= ep <= st + dur:
            live_contests.add(cid)
    for h_cid in history_by_cid:
        if h_cid in contest_by_id:
            live_contests.add(h_cid)

    # Sort participated contests newest first
    ordered_cids = sorted(
        live_contests,
        key=lambda cid: int(contest_by_id[cid].get("start_epoch_second") or 0),
        reverse=True,
    )[:limit]

    def _adj_diff(raw_d: Any) -> int | None:
        if raw_d is None:
            return None
        try:
            d = float(raw_d)
        except Exception:
            return None
        return int(round(d if d >= 400.0 else 400.0 / math.exp((400.0 - d) / 400.0)))

    def _slot_sort_key(p: dict[str, Any]) -> tuple[int, str]:
        idx = str(p.get("problem_index") or p.get("id", "").split("_")[-1]).upper()
        order = {"A": 1, "B": 2, "C": 3, "D": 4, "E": 5, "F": 6, "G": 7, "H": 8, "EX": 9}
        return (order.get(idx, 50), idx)

    results: list[dict[str, Any]] = []
    for cid in ordered_cids:
        cinfo = contest_by_id[cid]
        st = int(cinfo.get("start_epoch_second") or 0)
        dur = int(cinfo.get("duration_second") or 0)
        end = st + dur
        c_subs = sorted(subs_by_contest.get(cid, []), key=lambda x: int(x.get("epoch_second") or 0))
        c_probs = sorted(probs_by_contest.get(cid, []), key=_slot_sort_key)

        # Fallback if merged-problems didn't list problems for this contest
        if not c_probs:
            seen_pids = sorted({str(s.get("problem_id") or "") for s in c_subs if s.get("problem_id")})
            c_probs = [{"id": pid, "problem_index": pid.split("_")[-1].upper(), "title": pid} for pid in seen_pids]

        subs_by_pid: dict[str, list[dict[str, Any]]] = {}
        for s in c_subs:
            pid = str(s.get("problem_id") or "").strip().lower()
            if pid:
                subs_by_pid.setdefault(pid, []).append(s)

        prob_rows: list[dict[str, Any]] = []
        live_ac_events: list[tuple[int, int]] = []  # (ac_epoch, row_idx)
        total_wa_live = 0
        pen_on_ac = 0

        for row_i, p in enumerate(c_probs):
            pid = str(p.get("id") or "")
            p_idx = str(p.get("problem_index") or (pid.split("_")[-1].upper() if "_" in pid else "?"))
            title = str(p.get("title") or pid)
            m_obj = models_raw.get(pid) if isinstance(models_raw, dict) else None
            off_diff = _adj_diff((m_obj or {}).get("difficulty"))
            cid_l_est = cid.lower()
            is_awc_c = cid_l_est.startswith("awc")
            is_cal_unrated = is_awc_c or cid_l_est in {"apg4b", "dp", "typical90", "tessoku-book", "math-and-algorithm", "practice2", "tdpc"} or cid_l_est.startswith("aalc")
            prior_obj = None if is_cal_unrated else (ml_priors.get(pid) if isinstance(ml_priors, dict) else None)
            est_diff = None
            if off_diff is None:
                c_solvers = [int(x.get("solver_count") or 0) for x in c_probs]
                c_max_s = max(c_solvers) if c_solvers else 0
                p_sol = int(p.get("solver_count") or 0)
                if c_max_s >= 20 and p_sol > 0:
                    ratio_v = max(1e-4, min(1.0, p_sol / float(c_max_s)))
                    raw_d = max(50.0, min(3200.0, 200.0 + 460.0 * (-math.log2(ratio_v))))
                    if is_awc_c:
                        slope_boost_r = max(0.0, min(165.0, 70.0 * math.log2(700.0 / max(40.0, float(c_max_s)))))
                        est_diff = max(15, min(3600, int(round(35.0 + (520.0 + slope_boost_r) * (-math.log2(ratio_v))))))
                    elif cid_l_est in {"tessoku-book", "math-and-algorithm"}:
                        est_diff = max(50, min(1600, int(round(raw_d * 0.58))))
                    elif cid_l_est == "apg4b":
                        est_diff = max(20, min(600, int(round(raw_d * 0.25))))
                    else:
                        est_diff = max(30, min(3200, int(round(raw_d))))

                elif isinstance(prior_obj, dict) and prior_obj.get("prior_mean") is not None:
                    est_diff = max(30, min(3800, int(round(float(prior_obj["prior_mean"])))))
                ai_r = ai_diff_cache_r.get(pid.lower()) if isinstance(ai_diff_cache_r, dict) else None
                if isinstance(ai_r, dict) and int(ai_r.get("schema_version") or 0) >= 2 and isinstance(ai_r.get("modern_abc_diff"), (int, float)):
                    est_diff = max(0, min(3800, int(round(float(ai_r["modern_abc_diff"])))))
                fb_r = diff_fb_r.get(pid.lower()) if isinstance(diff_fb_r, dict) else None
                if isinstance(fb_r, dict) and isinstance(fb_r.get("posterior_diff") or fb_r.get("felt_diff"), (int, float)):
                    est_diff = max(0, min(3800, int(round(float(fb_r.get("posterior_diff") or fb_r.get("felt_diff"))))))

            psubs = subs_by_pid.get(pid.lower(), [])
            # Allow 60s grace after official end for last-second judge queue submissions
            live_subs = [s for s in psubs if st <= int(s.get("epoch_second") or 0) <= end + 60]
            after_subs = [s for s in psubs if int(s.get("epoch_second") or 0) > end + 60]

            first_live_ac = next((s for s in live_subs if str(s.get("result") or "") == "AC"), None)
            first_after_ac = next((s for s in after_subs if str(s.get("result") or "") == "AC"), None)
            after_wa = sum(1 for s in after_subs if str(s.get("result") or "") not in ("AC", "CE"))
            live_results = [str(s.get("result") or "") for s in live_subs if str(s.get("result") or "")]

            if first_live_ac:
                ac_ep = int(first_live_ac.get("epoch_second") or st)
                wa_before = sum(
                    1 for s in live_subs
                    if int(s.get("epoch_second") or 0) < ac_ep and str(s.get("result") or "") not in ("AC", "CE")
                )
                status = "AC"
                ac_min = round(min(dur / 60.0, max(0.0, (ac_ep - st) / 60.0)), 1)
                total_wa_live += wa_before
                pen_on_ac += wa_before
                live_ac_events.append((ac_ep, row_i))
                ac_sub_id = first_live_ac.get("id")
                wa_live = wa_before
            else:
                wa_live = sum(1 for s in live_subs if str(s.get("result") or "") not in ("AC", "CE"))
                total_wa_live += wa_live
                ac_min = None
                ac_sub_id = first_after_ac.get("id") if first_after_ac else None
                if first_after_ac:
                    status = "UPSOLVE"
                elif live_subs:
                    status = "WA"
                elif after_subs:
                    status = "UPSOLVE_WA"
                else:
                    status = "UNATTEMPTED"

            first_sub_min = round(min(dur / 60.0, max(0.0, (int(live_subs[0].get("epoch_second") or st) - st) / 60.0)), 1) if live_subs else None
            prob_rows.append({
                "id": pid,
                "index": p_idx,
                "title": title,
                "url": f"https://atcoder.jp/contests/{cid}/tasks/{pid}",
                "official_diff": off_diff,
                "deflated_diff": est_diff,
                "status": status,
                "ac_min": ac_min,
                "lap_min": None,
                "wa_live": wa_live,
                "after_wa": after_wa,
                "live_results": live_results[:10],
                "first_sub_min": first_sub_min,
                "ac_submission_id": ac_sub_id,
            })

        # Compute chronological lap minutes between consecutive live ACs
        live_ac_events.sort(key=lambda x: x[0])
        prev_ep = st
        last_ac_min = 0.0
        for ac_ep, r_idx in live_ac_events:
            lap = round(max(0.0, (ac_ep - prev_ep) / 60.0), 1)
            prob_rows[r_idx]["lap_min"] = lap
            prev_ep = ac_ep
            last_ac_min = round((ac_ep - st) / 60.0, 1)

        # Automatic bottleneck & upsolve target diagnosis
        ac_rows = [r for r in prob_rows if r["status"] == "AC"]
        wa_rows = [r for r in prob_rows if r["status"] == "WA"]
        unsolved_rows = [r for r in prob_rows if r["status"] in ("WA", "UPSOLVE_WA", "UNATTEMPTED")]

        bottleneck_parts: list[str] = []
        if ac_rows:
            slowest = max(ac_rows, key=lambda r: (r["lap_min"] or 0.0))
            if (slowest["lap_min"] or 0.0) >= 15.0:
                wa_txt = f" / {slowest['wa_live']}WA" if slowest["wa_live"] > 0 else ""
                bottleneck_parts.append(f"最長ラップ {slowest['index']} ({slowest['lap_min']:.0f}分{wa_txt})")
        if wa_rows:
            worst_wa = max(wa_rows, key=lambda r: r["wa_live"])
            bottleneck_parts.append(f"本番未AC {worst_wa['index']} ({worst_wa['wa_live']}WA)")
        if not prob_rows:
            bottleneck_parts.append("提出未同期（AtCoder自分の提出ページから「🏆 振り返りに取込」で即反映）")
        elif not bottleneck_parts:
            bottleneck_parts.append("大きな詰まりなし" if ac_rows else "本番ACなし")

        upsolve_targets = [r["id"] for r in unsolved_rows[:2]]
        date_jst = datetime.fromtimestamp(st, JST).strftime("%Y-%m-%d %H:%M")

        rev = saved_reviews.get(cid) or {}
        h_entry = history_by_cid.get(cid) or {}
        auto_perf = rev.get("perf")
        if auto_perf is None and h_entry:
            try:
                p_val = int(h_entry.get("Performance"))
                if h_entry.get("IsRated") or p_val > 0:
                    auto_perf = p_val
            except Exception:
                pass
        auto_delta = str(rev.get("rate_delta") or "")
        if not auto_delta and h_entry:
            if h_entry.get("IsRated"):
                try:
                    d_val = int(h_entry.get("NewRating")) - int(h_entry.get("OldRating"))
                    auto_delta = f"{d_val:+d}" if d_val != 0 else "0"
                except Exception:
                    pass
            else:
                auto_delta = "Unrated"
        results.append({
            "contest_id": cid,
            "title": str(cinfo.get("title") or cid.upper()),
            "date_jst": date_jst,
            "start_epoch": st,
            "duration_min": int(round(dur / 60.0)),
            "contest_url": f"https://atcoder.jp/contests/{cid}",
            "ac_count": len(ac_rows),
            "upsolve_count": sum(1 for r in prob_rows if r["status"] == "UPSOLVE"),
            "total_problems": len(prob_rows),
            "total_wa_live": total_wa_live,
            "pen_on_ac": pen_on_ac,
            "last_ac_min": last_ac_min,
            "score_min": round(last_ac_min + 5.0 * pen_on_ac, 1) if ac_rows else 0.0,
            "bottleneck": " ・ ".join(bottleneck_parts),
            "upsolve_targets": upsolve_targets,
            "problems": prob_rows,
            "review": {
                "perf": auto_perf,
                "rate_delta": auto_delta,
                "memo": str(rev.get("memo") or ""),
                "next_rule": str(rev.get("next_rule") or ""),
                "ai_summary": str(rev.get("ai_summary") or ""),
                "ai_model": str(rev.get("ai_model") or ""),
                "problem_reviews": rev.get("problem_reviews") if isinstance(rev.get("problem_reviews"), dict) else {},
                "updated_at": str(rev.get("updated_at") or ""),
            },
        })

    return results

def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
