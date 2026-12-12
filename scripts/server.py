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


def patch_bundle_problem_diff(cfg: CoachAppConfig, pid: str, new_md: int, new_mdk: str) -> None:
    """Immediately update problem_index & unsolved_problems in cached dashboard_data.json so reload preserves new diff."""
    bundle_path = cfg.cache_dir / "dashboard_data.json"
    if not bundle_path.exists():
        return
    try:
        bundle = coach_cli.load_json(bundle_path)
        mcol = coach_cli.diff_color_label(new_md)
        pidx = bundle.get("problem_index")
        if isinstance(pidx, dict) and pid in pidx and isinstance(pidx[pid], dict):
            pidx[pid]["md"] = new_md
            pidx[pid]["mdk"] = new_mdk
            pidx[pid]["mcol"] = mcol
        unsolved = bundle.get("unsolved_problems")
        if isinstance(unsolved, list):
            for row in unsolved:
                if isinstance(row, dict) and row.get("id") == pid:
                    row["md"] = new_md
                    row["mdk"] = new_mdk
                    row["mcol"] = mcol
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
        bundle["focus_modes"] = list(coach_cli.FOCUS_MODES.values())
        bundle["pattern_book"] = coach_cli.load_pattern_book(cfg.data_dir)
        bundle["pending_requests"] = coach_cli.load_pending_requests(cfg.data_dir)
        bundle["custom_problems"] = coach_cli.load_custom_problems(cfg.data_dir)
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
            headers={"User-Agent": "AtCoderCoach/2.17.13 (+https://github.com/kuro00128/atcoder-coach)"},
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


