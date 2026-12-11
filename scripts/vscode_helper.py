#!/usr/bin/env python3
"""AtCoder Coach VS Code & PowerShell (`atc`) CLI helper.

Supports both:
- Legacy VS Code Tasks invocations:
    py scripts/vscode_helper.py ai --file <path> --level lv1 --symptom stuck
    py scripts/vscode_helper.py solved --file <path>
- Short terminal commands via PowerShell `atc` function:
    atc <problem_id>          Create (from template/main.cpp) or open .cpp in VS Code
    atc h [lv1|lv2|lv3]       AI hint for active/latest .cpp
    atc h2 / atc h3           Shortcut for Lv2 / Lv3 AI hint
    atc wa [lv1|lv2|lv3]      WA hint for active/latest .cpp
    atc tle [lv1|lv2|lv3]     TLE hint for active/latest .cpp
    atc ok [memo...]          Record "✓ 解いた！" for active/latest .cpp (or problem_id)
    atc today                 Show Today's Mission in terminal
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
DATA_DIR = REPO_ROOT / "data"
DEFAULT_WORKSPACE_DIR = REPO_ROOT / "workspace"
TEMPLATE_MAIN_PATH = REPO_ROOT / "template" / "main.cpp"
JST = timezone(timedelta(hours=9))

PROBLEM_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*_[a-z0-9]+$")
CONTEST_DIR_RE = re.compile(r"^(abc|arc|agc|ahc)\d+$")
SKIP_DIRS = {".git", ".vscode", "template", "lib", "tools", "node_modules", "__pycache__", "data", "docs", "extension", "web", "scripts"}
SKIP_FILENAMES = {"template.cpp", "template_noacl.cpp", "debug.hpp"}


def normalize_problem_id(raw: str) -> str:
    s = raw.strip().lower()
    if "/" in s:
        parts = [p for p in s.split("/") if p]
        if len(parts) == 2 and re.match(r"^[a-z0-9]+$", parts[0]) and re.match(r"^[a-z0-9]+$", parts[1]):
            s = f"{parts[0]}_{parts[1]}"
    s = re.sub(r"[^a-z0-9_-]", "", s)
    return s


def is_problem_id_token(token: str) -> bool:
    norm = normalize_problem_id(token)
    return bool(PROBLEM_ID_RE.match(norm))


def load_workspace_dir() -> Path:
    cfg_file = DATA_DIR / "vscode_config.json"
    if cfg_file.exists():
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
            custom = str(data.get("workspace_dir") or "").strip()
            if custom:
                p = Path(custom).expanduser()
                if p.exists():
                    return p
        except Exception:
            pass
    return DEFAULT_WORKSPACE_DIR


def infer_problem_id(file_path: Path) -> str:
    stem = file_path.stem.strip().lower()
    if PROBLEM_ID_RE.match(stem):
        return stem

    parent = file_path.parent.name.strip().lower()
    grandparent = file_path.parent.parent.name.strip().lower() if file_path.parent.parent != file_path.parent else ""

    # e.g. abc350/d.cpp -> abc350_d
    if CONTEST_DIR_RE.match(parent) and re.match(r"^[a-z0-9]{1,3}$", stem):
        return f"{parent}_{stem}"

    # e.g. practice/abc333/f/main.cpp or contest/abc128/d/main.cpp -> abc333_f
    if stem == "main" and CONTEST_DIR_RE.match(grandparent) and re.match(r"^[a-z0-9]{1,3}$", parent):
        return f"{grandparent}_{parent}"

    # Fallback: check first 3 lines for a problem ID / AtCoder task URL comment
    try:
        head = file_path.read_text(encoding="utf-8", errors="replace").splitlines()[:5]
        for line in head:
            m_url = re.search(r"atcoder\.jp/contests/[^/\s]+/tasks/([a-zA-Z0-9_-]+)", line)
            if m_url:
                return m_url.group(1).lower()
            m_cmt = re.search(r"//\s*([a-zA-Z0-9]+_[a-zA-Z0-9]+)\b", line)
            if m_cmt:
                return m_cmt.group(1).lower()
    except Exception:
        pass

    return stem


def _collect_cpp_files(root: Path, max_depth: int = 2) -> list[Path]:
    found: list[Path] = []
    if not root.exists() or not root.is_dir():
        return found

    def _walk(cur: Path, depth: int) -> None:
        try:
            entries = list(cur.iterdir())
        except Exception:
            return
        for entry in entries:
            name_low = entry.name.lower()
            if entry.is_dir():
                if depth < max_depth and name_low not in SKIP_DIRS and not name_low.startswith("."):
                    _walk(entry, depth + 1)
            elif entry.is_file() and entry.suffix.lower() == ".cpp":
                if name_low in SKIP_FILENAMES:
                    continue
                # Skip root-level generic main.cpp unless inside a contest/problem directory
                if name_low == "main.cpp" and depth == 0 and not CONTEST_DIR_RE.match(cur.parent.name.lower()):
                    continue
                found.append(entry)

    _walk(root, 0)
    return found


def find_latest_cpp(cwd: Path, workspace_dir: Path) -> Path | None:
    cands = _collect_cpp_files(cwd, max_depth=2)
    if not cands and cwd.resolve() != workspace_dir.resolve():
        cands = _collect_cpp_files(workspace_dir, max_depth=2)
    if not cands:
        return None
    cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return cands[0]


def find_existing_problem_file(pid: str, cwd: Path, workspace_dir: Path) -> Path | None:
    contest, _, prob = pid.partition("_")
    candidates: list[Path] = [
        cwd / f"{pid}.cpp",
        workspace_dir / f"{pid}.cpp",
    ]
    if contest and prob:
        candidates.extend([
            cwd / contest / f"{prob}.cpp",
            cwd / contest / prob / "main.cpp",
            cwd / prob / "main.cpp",
            workspace_dir / contest / f"{prob}.cpp",
            workspace_dir / contest / prob / "main.cpp",
            workspace_dir / "practice" / contest / prob / "main.cpp",
            workspace_dir / "contest" / contest / prob / "main.cpp",
        ])
    seen: set[str] = set()
    for c in candidates:
        key = str(c).lower()
        if key in seen:
            continue
        seen.add(key)
        if c.exists() and c.is_file():
            return c
    return None


def resolve_new_problem_file(pid: str, cwd: Path, workspace_dir: Path) -> tuple[Path, Path]:
    """Decide target path (cpp_file, open_folder) matching existing layout rules."""
    contest, _, prob = pid.partition("_")

    # If user is currently inside a WSL-style practice/<contest> or contest/<contest> tree
    if contest and prob:
        if cwd.name.lower() == contest and (cwd.parent.name.lower() in {"practice", "contest"}):
            return cwd / prob / "main.cpp", cwd.parent.parent
        if (workspace_dir / "practice").is_dir() and (workspace_dir / "template.cpp").exists():
            return workspace_dir / "practice" / contest / prob / "main.cpp", workspace_dir

    # Default Windows workspace layout: flat <workspace_dir>/<problem_id>.cpp
    return workspace_dir / f"{pid}.cpp", workspace_dir


def render_template_code(pid: str, workspace_dir: Path) -> str:
    contest = pid.split("_")[0] if "_" in pid else ""
    url = f"https://atcoder.jp/contests/{contest}/tasks/{pid}" if contest else ""
    header = f"// {pid} - {url}\n" if url else f"// {pid}\n"

    for tpl in (workspace_dir / "template.cpp", TEMPLATE_MAIN_PATH):
        if tpl.exists() and tpl.is_file():
            body = tpl.read_text(encoding="utf-8", errors="replace")
            return header + body

    return (
        header
        + "#include <bits/stdc++.h>\n"
        + "using namespace std;\n\n"
        + "int main() {\n"
        + "    ios::sync_with_stdio(false);\n"
        + "    cin.tie(nullptr);\n\n"
        + "    return 0;\n"
        + "}\n"
    )


def find_vscode_bin() -> str:
    code_bin = shutil.which("code") or shutil.which("code.cmd")
    if code_bin:
        return code_bin
    for cand in (
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Microsoft VS Code" / "Code.exe",
        Path("C:/Program Files/Microsoft VS Code/Code.exe"),
    ):
        if str(cand) and cand.exists():
            return str(cand)
    return ""


def open_in_vscode(ws_dir: Path, cpp_file: Path) -> bool:
    code_bin = find_vscode_bin()
    if not code_bin:
        return False
    if os.environ.get("TERM_PROGRAM", "").lower() == "vscode":
        cmd = [code_bin, "-r", str(cpp_file)]
    else:
        cmd = [code_bin, str(ws_dir), str(cpp_file)]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def detect_server_base() -> str:
    for base in ("http://127.0.0.1:8000", "http://127.0.0.1:8001"):
        try:
            with urllib.request.urlopen(f"{base}/api/health", timeout=1.5) as r:
                data = json.loads(r.read().decode("utf-8"))
                if data.get("ok"):
                    return base
        except Exception:
            continue
    return ""


def get_json(base: str, path: str) -> dict[str, Any]:
    req = urllib.request.Request(f"{base}{path}", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc


def post_json(base: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    req = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Coach-Request": "1",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=65) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc


def print_help() -> None:
    ws = load_workspace_dir()
    print("AtCoder Coach ターミナルCLI (atc)")
    print(f"  作業フォルダ: {ws}")
    print(f"  テンプレート: {TEMPLATE_MAIN_PATH}")
    print()
    print("使い方:")
    print("  atc <problem_id>       問題ファイル(.cpp)を作成/開く（例: atc abc350_d）")
    print("  atc h [lv1|lv2|lv3]    最新 .cpp に対して AI ヒントを取得（既定: lv1）")
    print("  atc h2 / atc h3        Lv2 / Lv3 ヒントのショートカット")
    print("  atc wa [lv1|lv2|lv3]   WA 原因ヒントを取得（既定: lv1）")
    print("  atc tle [lv1|lv2|lv3]  TLE 原因ヒントを取得（既定: lv1）")
    print("  atc ok [メモ]          対象問題を「✓ 解いた！」として記録")
    print("  atc today              Today's Mission を表示")
    print("  atc help               このヘルプを表示")
    print()
    print("※ ファイル指定(--file <path>)を省略すると、カレントフォルダ（無ければ作業フォルダ）内の")
    print("   直近更新 .cpp を自動で対象にします。")


def cmd_open_problem(raw_pid: str, no_open: bool = False) -> int:
    pid = normalize_problem_id(raw_pid)
    if not pid:
        print("[Error] 問題IDを指定してください（例: atc abc350_d）")
        return 1

    cwd = Path.cwd()
    ws_dir = load_workspace_dir()
    existing = find_existing_problem_file(pid, cwd, ws_dir)
    if existing is not None:
        target = existing
        open_ws = ws_dir if str(existing).lower().startswith(str(ws_dir).lower()) else existing.parent
        print(f"📂 既存ファイルを開きます: {target}")
    else:
        target, open_ws = resolve_new_problem_file(pid, cwd, ws_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render_template_code(pid, ws_dir), encoding="utf-8")
        print(f"✓ テンプレートから作成しました: {target}")

    if not no_open:
        if open_in_vscode(open_ws, target):
            print("💻 VS Code で開きました")
        else:
            print("[Warn] VS Code の `code` コマンドが見つからなかったため、ファイル作成のみ完了しました。")
    return 0


def resolve_target_file(file_arg: str | None) -> Path | None:
    if file_arg:
        fp = Path(file_arg).expanduser()
        return fp if fp.exists() else None
    return find_latest_cpp(Path.cwd(), load_workspace_dir())


def cmd_ai(file_arg: str | None, level: str, symptom: str, note: str) -> int:
    fp = resolve_target_file(file_arg)
    if fp is None or not fp.exists():
        if file_arg:
            print(f"[Error] File not found: {file_arg}")
        else:
            print("[Error] 対象の .cpp ファイルが見つかりません（カレントフォルダまたは作業フォルダに .cpp がありません）。")
        return 1

    base = detect_server_base()
    if not base:
        print("[Error] AtCoder Coach サーバーが起動していません。スタートアップ VBS または `py scripts\\server.py --port 8000` で起動してください。")
        return 1

    pid = infer_problem_id(fp)
    contest = pid.split("_")[0] if "_" in pid else ""
    purl = f"https://atcoder.jp/contests/{contest}/tasks/{pid}" if contest else ""
    code_text = fp.read_text(encoding="utf-8", errors="replace")[:24000]

    print(f"🤖 {pid} ({fp.name}) の AI フィードバックを取得中... [{symptom} / {level}]\n")
    try:
        res = post_json(base, "/api/ai/feedback", {
            "problem_id": pid,
            "problem_url": purl,
            "hint_level": level,
            "symptom": symptom,
            "user_note": note or f"VS Code ({fp.name}) からの相談",
            "code_snippet": code_text,
        })
    except Exception as exc:
        print(f"[Error] AIフィードバック取得に失敗しました: {exc}")
        return 1

    if res.get("mode") == "live" and res.get("feedback"):
        print(f"=== AI アドバイス ({res.get('model', 'gemini')} / {level.upper()}) ===\n")
        print(res["feedback"])
        if level.lower() == "lv1":
            next_cmd = "atc h2" if symptom == "stuck" else f"atc {symptom} lv2"
            print(f"\n(もう少し具体的に見たい場合: `{next_cmd}` / 原因特定: `atc h3`)")
        elif level.lower() == "lv2":
            next_cmd = "atc h3" if symptom == "stuck" else f"atc {symptom} lv3"
            print(f"\n(原因・解法ガイドを見る場合: `{next_cmd}`)")
        return 0
    print(res.get("message") or "AI相談メモに保存しました。")
    return 0


def cmd_solved(file_arg: str | None, explicit_pid: str = "", memo: str = "") -> int:
    base = detect_server_base()
    if not base:
        print("[Error] AtCoder Coach サーバーが起動していません。スタートアップ VBS または `py scripts\\server.py --port 8000` で起動してください。")
        return 1

    pid = normalize_problem_id(explicit_pid) if explicit_pid else ""
    target_label = pid
    if not pid:
        fp = resolve_target_file(file_arg)
        if fp is None or not fp.exists():
            if file_arg:
                print(f"[Error] File not found: {file_arg}")
            else:
                print("[Error] 対象の .cpp ファイルが見つかりません。`atc ok <problem_id>` で問題IDを直接指定することもできます。")
            return 1
        pid = infer_problem_id(fp)
        target_label = f"{pid} ({fp.name})"

    contest = pid.split("_")[0] if "_" in pid else ""
    purl = f"https://atcoder.jp/contests/{contest}/tasks/{pid}" if contest else ""
    memo_text = memo.strip() or "✓ 解いた！（VS Code から記録）"

    try:
        res = post_json(base, "/api/weakness", {
            "id": f"vscode-solved-{pid}-{int(datetime.now().timestamp())}",
            "problem_id": pid,
            "url": purl,
            "status": "AC済",
            "tags": [],
            "memo": memo_text,
            "prevention": "",
            "elapsed_sec": 0,
        })
    except Exception as exc:
        print(f"[Error] 記録に失敗しました: {exc}")
        return 1

    if res.get("ok"):
        hrs = ((res.get("weekly") or {}).get("hours_logged"))
        hrs_msg = f" / 今週累計: {hrs}h" if hrs is not None else ""
        print(f"✓ {target_label} を「解いた！」として記録しました{hrs_msg}")
        return 0
    print("記録に失敗しました:", res)
    return 1


def cmd_today() -> int:
    base = detect_server_base()
    if not base:
        print("[Error] AtCoder Coach サーバーが起動していません。スタートアップ VBS または `py scripts\\server.py --port 8000` で起動してください。")
        return 1

    try:
        data = get_json(base, "/api/data")
    except Exception as exc:
        print(f"[Error] /api/data 取得に失敗しました: {exc}")
        return 1

    dp = (data.get("daily_plan") or {}).get("today") or {}
    items = dp.get("items") or []
    if not items:
        print("本日の Today's Mission がありません。ダッシュボードで再編成してください。")
        return 0

    done_cnt = sum(1 for x in items if x.get("done"))
    wk = (data.get("state") or {}).get("weekly") or {}
    wk_hrs = wk.get("hours_logged")
    wk_tgt = wk.get("target_hours_min") or 15
    wk_str = f" | 今週 {wk_hrs:.1f}/{wk_tgt}h" if isinstance(wk_hrs, (int, float)) else ""
    focus_lbl = dp.get("focus_label") or "バランス"
    mode_lbl = dp.get("mode_label") or dp.get("mode") or "standard"

    print(f"🎯 Today's Mission ({dp.get('date', '')} {dp.get('weekday_ja', '')}曜) — {dp.get('theme_title', '')}")
    print(f"   モード: {mode_lbl} / {focus_lbl} | 進捗: {done_cnt}/{len(items)} 完了{wk_str}")
    print("-" * 72)

    for idx, it in enumerate(items, 1):
        mark = "✓" if it.get("done") else " "
        kind = "既AC復習" if it.get("kind") == "reac" else "未AC演習"
        pid = it.get("problem_id") or "-"
        title = it.get("title") or ""
        diff = it.get("difficulty")
        color = it.get("color") or ""
        diff_str = f"Diff {diff}({color})" if diff is not None else "Diff ?"
        tmin = it.get("target_min") or 20
        print(f"  {idx}. [{mark}] {pid:<11} {kind} | {diff_str:<14} | 目安{tmin}分 | {title}")
        reason = (it.get("reason") or "").strip()
        if reason:
            print(f"       理由: {reason}")
        url = (it.get("url") or "").strip()
        if url:
            print(f"       URL : {url}")

    today_iso = datetime.now(JST).date().isoformat()
    pats = data.get("pattern_book") or []
    due_pats = [p for p in pats if isinstance(p, dict) and (not p.get("next_review_date") or str(p.get("next_review_date")) <= today_iso)]
    print("-" * 72)
    if due_pats:
        print(f"⚡ 典型図鑑フラッシュ復習: {len(due_pats)}件 復習待ち（ダッシュボード上部で確認）")
    first_todo = next((x.get("problem_id") for x in items if not x.get("done") and x.get("problem_id")), None)
    if first_todo:
        print(f"▶ すぐ始める: atc {first_todo}")
    return 0


def _parse_flag_options(tokens: list[str]) -> tuple[dict[str, str], list[str]]:
    opts: dict[str, str] = {}
    pos: list[str] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t in {"--file", "-f", "--level", "-l", "--symptom", "-s", "--note", "-n"} and i + 1 < len(tokens):
            key = {"-f": "file", "--file": "file", "-l": "level", "--level": "level", "-s": "symptom", "--symptom": "symptom", "-n": "note", "--note": "note"}[t]
            opts[key] = tokens[i + 1]
            i += 2
        elif t == "--no-open":
            opts["no_open"] = "1"
            i += 1
        else:
            pos.append(t)
            i += 1
    return opts, pos


def main(argv: list[str] | None = None) -> int:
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

    raw_args = list(sys.argv[1:] if argv is None else argv)
    if not raw_args or raw_args[0].lower() in {"help", "-h", "--help"}:
        print_help()
        return 0

    cmd = raw_args[0].lower()
    opts, pos = _parse_flag_options(raw_args[1:])

    # 1. Legacy & explicit commands
    if cmd == "ai":
        return cmd_ai(
            file_arg=opts.get("file") or (pos[0] if pos and pos[0].lower().endswith(".cpp") else None),
            level=opts.get("level", "lv1").lower(),
            symptom=opts.get("symptom", "stuck").lower(),
            note=opts.get("note", ""),
        )

    if cmd in {"solved", "ok"}:
        file_arg = opts.get("file")
        explicit_pid = ""
        memo_parts: list[str] = []
        for p in pos:
            if not file_arg and p.lower().endswith(".cpp"):
                file_arg = p
            elif not file_arg and not explicit_pid and is_problem_id_token(p):
                explicit_pid = p
            else:
                memo_parts.append(p)
        memo = opts.get("note") or " ".join(memo_parts)
        return cmd_solved(file_arg=file_arg, explicit_pid=explicit_pid, memo=memo)

    if cmd == "today":
        return cmd_today()

    if cmd in {"h", "hint", "h1", "h2", "h3", "wa", "tle", "review"}:
        default_level = {"h1": "lv1", "h2": "lv2", "h3": "lv3", "review": "lv3"}.get(cmd, "lv1")
        default_symptom = cmd if cmd in {"wa", "tle", "review"} else "stuck"
        level = opts.get("level", default_level).lower()
        symptom = opts.get("symptom", default_symptom).lower()
        file_arg = opts.get("file")
        note_parts: list[str] = []
        for p in pos:
            pl = p.lower()
            if pl in {"lv1", "lv2", "lv3", "1", "2", "3"} and "level" not in opts:
                level = f"lv{pl}" if pl in {"1", "2", "3"} else pl
            elif not file_arg and pl.endswith(".cpp"):
                file_arg = p
            else:
                note_parts.append(p)
        note = opts.get("note") or " ".join(note_parts)
        return cmd_ai(file_arg=file_arg, level=level, symptom=symptom, note=note)

    if cmd == "open":
        if not pos:
            print("[Error] 問題IDを指定してください（例: atc open abc350_d）")
            return 1
        return cmd_open_problem(pos[0], no_open=bool(opts.get("no_open")))

    # 2. Direct problem ID: `atc abc350_d`
    if is_problem_id_token(cmd):
        return cmd_open_problem(cmd, no_open=bool(opts.get("no_open")))

    print(f"[Error] 不明なコマンドです: {raw_args[0]}")
    print("`atc help` で使い方を確認してください。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
