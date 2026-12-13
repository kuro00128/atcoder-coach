#!/usr/bin/env python3
"""Lightweight local HTTP server for the AtCoder Coach Web Dashboard.

Uses only the Python standard library (http.server, json, urllib.parse).
Serves web/index.html at http://localhost:8000 and exposes local JSON APIs
for live sync, checklist persistence, weakness log updates, and similar search.
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timedelta
import io
import os
import subprocess
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sys
import threading
import time
import uuid
from typing import Any
from urllib.parse import parse_qs, urlparse

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import coach_cli  # noqa: E402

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

SYNC_LOCK = threading.Lock()
STATE_LOCK = threading.Lock()


class CoachAppConfig:
    def __init__(self, user: str, cache_dir: Path, data_dir: Path, port: int = 8000) -> None:
        self.user = user
        self.cache_dir = cache_dir
        self.data_dir = data_dir
        self.port = port
        self.boot_id = uuid.uuid4().hex[:12]
        self.restart_event = threading.Event()
        self.allowed_hosts = {
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            f"[::1]:{port}",
        }
        self.allowed_origins = {
            f"http://127.0.0.1:{port}",
            f"http://localhost:{port}",
            f"http://[::1]:{port}",
        }
        if port == 80:
            self.allowed_hosts.update({"127.0.0.1", "localhost", "[::1]"})
            self.allowed_origins.update({"http://127.0.0.1", "http://localhost", "http://[::1]"})


def load_or_build_bundle(cfg: CoachAppConfig) -> dict[str, Any]:
    bundle_path = cfg.cache_dir / "dashboard_data.json"
    state_path = cfg.data_dir / "dashboard_state.json"

    if not bundle_path.exists():
        _summary, bundle = coach_cli.run_sync_pipeline(
            user=cfg.user,
            cache_dir=cfg.cache_dir,
            data_dir=cfg.data_dir,
            offline=True,
        )
        return bundle

    bundle = coach_cli.load_json(bundle_path)
    if state_path.exists():
        bundle["state"] = coach_cli.load_json(state_path)
    history = coach_cli.load_vcon_history(cfg.data_dir)
    bundle["vcon_presets"] = list(coach_cli.VCON_PRESETS.values())
    bundle["vcon_history"] = history
    bundle["vcon_analytics"] = coach_cli.compute_vcon_analytics(history)
    bundle["review_queue"] = coach_cli.load_review_queue(cfg.data_dir)
    bundle["problem_tags"] = coach_cli.load_merged_problem_tags(cfg.data_dir)
    bundle["focus_modes"] = list(coach_cli.FOCUS_MODES.values())
    bundle["pattern_book"] = coach_cli.load_pattern_book(cfg.data_dir)
    bundle["pending_requests"] = coach_cli.load_pending_requests(cfg.data_dir)
    try:
        bundle["contest_retrospectives"] = coach_cli.build_live_contest_retrospectives(
            cfg.user, cfg.cache_dir, cfg.data_dir, limit=30
        )
    except Exception:
        bundle["contest_retrospectives"] = []
    daily_store = coach_cli.load_daily_plan_store(cfg.data_dir)
    today_iso = datetime.now(coach_cli.JST).date().isoformat()
    if today_iso in daily_store.get("plans", {}):
        bundle["daily_plan"] = {
            "today": daily_store["plans"][today_iso],
            "sr_schedule": daily_store.get("sr_schedule", {}),
            "flash_drill_logs": daily_store.get("flash_drill_logs", [])[:30],
            "modes": coach_cli.DAILY_MODES,
            "focus_modes": list(coach_cli.FOCUS_MODES.values()),
        }
    elif "daily_plan" not in bundle or "bug_dna" not in bundle or "contest_time_loss" not in bundle:
        catalog, stats, submissions, contests = coach_cli.load_cached_full_state(cfg.user, cfg.cache_dir)
        st = bundle.get("state") or coach_cli.load_or_init_dashboard_state(cfg.data_dir, cfg.user, catalog, stats)
        cur_focus = coach_cli.normalize_focus_mode(daily_store.get("selected_focus"))
        bundle["daily_plan"] = coach_cli.generate_daily_plan(
            cfg.data_dir, catalog, submissions, stats, st, bundle["review_queue"], mode="standard", focus=cur_focus, date_str=today_iso
        )
        bundle["bug_dna"] = coach_cli.compute_bug_dna(bundle["review_queue"], st.get("weakness_logs", []), submissions)
        bundle["contest_time_loss"] = coach_cli.compute_contest_time_loss(submissions, contests, catalog, limit=10)
        bundle["warmup_pool"] = coach_cli.build_warmup_pool(catalog, stats, limit=40)
    if "recent_ac_problems" not in bundle:
        try:
            catalog, _stats, submissions, _contests = coach_cli.load_cached_full_state(cfg.user, cfg.cache_dir)
            bundle["recent_ac_problems"] = coach_cli.build_recent_ac_problems(submissions, catalog, limit=30)
        except Exception:
            bundle["recent_ac_problems"] = []
    return bundle


def patch_bundle_problem_diff(cfg: CoachAppConfig, pid: str, new_md: int, new_mdk: str, fb_entry: dict[str, Any] | None = None) -> None:
    """Immediately update problem_index & unsolved_problems in cached dashboard_data.json so reload preserves new diff."""
    bundle_path = cfg.cache_dir / "dashboard_data.json"
    if not bundle_path.exists():
        return
    try:
        bundle = coach_cli.load_json(bundle_path)
        mcol = coach_cli.diff_color_label(new_md)
        pidx = bundle.get("problem_index")
        if isinstance(pidx, dict):
            target_k = pid if pid in pidx else next((k for k in pidx if k.lower() == pid.lower()), None)
            if target_k and isinstance(pidx.get(target_k), dict):
                pidx[target_k]["md"] = new_md
                pidx[target_k]["mdk"] = new_mdk
                pidx[target_k]["mcol"] = mcol
        unsolved = bundle.get("unsolved_problems")
        if isinstance(unsolved, list):
            for row in unsolved:
                if isinstance(row, dict) and row.get("id") == pid:
                    row["md"] = new_md
                    row["mdk"] = new_mdk
                    row["mcol"] = mcol
        if isinstance(fb_entry, dict):
            dfb = bundle.setdefault("diff_feedbacks", {})
            if isinstance(dfb, dict):
                dfb[pid] = fb_entry
        coach_cli.save_json(bundle_path, bundle)
    except Exception:
        pass


def refresh_bundle_and_standalone(cfg: CoachAppConfig, state: dict[str, Any] | None = None) -> dict[str, Any]:
    now_str = datetime.now(coach_cli.JST).strftime("%Y-%m-%d %H:%M:%S JST")
    if state is not None:
        state["updated_at_jst"] = now_str
        coach_cli.save_json(cfg.data_dir / "dashboard_state.json", state)

    bundle_path = cfg.cache_dir / "dashboard_data.json"
    if bundle_path.exists():
        bundle = coach_cli.load_json(bundle_path)
        if state is not None:
            bundle["state"] = state
        elif (cfg.data_dir / "dashboard_state.json").exists():
            bundle["state"] = coach_cli.load_json(cfg.data_dir / "dashboard_state.json")
        history = coach_cli.load_vcon_history(cfg.data_dir)
        bundle["vcon_presets"] = list(coach_cli.VCON_PRESETS.values())
        bundle["vcon_history"] = history
        bundle["vcon_analytics"] = coach_cli.compute_vcon_analytics(history)
        bundle["review_queue"] = coach_cli.load_review_queue(cfg.data_dir)
        bundle["problem_tags"] = coach_cli.load_merged_problem_tags(cfg.data_dir)
        bundle["diff_feedbacks"] = coach_cli.load_diff_feedback(cfg.data_dir)
        bundle["focus_modes"] = list(coach_cli.FOCUS_MODES.values())
        bundle["pattern_book"] = coach_cli.load_pattern_book(cfg.data_dir)
        bundle["pending_requests"] = coach_cli.load_pending_requests(cfg.data_dir)
        bundle["custom_problems"] = coach_cli.load_custom_problems(cfg.data_dir)
        try:
            bundle["contest_retrospectives"] = coach_cli.build_live_contest_retrospectives(
                cfg.user, cfg.cache_dir, cfg.data_dir, limit=30
            )
        except Exception:
            pass
        try:
            pidx = bundle.get("problem_index") or {}
            if isinstance(pidx, dict):
                ac_set_cur = {str(k) for k, pv in pidx.items() if isinstance(pv, dict) and pv.get("ac")}
            else:
                ac_set_cur = {str(pv.get("id") or "") for pv in pidx if isinstance(pv, dict) and (pv.get("ac") or pv.get("status") == "AC")}
            bundle["curriculum"] = coach_cli.build_curriculum_state(
                {"ac_problems": ac_set_cur}, bundle.get("state") or {}, data_dir=cfg.data_dir
            )
        except Exception:
            pass
        daily_store = coach_cli.load_daily_plan_store(cfg.data_dir)
        today_iso = datetime.now(coach_cli.JST).date().isoformat()
        if today_iso in daily_store.get("plans", {}):
            bundle["daily_plan"] = {
                "today": daily_store["plans"][today_iso],
                "sr_schedule": daily_store.get("sr_schedule", {}),
                "flash_drill_logs": daily_store.get("flash_drill_logs", [])[:30],
                "modes": coach_cli.DAILY_MODES,
                "focus_modes": list(coach_cli.FOCUS_MODES.values()),
            }
        # Refresh Bug DNA whenever weakness_logs or review_queue changed
        try:
            subs_path = cfg.cache_dir / f"submissions_{cfg.user}.json"
            subs = coach_cli.load_json(subs_path) if subs_path.exists() else []
            cur_state = bundle.get("state") or {}
            bundle["bug_dna"] = coach_cli.compute_bug_dna(
                bundle["review_queue"], cur_state.get("weakness_logs", []), subs
            )
        except Exception:
            pass
        # Refresh Bayesian practice-difficulty calibration live on every state/vcon/review/feedback change
        try:
            catalog_b, stats_b = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
            bundle["adaptive_adhoc_offsets"] = coach_cli.compute_bayesian_practice_profile(
                catalog_b, stats_b, data_dir=cfg.data_dir, tag_map=bundle.get("problem_tags")
            )
        except Exception:
            pass
        bundle["generated_at_jst"] = now_str
        coach_cli.save_json(bundle_path, bundle)
        coach_cli.build_standalone_dashboard_html(bundle, output_path=coach_cli.STANDALONE_DASHBOARD_PATH)
        coach_cli.build_github_pages_files(bundle)
        coach_cli.build_extension_files(bundle)
        return bundle

    _summary, bundle = coach_cli.run_sync_pipeline(
        user=cfg.user,
        cache_dir=cfg.cache_dir,
        data_dir=cfg.data_dir,
        offline=True,
    )
    return bundle


ALLOWED_ZIP_TOP_PREFIXES = (".gitignore", "dashboard.html", "AGENTS.md", "USAGE_GUIDE.md", "scripts/", "web/", "docs/", "extension/", "template/", "data/pending_requests.json")


def apply_update_zip_bytes(raw_bytes: bytes, repo_root: Path) -> list[str]:
    root_resolved = repo_root.resolve()
    updated: list[str] = []
    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel = info.filename.replace("\\", "/").lstrip("/")
            if not rel or ".." in Path(rel).parts:
                raise ValueError(f"不正なZIPパスを拒否しました: {info.filename}")
            if not any(rel == p or rel.startswith(p) for p in ALLOWED_ZIP_TOP_PREFIXES):
                raise ValueError(f"許可されていないパスです: {rel}")
            dest = (repo_root / rel).resolve()
            if not dest.is_relative_to(root_resolved):
                raise ValueError(f"パストラバーサルを検出しました: {rel}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(info))
            updated.append(rel)
    return updated



def load_gemini_config(data_dir: Path) -> tuple[str, str]:
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    configured_model = ""
    ai_cfg_path = data_dir / "ai_config.json"
    if ai_cfg_path.exists():
        try:
            ai_cfg = json.loads(ai_cfg_path.read_text(encoding="utf-8-sig"))
            if not api_key:
                api_key = str(ai_cfg.get("gemini_api_key") or "").strip()
            configured_model = str(ai_cfg.get("model") or "").strip()
        except Exception:
            pass
    return api_key, configured_model


def compact_cpp_code(code_snippet: str, max_len: int = 12000) -> str:
    compact = re.sub(
        r"#pragma\s+region\b([^\n]*)[\s\S]*?#pragma\s+endregion\b[^\n]*",
        lambda m: f"// [library region{m.group(1)} omitted; standard macros ll/mint/rep/ACL available]",
        code_snippet or "",
    )
    if len(compact) > max_len:
        compact = "// ...(truncated)...\n" + compact[-max_len:]
    return compact


def sanitize_latex_text(text: Any) -> str:
    """Repair common JSON single-backslash escape corruptions in LaTeX math (e.g. \f+rac -> \frac)."""
    s = str(text or "")
    if not s:
        return ""
    # Form-feed \x0c + rac/loor/orall -> \frac, \floor, \forall
    s = re.sub(r"\x0c(rac|loor|orall)\b", r"\\f\1", s)
    # Backspace \x08 + mod/inom/ig/egin/f -> \bmod, \binom, \big, \begin, \bf
    s = re.sub(r"\x08(mod|inom|ig|igl|igr|egin|f)\b", r"\\b\1", s)
    # Tab \t + imes/ext/frac/o -> \times, \text, \tfrac, \to
    s = re.sub(r"\t(imes|ext|frac)\b", r"\\t\1", s)
    s = re.sub(r"\to(?=[\s\}$)])", r"\\to", s)
    return s


def extract_atcoder_statement_from_html(raw_html: str, max_chars: int = 3500) -> str:
    """Robustly extract Japanese (or fallback) task-statement text from AtCoder HTML using HTMLParser."""
    from html.parser import HTMLParser

    class _AtCoderStmtParser(HTMLParser):
        def __init__(self, target_lang: str) -> None:
            super().__init__()
            self.target_lang = target_lang
            self.in_stmt = False
            self.stmt_depth = 0
            self.in_lang = False
            self.lang_depth = 0
            self.skip_depth = 0
            self.parts: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            t = tag.lower()
            if not self.in_stmt and attr_map.get("id") == "task-statement":
                self.in_stmt = True
                self.stmt_depth = 1
                return
            if self.in_stmt:
                self.stmt_depth += 1
            if self.in_stmt and not self.in_lang:
                classes = set(attr_map.get("class", "").split())
                if self.target_lang and self.target_lang in classes:
                    self.in_lang = True
                    self.lang_depth = 1
                    return
                if not self.target_lang:
                    self.in_lang = True
                    self.lang_depth = 1
            elif self.in_lang:
                self.lang_depth += 1
            if self.in_lang:
                if t in ("script", "style", "noscript"):
                    self.skip_depth += 1
                elif t in ("p", "div", "br", "li", "h2", "h3", "section", "pre", "tr"):
                    self.parts.append("\n")

        def handle_endtag(self, tag: str) -> None:
            t = tag.lower()
            if self.in_lang:
                if t in ("script", "style", "noscript") and self.skip_depth > 0:
                    self.skip_depth -= 1
                self.lang_depth -= 1
                if self.lang_depth <= 0:
                    self.in_lang = False
            if self.in_stmt:
                self.stmt_depth -= 1
                if self.stmt_depth <= 0:
                    self.in_stmt = False

        def handle_data(self, data: str) -> None:
            if self.in_lang and self.skip_depth == 0:
                self.parts.append(data)

    for lang in ("lang-ja", "lang-en", ""):
        parser = _AtCoderStmtParser(lang)
        try:
            parser.feed(raw_html)
            parser.close()
        except Exception:
            continue
        joined = "".join(parser.parts)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in joined.splitlines()]
        cleaned = "\n".join(ln for ln in lines if ln)
        if len(cleaned) >= 40:
            return cleaned[:max_chars]
    return ""


def fetch_problem_statement_excerpt(
    url: str,
    max_chars: int = 3500,
    cache_dir: Path | None = None,
    problem_id: str = "",
) -> str:
    """Fetch AtCoder problem statement HTML safely (with optional local text cache) and return plain-text excerpt."""
    if not url or not url.startswith("https://atcoder.jp/"):
        return ""
    safe_pid = re.sub(r"[^a-zA-Z0-9_-]", "", str(problem_id or "").strip().lower())
    cache_file = (cache_dir / "statements" / f"{safe_pid}.txt") if (cache_dir and safe_pid) else None
    if cache_file and cache_file.exists():
        try:
            cached_txt = cache_file.read_text(encoding="utf-8").strip()
            if len(cached_txt) >= 40:
                return cached_txt[:max_chars]
        except Exception:
            pass

    import urllib.request
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "AtCoderCoach/2.27.0 (+https://github.com/kuro00128/atcoder-coach)"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        text = extract_atcoder_statement_from_html(raw, max_chars=max(max_chars, 4000))
        if cache_file and len(text) >= 40:
            try:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(text, encoding="utf-8")
            except Exception:
                pass
        return text[:max_chars]
    except Exception:
        return ""


def extract_atcoder_editorial_from_html(raw_html: str, max_chars: int = 2500) -> str:
    """Extract clean editorial body text from an AtCoder editorial HTML page."""
    from html.parser import HTMLParser

    m = re.search(r'<div id="main-container"[\s\S]*?<hr\s*/?>([\s\S]*?)</div>\s*</div>\s*</div>', raw_html)
    frag = m.group(1) if m else raw_html

    class _EdParser(HTMLParser):
        def __init__(self, include_pre: bool = False) -> None:
            super().__init__()
            self.include_pre = include_pre
            self.skip_depth = 0
            self.pre_depth = 0
            self.parts: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            t = tag.lower()
            if t in ("script", "style", "noscript", "nav", "header", "footer"):
                self.skip_depth += 1
            elif t == "pre":
                self.pre_depth += 1
                if self.include_pre:
                    self.parts.append("\n")
            elif t in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "section", "tr"):
                if self.pre_depth == 0 or self.include_pre:
                    self.parts.append("\n")

        def handle_endtag(self, tag: str) -> None:
            t = tag.lower()
            if t in ("script", "style", "noscript", "nav", "header", "footer") and self.skip_depth > 0:
                self.skip_depth -= 1
            elif t == "pre" and self.pre_depth > 0:
                self.pre_depth -= 1

        def handle_data(self, data: str) -> None:
            if self.skip_depth > 0:
                return
            if self.pre_depth > 0 and not self.include_pre:
                return
            self.parts.append(data)

    for inc_pre in (False, True):
        parser = _EdParser(include_pre=inc_pre)
        try:
            parser.feed(frag)
            parser.close()
        except Exception:
            continue
        joined = "".join(parser.parts)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in joined.splitlines()]
        cleaned = "\n".join(ln for ln in lines if ln)
        if len(cleaned) >= 80 or inc_pre:
            return cleaned[:max_chars]
    return ""


def fetch_problem_editorial_excerpt(
    url: str = "",
    max_chars: int = 2500,
    cache_dir: Path | None = None,
    problem_id: str = "",
    contest_id: str = "",
) -> str:
    """Fetch AtCoder official editorial text (cached at cache_dir/editorials/<pid>.txt). Returns '' on failure."""
    safe_pid = re.sub(r"[^a-zA-Z0-9_-]", "", str(problem_id or "").strip().lower())
    if not safe_pid and url:
        m_p = re.search(r"/tasks/([a-zA-Z0-9_-]+)", url)
        if m_p:
            safe_pid = m_p.group(1).lower()
    if not safe_pid:
        return ""

    cache_file = (cache_dir / "editorials" / f"{safe_pid}.txt") if cache_dir else None
    if cache_file and cache_file.exists():
        try:
            cached_txt = cache_file.read_text(encoding="utf-8").strip()
            if len(cached_txt) >= 40:
                return cached_txt[:max_chars]
        except Exception:
            pass

    cid = re.sub(r"[^a-zA-Z0-9_-]", "", str(contest_id or "").strip().lower())
    if not cid and url:
        m_c = re.search(r"/contests/([a-zA-Z0-9_-]+)/", url)
        if m_c:
            cid = m_c.group(1).lower()
    if not cid and "_" in safe_pid:
        cid = safe_pid.split("_")[0]
    if not cid:
        return ""

    import urllib.request
    headers = {"User-Agent": "AtCoderCoach/2.27.0 (+https://github.com/kuro00128/atcoder-coach)"}
    try:
        list_url = f"https://atcoder.jp/contests/{cid}/tasks/{safe_pid}/editorial?lang=ja"
        req_list = urllib.request.Request(list_url, headers=headers)
        with urllib.request.urlopen(req_list, timeout=8) as resp:
            list_html = resp.read().decode("utf-8", errors="replace")

        # Prefer official editorial links before user editorials
        m_user = re.search(r"<h[234][^>]*>[^<]*(?:ユーザー解説|User\s+Editorial)", list_html, flags=re.I)
        official_zone = list_html[: m_user.start()] if m_user else list_html
        links = re.findall(rf'href="(/contests/{re.escape(cid)}/editorial/\d+)"', official_zone)
        if not links:
            links = re.findall(rf'href="(/contests/{re.escape(cid)}/editorial/\d+)"', list_html)
        if not links:
            return ""

        ed_url = f"https://atcoder.jp{links[0]}?lang=ja"
        req_ed = urllib.request.Request(ed_url, headers=headers)
        with urllib.request.urlopen(req_ed, timeout=8) as resp_ed:
            ed_html = resp_ed.read().decode("utf-8", errors="replace")

        text = extract_atcoder_editorial_from_html(ed_html, max_chars=max(max_chars, 4000))
        if cache_file and len(text) >= 40:
            try:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(text, encoding="utf-8")
            except Exception:
                pass
        return text[:max_chars]
    except Exception:
        return ""


def _extract_user_code_comments(code_snippet: str, max_chars: int = 1500) -> str:
    """Extract user inline comments (/* ... */ and // ...) outside omitted library regions."""
    if not code_snippet:
        return ""
    compact = compact_cpp_code(code_snippet, max_len=16000)
    found: list[str] = []
    for m in re.finditer(r"/\*[\s\S]*?\*/|//[^\n]*", compact):
        c = m.group(0).strip()
        if not c or "[library region" in c or "...(truncated)..." in c:
            continue
        if c.startswith("// https://atcoder.jp/") or re.match(r"^//\s*[a-z0-9_]+\s*-\s*https?://", c, re.I):
            continue
        found.append(c)
    return "\n".join(found)[:max_chars].strip()


_LAST_GOOD_GEMINI_MODEL: str = ""
_GEMINI_COOLDOWN_UNTIL: dict[str, float] = {}
_GEMINI_MODEL_LOCK = threading.Lock()


def _norm_gemini_model_id(model_id: str) -> str:
    m = str(model_id or "").strip()
    return m[len("models/"):] if m.startswith("models/") else m


def _mark_gemini_model_429(model_id: str, err_body: str) -> None:
    global _LAST_GOOD_GEMINI_MODEL
    norm = _norm_gemini_model_id(model_id)
    if not norm:
        return
    body_l = str(err_body or "").lower()
    if "limit: 0" in body_l or "free_tier_requests" in body_l or "per day" in body_l:
        cooldown_sec = 1800.0
    else:
        m_retry = re.search(r"retry\s+in\s+(\d+(?:\.\d+)?)s", body_l)
        if m_retry:
            cooldown_sec = min(180.0, max(30.0, float(m_retry.group(1)) + 5.0))
        else:
            cooldown_sec = 600.0
    now_ts = time.time()
    with _GEMINI_MODEL_LOCK:
        _GEMINI_COOLDOWN_UNTIL[norm] = now_ts + cooldown_sec
        if _norm_gemini_model_id(_LAST_GOOD_GEMINI_MODEL) == norm:
            _LAST_GOOD_GEMINI_MODEL = ""


def call_gemini_generate(
    data_dir: Path,
    sys_inst: str,
    prompt_text: str,
    temperature: float = 0.4,
    response_mime_type: str | None = None,
    prefer_pro: bool = False,
    allow_weak_fallback: bool = True,
    timeout_sec: int = 75,
) -> tuple[str, str]:
    """Call Gemini API with automatic model discovery/fallback and per-model 429 cooldown. Returns (text, model_name)."""
    global _LAST_GOOD_GEMINI_MODEL
    import urllib.request
    import urllib.error

    api_key, configured_model = load_gemini_config(data_dir)
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY_NOT_SET")

    gen_cfg: dict[str, Any] = {"temperature": temperature}
    if response_mime_type:
        gen_cfg["responseMimeType"] = response_mime_type

    req_body = json.dumps({
        "systemInstruction": {"parts": [{"text": sys_inst}]},
        "contents": [{"parts": [{"text": prompt_text}]}],
        "generationConfig": gen_cfg,
    }).encode("utf-8")

    def _call_one(model_id: str) -> dict[str, Any]:
        m_name = model_id if model_id.startswith("models/") else f"models/{model_id}"
        req_url = f"https://generativelanguage.googleapis.com/v1beta/{m_name}:generateContent"
        g_req = urllib.request.Request(
            req_url,
            data=req_body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
        )
        with urllib.request.urlopen(g_req, timeout=timeout_sec) as g_res:
            return json.loads(g_res.read().decode("utf-8"))

    now_ts = time.time()
    with _GEMINI_MODEL_LOCK:
        cached_good = _LAST_GOOD_GEMINI_MODEL
        active_cooldowns = {k for k, until in _GEMINI_COOLDOWN_UNTIL.items() if until > now_ts}

    # Do not let a temporary fallback to a weak/lite model stick forever once strong models' 429 cooldown expires
    cached_is_weak = bool(cached_good) and (
        "lite" in cached_good.lower() or "2.0-flash" in cached_good.lower()
    )
    if prefer_pro:
        raw_candidates = [
            "gemini-3.1-pro-preview",
            "gemini-3-pro-preview",
            "gemini-2.5-pro",
            configured_model if (configured_model and "pro" in configured_model.lower()) else None,
            "gemini-3-flash-preview",
            "gemini-2.5-flash",
            configured_model if (configured_model and "lite" not in configured_model.lower() and "2.0-flash" not in configured_model.lower()) else None,
        ]
        if allow_weak_fallback:
            raw_candidates.extend([
                "gemini-3.5-flash-lite",
                "gemini-3.1-flash-lite",
                "gemini-2.5-flash-lite",
                "gemini-2.0-flash",
            ])
    else:
        raw_candidates = [
            None if cached_is_weak else cached_good,
            configured_model,
            "gemini-3.1-pro-preview",
            "gemini-2.5-pro",
            "gemini-3-flash-preview",
            "gemini-2.5-flash",
            cached_good if cached_is_weak else None,
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-2.5-flash-lite",
            "gemini-2.0-flash",
            "gemini-2.0-flash-lite",
        ]
    candidates_models = list(dict.fromkeys(_norm_gemini_model_id(m) for m in raw_candidates if m))

    g_json = None
    used_model = ""
    last_err = None
    saw_429 = False
    tried_models: set[str] = set()

    for m_id in candidates_models:
        if m_id in active_cooldowns:
            saw_429 = True
            tried_models.add(m_id)
            continue
        tried_models.add(m_id)
        try:
            g_json = _call_one(m_id)
            used_model = m_id
            with _GEMINI_MODEL_LOCK:
                _LAST_GOOD_GEMINI_MODEL = m_id
                _GEMINI_COOLDOWN_UNTIL.pop(m_id, None)
            break
        except urllib.error.HTTPError as he:
            err_body = he.read().decode("utf-8", errors="replace")
            last_err = f"HTTP {he.code}: {err_body[:400]}"
            if he.code == 429:
                saw_429 = True
                _mark_gemini_model_429(m_id, err_body)
                active_cooldowns.add(m_id)
            if he.code not in (400, 403, 404, 429, 500, 502, 503, 504):
                raise ValueError(last_err)
        except (urllib.error.URLError, TimeoutError, OSError) as ue:
            last_err = f"Network/Timeout: {ue}"

    if g_json is None:
        try:
            list_req = urllib.request.Request(
                "https://generativelanguage.googleapis.com/v1beta/models",
                headers={"x-goog-api-key": api_key},
            )
            with urllib.request.urlopen(list_req, timeout=15) as lr:
                m_list = json.loads(lr.read().decode("utf-8")).get("models") or []
            non_text_tokens = ("tts", "image", "audio", "live", "embedding", "robotics", "computer-use", "vision", "aqa")
            avail = []
            for m in m_list:
                raw_name = str(m.get("name") or "")
                nl = raw_name.lower()
                norm_name = _norm_gemini_model_id(raw_name)
                if (
                    norm_name
                    and norm_name not in tried_models
                    and norm_name not in active_cooldowns
                    and "generateContent" in (m.get("supportedGenerationMethods") or [])
                    and "gemini" in nl
                    and not any(tok in nl for tok in non_text_tokens)
                ):
                    avail.append(norm_name)

            def _ver_key(name: str) -> tuple[int, str]:
                nl = name.lower()
                m_ver = re.search(r"gemini-(\d+(?:\.\d+)?)", nl)
                ver_num = int(float(m_ver.group(1)) * 100) if m_ver else 0
                return (-ver_num, nl)

            pro_models = sorted([n for n in avail if "pro" in n.lower() and "lite" not in n.lower()], key=_ver_key)
            flash_models = sorted([n for n in avail if "flash" in n.lower() and "lite" not in n.lower()], key=_ver_key)
            lite_models = sorted([n for n in avail if "lite" in n.lower()], key=_ver_key)
            other_models = sorted(
                [n for n in avail if n not in pro_models and n not in flash_models and n not in lite_models],
                key=_ver_key,
            )
            # Tier-balanced discovery: ensure Flash-Lite is always tried when Pro/Flash quotas are exhausted
            if allow_weak_fallback:
                balanced_fallback = pro_models[:3] + flash_models[:4] + lite_models[:4] + other_models[:2]
            else:
                strong_flash = [n for n in flash_models if "2.0-flash" not in n.lower()]
                balanced_fallback = pro_models[:4] + strong_flash[:3]

            for m_id in balanced_fallback:
                tried_models.add(m_id)
                try:
                    g_json = _call_one(m_id)
                    used_model = m_id
                    with _GEMINI_MODEL_LOCK:
                        _LAST_GOOD_GEMINI_MODEL = m_id
                        _GEMINI_COOLDOWN_UNTIL.pop(m_id, None)
                    break
                except urllib.error.HTTPError as he2:
                    err_body2 = he2.read().decode("utf-8", errors="replace")
                    last_err = f"HTTP {he2.code}: {err_body2[:400]}"
                    if he2.code == 429:
                        saw_429 = True
                        _mark_gemini_model_429(m_id, err_body2)
                except (urllib.error.URLError, TimeoutError, OSError) as ue2:
                    last_err = f"Network/Timeout: {ue2}"
        except Exception as le:
            last_err = f"{last_err or ''} / listModels: {le}"

    if g_json is None:
        if saw_429:
            raise ValueError(
                "Gemini API の無料枠上限（HTTP 429）に達しました（Pro / Flash / Flash-Lite いずれも上限または制限中）。"
                "しばらく時間をおくか、Google AI Studio (https://ai.dev/rate-limit) で使用量をご確認ください。"
                + (f" / 詳細: {last_err}" if last_err else "")
            )
        raise ValueError(last_err or "利用可能なGeminiモデルが見つかりませんでした。")

    cands = g_json.get("candidates") or []
    parts = (((cands[0] if cands else {}).get("content") or {}).get("parts") or [])
    text = "\n".join(str(p.get("text") or "") for p in parts if p.get("text") and not p.get("thought")).strip()
    return text, used_model


_CONTEST_AUTO_REVIEW_ACTIVE: set[str] = set()
_CONTEST_AUTO_REVIEW_LOCK = threading.Lock()


def run_contest_problem_reviews(
    cfg: ServerConfig,
    cid: str,
    target_pids: list[str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """コンテスト終了後に各問題の提出コードを自動取得し、問題ごとのAIコードレビューを生成して data/contest_reviews.json に保存する。"""
    cid_l = str(cid or "").strip().lower()
    if not cid_l:
        return {"ok": False, "error": "contest_id が空です", "reviewed_count": 0, "problem_reviews": {}}

    api_key, _ = load_gemini_config(cfg.data_dir)
    if not api_key:
        return {"ok": False, "error": "GEMINI_API_KEY が未設定です", "reviewed_count": 0, "problem_reviews": {}}

    with _CONTEST_AUTO_REVIEW_LOCK:
        if cid_l in _CONTEST_AUTO_REVIEW_ACTIVE:
            return {"ok": True, "already_running": True, "reviewed_count": 0, "problem_reviews": {}}
        _CONTEST_AUTO_REVIEW_ACTIVE.add(cid_l)

    try:
        catalog, _stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
        subs_path = cfg.cache_dir / f"submissions_{cfg.user}.json"
        subs_list = coach_cli.load_json(subs_path) if subs_path.exists() else []
        if not isinstance(subs_list, list):
            subs_list = []

        by_pid: dict[str, list[dict[str, Any]]] = {}
        for s in subs_list:
            if not isinstance(s, dict):
                continue
            scid = str(s.get("contest_id") or "").strip().lower()
            pid = str(s.get("problem_id") or "").strip().lower()
            if not pid:
                continue
            if scid == cid_l or pid.startswith(cid_l + "_"):
                by_pid.setdefault(pid, []).append(s)

        t_filter = {str(x).strip().lower() for x in (target_pids or []) if str(x).strip()}
        pids = sorted(by_pid.keys())
        if t_filter:
            pids = [p for p in pids if p in t_filter]

        with STATE_LOCK:
            reviews = coach_cli.load_contest_reviews(cfg.data_dir)
            c_rec = reviews.get(cid_l) if isinstance(reviews.get(cid_l), dict) else {}
            existing_pr = dict(c_rec.get("problem_reviews") or {})

        reviewed_count = 0
        errors: dict[str, str] = {}
        review_sys = (
            "あなたはAtCoder青〜黄を目指す競プロ中上級者向けの専属コードレビュアーです。\n"
            "コンテスト終了後の提出コードを問題ごとに簡潔かつ濃密にレビューし、必ず指定JSONのみを出力してください。\n"
            "抽象論は禁止。アルゴリズム選択・計算量・コーナーケース・より簡潔な実装や別解・バグ原因を具体的に書いてください。\n"
            "重要ルール: 提出結果が AC のコードに対して『このコードは誤り/WAになる』と誤った反例を捏造したり、問題条件（例: 同時刻移動か別時刻移動か等）を勝手に読み替えたりしないこと。ACコードは『問題文の厳密な条件のもとで正解している』前提で検証し、計算量・エッジケース・実装の簡潔化や別解を提案すること。"
        )

        weakness_synced = 0
        def _is_real_sid(val) -> bool:
            try:
                v = int(val or 0)
                return 0 < v < 1_000_000_000_000
            except Exception:
                return False

        def _fetch_code_safe(url_s: str) -> str:
            if not url_s:
                return ""
            try:
                html_txt = coach_cli.rate_limited_get_text(url_s)
                ext = coach_cli.extract_submission_code_from_html(html_txt)
                return ext if (ext and ext.strip()) else ""
            except Exception:
                return ""

        review_jobs: list[dict[str, Any]] = []
        for pid in pids:
            if not force and pid in existing_pr and isinstance(existing_pr[pid], dict) and existing_pr[pid].get("improvements"):
                continue

            psubs = sorted(by_pid[pid], key=lambda x: int(x.get("epoch_second") or 0))
            ac_subs = [x for x in psubs if str(x.get("result") or "") == "AC"]
            non_ce = [x for x in psubs if str(x.get("result") or "") != "CE"]
            first_ac = ac_subs[0] if ac_subs else None
            first_ac_ep = int(first_ac.get("epoch_second") or 0) if first_ac else 10**18
            wa_before_ac = [
                x for x in non_ce
                if str(x.get("result") or "") != "AC" and int(x.get("epoch_second") or 0) <= first_ac_ep
            ]
            wa_all = [x for x in non_ce if str(x.get("result") or "") != "AC"]

            wa_to_ac = bool(first_ac and wa_before_ac)
            unsolved_wa = bool(not first_ac and non_ce)
            chosen = first_ac if first_ac else (non_ce[-1] if non_ce else psubs[-1])
            sid = chosen.get("id")
            verdict = str(chosen.get("result") or "")
            sub_url = f"https://atcoder.jp/contests/{cid_l}/submissions/{sid}" if _is_real_sid(sid) else ""

            wa_sub = wa_before_ac[-1] if wa_to_ac else (wa_all[-1] if unsolved_wa else None)
            wa_sid = wa_sub.get("id") if wa_sub else None
            wa_verdict = str(wa_sub.get("result") or "") if wa_sub else ""
            wa_sub_url = f"https://atcoder.jp/contests/{cid_l}/submissions/{wa_sid}" if _is_real_sid(wa_sid) else ""

            code = _fetch_code_safe(sub_url)
            code_fetched = bool(code)
            wa_code = ""
            if wa_to_ac and wa_sub_url and wa_sub_url != sub_url:
                wa_code = _fetch_code_safe(wa_sub_url)

            p_meta = catalog.get(pid) or {}
            p_title = str(p_meta.get("title") or pid)
            p_diff = p_meta.get("difficulty")
            p_url = str(p_meta.get("url") or f"https://atcoder.jp/contests/{cid_l}/tasks/{pid}")
            stmt_txt = ""
            ed_txt = ""
            try:
                ml_tf = cfg.cache_dir / "diff_ml_texts" / f"{re.sub(r'[^a-zA-Z0-9_-]', '', pid)}.json"
                if ml_tf.exists():
                    ml_rec = json.loads(ml_tf.read_text(encoding="utf-8"))
                    stmt_txt = str(ml_rec.get("statement") or "")[:2400]
                    ed_txt = str(ml_rec.get("editorial") or "")[:900]
                elif p_url:
                    stmt_txt = fetch_problem_statement_excerpt(p_url, max_chars=2400, cache_dir=cfg.cache_dir, problem_id=pid)
            except Exception:
                pass

            compact_main = compact_cpp_code(code, max_len=9000) if code.strip() else ""
            compact_wa = compact_cpp_code(wa_code, max_len=6000) if wa_code.strip() else ""
            wa_cnt = len(wa_before_ac) if first_ac else len(wa_all)
            outcome_label = (
                f"WA→AC（{wa_cnt}回の非AC[{wa_verdict}]を経てAC）" if wa_to_ac
                else (f"未AC（最終結果: {verdict} / 非AC {wa_cnt}回）" if unsolved_wa else "一発AC")
            )
            prompt_txt = (
                f"コンテスト: {cid_l.upper()} / 問題ID: {pid} ({p_title})\n"
                f"Difficulty: {p_diff if p_diff is not None else '不明'} / 結果区分: {outcome_label}\n"
                f"問題概要:\n{stmt_txt or '(取得なし)'}\n"
                f"解説概要:\n{ed_txt or '(取得なし)'}\n"
            )
            if wa_to_ac:
                prompt_txt += "\n【重要】この問題はWA/TLE等を出した後に修正してACしています。WAコードとACコードの差分から、何がバグ・考察漏れだったか、なぜ修正で通ったか、今後の学習で何を定着させるべきかを重点的に分析してください。\n"
                if compact_wa:
                    prompt_txt += f"\nAC直前の非ACコード ({wa_verdict}):\n```cpp\n{compact_wa}\n```\n"
                if compact_main:
                    prompt_txt += f"\n最終ACコード:\n```cpp\n{compact_main}\n```\n"
            elif unsolved_wa:
                prompt_txt += f"\n【重要】この問題は提出したものの本番中にACできませんでした（結果: {verdict}）。提出コードの誤り・考察漏れ・コーナーケース・計算量ボトルネックを具体的に特定し、どう直せばACできるかと今後の学習テーマを示してください。\n"
                if compact_main:
                    prompt_txt += f"\n未AC提出コード ({verdict}):\n```cpp\n{compact_main}\n```\n"
            else:
                if compact_main:
                    prompt_txt += f"\n提出コード (AC):\n```cpp\n{compact_main}\n```\n"
                else:
                    prompt_txt += "\n※提出コードは取得できなかったため、結果・問題特性から改善ポイントと別解を簡潔に解説してください。\n"

            prompt_txt += (
                "\n以下のJSONオブジェクト1つのみ返してください:\n"
                "- cause_tags: 配列（[\"特に無し\", \"考察漏れ\", \"実装バグ\", \"コーナーケース\", \"時間配分\"] から1〜2個。一発ACで綺麗に通せていれば [\"特に無し\"]）\n"
                "- wa_cause_analysis: 文字列（WA→ACや未ACの場合、WA/TLE/REの根本原因・修正点・今後の学習に活かす具体的ポイントを150〜350文字で記述。一発ACで特段の詰まりが無ければ空文字でも可）\n"
                "- summary_good: 文字列（良かった点・実装方針の評価を100〜220文字で具体的に）\n"
                "- improvements: 文字列（改善ポイント・潜在バグ/コーナーケース・より簡潔な別解や計算量改善を200〜450文字で具体的に）\n"
                "- one_line_lesson: 文字列（次回コンテスト・今後の精進に活かす具体的かつ再現性のある1行教訓）\n"
            )
            review_jobs.append({
                "pid": pid,
                "p_title": p_title,
                "p_diff": p_diff,
                "p_url": p_url,
                "verdict": verdict,
                "wa_cnt": wa_cnt,
                "wa_to_ac": wa_to_ac,
                "unsolved_wa": unsolved_wa,
                "wa_verdict": wa_verdict,
                "sid": sid,
                "sub_url": sub_url,
                "wa_sub_url": wa_sub_url,
                "code_fetched": code_fetched,
                "wa_code": wa_code,
                "first_ac": first_ac,
                "outcome_label": outcome_label,
                "prompt_txt": prompt_txt,
            })

        def _exec_one_review(job: dict[str, Any]) -> tuple[str, dict[str, Any] | None, str | None]:
            try:
                raw_txt, used_model = call_gemini_generate(
                    cfg.data_dir,
                    review_sys,
                    job["prompt_txt"],
                    temperature=0.35,
                    response_mime_type="application/json",
                )
                cleaned = raw_txt.strip()
                if cleaned.startswith("```"):
                    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
                    cleaned = re.sub(r"\s*```$", "", cleaned)
                ai_obj = json.loads(cleaned)
                if not isinstance(ai_obj, dict):
                    return job["pid"], None, "AI応答がJSON形式ではありませんでした"
                return job["pid"], {"ai_obj": ai_obj, "used_model": used_model, "job": job}, None
            except Exception as exc_p:
                return job["pid"], None, str(exc_p)

        from concurrent.futures import ThreadPoolExecutor
        max_w = min(3, max(1, len(review_jobs)))
        results_list: list[tuple[str, dict[str, Any] | None, str | None]] = []
        if len(review_jobs) == 1:
            results_list = [_exec_one_review(review_jobs[0])]
        elif len(review_jobs) > 1:
            with ThreadPoolExecutor(max_workers=max_w) as pool:
                results_list = list(pool.map(_exec_one_review, review_jobs))

        for pid, ok_payload, err_msg in results_list:
            if err_msg or not ok_payload:
                errors[pid] = err_msg or "レビュー生成に失敗しました"
                continue
            ai_obj = ok_payload["ai_obj"]
            used_model = ok_payload["used_model"]
            job = ok_payload["job"]
            valid_causes = {"特に無し", "考察漏れ", "実装バグ", "コーナーケース", "時間配分"}
            c_tags = [t for t in (ai_obj.get("cause_tags") or []) if t in valid_causes] or ["特に無し"]
            wa_analysis = str(ai_obj.get("wa_cause_analysis") or "").strip()
            lesson = str(ai_obj.get("one_line_lesson") or "").strip()
            synced_to_weakness = False
            wa_to_ac = job["wa_to_ac"]
            unsolved_wa = job["unsolved_wa"]
            rec = {
                "problem_id": pid,
                "title": job["p_title"],
                "verdict": job["verdict"],
                "wa_count": job["wa_cnt"],
                "wa_to_ac": wa_to_ac,
                "unsolved_wa": unsolved_wa,
                "wa_verdict": job["wa_verdict"],
                "submission_id": str(job["sid"] or ""),
                "submission_url": job["sub_url"],
                "wa_submission_url": job["wa_sub_url"] if wa_to_ac else "",
                "code_fetched": job["code_fetched"],
                "wa_code_fetched": bool(job["wa_code"]),
                "cause_tags": c_tags,
                "wa_cause_analysis": wa_analysis,
                "summary_good": str(ai_obj.get("summary_good") or "").strip(),
                "improvements": str(ai_obj.get("improvements") or "").strip(),
                "one_line_lesson": lesson,
                "model": used_model,
                "reviewed_at": datetime.now(coach_cli.JST).strftime("%Y-%m-%d %H:%M JST"),
            }
            with STATE_LOCK:
                if wa_to_ac or unsolved_wa:
                    st_path = cfg.data_dir / "dashboard_state.json"
                    if st_path.exists():
                        st_obj = coach_cli.load_json(st_path)
                        wlogs = st_obj.setdefault("weakness_logs", [])
                        log_tags = [t for t in c_tags if t != "特に無し"] or (["実装バグ"] if wa_to_ac else ["考察漏れ"])
                        memo_txt = wa_analysis or rec["improvements"]
                        existing_w = next((w for w in wlogs if str(w.get("problem_id") or "").lower() == pid), None)
                        if existing_w is not None:
                            existing_w["tags"] = log_tags
                            existing_w["memo"] = f"[{cid_l.upper()} {job['outcome_label']}] {memo_txt}"[:800]
                            if lesson:
                                existing_w["prevention"] = lesson[:300]
                            existing_w["status"] = "AC済" if job["first_ac"] else "Attempted"
                        else:
                            wlogs.insert(0, {
                                "id": f"wl-{cid_l}-{pid}",
                                "problem_id": pid,
                                "title": job["p_title"],
                                "difficulty": job["p_diff"],
                                "color": coach_cli.diff_color_label(job["p_diff"]),
                                "url": job["p_url"],
                                "status": "AC済" if job["first_ac"] else "Attempted",
                                "tags": log_tags,
                                "memo": f"[{cid_l.upper()} {job['outcome_label']}] {memo_txt}"[:800],
                                "prevention": lesson[:300],
                            })
                        st_obj["updated_at_jst"] = datetime.now(coach_cli.JST).strftime("%Y-%m-%d %H:%M:%S JST")
                        coach_cli.save_json(st_path, st_obj)
                        synced_to_weakness = True
                        weakness_synced += 1

                rec["synced_to_weakness"] = synced_to_weakness
                existing_pr[pid] = rec
                reviewed_count += 1
                reviews = coach_cli.load_contest_reviews(cfg.data_dir)
                cur_c = dict(reviews.get(cid_l) or {})
                pr_map = dict(cur_c.get("problem_reviews") or {})
                pr_map[pid] = rec
                cur_c["problem_reviews"] = pr_map
                cur_c["updated_at"] = datetime.now(coach_cli.JST).strftime("%Y-%m-%d %H:%M:%S JST")
                reviews[cid_l] = cur_c
                coach_cli.save_contest_reviews(cfg.data_dir, reviews)

        if reviewed_count > 0:
            with STATE_LOCK:
                refresh_bundle_and_standalone(cfg, None)
        return {
            "ok": True,
            "contest_id": cid_l,
            "reviewed_count": reviewed_count,
            "weakness_synced_count": weakness_synced,
            "total_submitted_problems": len(pids),
            "problem_reviews": existing_pr,
            "errors": errors,
        }
    finally:
        with _CONTEST_AUTO_REVIEW_LOCK:
            _CONTEST_AUTO_REVIEW_ACTIVE.discard(cid_l)


def make_handler(cfg: CoachAppConfig) -> type[BaseHTTPRequestHandler]:
    class CoachRequestHandler(BaseHTTPRequestHandler):
        def _send_cors_headers(self) -> None:
            origin = (self.headers.get("Origin") or "").strip()
            if origin.lower().startswith("chrome-extension://"):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, html_path: Path) -> None:
            if not html_path.exists():
                self._send_json({"error": f"File not found: {html_path}"}, HTTPStatus.NOT_FOUND)
                return
            raw = html_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _verify_local_request(self, require_post_guard: bool = False) -> bool:
            """Protect local APIs against CSRF and DNS Rebinding attacks."""
            host = (self.headers.get("Host") or "").strip().lower()
            if host not in cfg.allowed_hosts:
                self._send_json(
                    {"error": f"Forbidden: invalid Host header ({host or 'empty'})."},
                    HTTPStatus.FORBIDDEN,
                )
                return False

            origin = (self.headers.get("Origin") or "").strip().lower()
            is_ext_origin = origin.startswith("chrome-extension://")
            if origin and not is_ext_origin and origin not in cfg.allowed_origins:
                self._send_json(
                    {"error": f"Forbidden: invalid Origin header ({origin})."},
                    HTTPStatus.FORBIDDEN,
                )
                return False

            sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_fetch_site == "cross-site" and not is_ext_origin and (require_post_guard or self.path.startswith("/api/")):
                self._send_json(
                    {"error": "Forbidden: cross-site request blocked."},
                    HTTPStatus.FORBIDDEN,
                )
                return False

            if require_post_guard:
                if self.headers.get("X-Coach-Request") != "1":
                    self._send_json(
                        {"error": "Forbidden: missing X-Coach-Request header."},
                        HTTPStatus.FORBIDDEN,
                    )
                    return False

            return True

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0:
                return {}
            if length > 15 * 1024 * 1024:
                raise ValueError("Request body too large (max 15MB).")
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object.")
            return data

        def do_OPTIONS(self) -> None:  # noqa: N802
            if not self._verify_local_request(require_post_guard=False):
                return
            self.send_response(HTTPStatus.NO_CONTENT)
            self._send_cors_headers()
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Coach-Request")
            self.send_header("Access-Control-Max-Age", "600")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            if not self._verify_local_request(require_post_guard=False):
                return
            parsed = urlparse(self.path)
            path = parsed.path

            if path in {"/", "/index.html"}:
                self._send_html(coach_cli.WEB_INDEX_PATH)
                return

            if path == "/api/health":
                self._send_json({
                    "ok": True,
                    "user": cfg.user,
                    "pid": os.getpid(),
                    "boot_id": cfg.boot_id,
                    "api_version": "2.30.1",
                    "capabilities": ["focus_mode", "auto_sync", "quick_review", "pending_requests", "closing_ritual"],
                })
                return

            if path == "/api/system/vscode_config":
                cfg_file = cfg.data_dir / "vscode_config.json"
                data = {"workspace_dir": str(coach_cli.REPO_ROOT / "workspace")}
                if cfg_file.exists():
                    try:
                        loaded = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
                        if isinstance(loaded, dict) and loaded.get("workspace_dir"):
                            data["workspace_dir"] = str(loaded["workspace_dir"])
                    except Exception:
                        pass
                self._send_json(data)
                return

            if path == "/api/requests":
                try:
                    with STATE_LOCK:
                        reqs = coach_cli.load_pending_requests(cfg.data_dir)
                    self._send_json({
                        "pending_requests": reqs,
                        "pending_count": sum(1 for x in reqs if x.get("status") == "pending"),
                    })
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path == "/api/data":
                try:
                    with STATE_LOCK:
                        bundle = load_or_build_bundle(cfg)
                    self._send_json(bundle)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path == "/api/fetch_submission":
                if not self._verify_local_request(require_post_guard=True):
                    return
                try:
                    qs = parse_qs(parsed.query)
                    sub_url = (qs.get("url") or [""])[0].strip()
                    p_url = urlparse(sub_url)
                    if p_url.scheme != "https" or p_url.hostname != "atcoder.jp" or "/submissions/" not in p_url.path:
                        self._send_json(
                            {"error": "有効な AtCoder 提出URL（https://atcoder.jp/contests/.../submissions/...）を指定してください。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    html_text = coach_cli.rate_limited_get_text(sub_url)
                    code = coach_cli.extract_submission_code_from_html(html_text)
                    if code is None:
                        self._send_json(
                            {
                                "found": False,
                                "error": "提出コードを取得できませんでした（セッション期限切れの可能性があります。WSLの ~/.atcoder_session を更新してください）。",
                            },
                            HTTPStatus.BAD_GATEWAY,
                        )
                        return
                    self._send_json({"found": True, "url": sub_url, "code": code})
                except Exception as exc:
                    self._send_json({"found": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path == "/api/submission_code_by_problem":
                if not self._verify_local_request(require_post_guard=True):
                    return
                try:
                    qs = parse_qs(parsed.query)
                    pid = (qs.get("problem_id") or [""])[0].strip().lower()
                    if not pid:
                        self._send_json({"found": False, "error": "problem_id が必要です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    subs_path = cfg.cache_dir / f"submissions_{cfg.user}.json"
                    subs_list = coach_cli.load_json(subs_path) if subs_path.exists() else []
                    matched = [
                        s for s in (subs_list if isinstance(subs_list, list) else [])
                        if isinstance(s, dict) and str(s.get("problem_id") or "").strip().lower() == pid
                    ]
                    if not matched:
                        self._send_json({"found": False, "error": f"{pid} の提出履歴が見つかりません。"})
                        return
                    matched.sort(key=lambda x: int(x.get("epoch_second") or 0))
                    def _is_real_sid(rec):
                        try:
                            v = int(rec.get("id") or 0)
                            return 0 < v < 1_000_000_000_000
                        except Exception:
                            return False
                    real_matched = [x for x in matched if _is_real_sid(x)]
                    if not real_matched:
                        self._send_json({
                            "found": False,
                            "error": "有効なAtCoder提出IDがキャッシュにありません（仮IDのみ）。右上の「同期」またはAtCoder提出一覧からの再取り込みを行ってください。",
                        })
                        return
                    ac_subs = [x for x in real_matched if str(x.get("result") or "") == "AC"]
                    non_ce = [x for x in real_matched if str(x.get("result") or "") != "CE"]
                    chosen = ac_subs[-1] if ac_subs else (non_ce[-1] if non_ce else real_matched[-1])
                    cid = str(chosen.get("contest_id") or (pid.split("_")[0] if "_" in pid else "")).strip().lower()
                    sid = chosen.get("id")
                    verdict = str(chosen.get("result") or "")
                    if not cid or not sid:
                        self._send_json({"found": False, "error": "提出IDが特定できませんでした。"})
                        return
                    sub_url = f"https://atcoder.jp/contests/{cid}/submissions/{sid}"
                    html_text = coach_cli.rate_limited_get_text(sub_url)
                    code = coach_cli.extract_submission_code_from_html(html_text)
                    if not code:
                        self._send_json({
                            "found": False,
                            "url": sub_url,
                            "verdict": verdict,
                            "error": "AtCoderから提出コードを取得できませんでした（セッション期限切れの可能性があります）。",
                        })
                        return
                    self._send_json({
                        "found": True,
                        "url": sub_url,
                        "verdict": verdict,
                        "submission_id": str(sid),
                        "code": code,
                    })
                except Exception as exc:
                    self._send_json({"found": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path == "/api/local_code":
                if not self._verify_local_request(require_post_guard=True):
                    return
                try:
                    qs = parse_qs(parsed.query)
                    pid = (qs.get("problem") or [""])[0].strip()
                    if not pid:
                        self._send_json({"error": "`problem` parameter is required."}, HTTPStatus.BAD_REQUEST)
                        return
                    res = coach_cli.find_local_submission_code(pid)
                    self._send_json(res)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path == "/api/review_queue":
                try:
                    with STATE_LOCK:
                        rq = coach_cli.load_review_queue(cfg.data_dir)
                    self._send_json(
                        {
                            "review_queue": rq,
                            "pending_count": sum(1 for x in rq if x.get("status") == "pending"),
                            "reviewed_count": sum(1 for x in rq if x.get("status") == "reviewed"),
                        }
                    )
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path == "/api/daily":
                try:
                    qs = parse_qs(parsed.query)
                    mode = (qs.get("mode") or ["standard"])[0].strip()
                    focus = coach_cli.normalize_focus_mode((qs.get("focus") or ["balanced"])[0])
                    with STATE_LOCK:
                        catalog, stats, submissions, _contests = coach_cli.load_cached_full_state(cfg.user, cfg.cache_dir)
                        state = coach_cli.load_or_init_dashboard_state(cfg.data_dir, cfg.user, catalog, stats)
                        rq = coach_cli.load_review_queue(cfg.data_dir)
                        dp = coach_cli.generate_daily_plan(
                            cfg.data_dir, catalog, submissions, stats, state, rq, mode=mode, focus=focus, force_regenerate=False
                        )
                    self._send_json(dp)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path == "/api/patterns":
                try:
                    with STATE_LOCK:
                        patterns = coach_cli.load_pattern_book(cfg.data_dir)
                    self._send_json({"pattern_book": patterns})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path == "/api/vcon/history":
                try:
                    with STATE_LOCK:
                        history = coach_cli.load_vcon_history(cfg.data_dir)
                        analytics = coach_cli.compute_vcon_analytics(history)
                    self._send_json({"history": history, "analytics": analytics})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path == "/api/similar":
                try:
                    qs = parse_qs(parsed.query)
                    problem_id = (qs.get("problem") or [None])[0]
                    diff_raw = (qs.get("diff") or [None])[0]
                    band_filter = (qs.get("band") or [None])[0]
                    tag_filter = (qs.get("tag") or [None])[0]
                    diff_range = int((qs.get("range") or ["150"])[0])
                    limit = int((qs.get("limit") or ["12"])[0])
                    all_contests = (qs.get("all_contests") or ["0"])[0] in {"1", "true", "yes"}
                    attempted_first = (qs.get("attempted_first") or ["0"])[0] in {"1", "true", "yes"}
                    include_ac = (qs.get("include_ac") or ["0"])[0] in {"1", "true", "yes"}

                    target_diff = int(diff_raw) if (diff_raw is not None and diff_raw != "") else None
                    if not problem_id and target_diff is None:
                        self._send_json(
                            {"error": "Specify either `problem` or `diff` query parameter."},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return

                    catalog, stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                    problem_tags = coach_cli.load_merged_problem_tags(cfg.data_dir)
                    payload = coach_cli.find_similar_problems(
                        catalog=catalog,
                        stats=stats,
                        problem_id=problem_id,
                        target_diff=target_diff,
                        band_filter=band_filter,
                        diff_range=diff_range,
                        limit=limit,
                        all_contests=all_contests,
                        attempted_first=attempted_first,
                        problem_tags=problem_tags,
                        tag_filter=tag_filter,
                        include_ac=include_ac,
                    )
                    self._send_json(payload)
                except (KeyError, ValueError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            self._send_json({"error": f"Not found: {path}"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            if not self._verify_local_request(require_post_guard=True):
                return
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/sync":
                if not SYNC_LOCK.acquire(blocking=False):
                    self._send_json(
                        {"error": "同期処理がすでに実行中です。少しお待ちください。"},
                        HTTPStatus.CONFLICT,
                    )
                    return
                try:
                    with STATE_LOCK:
                        _summary, bundle = coach_cli.run_sync_pipeline(
                            user=cfg.user,
                            cache_dir=cfg.cache_dir,
                            data_dir=cfg.data_dir,
                            offline=False,
                        )
                    self._send_json(bundle)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                finally:
                    SYNC_LOCK.release()
                return

            if path == "/api/sync/quick":
                if not SYNC_LOCK.acquire(blocking=False):
                    self._send_json({"ok": True, "skipped": True, "reason": "sync_in_progress"})
                    return
                try:
                    with STATE_LOCK:
                        prev_ac: set[str] = set()
                        try:
                            _cat, prev_stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                            prev_ac = set((prev_stats.get("ac_problems") or {}).keys())
                        except Exception:
                            prev_ac = set()
                        summary, bundle = coach_cli.run_sync_pipeline(
                            user=cfg.user,
                            cache_dir=cfg.cache_dir,
                            data_dir=cfg.data_dir,
                            offline=False,
                        )
                        try:
                            _cat2, new_stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                            new_ac = set((new_stats.get("ac_problems") or {}).keys())
                            newly_ac = sorted(new_ac - prev_ac) if prev_ac else []
                        except Exception:
                            newly_ac = []
                        payload = dict(bundle)
                        payload["newly_ac_problems"] = newly_ac
                        payload["added_submissions"] = summary.get("added_submissions", 0)
                    self._send_json(payload)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                finally:
                    SYNC_LOCK.release()
                return

            if path == "/api/sync_push":
                if not SYNC_LOCK.acquire(blocking=False):
                    self._send_json(
                        {"error": "同期処理がすでに実行中です。少しお待ちください。"},
                        HTTPStatus.CONFLICT,
                    )
                    return
                try:
                    with STATE_LOCK:
                        _summary, bundle = coach_cli.run_sync_pipeline(
                            user=cfg.user,
                            cache_dir=cfg.cache_dir,
                            data_dir=cfg.data_dir,
                            offline=False,
                        )
                        publish = coach_cli.git_publish_dashboard()
                    resp_payload = dict(bundle)
                    resp_payload["publish"] = publish
                    self._send_json(resp_payload)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                finally:
                    SYNC_LOCK.release()
                return

            if path == "/api/review/analyze":
                try:
                    body = self._read_json_body()
                    pid = str(body.get("problem_id") or "").strip().lower()
                    code = str(body.get("code") or "")
                    include_similar = bool(body.get("include_similar", False))
                    if not code.strip() and not pid:
                        self._send_json({"error": "問題IDまたは解析するC++コードを入力してください。"}, HTTPStatus.BAD_REQUEST)
                        return

                    catalog, stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                    p_meta = catalog.get(pid) if pid else None
                    if code.strip():
                        analysis = coach_cli.analyze_cpp_for_review(code, problem_meta=p_meta)
                    else:
                        analysis = {
                            "user_comments": [],
                            "user_comments_formatted": [],
                            "suggest_similar": True,
                            "draft_feedback": {
                                "cause_tags": ["特に無し"],
                                "comment_reply": "",
                                "why_wa_tle": "",
                                "library_suggestion": "",
                                "one_line_lesson": "",
                            },
                        }

                    api_key, _ = load_gemini_config(cfg.data_dir)
                    analysis["ai_used"] = False
                    if api_key:
                        try:
                            p_title = (p_meta or {}).get("title") or pid
                            p_diff = (p_meta or {}).get("difficulty")
                            p_url = (p_meta or {}).get("url") or (f"https://atcoder.jp/contests/{pid.split('_')[0]}/tasks/{pid}" if "_" in pid else "")
                            comments_txt = "\n".join(analysis.get("user_comments_formatted") or []) or "(コード内コメントなし)"
                            static_why = ((analysis.get("draft_feedback") or {}).get("why_wa_tle") or "").strip()
                            compact = compact_cpp_code(code, max_len=12000) if code.strip() else ""

                            review_sys = (
                                "あなたはAtCoderの競技プログラミング専属コーチ（青〜黄コーダーを目指す中上級者向け）です。\n"
                                "提出コードおよび問題情報をもとに、問題を解いているときの詳細レビューと同等以上の濃密で実践的な振り返りフィードバックを日本語で作成してください。\n"
                                "抽象的・一般的なテンプレ回答（「気をつけましょう」「見直しましょう」等）は禁止です。具体的なアルゴリズム、計算量、エッジケース、実装上の改善点、別解の視点まで踏み込んで書いてください。\n"
                                "重要ルール: 問題文の条件（同時刻か別時刻か・制約・入出力仕様）を勝手に別条件へ読み替えないこと。実際にACしているコードに対して『論理的欠陥がありWAになる』と誤指摘せず、正当性の根拠・計算量・より簡潔な実装や別解を解説すること。\n"
                                "必ず指定のJSONスキーマのみを出力してください。"
                            )
                            stmt_txt = ""
                            ed_txt = ""
                            try:
                                ml_tf = cfg.cache_dir / "diff_ml_texts" / f"{re.sub(r'[^a-zA-Z0-9_-]', '', pid.lower())}.json"
                                if ml_tf.exists():
                                    ml_rec = json.loads(ml_tf.read_text(encoding="utf-8"))
                                    stmt_txt = str(ml_rec.get("statement") or "")[:2400]
                                    ed_txt = str(ml_rec.get("editorial") or "")[:1200]
                                elif p_url and pid:
                                    stmt_txt = fetch_problem_statement_excerpt(p_url, max_chars=2400, cache_dir=cfg.cache_dir, problem_id=pid)
                            except Exception:
                                pass

                            review_prompt = (
                                f"問題ID: {pid}\n"
                                f"タイトル: {p_title}\n"
                                f"Difficulty: {p_diff if p_diff is not None else '不明'}\n"
                                f"URL: {p_url}\n"
                                f"問題文概要:\n{stmt_txt or '(取得なし)'}\n"
                                f"公式解説概要:\n{ed_txt or '(取得なし)'}\n"
                                f"提出コード内のユーザーコメント:\n{comments_txt}\n"
                                f"ローカル静的チェック参考メモ:\n{static_why or '(なし)'}\n"
                            )
                            if compact:
                                review_prompt += f"\n提出・作業中コード:\n```cpp\n{compact}\n```\n"
                            else:
                                review_prompt += "\n※コード未添付（未提出・本番取りこぼし等）。問題の特徴・典型的な詰まりポイント・定石解法から詳細に振り返りを作成してください。\n"

                            review_prompt += (
                                "\n以下のキーを持つJSONオブジェクトを1つだけ返してください:\n"
                                "- cause_tags: 配列（[\"特に無し\", \"考察漏れ\", \"実装バグ\", \"コーナーケース\", \"時間配分\"] から該当1〜2個。順調にACできた場合は無理に欠点を挙げず [\"特に無し\"] を選択）\n"
                                "- genre_tags: 配列（[\"DP\", \"区間DP\", \"bitDP\", \"木DP\", \"データ構造\", \"セグ木\", \"遅延セグ木\", \"グラフ\", \"木\", \"最短経路\", \"UnionFind\", \"数え上げ\", \"数学\", \"期待値\", \"考察\", \"貪欲\", \"構築\", \"二分探索\", \"文字列\", \"XOR\", \"幾何\"] から該当1〜3個）\n"
                                "- comment_reply: 文字列（ユーザーコメントへの丁寧な回答。コメントが無ければ今回のコードの実装方針・良かった点・思考プロセスの振り返りを150〜300文字程度で具体的に記述）\n"
                                "- why_wa_tle: 文字列（詳細レビュー本体。WA/TLE/詰まりの根本原因、またはACコードの計算量・コーナーケース・バグ潜在箇所・より簡潔な別解や改善ポイントを箇条書き交え300〜600文字程度で具体的に解説）\n"
                                "- library_suggestion: 文字列（ユーザーの既存ライブラリ bsearch/UnionFind/RollingHash/comb_init・nCr/rle/Point や ACL dsu/fenwicktree/segtree/lazysegtree/modint の具体的な活用案。特段不要ならその理由を簡潔に）\n"
                                "- one_line_lesson: 文字列（次回コンテストで同じ罠を踏まないための具体的かつ再現性のある1行教訓）\n"
                                "- pattern_trigger: 文字列（逆引き典型図鑑用の短いTrigger。例: 環状依存のある確率DP）\n"
                                "- pattern_solution: 文字列（逆引き典型図鑑用の短いPattern。例: 1変数で表して等比数列で循環を解消しO(N^2)で解く）\n"
                            )

                            raw_txt, used_model = call_gemini_generate(
                                cfg.data_dir,
                                review_sys,
                                review_prompt,
                                temperature=0.4,
                                response_mime_type="application/json",
                            )
                            cleaned = raw_txt.strip()
                            if cleaned.startswith("```"):
                                cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
                                cleaned = re.sub(r"\s*```$", "", cleaned)
                            ai_fb = json.loads(cleaned)
                            if isinstance(ai_fb, dict):
                                df = analysis.setdefault("draft_feedback", {})
                                valid_causes = {"特に無し", "考察漏れ", "実装バグ", "コーナーケース", "時間配分"}
                                c_tags = [t for t in (ai_fb.get("cause_tags") or []) if t in valid_causes]
                                if c_tags:
                                    df["cause_tags"] = c_tags
                                valid_genres = {
                                    "DP", "区間DP", "bitDP", "木DP", "データ構造", "セグ木", "遅延セグ木",
                                    "グラフ", "木", "最短経路", "UnionFind", "数え上げ", "数学", "期待値",
                                    "考察", "貪欲", "構築", "二分探索", "文字列", "XOR", "幾何",
                                }
                                g_tags = [t for t in (ai_fb.get("genre_tags") or []) if t in valid_genres]
                                if g_tags:
                                    df["genre_tags"] = g_tags
                                for k in ("comment_reply", "why_wa_tle", "library_suggestion", "one_line_lesson", "pattern_trigger", "pattern_solution"):
                                    v = str(ai_fb.get(k) or "").strip()
                                    if v:
                                        df[k] = v
                                analysis["ai_used"] = True
                                analysis["ai_model"] = used_model
                        except Exception as ai_exc:
                            analysis["ai_error"] = str(ai_exc)

                    similar_list: list[dict[str, Any]] = []
                    if pid and p_meta and (analysis.get("suggest_similar") or include_similar):
                        try:
                            problem_tags = coach_cli.load_merged_problem_tags(cfg.data_dir)
                            sim = coach_cli.find_similar_problems(
                                catalog=catalog,
                                stats=stats,
                                problem_id=pid,
                                diff_range=150,
                                limit=3,
                                attempted_first=True,
                                problem_tags=problem_tags,
                            )
                            similar_list = [
                                {
                                    "id": c["id"],
                                    "title": c["title"],
                                    "difficulty": c["difficulty"],
                                    "color": c["color"],
                                    "band": c["band"],
                                    "status": c["status"],
                                    "url": c["url"],
                                    "tags": c.get("tags", []),
                                    "shared_tags": c.get("shared_tags", []),
                                }
                                for c in sim.get("candidates", [])
                            ]
                        except Exception:
                            similar_list = []

                    analysis["similar_problems"] = similar_list
                    self._send_json(analysis)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/review/skip":
                try:
                    body = self._read_json_body()
                    queue_id = str(body.get("queue_id") or "").strip()
                    if not queue_id:
                        self._send_json({"error": "`queue_id` が必要です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    with STATE_LOCK:
                        rq = coach_cli.load_review_queue(cfg.data_dir)
                        found = False
                        for item in rq:
                            if item.get("id") == queue_id:
                                item["status"] = "skipped"
                                found = True
                                break
                        if not found:
                            self._send_json({"error": "対象のレビュー項目が見つかりませんでした。"}, HTTPStatus.NOT_FOUND)
                            return
                        coach_cli.save_review_queue(cfg.data_dir, rq)
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({"ok": True, "review_queue": rq})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/review/complete":
                try:
                    body = self._read_json_body()
                    queue_id = str(body.get("queue_id") or "").strip()
                    pid = str(body.get("problem_id") or "").strip().lower()
                    user_comments = body.get("user_comments") or []
                    feedback = body.get("feedback") or {}
                    also_add_wl = bool(body.get("also_add_weakness_log", True))
                    if not pid:
                        self._send_json({"error": "`problem_id` は必須です。"}, HTTPStatus.BAD_REQUEST)
                        return

                    now_str = datetime.now(coach_cli.JST).strftime("%Y-%m-%d %H:%M JST")
                    today_str = datetime.now(coach_cli.JST).date().isoformat()

                    with STATE_LOCK:
                        catalog, stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                        p = catalog.get(pid)
                        rq = coach_cli.load_review_queue(cfg.data_dir)

                        target_item = None
                        if queue_id:
                            target_item = next((x for x in rq if x.get("id") == queue_id), None)
                        if target_item is None:
                            target_item = next(
                                (x for x in rq if x.get("problem_id") == pid and x.get("status") == "pending"),
                                None,
                            )

                        if target_item is not None:
                            target_item["status"] = "reviewed"
                            target_item["reviewed_at"] = now_str
                            target_item["user_comments"] = user_comments
                            target_item["feedback"] = feedback
                            if not target_item.get("submitted_epoch"):
                                target_item["submitted_epoch"] = int(datetime.now().timestamp())
                        else:
                            new_item = {
                                "id": f"rq-manual-{pid}-{int(datetime.now().timestamp())}",
                                "detected_at": now_str,
                                "submitted_at": now_str,
                                "submitted_epoch": int(datetime.now().timestamp()),
                                "problem_id": pid,
                                "title": p["title"] if p else pid,
                                "difficulty": p["difficulty"] if p else None,
                                "color": p["color"] if p else "未設定",
                                "problem_url": p["url"] if p else coach_cli.problem_url(pid.split("_")[0], pid),
                                "category": "AC済" if pid in stats["ac_problems"] else "未AC",
                                "reasons": ["サイト内コードレビュー"],
                                "wa_count": 0,
                                "elapsed_sec": 0,
                                "anchor_submission_id": None,
                                "latest_non_ac_submission_id": None,
                                "latest_non_ac_url": None,
                                "ac_submission_id": None,
                                "ac_url": None,
                                "status": "reviewed",
                                "reviewed_at": now_str,
                                "user_comments": user_comments,
                                "feedback": feedback,
                            }
                            rq.insert(0, new_item)

                        rq.sort(
                            key=lambda x: (
                                0 if x.get("status") == "pending" else 1,
                                -int(x.get("submitted_epoch") or 0),
                            )
                        )
                        coach_cli.save_review_queue(cfg.data_dir, rq)

                        state = coach_cli.load_or_init_dashboard_state(
                            cfg.data_dir, cfg.user, catalog, stats
                        )
                        if also_add_wl:
                            memo_parts = []
                            if user_comments:
                                memo_parts.append("【メモ】" + " / ".join(str(c) for c in user_comments[:3]))
                            if feedback.get("why_wa_tle"):
                                memo_parts.append(str(feedback["why_wa_tle"]).strip())
                            wl_entry = {
                                "id": f"wl-rev-{int(datetime.now().timestamp() * 1000)}",
                                "date": today_str,
                                "problem_id": pid,
                                "title": p["title"] if p else pid,
                                "difficulty": p["difficulty"] if p else None,
                                "color": p["color"] if p else "未設定",
                                "url": p["url"] if p else coach_cli.problem_url(pid.split("_")[0], pid),
                                "status": "AC済" if pid in stats["ac_problems"] else "復習中",
                                "tags": list(feedback.get("cause_tags") or ["特に無し"]),
                                "memo": "\n".join(memo_parts) or "サイト内コードレビュー完了",
                                "prevention": str(feedback.get("one_line_lesson") or "").strip(),
                            }
                            state.setdefault("weakness_logs", []).insert(0, wl_entry)
                            coach_cli.append_weakness_to_markdown(cfg.data_dir, wl_entry)

                        # Optional genre tags learning into problem_tags.json
                        raw_gtags = body.get("genre_tags") or []
                        genre_tags = [str(t).strip() for t in raw_gtags if str(t).strip()] if isinstance(raw_gtags, list) else []
                        if genre_tags:
                            coach_cli.upsert_problem_tags(cfg.data_dir, pid, genre_tags)

                        # Optional 1-line Pattern Book registration during review save
                        pat_trigger = str(body.get("pattern_trigger") or "").strip()
                        pat_solution = str(body.get("pattern_solution") or "").strip()
                        patterns = coach_cli.load_pattern_book(cfg.data_dir)
                        if pat_trigger and pat_solution:
                            pat_tags = [
                                t.strip()
                                for t in (body.get("pattern_tags") or genre_tags or feedback.get("cause_tags") or ["典型"])
                                if str(t).strip()
                            ]
                            patterns.insert(
                                0,
                                {
                                    "id": f"pat-{int(datetime.now().timestamp() * 1000)}",
                                    "trigger": pat_trigger,
                                    "pattern": pat_solution,
                                    "tags": pat_tags,
                                    "problem_ids": [pid],
                                    "created_at": today_str,
                                },
                            )
                            coach_cli.save_pattern_book(cfg.data_dir, patterns)
                            coach_cli.upsert_problem_tags(cfg.data_dir, pid, pat_tags)

                        bundle = refresh_bundle_and_standalone(cfg, state)

                    self._send_json(
                        {
                            "ok": True,
                            "review_queue": rq,
                            "weakness_logs": state.get("weakness_logs", []),
                            "pattern_book": patterns,
                            "problem_tags": bundle.get("problem_tags", {}),
                            "bug_dna": bundle.get("bug_dna"),
                        }
                    )
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/state":
                try:
                    new_state = self._read_json_body()
                    if not isinstance(new_state.get("profile"), dict) or not isinstance(new_state.get("weekly_tasks"), list):
                        self._send_json(
                            {"error": "Invalid state schema: `profile` (object) and `weekly_tasks` (array) are required."},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    with STATE_LOCK:
                        refresh_bundle_and_standalone(cfg, new_state)
                    self._send_json({"ok": True, "state": new_state})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/diff_feedback":
                try:
                    body = self._read_json_body()
                    raw_pid = str(body.get("problem_id") or "").strip()
                    if not raw_pid:
                        self._send_json({"error": "`problem_id` は必須です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    raw_felt = body.get("felt_diff")
                    raw_delta = body.get("delta")
                    note = str(body.get("note") or "").strip()

                    with STATE_LOCK:
                        catalog, stats, _, _ = coach_cli.load_cached_full_state(cfg.user, cfg.cache_dir)
                        pid = raw_pid if raw_pid in catalog else next((k for k in catalog if k.lower() == raw_pid.lower()), raw_pid.lower())
                        prob = catalog.get(pid) or {}
                        base_diff = prob.get("modern_diff_base")
                        if base_diff is None:
                            base_diff = prob.get("modern_diff")
                        if base_diff is None:
                            base_diff = prob.get("difficulty")

                        felt_val: int | None = None
                        if raw_felt is not None and str(raw_felt).strip() != "":
                            felt_val = max(0, min(3800, int(round(float(raw_felt)))))
                        elif raw_delta is not None and base_diff is not None:
                            felt_val = max(0, min(3800, int(round(float(base_diff) + float(raw_delta)))))
                        else:
                            self._send_json({"error": "`felt_diff` または `delta` を指定してください。"}, HTTPStatus.BAD_REQUEST)
                            return

                        mode = str(body.get("mode") or "bayes").strip().lower()
                        if mode not in {"bayes", "exact"}:
                            mode = "bayes"
                        mdk_prev = str(prob.get("modern_diff_kind") or "")
                        ai_r = str((prob.get("ai_diff_info") or {}).get("r") or "")
                        prior_std = 531.2 if (mdk_prev in {"ai", "est"} or "AI暴落" in ai_r) else 295.1
                        bayes_res = None
                        final_md = felt_val
                        if mode != "exact" and base_diff is not None:
                            bayes_res = coach_cli.bayesian_update_diff(float(base_diff), prior_std, float(felt_val), user_std=220.0)
                            final_md = int(bayes_res["posterior"])

                        fb = coach_cli.load_diff_feedback(cfg.data_dir)
                        fb[pid] = {
                            "felt_diff": felt_val,
                            "posterior_diff": final_md,
                            "mode": mode,
                            "delta": int(round(float(raw_delta))) if raw_delta is not None else None,
                            "base_diff": int(base_diff) if base_diff is not None else None,
                            "series": str(prob.get("series") or "other"),
                            "note": note[:200],
                            "updated_at": datetime.now(coach_cli.JST).isoformat(timespec="seconds"),
                        }
                        coach_cli.save_diff_feedback(cfg.data_dir, fb)
                        cal_info = coach_cli.compute_feedback_calibration(fb)
                        patch_bundle_problem_diff(cfg, pid, final_md, "fb", fb_entry=fb[pid])
                        if not bool(body.get("fast")):
                            state = coach_cli.load_or_init_dashboard_state(cfg.data_dir, cfg.user, catalog, stats)
                            refresh_bundle_and_standalone(cfg, state)

                    self._send_json({
                        "ok": True,
                        "problem_id": pid,
                        "felt_diff": felt_val,
                        "posterior_diff": final_md,
                        "bayes": bayes_res,
                        "calibration": cal_info,
                    })
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/ai/estimate_diff":
                try:
                    body = self._read_json_body()
                    pid = str(body.get("problem_id") or "").strip().lower()
                    force = bool(body.get("force", False))
                    if not pid:
                        self._send_json({"error": "`problem_id` は必須です。"}, HTTPStatus.BAD_REQUEST)
                        return

                    with STATE_LOCK:
                        ai_cache = coach_cli.load_ai_diff_cache(cfg.data_dir)
                        if not force and pid in ai_cache:
                            self._send_json({"ok": True, "cached": True, "problem_id": pid, "estimate": ai_cache[pid]})
                            return
                        catalog, stats, _, _ = coach_cli.load_cached_full_state(cfg.user, cfg.cache_dir)
                        prob = catalog.get(pid) or {}
                        title = str(body.get("title") or prob.get("title") or pid)
                        url = str(body.get("url") or prob.get("url") or coach_cli.problem_url(pid.split("_")[0], pid))
                        off_diff = prob.get("difficulty")
                        cur_md = prob.get("modern_diff")

                    stmt_excerpt = fetch_problem_statement_excerpt(url, max_chars=3800, cache_dir=cfg.cache_dir, problem_id=pid)
                    sys_inst = (
                        "あなたはAtCoderの現代ABC（ABC350〜450+基準）の難易度査定の専門家です。"
                        "AI不正・大量AI提出や前問の時間泥棒による公式Diffの歪みを完全に排除するため、"
                        "公式DiffやAC人数には一切依存せず、問題文・制約の中身だけを読んで"
                        "『人間が初見で十分な時間で単体演習として解いた場合、現代ABCの何Diff相当か』を"
                        "知識(1-5)・発想力(1-5)・実装力(1-5)の3軸でゼロベース査定してください。"
                        "査定ルール："
                        "(1) 普及済み基礎典型（BFS/DFS・二分探索・UF・基礎セグ木・基礎DP・単純木DP）を素直にそのまま適用するだけの問題は現代ABCでは低め（例: 典型木DP=840前後, 基礎セグ木DP=1140前後）。"
                        "(2) 【知識×考察の融合問題】使う道具が基礎・中級典型であっても、そこに至る言い換え・構造発見・証明・構築（発想力4〜5）が重い融合問題は絶対に知識ゲー扱いして低く見積もらないこと。発想力の重みを最優先し、青〜黄〜橙〜赤（1600〜3000+）へ正当に高く引き上げること。"
                        "(3) 習得難度が高い高度知識（FPS/形式的冪級数・Alien DP/WQS二分探索・Slope Trick・燃やす埋める・高度最小費用流・Link-Cut Tree・永続データ構造・Suffix Automaton・高度数論・高度な組合せゲーム理論等）は、"
                        "たとえ『知っていれば一発の知識ゲー』であっても知識習得コスト自体が高いため低く見積もらず、現代ABCでも青上位〜黄〜橙〜赤（1800〜2800+）として適正に高く評価すること。"
                        "(4) aalc001（セグ木コン）や practice2（ACL Practice）等のデータ構造・アルゴリズム専門コンテストは灰・茶に落とさず現代ABC基準（基礎セグ木800〜950、遅延セグ木1200〜1450等）で適正評価すること。"
                        "(5) ARC/AGC等のA・B問題であっても、近年はAI勢の大量ACで公式Diffが緑〜水に暴落している難問が多数ある。A問題という位置やタイトルの簡潔さに惑わされず、問題文から実際に解法を導出し、人間が自力で発想・証明する難しさを厳密に評価すること。"
                        "(6) modern_abc_diff は50刻み・100刻みに丸めず、本物のAtCoder Diffのように1の位まで細かい整数（例: 842, 1185, 1637, 2148 等）で査定してください。"
                        "必ずJSONのみ返してください。"
                    )
                    prompt_text = (
                        f"問題ID: {pid}\n"
                        f"タイトル: {title}\n"
                        f"URL: {url}\n"
                        f"※公式Diff・AC人数はAI提出等による歪み防止のため意図的に非公開です。以下の問題文と制約から純粋に人間の初見難度を査定してください。\n"
                        f"問題文:\n{stmt_excerpt or '(問題文取得不可のため問題ID・タイトルから査定)'}\n\n"
                        '出力JSONスキーマ: {"modern_abc_diff": 0〜3600の整数, "knowledge": 1〜5, "insight": 1〜5, "impl": 1〜5, "reason": "60字以内の日本語根拠"}'
                    )

                    raw_text, used_model = call_gemini_generate(
                        cfg.data_dir,
                        sys_inst,
                        prompt_text,
                        temperature=0.2,
                        response_mime_type="application/json",
                    )
                    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip())
                    m_obj = re.search(r"\{[\s\S]*\}", cleaned)
                    parsed = json.loads(m_obj.group(0) if m_obj else cleaned)
                    if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                        parsed = parsed[0]
                    if not isinstance(parsed, dict) or parsed.get("modern_abc_diff") is None:
                        raise ValueError("AIレスポンスに modern_abc_diff が含まれていません。")
                    est_diff = max(0, min(3600, int(round(float(parsed.get("modern_abc_diff"))))))
                    est_rec = {
                        "schema_version": 2,
                        "modern_abc_diff": est_diff,
                        "knowledge": max(1, min(5, int(parsed.get("knowledge") or 3))),
                        "insight": max(1, min(5, int(parsed.get("insight") or 3))),
                        "impl": max(1, min(5, int(parsed.get("impl") or 3))),
                        "reason": str(parsed.get("reason") or "")[:120],
                        "model": used_model,
                        "updated_at": datetime.now(coach_cli.JST).isoformat(timespec="seconds"),
                    }
                    with STATE_LOCK:
                        ai_cache = coach_cli.load_ai_diff_cache(cfg.data_dir)
                        ai_cache[pid] = est_rec
                        coach_cli.save_ai_diff_cache(cfg.data_dir, ai_cache)
                        patch_bundle_problem_diff(cfg, pid, est_diff, "ai")
                        catalog2, stats2, _, _ = coach_cli.load_cached_full_state(cfg.user, cfg.cache_dir)
                        state = coach_cli.load_or_init_dashboard_state(cfg.data_dir, cfg.user, catalog2, stats2)
                        refresh_bundle_and_standalone(cfg, state)

                    self._send_json({"ok": True, "cached": False, "problem_id": pid, "estimate": est_rec})
                except RuntimeError as exc:
                    if "GEMINI_API_KEY_NOT_SET" in str(exc):
                        self._send_json({"error": "Gemini APIキーが未設定です。設定モーダルから登録してください。"}, HTTPStatus.BAD_REQUEST)
                    else:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)
                except Exception as exc:
                    self._send_json({"error": f"AI査定エラー: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/weakness":
                try:
                    entry = self._read_json_body()
                    pid = str(entry.get("problem_id") or "").strip().lower()
                    memo = str(entry.get("memo") or "").strip()
                    if not pid or not memo:
                        self._send_json(
                            {"error": "`problem_id` と `memo` は必須です。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return

                    with STATE_LOCK:
                        catalog, stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                        state = coach_cli.load_or_init_dashboard_state(
                            cfg.data_dir, cfg.user, catalog, stats
                        )
                        p = catalog.get(pid)
                        normalized = {
                            "id": str(entry.get("id") or f"wl-{int(datetime.now().timestamp() * 1000)}"),
                            "date": str(entry.get("date") or datetime.now(coach_cli.JST).date().isoformat()),
                            "problem_id": pid,
                            "title": p["title"] if p else str(entry.get("title") or pid),
                            "difficulty": p["difficulty"] if p else entry.get("difficulty"),
                            "color": p["color"] if p else str(entry.get("color") or "未設定"),
                            "url": p["url"] if p else str(entry.get("url") or coach_cli.problem_url(pid.split("_")[0], pid)),
                            "status": str(entry.get("status") or "未回収"),
                            "tags": list(entry.get("tags") if isinstance(entry.get("tags"), list) else (["未分類"] if str(entry.get("status") or "") != "AC済" else [])),
                            "memo": memo,
                            "prevention": str(entry.get("prevention") or "").strip(),
                            "ai_review": str(entry.get("ai_review") or "").strip(),
                        }
                        logs = state.setdefault("weakness_logs", [])

                        def _is_generic_auto_memo(m_txt: str) -> bool:
                            s = re.sub(r"\s*\[所要[^\]]+\]\s*", " ", str(m_txt or "")).strip()
                            return s in {"", "✓ 解いた！", "AC済", "拡張機能から記録", "問題ページ記録"}

                        def _extract_time_tag(m_txt: str) -> str:
                            mt = re.search(r"\[所要[^\]]+\]", str(m_txt or ""))
                            return mt.group(0) if mt else ""

                        existing_idx = next(
                            (i for i, x in enumerate(logs) if isinstance(x, dict) and x.get("id") == normalized["id"]),
                            None,
                        )
                        merged_existing = False
                        if existing_idx is None:
                            # Same-day, same-problem upsert to prevent duplicate AC / reflection rows
                            existing_idx = next(
                                (
                                    i for i, x in enumerate(logs)
                                    if isinstance(x, dict)
                                    and str(x.get("problem_id") or "").strip().lower() == pid
                                    and str(x.get("date") or "") == normalized["date"]
                                ),
                                None,
                            )

                        if existing_idx is not None:
                            target_entry = logs[existing_idx]
                            merged_existing = True
                            old_memo = str(target_entry.get("memo") or "").strip()
                            old_time_tag = _extract_time_tag(old_memo)
                            new_time_tag = _extract_time_tag(memo)
                            old_generic = _is_generic_auto_memo(old_memo)
                            new_generic = _is_generic_auto_memo(memo)

                            # Status: allow upgrading (e.g., ギブアップ -> 解説AC / AC済) or explicit update
                            if normalized["status"] in {"AC済", "解説AC"} or target_entry.get("status") not in {"AC済", "解説AC"}:
                                target_entry["status"] = normalized["status"]

                            # Memo: preserve richer memo and [所要X分] tag from auto-AC
                            if not new_generic:
                                merged_memo = memo
                                if not new_time_tag and old_time_tag:
                                    merged_memo = f"{merged_memo} {old_time_tag}"
                                target_entry["memo"] = merged_memo
                            elif old_generic:
                                if new_time_tag and not old_time_tag:
                                    target_entry["memo"] = memo
                                elif not old_memo:
                                    target_entry["memo"] = memo

                            if normalized["prevention"]:
                                target_entry["prevention"] = normalized["prevention"]
                            if normalized["ai_review"]:
                                target_entry["ai_review"] = normalized["ai_review"]
                            if normalized["title"] and (not target_entry.get("title") or target_entry.get("title") == pid):
                                target_entry["title"] = normalized["title"]

                            old_tags = [str(t) for t in (target_entry.get("tags") or []) if str(t).strip()]
                            new_tags = [str(t) for t in (normalized.get("tags") or []) if str(t).strip()]
                            combined_tags = list(dict.fromkeys(old_tags + new_tags))
                            if len(combined_tags) > 1 or target_entry.get("status") == "AC済":
                                combined_tags = [t for t in combined_tags if t != "未分類"]
                            target_entry["tags"] = combined_tags

                            # Move updated entry to top for immediate visibility
                            if existing_idx > 0:
                                logs.insert(0, logs.pop(existing_idx))
                            normalized = target_entry
                        else:
                            logs.insert(0, normalized)
                            coach_cli.append_weakness_to_markdown(cfg.data_dir, normalized)

                        felt_saved = False
                        raw_felt = entry.get("felt_diff")
                        raw_delta = entry.get("felt_delta")
                        if (raw_felt is not None and str(raw_felt).strip() != "") or (raw_delta is not None and str(raw_delta).strip() != ""):
                            try:
                                cat_fb, _, _, _ = coach_cli.load_cached_full_state(cfg.user, cfg.cache_dir)
                                p_fb = cat_fb.get(pid) or p or {}
                                base_d = p_fb.get("modern_diff_base")
                                if base_d is None:
                                    base_d = p_fb.get("modern_diff")
                                if base_d is None:
                                    base_d = p_fb.get("difficulty")
                                felt_val = None
                                if raw_felt is not None and str(raw_felt).strip() != "":
                                    felt_val = max(0, min(3800, int(round(float(raw_felt)))))
                                elif raw_delta is not None and base_d is not None:
                                    felt_val = max(0, min(3800, int(round(float(base_d) + float(raw_delta)))))
                                if felt_val is not None:
                                    mdk_prev = str(p_fb.get("modern_diff_kind") or "")
                                    prior_std = 531.2 if mdk_prev in {"ai", "est"} else 295.1
                                    final_md = felt_val
                                    if base_d is not None:
                                        b_res = coach_cli.bayesian_update_diff(float(base_d), prior_std, float(felt_val), user_std=220.0)
                                        final_md = int(b_res["posterior"])
                                    fb_map = coach_cli.load_diff_feedback(cfg.data_dir)
                                    fb_map[pid] = {
                                        "felt_diff": felt_val,
                                        "posterior_diff": final_md,
                                        "mode": "bayes",
                                        "delta": int(round(float(raw_delta))) if raw_delta is not None and str(raw_delta).strip() != "" else None,
                                        "base_diff": int(base_d) if base_d is not None else None,
                                        "series": str(p_fb.get("series") or "other"),
                                        "note": str(normalized.get("memo") or memo)[:120],
                                        "updated_at": datetime.now(coach_cli.JST).isoformat(timespec="seconds"),
                                    }
                                    coach_cli.save_diff_feedback(cfg.data_dir, fb_map)
                                    patch_bundle_problem_diff(cfg, pid, final_md, "fb", fb_entry=fb_map[pid])
                                    normalized["felt_diff"] = felt_val
                                    felt_saved = True
                            except Exception:
                                pass

                        state["updated_at_jst"] = datetime.now(coach_cli.JST).strftime("%Y-%m-%d %H:%M:%S JST")
                        coach_cli.save_json(cfg.data_dir / "dashboard_state.json", state)
                        updated_daily = False
                        retry_scheduled = False
                        retry_due_date = None
                        if normalized["status"] in {"AC済", "解説AC"}:
                            act_res = coach_cli.record_problem_activity(
                                cfg.data_dir,
                                cfg.user,
                                cfg.cache_dir,
                                pid,
                                elapsed_sec=int(entry.get("elapsed_sec") or 0),
                                mark_daily_done=True,
                                add_weekly_hours=True,
                            )
                            updated_daily = bool(act_res.get("updated_daily"))
                            save_bundle = refresh_bundle_and_standalone(cfg, None)
                        elif normalized["status"] in {"ギブアップ", "未回収", "復習中", "Attempted"}:
                            retry_res = coach_cli.schedule_unsolved_retry(cfg.data_dir, pid, days=7)
                            retry_scheduled = bool(retry_res.get("retry_scheduled"))
                            retry_due_date = retry_res.get("retry_due_date")
                            updated_daily = bool(retry_res.get("updated_daily"))
                            save_bundle = refresh_bundle_and_standalone(cfg, None)
                        else:
                            save_bundle = refresh_bundle_and_standalone(cfg, state)

                    self._send_json({
                        "ok": True,
                        "merged": merged_existing,
                        "entry": normalized,
                        "weakness_logs": (save_bundle.get("state") or {}).get("weakness_logs", logs),
                        "updated_daily": updated_daily,
                        "retry_scheduled": retry_scheduled,
                        "retry_due_date": retry_due_date,
                        "felt_saved": felt_saved,
                        "bug_dna": save_bundle.get("bug_dna"),
                        "daily_plan": save_bundle.get("daily_plan"),
                        "weekly": (save_bundle.get("state") or {}).get("weekly"),
                        "diff_feedbacks": save_bundle.get("diff_feedbacks"),
                    })
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/vcon/generate":
                try:
                    body = self._read_json_body()
                    preset_id = str(body.get("preset_id") or "df_75")
                    attempted_mode = str(body.get("attempted_mode") or "include")
                    contest_scope = str(body.get("contest_scope") or "abc_arc")
                    ac_mode = str(body.get("ac_mode") or "unsolved")
                    custom_count = body.get("custom_count", 0)
                    focus = coach_cli.normalize_focus_mode(body.get("focus"))
                    exclude_ids = set(body.get("exclude_ids") or [])
                    catalog, stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                    tag_map = coach_cli.load_merged_problem_tags(cfg.data_dir)
                    vcon_set = coach_cli.generate_vcon_set(
                        catalog=catalog,
                        stats=stats,
                        preset_id=preset_id,
                        attempted_mode=attempted_mode,
                        contest_scope=contest_scope,
                        exclude_ids=exclude_ids,
                        focus=focus,
                        tag_map=tag_map,
                        ac_mode=ac_mode,
                        custom_count=custom_count,
                        data_dir=cfg.data_dir,
                    )
                    self._send_json(vcon_set)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/vcon/reroll":
                try:
                    body = self._read_json_body()
                    preset_id = str(body.get("preset_id") or "df_75")
                    slot_index = int(body.get("slot_index", 0))
                    attempted_mode = str(body.get("attempted_mode") or "include")
                    contest_scope = str(body.get("contest_scope") or "abc_arc")
                    ac_mode = str(body.get("ac_mode") or "unsolved")
                    is_custom = bool(body.get("is_custom", False))
                    focus = coach_cli.normalize_focus_mode(body.get("focus"))
                    exclude_ids = set(body.get("exclude_ids") or [])
                    catalog, stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                    tag_map = coach_cli.load_merged_problem_tags(cfg.data_dir)
                    replacement = coach_cli.reroll_vcon_slot(
                        catalog=catalog,
                        stats=stats,
                        preset_id=preset_id,
                        slot_index=slot_index,
                        attempted_mode=attempted_mode,
                        contest_scope=contest_scope,
                        exclude_ids=exclude_ids,
                        focus=focus,
                        tag_map=tag_map,
                        ac_mode=ac_mode,
                        is_custom=is_custom,
                        data_dir=cfg.data_dir,
                    )
                    self._send_json(replacement)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/vcon/sync_check":
                if not SYNC_LOCK.acquire(blocking=False):
                    self._send_json(
                        {"error": "同期処理がすでに実行中です。少しお待ちください。"},
                        HTTPStatus.CONFLICT,
                    )
                    return
                try:
                    body = self._read_json_body()
                    started_at_epoch = int(body.get("started_at_epoch") or 0)
                    duration_sec = int(body.get("duration_sec") or 0)
                    problem_ids = [str(x) for x in (body.get("problem_ids") or [])]
                    if started_at_epoch <= 0 or duration_sec <= 0 or not problem_ids:
                        self._send_json(
                            {"error": "バチャ開始時刻・制限時間・問題IDリストが必要です。"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    offline = bool(body.get("offline", False))
                    check_res = coach_cli.sync_check_vcon(
                        user=cfg.user,
                        cache_dir=cfg.cache_dir,
                        started_at_epoch=started_at_epoch,
                        duration_sec=duration_sec,
                        problem_ids=problem_ids,
                        offline=offline,
                    )
                    self._send_json(check_res)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                finally:
                    SYNC_LOCK.release()
                return

            if path == "/api/vcon/history":
                try:
                    body = self._read_json_body()
                    problems = body.get("problems") or []
                    if not isinstance(problems, list) or not problems:
                        self._send_json({"error": "保存する問題結果が空です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    entry = {
                        "id": str(body.get("id") or f"vcon-{int(datetime.now().timestamp() * 1000)}"),
                        "date": str(body.get("date") or datetime.now(coach_cli.JST).strftime("%Y-%m-%d %H:%M JST")),
                        "preset_id": str(body.get("preset_id") or "custom"),
                        "preset_name": str(body.get("preset_name") or "バーチャルコンテスト"),
                        "duration_min": int(body.get("duration_min") or 0),
                        "elapsed_sec": int(body.get("elapsed_sec") or 0),
                        "score_ac": sum(1 for p in problems if p.get("result") == "AC"),
                        "total_problems": len(problems),
                        "total_wa": sum(int(p.get("wa") or 0) for p in problems),
                        "reflection": str(body.get("reflection") or "").strip(),
                        "problems": problems,
                    }
                    with STATE_LOCK:
                        history = coach_cli.load_vcon_history(cfg.data_dir)
                        history.insert(0, entry)
                        coach_cli.save_vcon_history(cfg.data_dir, history)
                        analytics = coach_cli.compute_vcon_analytics(history)
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({"ok": True, "entry": entry, "history": history, "analytics": analytics})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/daily/generate":
                try:
                    body = self._read_json_body()
                    mode = str(body.get("mode") or "standard")
                    focus = coach_cli.normalize_focus_mode(body.get("focus"))
                    regenerate = bool(body.get("regenerate", False))
                    with STATE_LOCK:
                        catalog, stats, submissions, _contests = coach_cli.load_cached_full_state(cfg.user, cfg.cache_dir)
                        state = coach_cli.load_or_init_dashboard_state(cfg.data_dir, cfg.user, catalog, stats)
                        rq = coach_cli.load_review_queue(cfg.data_dir)
                        dp = coach_cli.generate_daily_plan(
                            cfg.data_dir,
                            catalog,
                            submissions,
                            stats,
                            state,
                            rq,
                            mode=mode,
                            focus=focus,
                            force_regenerate=regenerate,
                        )
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({"ok": True, "daily_plan": dp})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/daily/reroll":
                try:
                    body = self._read_json_body()
                    slot_id = str(body.get("slot_id") or "").strip()
                    if not slot_id:
                        self._send_json({"error": "`slot_id` は必須です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    with STATE_LOCK:
                        catalog, stats, submissions, _contests = coach_cli.load_cached_full_state(cfg.user, cfg.cache_dir)
                        state = coach_cli.load_or_init_dashboard_state(cfg.data_dir, cfg.user, catalog, stats)
                        rq = coach_cli.load_review_queue(cfg.data_dir)
                        store = coach_cli.load_daily_plan_store(cfg.data_dir)
                        today_iso = datetime.now(coach_cli.JST).date().isoformat()
                        if today_iso not in store.get("plans", {}):
                            cur_focus = coach_cli.normalize_focus_mode(body.get("focus") or store.get("selected_focus"))
                            cur_mode = str(body.get("mode") or "standard")
                            coach_cli.generate_daily_plan(
                                cfg.data_dir, catalog, submissions, stats, state, rq, mode=cur_mode, focus=cur_focus
                            )
                        dp = coach_cli.reroll_daily_slot(
                            cfg.data_dir, catalog, submissions, stats, state, rq, slot_id=slot_id
                        )
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({"ok": True, "daily_plan": dp})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/daily/complete":
                try:
                    body = self._read_json_body()
                    slot_id = str(body.get("slot_id") or "").strip()
                    done = body.get("done")
                    sr_rating = body.get("sr_rating")
                    if not slot_id:
                        self._send_json({"error": "`slot_id` は必須です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    with STATE_LOCK:
                        dp = coach_cli.update_daily_item_status(
                            cfg.data_dir,
                            slot_id=slot_id,
                            done=bool(done) if done is not None else None,
                            sr_rating=str(sr_rating) if sr_rating else None,
                        )
                        if bool(done) or sr_rating:
                            slot_item = next((x for x in (dp.get("today") or {}).get("items", []) if x.get("slot_id") == slot_id), None)
                            if slot_item and slot_item.get("problem_id"):
                                coach_cli.record_problem_activity(
                                    cfg.data_dir,
                                    cfg.user,
                                    cfg.cache_dir,
                                    slot_item["problem_id"],
                                    elapsed_sec=0,
                                    mark_daily_done=False,
                                    add_weekly_hours=True,
                                )
                        bundle = refresh_bundle_and_standalone(cfg, None)
                    self._send_json({
                        "ok": True,
                        "daily_plan": dp,
                        "weekly": (bundle.get("state") or {}).get("weekly"),
                    })
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/patterns":
                try:
                    body = self._read_json_body()
                    trigger = str(body.get("trigger") or "").strip()
                    pattern = str(body.get("pattern") or "").strip()
                    if not trigger or not pattern:
                        self._send_json({"error": "`trigger` と `pattern` は必須です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    raw_tags = body.get("tags") or []
                    if isinstance(raw_tags, str):
                        tags = [t.strip() for t in re.split(r"[,、\s]+", raw_tags) if t.strip()]
                    else:
                        tags = [str(t).strip() for t in raw_tags if str(t).strip()]
                    raw_pids = body.get("problem_ids") or []
                    if isinstance(raw_pids, str):
                        pids = [p.strip().lower() for p in re.split(r"[,、\s]+", raw_pids) if p.strip()]
                    else:
                        pids = [str(p).strip().lower() for p in raw_pids if str(p).strip()]
                    entry = {
                        "id": f"pat-{int(datetime.now().timestamp() * 1000)}",
                        "trigger": trigger,
                        "pattern": pattern,
                        "tags": tags or ["典型"],
                        "problem_ids": pids,
                        "created_at": datetime.now(coach_cli.JST).date().isoformat(),
                    }
                    with STATE_LOCK:
                        patterns = coach_cli.load_pattern_book(cfg.data_dir)
                        patterns.insert(0, entry)
                        coach_cli.save_pattern_book(cfg.data_dir, patterns)
                        for linked_pid in pids:
                            coach_cli.upsert_problem_tags(cfg.data_dir, linked_pid, entry["tags"])
                        bundle = refresh_bundle_and_standalone(cfg, None)
                    self._send_json(
                        {
                            "ok": True,
                            "entry": entry,
                            "pattern_book": patterns,
                            "problem_tags": bundle.get("problem_tags", {}),
                        }
                    )
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/patterns/review":
                try:
                    body = self._read_json_body()
                    target_id = str(body.get("pattern_id") or body.get("id") or "").strip()
                    remembered = bool(body.get("remembered", True))
                    if not target_id:
                        self._send_json({"error": "`pattern_id` が必要です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    intervals = [3, 7, 21, 60]
                    today_dt = datetime.now(coach_cli.JST).date()
                    with STATE_LOCK:
                        patterns = coach_cli.load_pattern_book(cfg.data_dir)
                        updated_item = None
                        for p in patterns:
                            if p.get("id") == target_id:
                                cur_stage = int(p.get("review_stage") or 0)
                                if remembered:
                                    days = intervals[min(cur_stage, len(intervals) - 1)]
                                    p["review_stage"] = min(cur_stage + 1, len(intervals))
                                else:
                                    days = 1
                                    p["review_stage"] = 0
                                p["last_reviewed_at"] = today_dt.isoformat()
                                p["next_review_date"] = (today_dt + timedelta(days=days)).isoformat()
                                updated_item = p
                                break
                        if updated_item is None:
                            self._send_json({"error": "対象の典型図鑑エントリが見つかりません。"}, HTTPStatus.NOT_FOUND)
                            return
                        coach_cli.save_pattern_book(cfg.data_dir, patterns)
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({
                        "ok": True,
                        "entry": updated_item,
                        "pattern_book": patterns,
                    })
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/patterns/delete":
                try:
                    body = self._read_json_body()
                    target_id = str(body.get("id") or "").strip()
                    with STATE_LOCK:
                        patterns = [
                            p for p in coach_cli.load_pattern_book(cfg.data_dir) if p.get("id") != target_id
                        ]
                        coach_cli.save_pattern_book(cfg.data_dir, patterns)
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({"ok": True, "pattern_book": patterns})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/flash_drill/record":
                try:
                    body = self._read_json_body()
                    pid = str(body.get("problem_id") or "").strip().lower()
                    outcome = str(body.get("outcome") or "").strip()
                    memo = str(body.get("memo") or "").strip()
                    add_to_queue = bool(body.get("add_to_queue", outcome == "invisible"))
                    if not pid:
                        self._send_json({"error": "`problem_id` は必須です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    today_iso = datetime.now(coach_cli.JST).date().isoformat()
                    with STATE_LOCK:
                        catalog, stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                        store = coach_cli.load_daily_plan_store(cfg.data_dir)
                        log_entry = {
                            "date": today_iso,
                            "problem_id": pid,
                            "outcome": outcome,
                            "memo": memo,
                        }
                        store.setdefault("flash_drill_logs", []).insert(0, log_entry)
                        store["flash_drill_logs"] = store["flash_drill_logs"][:60]
                        coach_cli.save_daily_plan_store(cfg.data_dir, store)

                        state = coach_cli.load_or_init_dashboard_state(cfg.data_dir, cfg.user, catalog, stats)
                        added_task = False
                        if add_to_queue:
                            tasks = state.setdefault("weekly_tasks", [])
                            if not any(t.get("problem_id") == pid for t in tasks):
                                p = catalog.get(pid)
                                diff_str = f" (Diff {p['difficulty']} {p['color']})" if p and p.get("difficulty") is not None else ""
                                tasks.insert(
                                    0,
                                    {
                                        "id": f"task-drill-{int(datetime.now().timestamp() * 1000)}",
                                        "group": "3分考察ドリル（要実装）",
                                        "problem_id": pid,
                                        "text": f"{pid} {p['title']}{diff_str}" if p else pid,
                                        "note": f"3分ドリルで見えず: {memo[:80]}" if memo else "3分考察ドリルから自動追加",
                                        "url": p["url"] if p else coach_cli.problem_url(pid.split("_")[0], pid),
                                        "done": False,
                                    },
                                )
                                added_task = True
                        refresh_bundle_and_standalone(cfg, state if added_task else None)
                    self._send_json(
                        {
                            "ok": True,
                            "added_task": added_task,
                            "weekly_tasks": state.get("weekly_tasks", []),
                            "flash_drill_logs": store.get("flash_drill_logs", [])[:30],
                        }
                    )
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/vcon/history/delete":
                try:
                    body = self._read_json_body()
                    target_id = str(body.get("id") or "")
                    with STATE_LOCK:
                        history = [
                            h for h in coach_cli.load_vcon_history(cfg.data_dir) if h.get("id") != target_id
                        ]
                        coach_cli.save_vcon_history(cfg.data_dir, history)
                        analytics = coach_cli.compute_vcon_analytics(history)
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({"ok": True, "history": history, "analytics": analytics})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/contest_review/save":
                try:
                    body = self._read_json_body()
                    cid = str(body.get("contest_id") or "").strip().lower()
                    if not cid:
                        self._send_json({"error": "`contest_id` is required."}, HTTPStatus.BAD_REQUEST)
                        return
                    perf_raw = body.get("perf")
                    perf_val = int(perf_raw) if (perf_raw is not None and str(perf_raw).strip() != "") else None
                    with STATE_LOCK:
                        reviews = coach_cli.load_contest_reviews(cfg.data_dir)
                        prev = reviews.get(cid) if isinstance(reviews.get(cid), dict) else {}
                        entry = {
                            "perf": perf_val,
                            "rate_delta": str(body.get("rate_delta") or "").strip()[:32],
                            "memo": str(body.get("memo") or "").strip()[:4000],
                            "next_rule": str(body.get("next_rule") or "").strip()[:600],
                            "ai_summary": str(prev.get("ai_summary") or ""),
                            "updated_at": datetime.now(coach_cli.JST).isoformat(timespec="seconds"),
                        }
                        reviews[cid] = entry
                        coach_cli.save_contest_reviews(cfg.data_dir, reviews)
                    self._send_json({"ok": True, "contest_id": cid, "review": entry})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/contest_review/ai_summary":
                try:
                    body = self._read_json_body()
                    cid = str(body.get("contest_id") or "").strip().lower()
                    if not cid:
                        self._send_json({"error": "`contest_id` is required."}, HTTPStatus.BAD_REQUEST)
                        return
                    with STATE_LOCK:
                        retros = coach_cli.build_live_contest_retrospectives(
                            cfg.user, cfg.cache_dir, cfg.data_dir, limit=40
                        )
                    target = next((r for r in retros if r.get("contest_id") == cid), None)
                    if not target:
                        self._send_json({"error": f"コンテスト `{cid}` の本番参加記録が見つかりません。"}, HTTPStatus.NOT_FOUND)
                        return
                    memo = str(body.get("memo") if body.get("memo") is not None else target["review"].get("memo") or "").strip()
                    next_rule = str(body.get("next_rule") if body.get("next_rule") is not None else target["review"].get("next_rule") or "").strip()
                    perf = body.get("perf") if body.get("perf") is not None else target["review"].get("perf")
                    prob_lines = []
                    for pr in target.get("problems", []):
                        d_s = f"Diff {pr['official_diff']}" if pr.get("official_diff") is not None else "Diff不明"
                        if pr.get("deflated_diff"):
                            d_s += f" (推定 {pr['deflated_diff']})"
                        st_code = pr.get("status")
                        if pr.get("ac_min") is not None:
                            t_s = f"AC {pr['ac_min']}分 (ラップ {pr['lap_min']}分)"
                        elif pr.get("first_sub_min") is not None:
                            t_s = f"初提出 {pr['first_sub_min']}分 (本番ACできず)"
                        else:
                            t_s = "-"
                        st_ja = {
                            "AC": "本番AC",
                            "WA": f"本番未AC(挑戦あり: {','.join(pr.get('live_results') or ['WA'])})",
                            "UPSOLVE": f"Upsolve済" + (f" (本番{pr['wa_live']}WAで未AC)" if pr.get("wa_live") else ""),
                            "UPSOLVE_WA": f"Upsolve挑戦中({pr.get('after_wa', 0)}WA)",
                            "UNATTEMPTED": "未提出",
                        }.get(st_code, str(st_code))
                        prob_lines.append(f"- {pr['index']} {pr['title']} [{d_s}]: {st_ja} | 時刻={t_s} | 本番WA={pr['wa_live']}")
                    prompt_text = (
                        f"対象コンテスト: {target['title']} ({cid}, {target['date_jst']}, {target['duration_min']}分)\n"
                        f"結果: 本番 {target['ac_count']}/{target['total_problems']} AC / 本番WA合計 {target['total_wa_live']} / 最終AC {target['last_ac_min']}分\n"
                        f"自動検出ボトルネック: {target['bottleneck']}\n"
                        f"Perf: {perf if perf is not None else '未入力'}\n\n"
                        f"各問題タイムライン:\n" + "\n".join(prob_lines) + "\n\n"
                        f"本人の振り返りメモ:\n{memo or '（未入力）'}\n\n"
                        f"本人の次回ルール案:\n{next_rule or '（未入力）'}\n\n"
                        "以下の3見出しで、水色→青→黄を目指す競技プログラマー向けに実践的で簡潔な振り返り総評を日本語（450〜700文字程度）で書いてください:\n"
                        "1. 良かった点（スピード・安定感）\n"
                        "2. 時間配分・詰まり原因の分析（具体的にどの枠で何分ロスしたか）\n"
                        "3. 次回コンテストの具体的アクション＆優先Upsolve対象（1〜2問）"
                    )
                    sys_inst = "あなたはAtCoderの青〜黄コーダーを目指す学習者を指導する実践的な競技プログラミングコーチです。抽象論を避け、実際のラップタイムとWA数に基づいて具体的にフィードバックしてください。"
                    ai_text, used_model = call_gemini_generate(cfg.data_dir, sys_inst, prompt_text, temperature=0.35)
                    with STATE_LOCK:
                        reviews = coach_cli.load_contest_reviews(cfg.data_dir)
                        prev = reviews.get(cid) if isinstance(reviews.get(cid), dict) else {}
                        prev.update({
                            "memo": memo or str(prev.get("memo") or ""),
                            "next_rule": next_rule or str(prev.get("next_rule") or ""),
                            "ai_summary": ai_text.strip(),
                            "updated_at": datetime.now(coach_cli.JST).isoformat(timespec="seconds"),
                        })
                        if perf is not None and str(perf).strip() != "":
                            prev["perf"] = int(perf)
                        reviews[cid] = prev
                        coach_cli.save_contest_reviews(cfg.data_dir, reviews)
                    self._send_json({"ok": True, "contest_id": cid, "ai_summary": ai_text.strip(), "model": used_model})
                except RuntimeError as exc:
                    if "GEMINI_API_KEY_NOT_SET" in str(exc):
                        self._send_json({"error": "Gemini APIキーが設定されていません。右上の⚙設定からAPIキーを保存してください。"}, HTTPStatus.BAD_REQUEST)
                    else:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path == "/api/contest_review/auto_review_problems":
                try:
                    body = self._read_json_body()
                    cid = str(body.get("contest_id") or "").strip().lower()
                    if not cid:
                        self._send_json({"error": "`contest_id` is required."}, HTTPStatus.BAD_REQUEST)
                        return
                    target_pids = body.get("problem_ids") if isinstance(body.get("problem_ids"), list) else None
                    force = bool(body.get("force", False))
                    res = run_contest_problem_reviews(cfg, cid, target_pids=target_pids, force=force)
                    if not res.get("ok"):
                        self._send_json({"error": res.get("error") or "自動レビューに失敗しました"}, HTTPStatus.BAD_REQUEST)
                        return
                    try:
                        with STATE_LOCK:
                            res["contest_retrospectives"] = coach_cli.build_live_contest_retrospectives(
                                cfg.user, cfg.cache_dir, cfg.data_dir, limit=30
                            )
                    except Exception:
                        bundle_path = cfg.cache_dir / "dashboard_data.json"
                        bundle_obj = coach_cli.load_json(bundle_path) if bundle_path.exists() else {}
                        res["contest_retrospectives"] = bundle_obj.get("contest_retrospectives", [])
                    self._send_json(res)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/contest_review/import_submissions":
                try:
                    body = self._read_json_body()
                    cid = str(body.get("contest_id") or "").strip().lower()
                    if not cid:
                        self._send_json({"error": "`contest_id` is required."}, HTTPStatus.BAD_REQUEST)
                        return
                    incoming_subs = body.get("submissions") if isinstance(body.get("submissions"), list) else []
                    incoming_probs = body.get("problems") if isinstance(body.get("problems"), list) else []
                    contest_title = str(body.get("contest_title") or cid.upper()).strip()
                    start_ep = int(body.get("start_epoch_second") or 0)
                    dur_sec = int(body.get("duration_second") or 0)

                    with STATE_LOCK:
                        # Force-refresh user history cache so latest NewRating is reflected immediately
                        hist_list = coach_cli.fetch_or_load_user_history(cfg.user, cfg.cache_dir, force_refresh=True, offline=False)
                        for h in (hist_list if isinstance(hist_list, list) else []):
                            if not isinstance(h, dict):
                                continue
                            h_cid = str(h.get("ContestScreenName") or "").split(".")[0].strip().lower()
                            if h_cid == cid:
                                try:
                                    if start_ep <= 0 and h.get("StartTime"):
                                        start_ep = int(datetime.fromisoformat(str(h["StartTime"])).timestamp())
                                    if dur_sec <= 0 and h.get("StartTime") and h.get("EndTime"):
                                        st_t = int(datetime.fromisoformat(str(h["StartTime"])).timestamp())
                                        en_t = int(datetime.fromisoformat(str(h["EndTime"])).timestamp())
                                        if en_t > st_t:
                                            dur_sec = en_t - st_t
                                    elif start_ep <= 0 and h.get("EndTime"):
                                        en_t = int(datetime.fromisoformat(str(h["EndTime"])).timestamp())
                                        inf_d = 7200 if cid.startswith("arc") else (9000 if cid.startswith("agc") else (3600 if cid.startswith("awc") else 6000))
                                        dur_sec = dur_sec if dur_sec > 0 else inf_d
                                        start_ep = en_t - dur_sec
                                    if h.get("ContestName"):
                                        contest_title = str(h["ContestName"])
                                except Exception:
                                    pass
                                break

                        # 1) Merge contest metadata if missing
                        contests_path = cfg.cache_dir / "contests.json"
                        contests_list = coach_cli.load_json(contests_path) if contests_path.exists() else []
                        if isinstance(contests_list, list) and not any(str(c.get("id") or "").lower() == cid for c in contests_list):
                            if start_ep <= 0 and incoming_subs:
                                eps = [int(s.get("epoch_second") or 0) for s in incoming_subs if int(s.get("epoch_second") or 0) > 0]
                                if eps:
                                    start_ep = min(eps)
                            contests_list.append({
                                "id": cid,
                                "title": contest_title,
                                "start_epoch_second": start_ep,
                                "duration_second": dur_sec if dur_sec > 0 else 6000,
                                "rate_change": "All",
                            })
                            coach_cli.save_json(contests_path, contests_list)

                        # 2) Merge problems into merged-problems.json if missing
                        if incoming_probs:
                            merged_path = cfg.cache_dir / "merged-problems.json"
                            merged_list = coach_cli.load_json(merged_path) if merged_path.exists() else []
                            if isinstance(merged_list, list):
                                existing_pids = {str(p.get("id") or "").lower() for p in merged_list}
                                added_p = False
                                for pr in incoming_probs:
                                    pid = str(pr.get("id") or "").strip().lower()
                                    if pid and pid not in existing_pids:
                                        existing_pids.add(pid)
                                        merged_list.append({
                                            "id": pid,
                                            "contest_id": cid,
                                            "problem_index": str(pr.get("problem_index") or pid.split("_")[-1].upper()),
                                            "name": str(pr.get("title") or pid),
                                            "title": str(pr.get("title") or pid),
                                            "solver_count": 0,
                                        })
                                        added_p = True
                                if added_p:
                                    coach_cli.save_json(merged_path, merged_list)

                        # 3) Merge submissions into submissions_<user>.json
                        subs_path = cfg.cache_dir / f"submissions_{cfg.user}.json"
                        subs_list = coach_cli.load_json(subs_path) if subs_path.exists() else []
                        if not isinstance(subs_list, list):
                            subs_list = []
                        seen_ids = {int(s["id"]) for s in subs_list if s.get("id") is not None and str(s["id"]).isdigit()}
                        sig_to_idx = {
                            (int(s.get("epoch_second") or 0), str(s.get("problem_id") or "").lower(), str(s.get("result") or "")): i
                            for i, s in enumerate(subs_list)
                        }
                        added_cnt = 0
                        upgraded_cnt = 0
                        for s in incoming_subs:
                            pid = str(s.get("problem_id") or "").strip().lower()
                            res_str = str(s.get("result") or "").strip()
                            ep = int(s.get("epoch_second") or 0)
                            if not pid or not res_str or ep <= 0:
                                continue
                            sid_raw = s.get("id")
                            sid_int = int(sid_raw) if (sid_raw is not None and str(sid_raw).isdigit()) else None
                            sig = (ep, pid, res_str)
                            if sig in sig_to_idx:
                                ex_idx = sig_to_idx[sig]
                                ex_id = int(subs_list[ex_idx].get("id") or 0)
                                # Upgrade synthetic fallback ID (>= 10^12) to real AtCoder submission ID
                                if sid_int is not None and 0 < sid_int < 1_000_000_000_000 and ex_id >= 1_000_000_000_000:
                                    subs_list[ex_idx]["id"] = sid_int
                                    seen_ids.add(sid_int)
                                    upgraded_cnt += 1
                                continue
                            if sid_int is not None and sid_int in seen_ids:
                                continue
                            rec = {
                                "id": sid_int if sid_int is not None else int(f"{ep}{abs(hash(pid + res_str)) % 1000:03d}"),
                                "epoch_second": ep,
                                "problem_id": pid,
                                "contest_id": cid,
                                "user_id": cfg.user,
                                "language": str(s.get("language") or "C++"),
                                "point": float(s.get("point") or 0.0),
                                "length": int(s.get("length") or 0),
                                "result": res_str,
                                "execution_time": int(s.get("execution_time") or 0),
                            }
                            subs_list.append(rec)
                            seen_ids.add(int(rec["id"]))
                            sig_to_idx[sig] = len(subs_list) - 1
                            added_cnt += 1
                        if added_cnt > 0 or upgraded_cnt > 0:
                            subs_list.sort(key=lambda x: int(x.get("epoch_second") or 0))
                            coach_cli.save_json(subs_path, subs_list)

                        # Run fast prospective blind diff estimation for all contest problems
                        target_pids = sorted({
                            str(p.get("id") or "").strip().lower()
                            for p in incoming_probs if str(p.get("id") or "").strip()
                        } | {
                            str(s.get("problem_id") or "").strip().lower()
                            for s in incoming_subs if str(s.get("problem_id") or "").strip()
                        })
                        est_map = {}
                        if target_pids:
                            try:
                                import diff_model_eval as _dme
                                est_map = _dme.predict_new_problems_blind(
                                    target_pids, cid, cache_dir=cfg.cache_dir, data_dir=cfg.data_dir, use_embed=True
                                )
                            except Exception:
                                est_map = {}

                        # Optional explicit new_rating if passed by extension
                        exp_new_rating = body.get("new_rating")
                        if exp_new_rating is not None:
                            try:
                                _st_path = cfg.data_dir / "dashboard_state.json"
                                if _st_path.exists():
                                    _st_obj = coach_cli.load_json(_st_path)
                                    coach_cli.sync_profile_rating_from_history(
                                        _st_obj, cfg.user, cfg.cache_dir, cfg.data_dir,
                                        explicit_new_rating=int(exp_new_rating),
                                    )
                            except Exception:
                                pass

                        _summary, bundle = coach_cli.run_sync_pipeline(
                            user=cfg.user,
                            cache_dir=cfg.cache_dir,
                            data_dir=cfg.data_dir,
                            offline=True,
                        )
                        _prof = (bundle.get("state") or {}).get("profile") or {}
                    auto_rev_started = False
                    if bool(body.get("auto_review", True)) and incoming_subs:
                        _ak, _ = load_gemini_config(cfg.data_dir)
                        if _ak:
                            auto_rev_started = True
                            threading.Thread(
                                target=run_contest_problem_reviews,
                                args=(cfg, cid),
                                kwargs={"force": False},
                                daemon=True,
                            ).start()
                    self._send_json({
                        "ok": True,
                        "contest_id": cid,
                        "added_submissions": added_cnt,
                        "total_received": len(incoming_subs),
                        "total_problems": len(target_pids),
                        "estimated_count": len(est_map),
                        "estimated_diffs": {k: v.get("prior_mean") for k, v in est_map.items()},
                        "profile": _prof,
                        "auto_review_started": auto_rev_started,
                        "contest_retrospectives": bundle.get("contest_retrospectives", []),
                    })
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/contest_review/queue_problem":
                try:
                    body = self._read_json_body()
                    pid = str(body.get("problem_id") or "").strip().lower()
                    cid = str(body.get("contest_id") or (pid.split("_")[0] if "_" in pid else "")).strip().lower()
                    title = str(body.get("title") or pid).strip()
                    diff_raw = body.get("difficulty")
                    diff_val = int(diff_raw) if diff_raw is not None and str(diff_raw).strip() != "" else None
                    wa_cnt = int(body.get("wa_count") or 0)
                    if not pid:
                        self._send_json({"error": "`problem_id` is required."}, HTTPStatus.BAD_REQUEST)
                        return
                    with STATE_LOCK:
                        rq = coach_cli.load_review_queue(cfg.data_dir)
                        existing = next((x for x in rq if str(x.get("problem_id") or "").lower() == pid and x.get("status") != "reviewed"), None)
                        if existing:
                            self._send_json({"ok": True, "already_exists": True, "item": existing})
                            return
                        now_iso = datetime.now(coach_cli.JST).isoformat(timespec="seconds")
                        now_ep = int(datetime.now(coach_cli.JST).timestamp())
                        col = coach_cli.diff_color(diff_val) if hasattr(coach_cli, "diff_color") and diff_val is not None else "gray"
                        new_item = {
                            "id": f"cr_{pid}_{now_ep}",
                            "detected_at": now_iso,
                            "submitted_at": now_iso,
                            "submitted_epoch": now_ep,
                            "problem_id": pid,
                            "title": title,
                            "difficulty": diff_val,
                            "color": col,
                            "problem_url": f"https://atcoder.jp/contests/{cid}/tasks/{pid}",
                            "category": "contest_miss",
                            "reasons": [f"本番コンテスト({cid.upper()})振り返りから復習登録"],
                            "wa_count": wa_cnt,
                            "elapsed_sec": 0,
                            "anchor_submission_id": None,
                            "latest_non_ac_submission_id": None,
                            "latest_non_ac_url": "",
                            "ac_submission_id": None,
                            "ac_url": "",
                            "status": "pending",
                            "reviewed_at": None,
                            "user_comments": [],
                            "feedback": None,
                        }
                        rq.insert(0, new_item)
                        coach_cli.save_review_queue(cfg.data_dir, rq)
                    self._send_json({"ok": True, "already_exists": False, "item": new_item})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/requests":
                try:
                    body = self._read_json_body()
                    pid = str(body.get("problem_id") or "").strip().lower()
                    req_type = str(body.get("request_type") or "review").strip()
                    if not pid and not str(body.get("user_note") or "").strip():
                        self._send_json({"error": "`problem_id` または `user_note` が必要です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    with STATE_LOCK:
                        entry = coach_cli.add_pending_request(cfg.data_dir, body)
                        reqs = coach_cli.load_pending_requests(cfg.data_dir)
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({
                        "ok": True,
                        "entry": entry,
                        "pending_requests": reqs,
                        "pending_count": sum(1 for x in reqs if x.get("status") == "pending"),
                    })
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/requests/resolve":
                try:
                    body = self._read_json_body()
                    req_id = str(body.get("id") or "").strip()
                    status = str(body.get("status") or "done").strip()
                    note = str(body.get("resolution_note") or "").strip()
                    if not req_id:
                        self._send_json({"error": "`id` は必須です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    with STATE_LOCK:
                        reqs = coach_cli.resolve_pending_request(cfg.data_dir, req_id, status=status, resolution_note=note)
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({
                        "ok": True,
                        "pending_requests": reqs,
                        "pending_count": sum(1 for x in reqs if x.get("status") == "pending"),
                    })
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/curriculum/toggle":
                try:
                    body = self._read_json_body()
                    item_id = str(body.get("item_id") or "").strip()
                    if not item_id:
                        self._send_json({"error": "`item_id` が必要です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    with STATE_LOCK:
                        st = coach_cli.load_json(cfg.data_dir / "dashboard_state.json") if (cfg.data_dir / "dashboard_state.json").exists() else {}
                        done_list = list(st.get("curriculum_done") or [])
                        if item_id in done_list:
                            done_list = [x for x in done_list if x != item_id]
                            now_done = False
                        else:
                            done_list.append(item_id)
                            now_done = True
                        st["curriculum_done"] = done_list
                        bundle = refresh_bundle_and_standalone(cfg, st)
                    self._send_json({"ok": True, "item_id": item_id, "done": now_done, "curriculum": bundle.get("curriculum")})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/system/reset_review_and_patterns":
                try:
                    import shutil
                    ts = datetime.now(coach_cli.JST).strftime("%Y%m%d_%H%M%S")
                    bak_dir = cfg.data_dir / "backups" / f"reset_{ts}"
                    bak_dir.mkdir(parents=True, exist_ok=True)
                    with STATE_LOCK:
                        for fname in ("dashboard_state.json", "review_queue.json", "pattern_book.json"):
                            fp = cfg.data_dir / fname
                            if fp.exists():
                                shutil.copy2(fp, bak_dir / fname)
                        st = coach_cli.load_json(cfg.data_dir / "dashboard_state.json") if (cfg.data_dir / "dashboard_state.json").exists() else {}
                        prev_wl = len(st.get("weakness_logs") or [])
                        prev_rq = len(coach_cli.load_review_queue(cfg.data_dir))
                        prev_pb = len(coach_cli.load_pattern_book(cfg.data_dir))
                        st["weakness_logs"] = []
                        coach_cli.save_review_queue(cfg.data_dir, [])
                        coach_cli.save_pattern_book(cfg.data_dir, [])
                        bundle = refresh_bundle_and_standalone(cfg, st)
                    self._send_json({
                        "ok": True,
                        "cleared": {"weakness_logs": prev_wl, "review_queue": prev_rq, "pattern_book": prev_pb},
                        "backup_dir": f"data/backups/reset_{ts}",
                        "state": bundle.get("state"),
                        "review_queue": bundle.get("review_queue") or [],
                        "pattern_book": bundle.get("pattern_book") or [],
                        "bug_dna": bundle.get("bug_dna"),
                    })
                except Exception as exc:
                    self._send_json({"error": f"初期化に失敗しました: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/external_catalog/sync":
                try:
                    import sync_external_catalog as ext_sync  # type: ignore
                    body = self._read_json_body()
                    cf_min = int(body.get("cf_min_rating") or 800)
                    cf_max = int(body.get("cf_max_rating") or 2900)
                    min_solved = int(body.get("min_solved") or 400)
                    yuki_min = float(body.get("yuki_min_level") or 1.5)
                    yuki_max = float(body.get("yuki_max_level") or 5.0)
                    res = ext_sync.sync_external_catalog(
                        data_dir=cfg.data_dir,
                        cf_min_rating=cf_min,
                        cf_max_rating=cf_max,
                        min_solved=min_solved,
                        yuki_min_level=yuki_min,
                        yuki_max_level=yuki_max,
                    )
                    with STATE_LOCK:
                        bundle = refresh_bundle_and_standalone(cfg, None)
                    self._send_json({
                        "ok": True,
                        "counts": res.get("counts"),
                        "warnings": res.get("warnings") or [],
                        "curriculum": bundle.get("curriculum"),
                    })
                except Exception as exc:
                    self._send_json({"error": f"外部カタログ同期に失敗しました: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/custom_problem/generate":
                try:
                    body = self._read_json_body()
                    source_item_id = str(body.get("source_item_id") or "").strip()
                    raw_topic = str(body.get("topic") or "").strip()
                    req_diff = int(body.get("difficulty") or 1700)
                    existing_cps = coach_cli.load_custom_problems(cfg.data_dir)
                    recent_titles = [str(x.get("title") or "") for x in existing_cps[:12] if x.get("title")]
                    used_seed_ids = {str(x.get("source_item_id") or "") for x in existing_cps if x.get("source_item_id")}
                    st_cur = coach_cli.load_json(cfg.data_dir / "dashboard_state.json") if (cfg.data_dir / "dashboard_state.json").exists() else {}
                    done_seed_ids = set(str(x) for x in (st_cur.get("curriculum_done") or [])) | used_seed_ids

                    seed_info = coach_cli.get_external_curriculum_seed(source_item_id, data_dir=cfg.data_dir) if source_item_id else None
                    if not seed_info and raw_topic.startswith("外部良問アレンジ"):
                        site_f = ""
                        if "CSES" in raw_topic:
                            site_f = "cses"
                        elif "Codeforces" in raw_topic:
                            site_f = "codeforces"
                        elif "USACO" in raw_topic:
                            site_f = "usaco"
                        elif "yukicoder" in raw_topic.lower():
                            site_f = "yukicoder"
                        elif "aoj" in raw_topic.lower():
                            site_f = "aoj"
                        elif "Library Checker" in raw_topic:
                            site_f = "library checker"
                        seed_info = coach_cli.pick_random_external_seed(
                            done_ids=done_seed_ids,
                            site_filter=site_f,
                            target_diff=req_diff,
                            data_dir=cfg.data_dir,
                        )
                        if seed_info:
                            source_item_id = str(seed_info["id"])

                    if seed_info:
                        topic = raw_topic or f"外部良問アレンジ ({seed_info['site']})"
                        target_diff = int(body.get("difficulty") or seed_info.get("diff") or 1650)
                    else:
                        topic = raw_topic or "Bug DNA: 境界・添字・二分探索"
                        target_diff = req_diff
                    api_key, _ = load_gemini_config(cfg.data_dir)
                    if not api_key:
                        self._send_json({"error": "GEMINI_API_KEY が未設定のため自作問題を生成できません。"}, HTTPStatus.BAD_REQUEST)
                        return
                    sys_inst = (
                        "あなたはAtCoderの灰〜赤まで幅広い難易度に対応できるオリジナル問題作家です。\n"
                        "CSES・Codeforces・Library Checker等の海外・外部サイトの良問エッセンスを学び取り、そのまま翻訳・コピーするのではなく、"
                        "設定や条件に自然なひねり（オリジナリティ）を加えた日本語AtCoder形式のオリジナル問題を作成します。\n"
                        "必ず厳密に正しいテストケースとC++20想定解を持つ、高品質な競技プログラミング問題を1問だけJSONで出力してください。\n"
                        "JSON以外のテキスト（前置き・マークダウン説明）は一切書かず、純粋なJSONオブジェクトのみを出力してください。\n"
                        "重要: title・statement・constraints・input_format・output_format には、アルゴリズム名や元ネタ問題名などの解法ネタバレを一切書かないこと。\n"
                        "必須キー:\n"
                        "- title: 文字列（ネタバレなしの簡潔な日本語タイトル）\n"
                        "- estimated_diff: 整数（目標難易度を踏まえつつ、実際に生成した問題内容に合わせて50刻みに丸めず1の位まで査定した現代ABC相当Diff。例: 1684, 932, 2147）\n"
                        "- statement: 文字列（明確な日本語のAtCoder形式問題文。数式や変数・分数 \\frac{N(N+1)}{2} 等は必ず $...$ または $$...$$ で囲み、JSON内ではバックスラッシュを必ず二重エスケープ \\\\ にすること。外部サイト問題がベースの場合も、ストーリーと条件にオリジナルのひねりを加えること）\n"
                        "- constraints: 文字列（AtCoder風の改行区切り制約リスト。各数式は $1 \\le N \\le 10^5$ のように $...$ で囲み、想定解がC++で確実に0.1秒以内に通る妥当な制約にすること）\n"
                        "- input_format: 文字列（AtCoder風の標準入力形式。行ごとに改行し、変数は $N$ や $A_1 \\ A_2 \\ \\dots \\ A_N$ のように書くこと）\n"
                        "- output_format: 文字列（標準出力の形式。単一整数やYes/Noや数列など一意に判定できる出力にすること）\n"
                        "- trap_intent: 文字列（この問題で鍛える罠・境界条件・計算量の意図）\n"
                        "- inspiration_note: 文字列（AC後に表示するメモ：どの外部良問エッセンスをどうアレンジしてオリジナリティを出したかを2〜3文で説明）\n"
                        "- editorial: 文字列（解法と計算量の解説）\n"
                        "- reference_cpp: 文字列（#include <bits/stdc++.h> から始まる完全なC++20想定解。AtCoder Library の <atcoder/modint>, <atcoder/dsu>, <atcoder/fenwicktree>, <atcoder/segtree>, <atcoder/lazysegtree> 等も使用可。全テストケースで確実に正しい答えを高速出力すること）\n"
                        "- samples: 配列（3〜4件。一般的なAtCoder ABC/ARCと同等の強さにする。各要素は {name, input, output, explanation}。input/outputは末尾改行あり文字列。Sample 1は手計算で確認できる小規模ケース、Sample 2は素朴な貪欲・誤読・同値や例外（0/-1等）を弾けるひねりのあるケース、Sample 3〜4は N=8〜15 程度や大きな値・mod 998244353 を含み、誤解法やオフバイワン・オーバーフローをサンプル段階で落とせる強めのケースにすること）\n"
                        "- hidden_tests: 配列（6〜7件。各要素は {name, category, input, output}。category は \"corner\" を基本とし、N=1最小ケース・答え0/自明ケース・境界値・同値連続・64bitオーバーフロー・ソート済/逆順・穴となるハックケースを必ず網羅すること）\n"
                        "- generator_py: 文字列（標準ライブラリのみ・乱数シード固定 random.Random(42) の自己完結Python3スクリプト。引数なしの関数 generate_cases() を定義し、9〜11件の {\"name\": str, \"category\": str, \"input\": str} のリストを返すこと。category は \"small\" (小規模ランダム2件), \"corner\" (大きめの極端/穴ケース：全同値・交互・星型/鎖型グラフ等2件), \"medium\" (中規模ランダム2〜3件), \"large\" (制約最大級 N=N_max 付近のランダム＆最悪・TLE検証ケース3〜4件) を満遍なく生成すること。各ケースの入力は問題文の制約を厳密に満たし、1ケースあたりの入力テキストが2MBを超えない範囲に収めること）"
                    )
                    if seed_info:
                        prompt_text = (
                            f"【外部サイト良問ベースのアレンジ生成】\n"
                            f"着想元サイト: {seed_info['site']}\n"
                            f"着想元問題: {seed_info['title']}\n"
                            f"取り入れるアルゴリズム本質とアレンジ指針: {seed_info['essence']}\n"
                            f"目標難易度: 現代AtCoder Diff {target_diff} 相当\n"
                            "条件:\n"
                            "1. 単なる日本語訳にせず、必ず新しい設定・ストーリーと1つ以上の条件アレンジを加えて完全初見のオリジナル問題にすること。\n"
                            "2. 問題文・タイトルには着想元問題名や解法アルゴリズム名を書かないこと（ネタバレ禁止）。\n"
                            "3. 出力は一意に定まる形式（整数1個、Yes/No、数列など）にし、浮動小数点誤差が出ないようにすること。\n"
                            "4. samples は3〜4件とし、AtCoder本番並みに強くすること（Sample 1: 仕様理解用の小規模、Sample 2: 誤読/素朴解/境界を弾くケース、Sample 3〜4: N=8〜15規模やmod/64bitを含む強めの検証ケース）。\n"
                            "5. hidden_tests（6〜7件のコーナー/穴ケース）＋ generator_py（9〜11件の小規模・極端コーナー・中規模・制約最大級大規模ケース）で合計18〜20ケースの網羅的なテストセットを構築すること。\n"
                            "6. reference_cpp は実際に g++ -std=gnu++20 -O2 (ACL利用可) でコンパイルして全ケース（最大制約含む）を高速に正解する完全なコードを書くこと。\n"
                        )
                    else:
                        ext_hint = ""
                        if "外部良問アレンジ" in topic:
                            ext_hint = (
                                "着想方針: CSES・Codeforces・Library Checker 等の定番・良問からアルゴリズムのエッセンスを取り入れつつ、"
                                "そのままの翻訳ではなくストーリー・制約・条件に自然なひねりを加えたオリジナル日本語問題にすること。\n"
                            )
                        prompt_text = (
                            f"テーマ: {topic}\n"
                            f"{ext_hint}"
                            f"目標難易度: 現代AtCoder Diff {target_diff} 相当\n"
                            "条件:\n"
                            "1. 問題文・タイトルには解法アルゴリズム名や元ネタ問題名を書かないこと（ネタバレ禁止）。\n"
                            "2. 出力は一意に定まる形式（整数1個、Yes/No、数列など）にし、浮動小数点誤差が出ないようにすること。\n"
                            "3. samples は3〜4件とし、AtCoder本番並みに強くすること（Sample 1: 仕様理解用の小規模、Sample 2: 誤読/素朴解/境界を弾くケース、Sample 3〜4: N=8〜15規模やmod/64bitを含む強めの検証ケース）。\n"
                            "4. hidden_tests（6〜7件のコーナー/穴ケース）＋ generator_py（9〜11件の小規模・極端コーナー・中規模・制約最大級大規模ケース）で合計18〜20ケースの網羅的なテストセットを構築すること。\n"
                            "5. reference_cpp は実際に g++ -std=gnu++20 -O2 (ACL利用可) でコンパイルして全ケース（最大制約含む）を高速に正解する完全なコードを書くこと。\n"
                        )
                    if recent_titles:
                        prompt_text += "既出の自作問題タイトル（これらと設定・題材が被らない完全初見問題にすること）: " + " / ".join(recent_titles[:8]) + "\n"
                    def _parse_llm_json_lenient(txt: str) -> dict[str, Any]:
                        c = str(txt or "").strip()
                        if "```" in c:
                            m_j = re.search(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", c)
                            if m_j:
                                c = m_j.group(1)
                        fb, lb = c.find("{"), c.rfind("}")
                        if fb != -1 and lb > fb:
                            c = c[fb : lb + 1]
                        try:
                            return json.loads(c)
                        except json.JSONDecodeError:
                            # Repair unescaped LaTeX/C++ backslashes (e.g. \le, \sum, \times, \dots)
                            repaired = re.sub(r'\\(?!(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))', r'\\\\', c)
                            try:
                                return json.loads(repaired, strict=False)
                            except json.JSONDecodeError:
                                repaired2 = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', ' ', repaired)
                                return json.loads(repaired2, strict=False)

                    raw_text, used_model = call_gemini_generate(
                        cfg.data_dir,
                        sys_inst=sys_inst,
                        prompt_text=prompt_text,
                        temperature=0.55,
                        response_mime_type="application/json",
                        prefer_pro=True,
                        allow_weak_fallback=False,
                        timeout_sec=120,
                    )
                    prob_obj = _parse_llm_json_lenient(raw_text)

                    samples = []
                    for i, s in enumerate(prob_obj.get("samples") or [], 1):
                        if isinstance(s, dict) and s.get("input") is not None:
                            samples.append({
                                "name": str(s.get("name") or f"Sample {i}"),
                                "kind": "sample",
                                "input": str(s.get("input")),
                                "output": str(s.get("output") or ""),
                                "explanation": sanitize_latex_text(s.get("explanation") or ""),
                            })
                    hidden = []
                    for i, h in enumerate(prob_obj.get("hidden_tests") or [], 1):
                        if isinstance(h, dict) and h.get("input") is not None:
                            inp_s = str(h.get("input"))
                            if inp_s and not inp_s.endswith("\n"):
                                inp_s += "\n"
                            hidden.append({
                                "name": str(h.get("name") or f"Corner {i}"),
                                "kind": "hidden",
                                "category": str(h.get("category") or "corner").strip().lower(),
                                "input": inp_s,
                                "output": str(h.get("output") or ""),
                            })

                    generator_py = str(prob_obj.get("generator_py") or "").strip()

                    if not samples and not hidden:
                        raise ValueError("テストケースが生成されませんでした。もう一度お試しください。")

                    ref_cpp = str(prob_obj.get("reference_cpp") or "").strip()
                    verified_by_ref = False
                    if ref_cpp and samples:
                        # Step 1: Verify reference_cpp strictly against samples first (NEVER silently corrupt sample outputs!)
                        samp_res = coach_cli.judge_cpp_submission(ref_cpp, samples, time_limit_ms=2500)
                        if samp_res.get("verdict") != "AC":
                            # Attempt 1 automatic self-repair pass with Gemini if reference_cpp disagrees with samples
                            try:
                                mismatch_lines = []
                                for sc_res in (samp_res.get("cases") or []):
                                    if sc_res.get("status") != "AC":
                                        mismatch_lines.append(
                                            f"- {sc_res.get('name')}: status={sc_res.get('status')}, "
                                            f"expected={sc_res.get('expected')}, actual={sc_res.get('actual')}, "
                                            f"detail={sc_res.get('detail') or ''}"
                                        )
                                if samp_res.get("compile_error"):
                                    mismatch_lines.append(f"CE: {str(samp_res.get('compile_error'))[:400]}")
                                repair_prompt = (
                                    "直前に生成した自作問題で、想定解 reference_cpp とサンプルケースが一致しませんでした。\n"
                                    "不一致内容:\n" + "\n".join(mismatch_lines) + "\n\n"
                                    "問題文とサンプル解説を丁寧に再検証し、数学的に正しい reference_cpp と整合する samples / hidden_tests に修正した"
                                    "JSONオブジェクト（キー: reference_cpp, samples, hidden_tests）のみを返してください。\n"
                                    f"元の問題文:\n{prob_obj.get('statement') or ''}\n"
                                    f"元のsamples:\n{json.dumps(samples, ensure_ascii=False)}\n"
                                    f"元のreference_cpp:\n{ref_cpp}\n"
                                )
                                rep_raw, _ = call_gemini_generate(
                                    cfg.data_dir,
                                    sys_inst="あなたは厳密な競技プログラミング問題の検算者です。純粋なJSONオブジェクトのみを出力してください。",
                                    prompt_text=repair_prompt,
                                    temperature=0.2,
                                    response_mime_type="application/json",
                                    prefer_pro=True,
                                    allow_weak_fallback=False,
                                    timeout_sec=120,
                                )
                                rep_obj = _parse_llm_json_lenient(rep_raw)
                                if isinstance(rep_obj, dict):
                                    if rep_obj.get("reference_cpp"):
                                        ref_cpp = str(rep_obj["reference_cpp"]).strip()
                                    if isinstance(rep_obj.get("samples"), list) and rep_obj["samples"]:
                                        samples = [
                                            {
                                                "name": str(s.get("name") or f"Sample {i}"),
                                                "kind": "sample",
                                                "input": str(s.get("input")),
                                                "output": str(s.get("output") or ""),
                                                "explanation": sanitize_latex_text(s.get("explanation") or ""),
                                            }
                                            for i, s in enumerate(rep_obj["samples"], 1)
                                            if isinstance(s, dict) and s.get("input") is not None
                                        ]
                                    if isinstance(rep_obj.get("hidden_tests"), list) and rep_obj["hidden_tests"]:
                                        hidden = [
                                            {
                                                "name": str(h.get("name") or f"Corner {i}"),
                                                "kind": "hidden",
                                                "category": str(h.get("category") or "corner").strip().lower(),
                                                "input": str(h.get("input")) + ("" if str(h.get("input")).endswith("\n") else "\n"),
                                                "output": str(h.get("output") or ""),
                                            }
                                            for i, h in enumerate(rep_obj["hidden_tests"], 1)
                                            if isinstance(h, dict) and h.get("input") is not None
                                        ]
                                    samp_res = coach_cli.judge_cpp_submission(ref_cpp, samples, time_limit_ms=2500)
                            except Exception:
                                pass

                        # Step 2: Expand hidden tests using generator_py (small/corner/medium/large) up to 20 total cases
                        max_hidden_allowed = max(12, 20 - len(samples))
                        if generator_py and samp_res.get("verdict") == "AC":
                            gen_cases, _gen_err = coach_cli.run_custom_test_generator(
                                generator_py,
                                max_cases=max(1, max_hidden_allowed - len(hidden) + 3),
                                timeout_sec=8.0,
                            )
                            if gen_cases:
                                seen_inputs = {str(s.get("input") or "").strip() for s in samples} | {
                                    str(h.get("input") or "").strip() for h in hidden
                                }
                                for gc in gen_cases:
                                    if len(hidden) >= max_hidden_allowed:
                                        break
                                    key = str(gc.get("input") or "").strip()
                                    if not key or key in seen_inputs:
                                        continue
                                    seen_inputs.add(key)
                                    hidden.append(gc)

                        # Step 3: Compute verified exact expected outputs for all hidden tests via compiled reference_cpp
                        if samp_res.get("verdict") == "AC":
                            if hidden:
                                ref_out = coach_cli.compute_reference_outputs(ref_cpp, hidden, time_limit_ms=3000)
                                if ref_out.get("ok"):
                                    verified_hidden: list[dict[str, Any]] = []
                                    for h_item, r_item in zip(hidden, ref_out.get("results") or []):
                                        if r_item.get("ok") and r_item.get("output"):
                                            h_copy = dict(h_item)
                                            h_copy["output"] = str(r_item["output"])
                                            verified_hidden.append(h_copy)
                                    if verified_hidden:
                                        hidden = verified_hidden
                                        verified_by_ref = True
                            else:
                                verified_by_ref = True

                    # Ensure every hidden case has a non-empty output (filter out uncomputed generator cases if ref failed)
                    hidden = [h for h in hidden if str(h.get("output") or "").strip() != ""]

                    raw_est_d = prob_obj.get("estimated_diff")
                    try:
                        est_diff_val = max(0, min(4000, int(round(float(raw_est_d))))) if raw_est_d is not None else target_diff
                    except Exception:
                        est_diff_val = target_diff
                    pid = "custom_" + datetime.now(coach_cli.JST).strftime("%Y%m%d_%H%M%S")
                    cat_counts: dict[str, int] = {}
                    for h in hidden:
                        c_key = str(h.get("category") or "hidden")
                        cat_counts[c_key] = cat_counts.get(c_key, 0) + 1
                    entry = {
                        "id": pid,
                        "title": str(prob_obj.get("title") or f"自作問題 ({topic})"),
                        "topic": topic,
                        "difficulty": est_diff_val,
                        "estimated_diff": est_diff_val,
                        "target_diff": target_diff,
                        "user_diff": None,
                        "user_diff_note": "",
                        "user_rated_at": "",
                        "time_limit_ms": 2000,
                        "statement": sanitize_latex_text(prob_obj.get("statement") or ""),
                        "constraints": sanitize_latex_text(prob_obj.get("constraints") or ""),
                        "input_format": sanitize_latex_text(prob_obj.get("input_format") or ""),
                        "output_format": sanitize_latex_text(prob_obj.get("output_format") or ""),
                        "trap_intent": sanitize_latex_text(prob_obj.get("trap_intent") or ""),
                        "inspiration_note": sanitize_latex_text(prob_obj.get("inspiration_note") or ""),
                        "source_item_id": source_item_id,
                        "source_site": str(seed_info["site"]) if seed_info else "",
                        "source_title": str(seed_info["title"]) if seed_info else "",
                        "editorial": sanitize_latex_text(prob_obj.get("editorial") or ""),
                        "reference_cpp": ref_cpp,
                        "samples": samples,
                        "hidden_tests": coach_cli.strip_custom_tests_for_metadata(hidden),
                        "test_summary": {"samples": len(samples), "hidden": len(hidden), "categories": cat_counts},
                        "verified_by_ref": verified_by_ref,
                        "model": used_model,
                        "status": "未AC",
                        "created_at": datetime.now(coach_cli.JST).strftime("%Y-%m-%d %H:%M JST"),
                        "solved_at": "",
                        "solve_sec": None,
                    }
                    with STATE_LOCK:
                        coach_cli.save_custom_problem_tests(cfg.data_dir, pid, hidden)
                        items = coach_cli.load_custom_problems(cfg.data_dir)
                        items.insert(0, entry)
                        items = items[:40]
                        coach_cli.save_custom_problems(cfg.data_dir, items)
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({"ok": True, "problem": entry, "custom_problems": items})
                except Exception as exc:
                    self._send_json({"error": f"自作問題の生成に失敗しました: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/custom_problem/judge":
                try:
                    body = self._read_json_body()
                    pid = str(body.get("problem_id") or "").strip()
                    code = str(body.get("code") or "")
                    items = coach_cli.load_custom_problems(cfg.data_dir)
                    target = next((x for x in items if str(x.get("id") or "") == pid), None)
                    if not target:
                        self._send_json({"error": f"問題 `{pid}` が見つかりません。"}, HTTPStatus.NOT_FOUND)
                        return
                    hidden_cases = coach_cli.load_custom_problem_tests(cfg.data_dir, target)
                    all_cases = list(target.get("samples") or []) + hidden_cases
                    tlim = int(target.get("time_limit_ms") or 2000)
                    raw_solve_sec = body.get("solve_sec")
                    try:
                        solve_sec = int(raw_solve_sec) if raw_solve_sec is not None and int(raw_solve_sec) > 0 else None
                    except Exception:
                        solve_sec = None
                    res = coach_cli.judge_cpp_submission(code, all_cases, time_limit_ms=tlim)
                    updated_curriculum = None
                    updated_daily = None
                    auto_synced_item_id = ""
                    if res.get("verdict") == "AC":
                        with STATE_LOCK:
                            items = coach_cli.load_custom_problems(cfg.data_dir)
                            src_item_id = ""
                            for x in items:
                                if str(x.get("id") or "") == pid:
                                    x["status"] = "AC"
                                    x["solved_at"] = datetime.now(coach_cli.JST).strftime("%Y-%m-%d %H:%M JST")
                                    x["last_ac_code"] = code[:24000]
                                    if solve_sec is not None:
                                        x["solve_sec"] = solve_sec
                                    src_item_id = str(x.get("source_item_id") or "").strip()
                                    break
                            coach_cli.save_custom_problems(cfg.data_dir, items)
                            st_override = None
                            if src_item_id:
                                st = coach_cli.load_json(cfg.data_dir / "dashboard_state.json") if (cfg.data_dir / "dashboard_state.json").exists() else {}
                                done_list = list(st.get("curriculum_done") or [])
                                if src_item_id not in done_list:
                                    done_list.append(src_item_id)
                                    st["curriculum_done"] = done_list
                                    st_override = st
                                auto_synced_item_id = src_item_id
                                # Also mark matching Today's Mission anti_overfit slot as done
                                try:
                                    today_iso = datetime.now(coach_cli.JST).date().isoformat()
                                    dp_store = coach_cli.load_daily_plan_store(cfg.data_dir)
                                    plan = (dp_store.get("plans") or {}).get(today_iso)
                                    if isinstance(plan, dict) and isinstance(plan.get("items"), list):
                                        changed_dp = False
                                        for slot in plan["items"]:
                                            if isinstance(slot, dict) and str(slot.get("problem_id") or "") == src_item_id and not slot.get("done"):
                                                slot["done"] = True
                                                changed_dp = True
                                        if changed_dp:
                                            coach_cli.save_daily_plan_store(cfg.data_dir, dp_store)
                                except Exception:
                                    pass
                            bundle = refresh_bundle_and_standalone(cfg, st_override)
                            updated_curriculum = bundle.get("curriculum")
                            updated_daily = bundle.get("daily_plan")
                    self._send_json({
                        "ok": True,
                        "result": res,
                        "custom_problems": items,
                        "curriculum": updated_curriculum,
                        "daily_plan": updated_daily,
                        "auto_synced_item_id": auto_synced_item_id,
                    })
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/custom_problem/delete":
                try:
                    body = self._read_json_body()
                    pid = str(body.get("problem_id") or "").strip()
                    with STATE_LOCK:
                        coach_cli.delete_custom_problem_tests(cfg.data_dir, pid)
                        items = [x for x in coach_cli.load_custom_problems(cfg.data_dir) if str(x.get("id") or "") != pid]
                        coach_cli.save_custom_problems(cfg.data_dir, items)
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({"ok": True, "custom_problems": items})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/custom_problem/rate":
                try:
                    body = self._read_json_body()
                    pid = str(body.get("problem_id") or "").strip()
                    raw_ud = body.get("user_diff")
                    note = str(body.get("note") or "").strip()[:200]
                    if not pid:
                        self._send_json({"error": "problem_id を指定してください。"}, HTTPStatus.BAD_REQUEST)
                        return
                    with STATE_LOCK:
                        items = coach_cli.load_custom_problems(cfg.data_dir)
                        updated_prob = None
                        for x in items:
                            if str(x.get("id") or "") == pid:
                                if x.get("estimated_diff") is None:
                                    x["estimated_diff"] = int(x.get("difficulty") or 1600)
                                if raw_ud is None or str(raw_ud).strip() == "":
                                    x["user_diff"] = None
                                    x["user_diff_note"] = ""
                                    x["user_rated_at"] = ""
                                    x["difficulty"] = int(x.get("estimated_diff") or 1600)
                                else:
                                    ud_val = max(0, min(4000, int(round(float(raw_ud)))))
                                    use_bayes = body.get("use_bayes", True) is not False
                                    prior_m = float(x.get("estimated_diff") or x.get("difficulty") or ud_val)
                                    if use_bayes:
                                        b_res = coach_cli.bayesian_update_diff(prior_m, prior_std=320.0, user_diff=float(ud_val), user_std=200.0)
                                        x["user_diff"] = ud_val
                                        x["difficulty"] = b_res["posterior"]
                                        x["bayes_diff_info"] = b_res
                                    else:
                                        x["user_diff"] = ud_val
                                        x["difficulty"] = ud_val
                                        x.pop("bayes_diff_info", None)
                                    x["user_diff_note"] = note
                                    x["user_rated_at"] = datetime.now(coach_cli.JST).strftime("%Y-%m-%d %H:%M JST")
                                updated_prob = x
                                break
                        if updated_prob is None:
                            self._send_json({"error": f"問題 `{pid}` が見つかりません。"}, HTTPStatus.NOT_FOUND)
                            return
                        coach_cli.save_custom_problems(cfg.data_dir, items)
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({"ok": True, "problem": updated_prob, "custom_problems": items})
                except Exception as exc:
                    self._send_json({"error": f"Diff査定の保存に失敗しました: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/custom_problem/regenerate_tests":
                try:
                    body = self._read_json_body()
                    pid = str(body.get("problem_id") or "").strip()
                    if not pid:
                        self._send_json({"error": "problem_id を指定してください。"}, HTTPStatus.BAD_REQUEST)
                        return
                    items_cur = coach_cli.load_custom_problems(cfg.data_dir)
                    target = next((x for x in items_cur if str(x.get("id") or "") == pid), None)
                    if not target:
                        self._send_json({"error": f"問題 `{pid}` が見つかりません。"}, HTTPStatus.NOT_FOUND)
                        return
                    api_key, _ = load_gemini_config(cfg.data_dir)
                    if not api_key:
                        self._send_json({"error": "GEMINI_API_KEY が未設定のためテストケースを再生成できません。"}, HTTPStatus.BAD_REQUEST)
                        return

                    regen_sys = (
                        "あなたは厳密な競技プログラミング問題のテストケース＆想定解の検算エンジニアです。\n"
                        "与えられた問題文・制約・入出力形式は一切変更せず、その問題に対して数学的に100%正しい C++20 想定解と、"
                        "AtCoder本番並みに強いサンプル（3〜4件）＋網羅的な隠しテスト（合計15〜20件）をJSONのみで出力してください。\n"
                        "JSON以外の前置き・説明は一切書かないこと。\n"
                        "必須キー:\n"
                        "- reference_cpp: 文字列（#include <bits/stdc++.h> から始まる完全なC++20想定解。AtCoder Library の <atcoder/modint>, <atcoder/dsu>, <atcoder/segtree> 等も使用可。全制約で高速に正解すること）\n"
                        "- editorial: 文字列（正しい解法と計算量の簡潔な解説）\n"
                        "- samples: 配列（3〜4件。{name, input, output, explanation}。Sample 1は小規模確認、Sample 2は素朴解・境界を弾くケース、Sample 3〜4は N=8〜15 規模や大きな値・mod を含む強めのケース）\n"
                        "- hidden_tests: 配列（6〜7件。{name, category, input, output}。category は \"corner\"。N=1・答え0・境界値・同値連続・64bitオーバーフロー・星型/鎖型・穴ケースを網羅）\n"
                        "- generator_py: 文字列（標準ライブラリのみ・random.Random(42)固定のPython3スクリプト。generate_cases() で 9〜11件の {\"name\", \"category\", \"input\"} を返す。small 2件 / corner 2件 / medium 2〜3件 / large 制約最大級 3〜4件）"
                    )
                    regen_prompt = (
                        f"対象問題タイトル: {target.get('title') or pid}\n"
                        f"問題文:\n{target.get('statement') or ''}\n\n"
                        f"制約:\n{target.get('constraints') or ''}\n\n"
                        f"入力形式:\n{target.get('input_format') or ''}\n\n"
                        f"出力形式:\n{target.get('output_format') or ''}\n\n"
                        "重要: 既存の想定解やサンプルに誤りがある可能性があるため、問題文と制約をゼロから厳密に読み直して正しい数学的結論と reference_cpp・samples・hidden_tests・generator_py を構築してください。"
                    )

                    def _parse_regen_json(txt: str) -> dict[str, Any]:
                        c = str(txt or "").strip()
                        if "```" in c:
                            m_j = re.search(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", c)
                            if m_j:
                                c = m_j.group(1)
                        fb, lb = c.find("{"), c.rfind("}")
                        if fb != -1 and lb > fb:
                            c = c[fb : lb + 1]
                        try:
                            return json.loads(c)
                        except json.JSONDecodeError:
                            repaired = re.sub(r'\\(?!(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))', r'\\\\', c)
                            try:
                                return json.loads(repaired, strict=False)
                            except json.JSONDecodeError:
                                repaired2 = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', ' ', repaired)
                                return json.loads(repaired2, strict=False)

                    raw_rg, used_model = call_gemini_generate(
                        cfg.data_dir,
                        sys_inst=regen_sys,
                        prompt_text=regen_prompt,
                        temperature=0.25,
                        response_mime_type="application/json",
                        prefer_pro=True,
                        allow_weak_fallback=False,
                        timeout_sec=120,
                    )
                    rg_obj = _parse_regen_json(raw_rg)
                    samples_new = []
                    for i, s in enumerate(rg_obj.get("samples") or [], 1):
                        if isinstance(s, dict) and s.get("input") is not None:
                            inp_s = str(s.get("input"))
                            if inp_s and not inp_s.endswith("\n"):
                                inp_s += "\n"
                            out_s = str(s.get("output") or "")
                            if out_s and not out_s.endswith("\n"):
                                out_s += "\n"
                            samples_new.append({
                                "name": str(s.get("name") or f"Sample {i}"),
                                "kind": "sample",
                                "input": inp_s,
                                "output": out_s,
                                "explanation": sanitize_latex_text(s.get("explanation") or ""),
                            })
                    hidden_new = []
                    for i, h in enumerate(rg_obj.get("hidden_tests") or [], 1):
                        if isinstance(h, dict) and h.get("input") is not None:
                            inp_s = str(h.get("input"))
                            if inp_s and not inp_s.endswith("\n"):
                                inp_s += "\n"
                            hidden_new.append({
                                "name": str(h.get("name") or f"Corner {i}"),
                                "kind": "hidden",
                                "category": str(h.get("category") or "corner").strip().lower(),
                                "input": inp_s,
                                "output": str(h.get("output") or ""),
                            })
                    gen_py = str(rg_obj.get("generator_py") or "").strip()
                    ref_cpp = str(rg_obj.get("reference_cpp") or "").strip()
                    if not ref_cpp or not samples_new:
                        raise ValueError("想定解またはサンプルの再生成に失敗しました。")

                    samp_res = coach_cli.judge_cpp_submission(ref_cpp, samples_new, time_limit_ms=2500)
                    if samp_res.get("verdict") != "AC":
                        try:
                            mismatch_lines = [
                                f"- {sc.get('name')}: status={sc.get('status')}, exp={sc.get('expected')}, act={sc.get('actual')}, detail={sc.get('detail') or ''}"
                                for sc in (samp_res.get("cases") or [])
                                if sc.get("status") != "AC"
                            ]
                            if samp_res.get("compile_error"):
                                mismatch_lines.append(f"CE: {str(samp_res.get('compile_error'))[:400]}")
                            rep_raw, _ = call_gemini_generate(
                                cfg.data_dir,
                                sys_inst="あなたは厳密な競技プログラミング問題の検算者です。純粋なJSONオブジェクトのみを出力してください。",
                                prompt_text=(
                                    "テストケース再生成で reference_cpp と samples が一致しませんでした。\n"
                                    "不一致:\n" + "\n".join(mismatch_lines) + "\n"
                                    f"問題文:\n{target.get('statement') or ''}\n"
                                    f"samples:\n{json.dumps(samples_new, ensure_ascii=False)}\n"
                                    f"reference_cpp:\n{ref_cpp}\n"
                                    "正しい reference_cpp と samples のみを含むJSON（キー: reference_cpp, samples）を返してください。"
                                ),
                                temperature=0.15,
                                response_mime_type="application/json",
                                prefer_pro=True,
                                allow_weak_fallback=False,
                                timeout_sec=120,
                            )
                            rep_obj = _parse_regen_json(rep_raw)
                            if isinstance(rep_obj, dict):
                                if rep_obj.get("reference_cpp"):
                                    ref_cpp = str(rep_obj["reference_cpp"]).strip()
                                if isinstance(rep_obj.get("samples"), list) and rep_obj["samples"]:
                                    samples_new = [
                                        {
                                            "name": str(s.get("name") or f"Sample {i}"),
                                            "kind": "sample",
                                            "input": str(s.get("input")) + ("" if str(s.get("input")).endswith("\n") else "\n"),
                                            "output": str(s.get("output") or "") + ("" if str(s.get("output") or "").endswith("\n") else "\n"),
                                            "explanation": sanitize_latex_text(s.get("explanation") or ""),
                                        }
                                        for i, s in enumerate(rep_obj["samples"], 1)
                                        if isinstance(s, dict) and s.get("input") is not None
                                    ]
                                samp_res = coach_cli.judge_cpp_submission(ref_cpp, samples_new, time_limit_ms=2500)
                        except Exception:
                            pass

                    verified_by_ref = False
                    if samp_res.get("verdict") == "AC":
                        max_hid = max(12, 20 - len(samples_new))
                        if gen_py:
                            gen_cases, _ = coach_cli.run_custom_test_generator(gen_py, max_cases=max(1, max_hid - len(hidden_new) + 3), timeout_sec=8.0)
                            if gen_cases:
                                seen_in = {str(s.get("input") or "").strip() for s in samples_new} | {str(h.get("input") or "").strip() for h in hidden_new}
                                for gc in gen_cases:
                                    if len(hidden_new) >= max_hid:
                                        break
                                    k = str(gc.get("input") or "").strip()
                                    if k and k not in seen_in:
                                        seen_in.add(k)
                                        hidden_new.append(gc)
                        if hidden_new:
                            ref_out = coach_cli.compute_reference_outputs(ref_cpp, hidden_new, time_limit_ms=3000)
                            if ref_out.get("ok"):
                                verified_hid = []
                                for h_item, r_item in zip(hidden_new, ref_out.get("results") or []):
                                    if r_item.get("ok") and r_item.get("output"):
                                        hc = dict(h_item)
                                        hc["output"] = str(r_item["output"])
                                        verified_hid.append(hc)
                                if verified_hid:
                                    hidden_new = verified_hid
                                    verified_by_ref = True
                        else:
                            verified_by_ref = True

                    hidden_new = [h for h in hidden_new if str(h.get("output") or "").strip() != ""]
                    cat_counts: dict[str, int] = {}
                    for h in hidden_new:
                        ck = str(h.get("category") or "hidden")
                        cat_counts[ck] = cat_counts.get(ck, 0) + 1

                    with STATE_LOCK:
                        coach_cli.save_custom_problem_tests(cfg.data_dir, pid, hidden_new)
                        items = coach_cli.load_custom_problems(cfg.data_dir)
                        updated_prob = None
                        for x in items:
                            if str(x.get("id") or "") == pid:
                                x["samples"] = samples_new
                                x["hidden_tests"] = coach_cli.strip_custom_tests_for_metadata(hidden_new)
                                x["test_summary"] = {"samples": len(samples_new), "hidden": len(hidden_new), "categories": cat_counts}
                                x["reference_cpp"] = ref_cpp
                                if rg_obj.get("editorial"):
                                    x["editorial"] = sanitize_latex_text(rg_obj.get("editorial") or "")
                                x["verified_by_ref"] = verified_by_ref
                                x["model"] = used_model
                                updated_prob = x
                                break
                        coach_cli.save_custom_problems(cfg.data_dir, items)
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({"ok": True, "problem": updated_prob, "custom_problems": items})
                except Exception as exc:
                    self._send_json({"error": f"テストケース再生成に失敗しました: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/custom_problem/log":
                try:
                    body = self._read_json_body()
                    pid = str(body.get("problem_id") or "").strip()
                    outcome = str(body.get("outcome") or "later").strip().lower()
                    comment = str(body.get("comment") or "").strip()[:3000]
                    code = str(body.get("code") or "")[:24000]
                    raw_tags = body.get("context_tags")
                    tags = [str(t).strip() for t in raw_tags if str(t).strip()] if isinstance(raw_tags, list) else []
                    raw_sec = body.get("solve_sec")
                    try:
                        spent_sec = int(raw_sec) if raw_sec is not None and int(raw_sec) > 0 else None
                    except Exception:
                        spent_sec = None
                    if not pid:
                        self._send_json({"error": "problem_id を指定してください。"}, HTTPStatus.BAD_REQUEST)
                        return

                    now_jst = datetime.now(coach_cli.JST)
                    now_str = now_jst.strftime("%Y-%m-%d %H:%M JST")
                    if outcome == "later":
                        retry_days = int(body.get("retry_days") or 7)
                    elif outcome == "ac_hard":
                        retry_days = int(body.get("retry_days") or 21)
                    elif outcome == "ac":
                        retry_days = int(body.get("retry_days") or 90)
                    else:
                        retry_days = 7
                    retry_due = (now_jst.date() + timedelta(days=max(1, retry_days))).isoformat()

                    with STATE_LOCK:
                        items = coach_cli.load_custom_problems(cfg.data_dir)
                        updated_prob = None
                        for x in items:
                            if str(x.get("id") or "") == pid:
                                if outcome == "later":
                                    if x.get("status") != "AC":
                                        x["status"] = "また今度"
                                    x["review_outcome"] = "later"
                                elif outcome == "ac_hard":
                                    x["status"] = "AC"
                                    x["review_outcome"] = "ac_hard"
                                    if not x.get("solved_at"):
                                        x["solved_at"] = now_str
                                elif outcome == "ac":
                                    x["status"] = "AC"
                                    x["review_outcome"] = "ac"
                                    if not x.get("solved_at"):
                                        x["solved_at"] = now_str
                                x["retry_due_at"] = retry_due
                                x["user_comment"] = comment
                                x["context_tags"] = tags
                                if code.strip():
                                    x["draft_code"] = code
                                if spent_sec is not None:
                                    if outcome in ("ac", "ac_hard"):
                                        x["solve_sec"] = spent_sec
                                    else:
                                        x["spent_sec"] = spent_sec
                                x["last_logged_at"] = now_str
                                updated_prob = x
                                break
                        if updated_prob is None:
                            self._send_json({"error": f"問題 `{pid}` が見つかりません。"}, HTTPStatus.NOT_FOUND)
                            return
                        coach_cli.save_custom_problems(cfg.data_dir, items)

                        # Also record into weakness_logs so it integrates with Bug DNA & dashboard reflection log
                        st_override = None
                        if outcome in ("later", "ac_hard") or comment or tags:
                            st = coach_cli.load_json(cfg.data_dir / "dashboard_state.json") if (cfg.data_dir / "dashboard_state.json").exists() else {}
                            logs = list(st.get("weakness_logs") or [])
                            tag_str = " / ".join(tags) if tags else ("また今度" if outcome == "later" else "AC振り返り")
                            cause_map = {
                                "later": f"自作問題・また今度 ({tag_str})",
                                "ac_hard": f"自作問題・詰まりAC ({tag_str})",
                                "ac": f"自作問題・AC ({tag_str})",
                            }
                            logs.insert(0, {
                                "date": now_jst.date().isoformat(),
                                "problem_id": pid,
                                "title": f"[自作] {updated_prob.get('title') or pid}",
                                "difficulty": updated_prob.get("difficulty"),
                                "symptom": "later" if outcome == "later" else "ac",
                                "cause": cause_map.get(outcome, tag_str),
                                "context_tags": tags,
                                "next_rule": comment[:300] if comment else f"再挑戦予定: {retry_due}",
                                "solve_sec": spent_sec,
                            })
                            st["weakness_logs"] = logs[:400]
                            st_override = st

                        bundle = refresh_bundle_and_standalone(cfg, st_override)
                    self._send_json({
                        "ok": True,
                        "problem": updated_prob,
                        "custom_problems": items,
                        "state": bundle.get("state"),
                    })
                except Exception as exc:
                    self._send_json({"error": f"自作問題の記録保存に失敗しました: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/ai/feedback":
                try:
                    body = self._read_json_body()
                    pid = str(body.get("problem_id") or "").strip().lower()
                    purl = str(body.get("problem_url") or "").strip()
                    hint_level = str(body.get("hint_level") or "lv1").strip()
                    symptom = str(body.get("symptom") or "stuck").strip()
                    user_note = str(body.get("user_note") or "").strip()
                    raw_ctx_tags = body.get("context_tags")
                    context_tags = [str(t).strip() for t in raw_ctx_tags if str(t).strip()] if isinstance(raw_ctx_tags, list) else []
                    code_snippet = str(body.get("code_snippet") or "").strip()
                    manual_editorial = str(body.get("editorial_text") or "").strip()
                    auto_loaded_file = ""
                    if not code_snippet and pid:
                        try:
                            found_local = coach_cli.find_local_submission_code(pid)
                            if found_local.get("found") and found_local.get("code"):
                                code_snippet = str(found_local["code"])[:24000]
                                auto_loaded_file = Path(str(found_local.get("path") or "")).name
                        except Exception:
                            pass
                    if not pid and not user_note:
                        self._send_json({"error": "`problem_id` または `user_note` が必要です。"}, HTTPStatus.BAD_REQUEST)
                        return

                    api_key, _ = load_gemini_config(cfg.data_dir)
                    if api_key:
                        is_review = (symptom.lower() == "review" or hint_level.lower() == "review")
                        is_giveup = (symptom.lower() == "giveup" or hint_level.lower() == "giveup")
                        lv_key = "giveup" if is_giveup else ("review" if is_review else hint_level.lower())

                        stmt_txt = ""
                        ed_txt = manual_editorial[:2500] if manual_editorial else ""
                        if pid.startswith("custom_"):
                            try:
                                cp_match = next(
                                    (x for x in coach_cli.load_custom_problems(cfg.data_dir) if str(x.get("id") or "").strip().lower() == pid),
                                    None,
                                )
                                if isinstance(cp_match, dict):
                                    stmt_parts = [
                                        f"タイトル: {cp_match.get('title') or pid}",
                                        f"問題文:\n{cp_match.get('statement') or ''}",
                                        f"制約:\n{cp_match.get('constraints') or ''}",
                                        f"入力形式:\n{cp_match.get('input_format') or ''}",
                                        f"出力形式:\n{cp_match.get('output_format') or ''}",
                                    ]
                                    stmt_txt = "\n\n".join(stmt_parts)[:3200]
                                    if not ed_txt:
                                        ed_parts = []
                                        if cp_match.get("trap_intent"):
                                            ed_parts.append(f"作問意図・罠: {cp_match.get('trap_intent')}")
                                        if cp_match.get("editorial"):
                                            ed_parts.append(f"公式解説:\n{cp_match.get('editorial')}")
                                        if cp_match.get("reference_cpp"):
                                            ed_parts.append(f"想定解C++:\n{str(cp_match.get('reference_cpp'))[:2200]}")
                                        ed_txt = "\n\n".join(ed_parts)[:3800]
                            except Exception:
                                pass
                        try:
                            safe_pid_fb = re.sub(r"[^a-zA-Z0-9_-]", "", pid)
                            ml_tf = (cfg.cache_dir / "diff_ml_texts" / f"{safe_pid_fb}.json") if safe_pid_fb else None
                            if ml_tf and ml_tf.exists():
                                ml_rec = json.loads(ml_tf.read_text(encoding="utf-8"))
                                stmt_txt = str(ml_rec.get("statement") or "")[:2400]
                                if not ed_txt:
                                    ml_ed = str(ml_rec.get("editorial") or "").strip()
                                    if len(ml_ed) >= 40:
                                        ed_txt = ml_ed[:2500]
                            if not stmt_txt and not pid.startswith("custom_"):
                                if purl and pid:
                                    stmt_txt = fetch_problem_statement_excerpt(purl, max_chars=2400, cache_dir=cfg.cache_dir, problem_id=pid)
                                elif pid and "_" in pid:
                                    fallback_url = f"https://atcoder.jp/contests/{pid.split('_')[0]}/tasks/{pid}"
                                    stmt_txt = fetch_problem_statement_excerpt(fallback_url, max_chars=2400, cache_dir=cfg.cache_dir, problem_id=pid)
                            if not ed_txt and pid and not pid.startswith("custom_"):
                                ed_txt = fetch_problem_editorial_excerpt(
                                    url=purl,
                                    max_chars=2500,
                                    cache_dir=cfg.cache_dir,
                                    problem_id=pid,
                                )
                        except Exception:
                            pass
                        used_editorial = bool(ed_txt and len(ed_txt.strip()) >= 30)

                        no_ed_guard = (
                            "\n【重要・捏造禁止ガード】公式解説本文が無いため、不確かな解法や解説に根拠のないアルゴリズム名・データ構造名を断定・捏造しないこと。"
                            "ユーザーのコード・コメントの論理の整合性と明らかな見落とし・境界条件・計算量の確認だけに絞ること。"
                        )

                        level_rules = {
                            "lv1": (
                                "【Lv1：きっかけ・問いかけのみ（厳格ネタバレ禁止・誤指摘厳禁）】\n"
                                "- 絶対に書いてはいけないこと：具体的なアルゴリズム名、データ構造名、DPの状態定義、遷移式、数式による結論、ソースコード、バグ箇所の直接指摘。\n"
                                "- 誤指摘防止（最重要）：公式解説（教師用）と問題制約を必ず照合し、ユーザーの考察・コードのうち**数学的に正しい前提を「本当にそうか疑え」と誤指摘することは厳禁**。コードがある場合は必ず小さい具体例でユーザーコードを手計算トレースし、**実際に破綻する箇所だけ**を根拠に問いかけを作ること。\n"
                                "- 書くこと：ユーザーが自力で真の原因に気づくための「視点のヒント」または「確認すべき具体状況の問い」を1〜2個だけ。\n"
                                "- 分量：日本語で100〜180文字以内（箇条書き最大2点）。前置き・見出し・締めの挨拶は一切書かない。"
                            ),
                            "lv2": (
                                "【Lv2：着眼点・最小反例（結論の手前で止める・誤指摘厳禁）】\n"
                                "- 絶対に書いてはいけないこと：完成された遷移式、式変形の最終結果、実装手順の完全な解説、ソースコード、そのまま貼れる修正案。\n"
                                "- 誤指摘防止（最重要）：公式解説（教師用）と照合し、正しい部分を否定しないこと。コードがある場合は**実際にWA/破綻する小さい反例（またはその状況）**を頭の中で検証してからヒントを出すこと。\n"
                                "- 書くこと：問題の構造を捉えるための着眼点（または実際に破綻する最小反例・見落としやすいケース）を2〜3点まで。\n"
                                "- 必ず「具体的な式や実装は自分で組み立てる」余白を残して手前で止めること。\n"
                                "- 分量：日本語で200〜350文字以内（箇条書き最大3点）。前置き・締めの挨拶は一切書かない。"
                            ),
                            "lv3": (
                                "【Lv3：原因特定・解法ガイド（完成コード全文は禁止・根拠ベース）】\n"
                                "- 絶対に書いてはいけないこと：そのまま提出できる完成コード全文の出力。\n"
                                "- 誤指摘防止（最重要）：公式解説（教師用）と問題制約に基づき、ユーザーのコードが実際に破綻する具体箇所と正しい条件・解法だけを正確に指摘すること。\n"
                                "- 書くこと：核心となる解法・式変形、またはコード内の具体的なバグ箇所と修正方針。\n"
                                "- 分量：日本語で500文字以内。前置き・締めの挨拶は書かず要点のみ。"
                            ),
                            "review": (
                                "【ACコード講評（ネタバレ制限なし）】\n"
                                "- ユーザーはすでにこの問題をAC済みです。ユーザーが直接書いた「考察・振り返りコメント」（ヒントを見てやったこと・実装で詰まった点など）および提出コード・コード内コメント（/* ... */, // ...）を精読し、詰まった点への改善策や疑問点にも直接応えながら実力を一段引き上げる具体的なコード講評を行ってください。\n"
                                "- 書くこと：①良い点・計算量評価、②実装の簡潔さやバグ潜在箇所（オーバーフロー・境界条件・定数倍・可読性）、③公式解説が添付されている場合は公式解説との解法比較・より簡潔な別解（根拠ベース）と次につながる教訓。\n"
                                "- 重要：AC済みコードに対して根拠なく「WAになる」と誤指摘したり、公式解説に無い不確かな別解を捏造しないこと。\n"
                                "- 分量：日本語で300〜600文字程度（箇条書き可）。前置き・締めの挨拶は書かず要点のみ。"
                                + ("" if used_editorial else no_ed_guard)
                            ),
                            "giveup": (
                                "【ギブアップ振り返り・ユーザー考察との差分診断（ネタバレ制限なし）】\n"
                                "- ユーザーが直接書いた「考察・詰まりコメント」および途中コード・コード内コメント（/* ... */, // ...）を必ず精読し、ユーザーの考察と公式解説の具体的な差分だけを診断してください（コードが書けず考察コメントのみの場合も、その考察と解説の差分を丁寧に診断すること）。\n"
                                "- 出力は以下の3点のみに厳格に絞ること（前置き・締めの挨拶・関係ない一般論は禁止）：\n"
                                "  1. どこまで正しく見えていたか（ユーザーの考察・コード・コメントで正解に届いていた部分を具体的に評価）\n"
                                "  2. 正解まであと一歩、何が足りなかったか（公式解説との具体的な差分のみ。一般論や解説に無いアルゴリズム名の捏造は厳禁）\n"
                                "  3. 次回のための1行ルール（短く具体的）\n"
                                "- 分量：日本語で300〜550文字程度。"
                                + ("" if used_editorial else no_ed_guard)
                            ),
                        }
                        if is_giveup:
                            sys_inst = (
                                "あなたはAtCoderの競技プログラミング専属コーチです。\n"
                                "ギブアップまたは解説ACした問題について、ユーザーの途中コード・考察コメントと公式解説を突き合わせ、「どこまで見えていて、何が差分だったか」を誠実かつ具体的に診断してください。\n\n"
                                + level_rules["giveup"]
                            )
                        elif is_review:
                            sys_inst = (
                                "あなたはAtCoderの競技プログラミング専属コーチです。\n"
                                "AC済みコードに対して、計算量・実装の質・潜在リスク・公式解説との比較の観点から根拠ベースで的確に講評してください。\n\n"
                                + level_rules["review"]
                            )
                        else:
                            sys_inst = (
                                "あなたはAtCoderの競技プログラミング専属コーチです。\n"
                                "ユーザーの自力考察力を伸ばすことが最優先であり、指定レベルを超えたネタバレは厳禁です。\n"
                                "以下のルールと文字数上限を絶対に厳守してください。\n\n"
                                + level_rules.get(lv_key, level_rules["lv1"])
                            )

                        note_heading = (
                            "【ユーザーが直接書いた考察・詰まりコメント】"
                            if is_giveup
                            else ("【ユーザーが直接書いた考察・振り返りコメント】" if is_review else "ユーザーの相談メモ:")
                        )
                        tags_line = (
                            f"【ユーザーが選んだ状況カテゴリ（必ずこの観点・悩みにも触れてフィードバックすること）】: {', '.join(context_tags)}\n"
                            if context_tags else ""
                        )
                        prompt_text = (
                            f"問題ID: {pid}\nURL: {purl}\n状況: {symptom}\n希望レベル: {lv_key}\n"
                            f"{tags_line}"
                            f"{note_heading}\n{user_note}\n"
                        )
                        if stmt_txt:
                            prompt_text += f"\n問題文概要:\n{stmt_txt}\n"
                        if used_editorial:
                            if is_review or is_giveup:
                                prompt_text += f"\n公式解説本文（この解説を唯一の正解根拠として差分診断・比較すること）:\n{ed_txt}\n"
                            else:
                                prompt_text += (
                                    f"\n【教師用・公式解説（内部検証専用・指定レベルを超えるネタバレは絶対に出力しないこと）】:\n{ed_txt}\n"
                                    "※この公式解説で正解とユーザーコードの真のズレを確認したうえで、出力は必ず指定レベル（Lv1/Lv2/Lv3）のネタバレ制限を厳守すること。\n"
                                )
                        else:
                            prompt_text += (
                                "\n公式解説本文: (取得できませんでした)\n"
                                "※解説本文が無いため、不確かな解法や制約に反する誤指摘・アルゴリズム名の捏造は厳禁。"
                                "ユーザーのコード・コメントの論理を小さい具体例で検証し、確実に破綻する点だけに絞ること。\n"
                            )
                        user_comments_txt = _extract_user_code_comments(code_snippet) if code_snippet else ""
                        if user_comments_txt:
                            prompt_text += f"\nユーザーの途中コード内コメント（必ず精読し、考察の評価・回答に反映すること）:\n{user_comments_txt}\n"
                        if code_snippet:
                            compact_code = compact_cpp_code(code_snippet, max_len=12000)
                            if is_review:
                                code_note = "\nAC済みコード（計算量・実装の質・潜在リスク・公式解説との比較や別解を講評すること）:"
                            elif is_giveup:
                                code_note = "\nユーザーの途中コード・考察（コメント含め精読し、公式解説との差分を診断すること）:"
                            elif lv_key == "lv1":
                                code_note = "\n作成中コード（バグ箇所や答えは直接言わず、疑うべき観点・入力条件だけ1つ示すこと）:"
                            elif lv_key == "lv2":
                                code_note = "\n作成中コード（修正コードは書かず、破綻する最小反例や怪しい前提だけ示すこと）:"
                            else:
                                code_note = "\n作成中コード（具体的なバグ箇所と修正方針を指摘すること。完成コード全文は出さないこと）:"
                            prompt_text += f"{code_note}\n```\n{compact_code}\n```\n"

                        feedback, used_model = call_gemini_generate(
                            cfg.data_dir,
                            sys_inst=sys_inst,
                            prompt_text=prompt_text,
                            temperature=0.2,
                            prefer_pro=True,
                            allow_weak_fallback=True,
                            timeout_sec=90,
                        )
                        saved_to_log = False
                        saved_log_id = ""
                        if (is_review or is_giveup) and pid and feedback and bool(body.get("save_to_log", True)):
                            try:
                                target_log_id = str(body.get("log_id") or "").strip()
                                with STATE_LOCK:
                                    cat_rv, stats_rv = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                                    st_rv = coach_cli.load_or_init_dashboard_state(cfg.data_dir, cfg.user, cat_rv, stats_rv)
                                    wlogs = st_rv.setdefault("weakness_logs", [])
                                    target_item = None
                                    if target_log_id:
                                        target_item = next((x for x in wlogs if isinstance(x, dict) and x.get("id") == target_log_id), None)
                                    if target_item is None:
                                        today_d = datetime.now(coach_cli.JST).date().isoformat()
                                        target_item = next(
                                            (x for x in wlogs if isinstance(x, dict) and str(x.get("problem_id") or "").lower() == pid and x.get("date") == today_d),
                                            None,
                                        )
                                    if target_item is not None:
                                        target_item["ai_review"] = feedback
                                        target_item["ai_review_model"] = used_model
                                        target_item["ai_review_kind"] = "giveup" if is_giveup else "review"
                                        target_item["ai_review_used_editorial"] = used_editorial
                                        refresh_bundle_and_standalone(cfg, st_rv)
                                        saved_to_log = True
                                        saved_log_id = str(target_item.get("id") or "")
                            except Exception:
                                pass
                        self._send_json({
                            "ok": True,
                            "mode": "live",
                            "model": used_model,
                            "used_editorial": used_editorial,
                            "feedback": feedback or "(応答が空でした)",
                            "auto_loaded_code": bool(auto_loaded_file),
                            "auto_loaded_file": auto_loaded_file,
                            "saved_to_log": saved_to_log,
                            "log_id": saved_log_id,
                        })
                        return

                    with STATE_LOCK:
                        entry = coach_cli.add_pending_request(cfg.data_dir, {
                            "request_type": "hint",
                            "problem_id": pid,
                            "problem_url": purl,
                            "hint_level": hint_level,
                            "symptom": symptom,
                            "user_note": user_note or f"AIフィードバック依頼 ({pid})",
                            "code_snippet": code_snippet,
                            "elapsed_sec": int(body.get("elapsed_sec") or 0),
                        })
                        reqs = coach_cli.load_pending_requests(cfg.data_dir)
                        refresh_bundle_and_standalone(cfg, None)
                    self._send_json({
                        "ok": True,
                        "mode": "queued",
                        "entry": entry,
                        "pending_requests": reqs,
                        "message": "GEMINI_API_KEY 未設定のため AI相談メモ に保存しました（環境変数 GEMINI_API_KEY または data/ai_config.json を設定するとその場で即時返答できます）。",
                    })
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/system/vscode_config":
                try:
                    body = self._read_json_body()
                    ws_raw = str(body.get("workspace_dir") or "").strip().strip('"')
                    install_tasks = bool(body.get("install_tasks", True))
                    if not ws_raw:
                        self._send_json({"error": "フォルダパスを入力してください。"}, HTTPStatus.BAD_REQUEST)
                        return
                    ws_path = Path(ws_raw).expanduser()
                    if not ws_path.exists():
                        self._send_json({"error": f"フォルダが見つかりません: {ws_path}"}, HTTPStatus.BAD_REQUEST)
                        return
                    cfg_file = cfg.data_dir / "vscode_config.json"
                    coach_cli.save_json(cfg_file, {"workspace_dir": str(ws_path)})
                    tasks_installed = False
                    if install_tasks:
                        vscode_dir = ws_path / ".vscode"
                        vscode_dir.mkdir(parents=True, exist_ok=True)
                        helper_path = str(coach_cli.REPO_ROOT / "scripts" / "vscode_helper.py")
                        tasks_file = vscode_dir / "tasks.json"
                        existing_tasks = []
                        if tasks_file.exists():
                            try:
                                prev_obj = json.loads(tasks_file.read_text(encoding="utf-8-sig"))
                                existing_tasks = [
                                    t for t in (prev_obj.get("tasks") or [])
                                    if not str(t.get("label") or "").startswith("AtCoder Coach:")
                                ]
                            except Exception:
                                existing_tasks = []
                        coach_tasks = [
                            {
                                "label": "AtCoder Coach: AIアドバイス (Lv1 方針ヒント)",
                                "type": "shell",
                                "command": "py",
                                "args": [helper_path, "ai", "--file", "${file}", "--level", "lv1", "--symptom", "stuck"],
                                "presentation": {"reveal": "always", "panel": "dedicated", "clear": True},
                                "problemMatcher": [],
                            },
                            {
                                "label": "AtCoder Coach: AIコード講評・バグ探し (Lv3)",
                                "type": "shell",
                                "command": "py",
                                "args": [helper_path, "ai", "--file", "${file}", "--level", "lv3", "--symptom", "wa"],
                                "presentation": {"reveal": "always", "panel": "dedicated", "clear": True},
                                "problemMatcher": [],
                            },
                            {
                                "label": "AtCoder Coach: 解いた！を記録",
                                "type": "shell",
                                "command": "py",
                                "args": [helper_path, "solved", "--file", "${file}"],
                                "presentation": {"reveal": "always", "panel": "dedicated", "clear": True},
                                "problemMatcher": [],
                            },
                        ]
                        coach_cli.save_json(tasks_file, {"version": "2.0.0", "tasks": existing_tasks + coach_tasks})
                        tasks_installed = True
                    self._send_json({"ok": True, "workspace_dir": str(ws_path), "tasks_installed": tasks_installed})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/system/open_vscode":
                try:
                    import shutil
                    body = self._read_json_body()
                    pid = re.sub(r"[^a-zA-Z0-9_-]", "", str(body.get("problem_id") or "").strip().lower())
                    code_bin = shutil.which("code") or shutil.which("code.cmd")
                    if not code_bin:
                        for cand in [
                            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Microsoft VS Code" / "Code.exe",
                            Path("C:/Program Files/Microsoft VS Code/Code.exe"),
                        ]:
                            if str(cand) and cand.exists():
                                code_bin = str(cand)
                                break
                    if not code_bin:
                        self._send_json({"error": "VS Code の `code` コマンドが見つかりません（VS Code で PATH 追加を実行してください）。"}, HTTPStatus.BAD_REQUEST)
                        return

                    ws_dir = coach_cli.REPO_ROOT / "workspace"
                    cfg_file = cfg.data_dir / "vscode_config.json"
                    if cfg_file.exists():
                        try:
                            vc = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
                            custom_ws = str(vc.get("workspace_dir") or "").strip()
                            if custom_ws and Path(custom_ws).exists():
                                ws_dir = Path(custom_ws)
                        except Exception:
                            pass

                    target_path = ws_dir
                    if pid:
                        ws_dir.mkdir(parents=True, exist_ok=True)
                        cpp_file = ws_dir / f"{pid}.cpp"
                        if not cpp_file.exists():
                            contest = pid.split("_")[0] if "_" in pid else ""
                            purl_resolved = f"https://atcoder.jp/contests/{contest}/tasks/{pid}" if contest else ""
                            try:
                                probs_cache = cfg.cache_dir / "problems.json"
                                if probs_cache.exists():
                                    for _p in json.loads(probs_cache.read_text(encoding="utf-8")):
                                        if str(_p.get("id") or "").lower() == pid:
                                            _cid = str(_p.get("contest_id") or "").strip()
                                            if _cid:
                                                purl_resolved = f"https://atcoder.jp/contests/{_cid}/tasks/{pid}"
                                            break
                            except Exception:
                                pass
                            header = f"// {pid} - {purl_resolved}\n" if purl_resolved else f"// {pid}\n"
                            tpl_path = coach_cli.REPO_ROOT / "template" / "main.cpp"
                            if tpl_path.exists():
                                tpl_body = tpl_path.read_text(encoding="utf-8-sig")
                                cpp_file.write_text(header + tpl_body, encoding="utf-8")
                            else:
                                cpp_file.write_text(
                                    header + "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    ios::sync_with_stdio(false);\n    cin.tie(nullptr);\n\n    return 0;\n}\n",
                                    encoding="utf-8",
                                )
                        subprocess.Popen([code_bin, str(ws_dir), str(cpp_file)])
                        target_path = cpp_file
                    else:
                        subprocess.Popen([code_bin, str(ws_dir)])
                    self._send_json({"ok": True, "path": str(target_path)})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/system/pull":
                try:
                    proc = subprocess.run(
                        ["git", "pull", "--ff-only"],
                        cwd=str(coach_cli.REPO_ROOT),
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    out = (proc.stdout or "").strip()
                    err = (proc.stderr or "").strip()
                    if proc.returncode != 0:
                        self._send_json({"error": err or out or "git pull に失敗しました"}, HTTPStatus.BAD_REQUEST)
                        return
                    self._send_json({"ok": True, "message": out or "Already up to date."})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if path == "/api/system/apply_zip":
                try:
                    body = self._read_json_body()
                    b64 = str(body.get("zip_base64") or "").strip()
                    if not b64:
                        self._send_json({"error": "ZIPデータが空です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    raw_bytes = base64.b64decode(b64, validate=True)
                    with STATE_LOCK:
                        updated = apply_update_zip_bytes(raw_bytes, coach_cli.REPO_ROOT)
                    self._send_json({"ok": True, "updated_files": updated})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/system/restart":
                self._send_json({
                    "ok": True,
                    "restarting": True,
                    "pid": os.getpid(),
                    "boot_id": cfg.boot_id,
                })
                cfg.restart_event.set()
                srv = self.server

                def _trigger_shutdown() -> None:
                    import time as _time
                    _time.sleep(0.25)
                    try:
                        srv.shutdown()
                    except Exception:
                        pass

                threading.Thread(target=_trigger_shutdown, daemon=False).start()
                return

            self._send_json({"error": f"Not found: {path}"}, HTTPStatus.NOT_FOUND)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
            ts = datetime.now(coach_cli.JST).strftime("%H:%M:%S")
            sys.stderr.write(f"[{ts}] {self.address_string()} - {format % args}\n")

    return CoachRequestHandler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AtCoder Coach Local Web Dashboard Server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    parser.add_argument("--user", default=coach_cli.DEFAULT_USER, help="AtCoder user ID")
    parser.add_argument("--cache-dir", default=str(coach_cli.DEFAULT_CACHE_DIR))
    parser.add_argument("--data-dir", default=str(coach_cli.DEFAULT_DATA_DIR))
    parser.add_argument("--restarting", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    cfg = CoachAppConfig(
        user=args.user,
        cache_dir=Path(args.cache_dir),
        data_dir=Path(args.data_dir),
        port=args.port,
    )

    if not args.restarting:
        try:
            import urllib.request
            with urllib.request.urlopen(f"http://{args.host}:{args.port}/api/health", timeout=0.8) as r:
                if r.status == 200:
                    print(f"AtCoder Coach server is already running at http://localhost:{args.port}. Exiting.")
                    return 0
        except Exception:
            pass

    import time as _time
    server = None
    bind_err = None
    max_tries = 24 if args.restarting else 4
    for _attempt in range(max_tries):
        try:
            server = ThreadingHTTPServer((args.host, args.port), make_handler(cfg))
            break
        except OSError as exc:
            bind_err = exc
            _time.sleep(0.25)
    if server is None:
        raise bind_err or OSError(f"Failed to bind {args.host}:{args.port}")
    url = f"http://localhost:{args.port}"
    print(f"AtCoder Coach Dashboard server running at {url}")
    print(f"  User        : {cfg.user}")
    print(f"  Web UI      : {coach_cli.WEB_INDEX_PATH}")
    print(f"  Standalone  : {coach_cli.STANDALONE_DASHBOARD_PATH}")
    print(f"  GitHub Pages: {coach_cli.DOCS_INDEX_PATH} + {coach_cli.DOCS_DATA_PATH}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
    finally:
        server.server_close()

    if cfg.restart_event.is_set():
        _time.sleep(0.3)
        child_args = [a for a in sys.argv[1:] if a != "--restarting"]
        child_args.append("--restarting")
        cmd = [sys.executable, str(Path(__file__).resolve()), *child_args]
        if os.name == "nt":
            flags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
            subprocess.Popen(
                cmd,
                cwd=str(coach_cli.REPO_ROOT),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                close_fds=True,
            )
            os._exit(0)
        else:
            os.execv(sys.executable, cmd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
