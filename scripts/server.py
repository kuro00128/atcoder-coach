#!/usr/bin/env python3
"""Lightweight local HTTP server for the AtCoder Coach Web Dashboard.

Uses only the Python standard library (http.server, json, urllib.parse).
Serves web/index.html at http://localhost:8000 and exposes local JSON APIs
for live sync, checklist persistence, weakness log updates, and similar search.
"""

from __future__ import annotations

import argparse
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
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
    bundle["problem_tags"] = coach_cli.load_problem_tags(cfg.data_dir)
    return bundle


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
        history = coach_cli.load_vcon_history(cfg.data_dir)
        bundle["vcon_presets"] = list(coach_cli.VCON_PRESETS.values())
        bundle["vcon_history"] = history
        bundle["vcon_analytics"] = coach_cli.compute_vcon_analytics(history)
        bundle["review_queue"] = coach_cli.load_review_queue(cfg.data_dir)
        bundle["problem_tags"] = coach_cli.load_problem_tags(cfg.data_dir)
        bundle["generated_at_jst"] = now_str
        coach_cli.save_json(bundle_path, bundle)
        coach_cli.build_standalone_dashboard_html(bundle, output_path=coach_cli.STANDALONE_DASHBOARD_PATH)
        coach_cli.build_github_pages_files(bundle)
        return bundle

    _summary, bundle = coach_cli.run_sync_pipeline(
        user=cfg.user,
        cache_dir=cfg.cache_dir,
        data_dir=cfg.data_dir,
        offline=True,
    )
    return bundle


def make_handler(cfg: CoachAppConfig) -> type[BaseHTTPRequestHandler]:
    class CoachRequestHandler(BaseHTTPRequestHandler):
        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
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
            if origin and origin not in cfg.allowed_origins:
                self._send_json(
                    {"error": f"Forbidden: invalid Origin header ({origin})."},
                    HTTPStatus.FORBIDDEN,
                )
                return False

            sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_fetch_site == "cross-site" and (require_post_guard or self.path.startswith("/api/")):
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
            if length > 5 * 1024 * 1024:
                raise ValueError("Request body too large (max 5MB).")
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object.")
            return data

        def do_GET(self) -> None:  # noqa: N802
            if not self._verify_local_request(require_post_guard=False):
                return
            parsed = urlparse(self.path)
            path = parsed.path

            if path in {"/", "/index.html"}:
                self._send_html(coach_cli.WEB_INDEX_PATH)
                return

            if path == "/api/health":
                self._send_json({"ok": True, "user": cfg.user})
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

                    target_diff = int(diff_raw) if (diff_raw is not None and diff_raw != "") else None
                    if not problem_id and target_diff is None:
                        self._send_json(
                            {"error": "Specify either `problem` or `diff` query parameter."},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return

                    catalog, stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                    problem_tags = coach_cli.load_problem_tags(cfg.data_dir)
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
                    if not code.strip():
                        self._send_json({"error": "解析するC++コードを入力または読み込んでください。"}, HTTPStatus.BAD_REQUEST)
                        return

                    catalog, stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                    p_meta = catalog.get(pid) if pid else None
                    analysis = coach_cli.analyze_cpp_for_review(code, problem_meta=p_meta)

                    similar_list: list[dict[str, Any]] = []
                    if pid and p_meta and (analysis.get("suggest_similar") or include_similar):
                        try:
                            problem_tags = coach_cli.load_problem_tags(cfg.data_dir)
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

                        refresh_bundle_and_standalone(cfg, state)

                    self._send_json(
                        {
                            "ok": True,
                            "review_queue": rq,
                            "weakness_logs": state.get("weakness_logs", []),
                        }
                    )
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/state":
                try:
                    new_state = self._read_json_body()
                    with STATE_LOCK:
                        refresh_bundle_and_standalone(cfg, new_state)
                    self._send_json({"ok": True, "state": new_state})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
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
                            "tags": list(entry.get("tags") or ["未分類"]),
                            "memo": memo,
                            "prevention": str(entry.get("prevention") or "").strip(),
                        }
                        logs = state.setdefault("weakness_logs", [])
                        logs.insert(0, normalized)
                        coach_cli.append_weakness_to_markdown(cfg.data_dir, normalized)
                        refresh_bundle_and_standalone(cfg, state)

                    self._send_json({"ok": True, "entry": normalized, "weakness_logs": logs})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/vcon/generate":
                try:
                    body = self._read_json_body()
                    preset_id = str(body.get("preset_id") or "df_75")
                    attempted_mode = str(body.get("attempted_mode") or "prefer")
                    contest_scope = str(body.get("contest_scope") or "abc_arc")
                    exclude_ids = set(body.get("exclude_ids") or [])
                    catalog, stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                    vcon_set = coach_cli.generate_vcon_set(
                        catalog=catalog,
                        stats=stats,
                        preset_id=preset_id,
                        attempted_mode=attempted_mode,
                        contest_scope=contest_scope,
                        exclude_ids=exclude_ids,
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
                    exclude_ids = set(body.get("exclude_ids") or [])
                    catalog, stats = coach_cli.load_cached_state(cfg.user, cfg.cache_dir)
                    replacement = coach_cli.reroll_vcon_slot(
                        catalog=catalog,
                        stats=stats,
                        preset_id=preset_id,
                        slot_index=slot_index,
                        attempted_mode=attempted_mode,
                        contest_scope=contest_scope,
                        exclude_ids=exclude_ids,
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
    args = parser.parse_args(argv)

    cfg = CoachAppConfig(
        user=args.user,
        cache_dir=Path(args.cache_dir),
        data_dir=Path(args.data_dir),
        port=args.port,
    )

    server = ThreadingHTTPServer((args.host, args.port), make_handler(cfg))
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