def call_gemini_generate(
    data_dir: Path,
    sys_inst: str,
    prompt_text: str,
    temperature: float = 0.4,
    response_mime_type: str | None = None,
) -> tuple[str, str]:
    """Call Gemini API with automatic model discovery/fallback. Returns (text, model_name)."""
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
        with urllib.request.urlopen(g_req, timeout=60) as g_res:
            return json.loads(g_res.read().decode("utf-8"))

    candidates_models = list(dict.fromkeys([m for m in [
        configured_model,
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
    ] if m]))

    g_json = None
    used_model = ""
    last_err = None
    for m_id in candidates_models:
        try:
            g_json = _call_one(m_id)
            used_model = m_id
            break
        except urllib.error.HTTPError as he:
            err_body = he.read().decode("utf-8", errors="replace")
            last_err = f"HTTP {he.code}: {err_body[:400]}"
            if he.code not in (404, 429, 500, 502, 503, 504):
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
            avail = [
                str(m.get("name") or "")
                for m in m_list
                if "generateContent" in (m.get("supportedGenerationMethods") or [])
                and "gemini" in str(m.get("name") or "").lower()
                and not any(tok in str(m.get("name") or "").lower() for tok in non_text_tokens)
            ]
            flash_first = sorted(avail, key=lambda x: (0 if "flash" in x else 1, x), reverse=False)
            for m_id in flash_first[:6]:
                try:
                    g_json = _call_one(m_id)
                    used_model = m_id
                    break
                except urllib.error.HTTPError as he2:
                    last_err = f"HTTP {he2.code}: {he2.read().decode('utf-8', errors='replace')[:400]}"
                except (urllib.error.URLError, TimeoutError, OSError) as ue2:
                    last_err = f"Network/Timeout: {ue2}"
        except Exception as le:
            last_err = f"{last_err or ''} / listModels: {le}"

    if g_json is None:
        raise ValueError(last_err or "利用可能なGeminiモデルが見つかりませんでした。")

    cands = g_json.get("candidates") or []
    parts = (((cands[0] if cands else {}).get("content") or {}).get("parts") or [])
    text = "\n".join(str(p.get("text") or "") for p in parts if p.get("text")).strip()
    return text, used_model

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
                    "api_version": "2.17.13",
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
                                "cause_tags": ["考察漏れ"],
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
                                "必ず指定のJSONスキーマのみを出力してください。"
                            )
                            review_prompt = (
                                f"問題ID: {pid}\n"
                                f"タイトル: {p_title}\n"
                                f"Difficulty: {p_diff if p_diff is not None else '不明'}\n"
                                f"URL: {p_url}\n"
                                f"提出コード内のユーザーコメント:\n{comments_txt}\n"
                                f"ローカル静的チェック参考メモ:\n{static_why or '(なし)'}\n"
                            )
                            if compact:
                                review_prompt += f"\n提出・作業中コード:\n```cpp\n{compact}\n```\n"
                            else:
                                review_prompt += "\n※コード未添付（未提出・本番取りこぼし等）。問題の特徴・典型的な詰まりポイント・定石解法から詳細に振り返りを作成してください。\n"

                            review_prompt += (
                                "\n以下のキーを持つJSONオブジェクトを1つだけ返してください:\n"
                                "- cause_tags: 配列（[\"考察漏れ\", \"実装バグ\", \"コーナーケース\", \"時間配分\"] から該当1〜2個）\n"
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
                                valid_causes = {"考察漏れ", "実装バグ", "コーナーケース", "時間配分"}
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
                                "tags": list(feedback.get("cause_tags") or ["考察漏れ"]),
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
                    pid = str(body.get("problem_id") or "").strip().lower()
                    if not pid:
                        self._send_json({"error": "`problem_id` は必須です。"}, HTTPStatus.BAD_REQUEST)
                        return
                    raw_felt = body.get("felt_diff")
                    raw_delta = body.get("delta")
                    note = str(body.get("note") or "").strip()

                    with STATE_LOCK:
                        catalog, stats, _, _ = coach_cli.load_cached_full_state(cfg.user, cfg.cache_dir)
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

                        fb = coach_cli.load_diff_feedback(cfg.data_dir)
                        fb[pid] = {
                            "felt_diff": felt_val,
                            "delta": int(round(float(raw_delta))) if raw_delta is not None else None,
                            "base_diff": int(base_diff) if base_diff is not None else None,
                            "series": str(prob.get("series") or "other"),
                            "note": note[:200],
                            "updated_at": datetime.now(coach_cli.JST).isoformat(timespec="seconds"),
                        }
                        coach_cli.save_diff_feedback(cfg.data_dir, fb)
                        cal_info = coach_cli.compute_feedback_calibration(fb)
                        patch_bundle_problem_diff(cfg, pid, felt_val, "fb")
                        state = coach_cli.load_or_init_dashboard_state(cfg.data_dir, cfg.user, catalog, stats)
                        refresh_bundle_and_standalone(cfg, state)

                    self._send_json({
                        "ok": True,
                        "problem_id": pid,
                        "felt_diff": felt_val,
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
                        }
                        logs = state.setdefault("weakness_logs", [])
                        existing = next((x for x in logs if isinstance(x, dict) and x.get("id") == normalized["id"]), None)
                        if existing is not None:
                            bundle = load_or_build_bundle(cfg)
                            self._send_json({
                                "ok": True,
                                "duplicate": True,
                                "entry": existing,
                                "weakness_logs": logs,
                                "bug_dna": bundle.get("bug_dna"),
                            })
                            return
                        logs.insert(0, normalized)
                        coach_cli.append_weakness_to_markdown(cfg.data_dir, normalized)
                        save_bundle = refresh_bundle_and_standalone(cfg, state)
                        if normalized["status"] in {"AC済", "解説AC"}:
                            coach_cli.record_problem_activity(
                                cfg.data_dir,
                                cfg.user,
                                cfg.cache_dir,
                                pid,
                                elapsed_sec=int(entry.get("elapsed_sec") or 0),
                                mark_daily_done=True,
                                add_weekly_hours=True,
                            )
                            save_bundle = refresh_bundle_and_standalone(cfg, None)

                    self._send_json({
                        "ok": True,
                        "entry": normalized,
                        "weakness_logs": logs,
                        "bug_dna": save_bundle.get("bug_dna"),
                        "daily_plan": save_bundle.get("daily_plan"),
                        "weekly": (save_bundle.get("state") or {}).get("weekly"),
                    })
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/vcon/generate":
                try:
                    body = self._read_json_body()
                    preset_id = str(body.get("preset_id") or "df_75")
                    attempted_mode = str(body.get("attempted_mode") or "prefer")
                    contest_scope = str(body.get("contest_scope") or "abc_arc")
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
                    attempted_mode = str(body.get("attempted_mode") or "prefer")
                    contest_scope = str(body.get("contest_scope") or "abc_arc")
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
                        "- reference_cpp: 文字列（#include <bits/stdc++.h> から始まる完全なC++20想定解。全テストケースで確実に正しい答えを出力すること）\n"
                        "- samples: 配列（2〜3件。各要素は {name, input, output, explanation}。input/outputは末尾改行あり文字列）\n"
                        "- hidden_tests: 配列（7〜8件。samplesと合わせて合計10ケース前後になるようにし、各要素は {name, input, output}。N=1・答え0・境界値・同値連続・64bitオーバーフロー・中規模ランダム等を必ず含める）"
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
                            "4. samples は2〜3件（分かりやすいexplanation付き）、hidden_tests は7〜8件（samplesと合わせて合計10ケース前後）（N=1・境界値・オーバーフロー等の罠ケース必須）を作成すること。\n"
                            "5. reference_cpp は実際に g++ -std=gnu++20 -O2 でコンパイルして全ケース正解する完全なコードを書くこと。\n"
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
                            "3. samples は2〜3件（explanation付き）、hidden_tests は7〜8件（samplesと合わせて合計10ケース前後）（N=1・境界値・オーバーフロー等の罠ケース必須）を作成すること。\n"
                            "4. reference_cpp は実際に g++ -std=gnu++20 -O2 でコンパイルして全ケース正解する完全なコードを書くこと。\n"
                        )
                    if recent_titles:
                        prompt_text += "既出の自作問題タイトル（これらと設定・題材が被らない完全初見問題にすること）: " + " / ".join(recent_titles[:8]) + "\n"
                    raw_text, used_model = call_gemini_generate(
                        cfg.data_dir,
                        sys_inst=sys_inst,
                        prompt_text=prompt_text,
                        temperature=0.55,
                    )
                    cleaned = str(raw_text or "").strip()
                    if "```" in cleaned:
                        m_json = re.search(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", cleaned)
                        if m_json:
                            cleaned = m_json.group(1)
                    first_b = cleaned.find("{")
                    last_b = cleaned.rfind("}")
                    if first_b != -1 and last_b > first_b:
                        cleaned = cleaned[first_b : last_b + 1]
                    prob_obj = json.loads(cleaned)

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
                            hidden.append({
                                "name": str(h.get("name") or f"Hidden {i}"),
                                "kind": "hidden",
                                "input": str(h.get("input")),
                                "output": str(h.get("output") or ""),
                            })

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
                                )
                                rep_clean = str(rep_raw or "").strip()
                                fb, lb = rep_clean.find("{"), rep_clean.rfind("}")
                                if fb != -1 and lb > fb:
                                    rep_obj = json.loads(rep_clean[fb : lb + 1])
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
                                                "name": str(h.get("name") or f"Hidden {i}"),
                                                "kind": "hidden",
                                                "input": str(h.get("input")),
                                                "output": str(h.get("output") or ""),
                                            }
                                            for i, h in enumerate(rep_obj["hidden_tests"], 1)
                                            if isinstance(h, dict) and h.get("input") is not None
                                        ]
                                    samp_res = coach_cli.judge_cpp_submission(ref_cpp, samples, time_limit_ms=2500)
                            except Exception:
                                pass

                        # Step 2: Only after samples pass 100%, sync hidden_tests expected outputs from verified reference_cpp
                        if samp_res.get("verdict") == "AC":
                            if hidden:
                                hid_res = coach_cli.judge_cpp_submission(ref_cpp, hidden, time_limit_ms=2500)
                                if hid_res.get("ok") and hid_res.get("verdict") != "CE":
                                    if hid_res.get("verdict") != "AC":
                                        for idx_h, hc in enumerate(hid_res.get("cases") or []):
                                            if hc.get("status") == "WA" and hc.get("actual") is not None:
                                                hidden[idx_h]["output"] = str(hc["actual"]).strip() + "\n"
                                        hid_res = coach_cli.judge_cpp_submission(ref_cpp, hidden, time_limit_ms=2500)
                                    verified_by_ref = bool(hid_res.get("verdict") == "AC")
                            else:
                                verified_by_ref = True

                    raw_est_d = prob_obj.get("estimated_diff")
                    try:
                        est_diff_val = max(0, min(4000, int(round(float(raw_est_d))))) if raw_est_d is not None else target_diff
                    except Exception:
                        est_diff_val = target_diff
                    pid = "custom_" + datetime.now(coach_cli.JST).strftime("%Y%m%d_%H%M%S")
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
                        "hidden_tests": hidden,
                        "verified_by_ref": verified_by_ref,
                        "model": used_model,
                        "status": "未AC",
                        "created_at": datetime.now(coach_cli.JST).strftime("%Y-%m-%d %H:%M JST"),
                        "solved_at": "",
                    }
                    with STATE_LOCK:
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
                    all_cases = list(target.get("samples") or []) + list(target.get("hidden_tests") or [])
                    tlim = int(target.get("time_limit_ms") or 2000)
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

            if path == "/api/ai/feedback":
                try:
                    body = self._read_json_body()
                    pid = str(body.get("problem_id") or "").strip().lower()
                    purl = str(body.get("problem_url") or "").strip()
                    hint_level = str(body.get("hint_level") or "lv1").strip()
                    symptom = str(body.get("symptom") or "stuck").strip()
                    user_note = str(body.get("user_note") or "").strip()
                    code_snippet = str(body.get("code_snippet") or "").strip()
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
                        lv_key = "review" if is_review else hint_level.lower()
                        level_rules = {
                            "lv1": (
                                "【Lv1：きっかけ・問いかけのみ（厳格ネタバレ禁止）】\n"
                                "- 絶対に書いてはいけないこと：具体的なアルゴリズム名、データ構造名、DPの状態定義、遷移式、数式による結論、ソースコード、バグ箇所の直接指摘。\n"
                                "- 書くこと：ユーザーが自力で閃くための「視点のヒント」または「考えるべき問い」を1〜2個だけ。\n"
                                "- コードがある場合：バグの答えは言わず、「どの入力パターンや前提条件を疑うべきか」という確認観点だけを1つ示す。\n"
                                "- 分量：日本語で100〜180文字以内（箇条書き最大2点）。前置き・見出し・締めの挨拶は一切書かない。"
                            ),
                            "lv2": (
                                "【Lv2：着眼点・最小反例（結論の手前で止める）】\n"
                                "- 絶対に書いてはいけないこと：完成された遷移式、式変形の最終結果、実装手順の完全な解説、ソースコード、そのまま貼れる修正案。\n"
                                "- 書くこと：問題の構造を捉えるための着眼点（またはアプローチ候補・最小の反例・見落としやすい制約）を2〜3点まで。\n"
                                "- 必ず「具体的な式や実装は自分で組み立てる」余白を残して手前で止めること。\n"
                                "- コードがある場合：怪しいロジックの領域や、破綻する小さい入力例（反例）のヒントだけ示し、修正コードは書かない。\n"
                                "- 分量：日本語で200〜350文字以内（箇条書き最大3点）。前置き・締めの挨拶は一切書かない。"
                            ),
                            "lv3": (
                                "【Lv3：原因特定・解法ガイド（完成コード全文は禁止）】\n"
                                "- 絶対に書いてはいけないこと：そのまま提出できる完成コード全文の出力。\n"
                                "- 書くこと：核心となる解法・式変形、またはコード内の具体的なバグ箇所と修正方針。\n"
                                "- 分量：日本語で500文字以内。前置き・締めの挨拶は書かず要点のみ。"
                            ),
                            "review": (
                                "【ACコード講評（ネタバレ制限なし）】\n"
                                "- ユーザーはすでにこの問題をAC済みです。ヒントではなく、実力を一段引き上げるための具体的なコード講評を行ってください。\n"
                                "- 書くこと：①良い点・計算量評価、②実装の簡潔さやバグ潜在箇所（オーバーフロー・境界条件・定数倍・可読性）、③より洗練された別解やライブラリ化・次につながる教訓。\n"
                                "- 分量：日本語で300〜600文字程度（箇条書き可）。前置き・締めの挨拶は書かず要点のみ。"
                            ),
                        }
                        if is_review:
                            sys_inst = (
                                "あなたはAtCoderの競技プログラミング専属コーチです。\n"
                                "AC済みコードに対して、計算量・実装の質・潜在リスク・別解の観点から的確に講評してください。\n\n"
                                + level_rules["review"]
                            )
                        else:
                            sys_inst = (
                                "あなたはAtCoderの競技プログラミング専属コーチです。\n"
                                "ユーザーの自力考察力を伸ばすことが最優先であり、指定レベルを超えたネタバレは厳禁です。\n"
                                "以下のルールと文字数上限を絶対に厳守してください。\n\n"
                                + level_rules.get(lv_key, level_rules["lv1"])
                            )
                        prompt_text = (
                            f"問題ID: {pid}\nURL: {purl}\n状況: {symptom}\n希望レベル: {lv_key}\n"
                            f"ユーザーの相談メモ: {user_note}\n"
                        )
                        if code_snippet:
                            compact_code = compact_cpp_code(code_snippet, max_len=12000)
                            if is_review:
                                code_note = "\nAC済みコード（計算量・実装の質・潜在リスク・より簡潔な別解や改善点を講評すること）:"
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
                            temperature=0.4,
                        )
                        self._send_json({
                            "ok": True,
                            "mode": "live",
                            "model": used_model,
                            "feedback": feedback or "(応答が空でした)",
                            "auto_loaded_code": bool(auto_loaded_file),
                            "auto_loaded_file": auto_loaded_file,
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
