#!/usr/bin/env python3
"""Helper invoked from VS Code Tasks and PowerShell `atc` CLI to talk to local AtCoder Coach server."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
PID_RE = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)+$")


def resolve_problem_url(pid: str) -> str:
    pid_l = pid.strip().lower()
    cache_file = DATA_DIR / "cache" / "problems.json"
    if cache_file.exists():
        try:
            for item in json.loads(cache_file.read_text(encoding="utf-8")):
                if str(item.get("id") or "").lower() == pid_l:
                    cid = str(item.get("contest_id") or "").strip()
                    if cid:
                        return f"https://atcoder.jp/contests/{cid}/tasks/{pid_l}"
                    break
        except Exception:
            pass
    contest = pid_l.split("_")[0] if "_" in pid_l else ""
    return f"https://atcoder.jp/contests/{contest}/tasks/{pid_l}" if contest else ""
URL_PID_RE = re.compile(r"atcoder\.jp/contests/([a-z0-9_-]+)/tasks/([a-z0-9_]+)", re.IGNORECASE)


def load_workspace_dir() -> Path:
    cfg_file = DATA_DIR / "vscode_config.json"
    if cfg_file.exists():
        try:
            vc = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
            custom = str(vc.get("workspace_dir") or "").strip()
            if custom:
                p = Path(custom).expanduser()
                if p.exists():
                    return p
        except Exception:
            pass
    ws = REPO_ROOT / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    return ws


def infer_problem_id(file_path: Path) -> str:
    # 1. Check first 5 lines for AtCoder task URL comment
    try:
        head = "\n".join(file_path.read_text(encoding="utf-8", errors="replace").splitlines()[:5])
        m = URL_PID_RE.search(head)
        if m:
            return m.group(2).lower()
    except Exception:
        pass

    stem = file_path.stem.strip().lower()
    # 2. Flat naming: abc350_d.cpp
    if PID_RE.match(stem):
        return stem

    parent = file_path.parent.name.strip().lower()
    grand = file_path.parent.parent.name.strip().lower() if file_path.parent.parent else ""

    # 3. Contest folder naming: abc350/d.cpp
    if re.match(r"^(abc|arc|agc|ahc)\d+$", parent) and re.match(r"^[a-z0-9]{1,3}$", stem):
        return f"{parent}_{stem}"

    # 4. Nested WSL naming: practice/abc333/f/main.cpp
    if stem == "main" and re.match(r"^[a-z0-9]{1,3}$", parent) and re.match(r"^(abc|arc|agc|ahc)\d+$", grand):
        return f"{grand}_{parent}"

    return stem


def find_latest_cpp(search_dir: Path) -> Path | None:
    if not search_dir.exists():
        return None
    candidates = [p for p in search_dir.glob("*.cpp") if p.is_file()]
    if not candidates:
        candidates = [
            p for p in search_dir.rglob("*.cpp")
            if p.is_file() and ".git" not in p.parts and "template" not in p.parts
        ]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def resolve_target_file(file_arg: str | None) -> Path | None:
    if file_arg:
        p = Path(file_arg).expanduser()
        return p if p.exists() else None
    cwd_hit = find_latest_cpp(Path.cwd())
    if cwd_hit:
        return cwd_hit
    return find_latest_cpp(load_workspace_dir())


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


def get_json(base: str, path: str) -> dict:
    with urllib.request.urlopen(f"{base}{path}", timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def post_json(base: str, path: str, payload: dict) -> dict:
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


def find_code_bin() -> str:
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


def open_problem(pid: str) -> int:
    pid = re.sub(r"[^a-zA-Z0-9_-]", "", pid.strip().lower())
    if not pid:
        print("[Error] 問題IDを指定してください（例: atc abc350_d）")
        return 1
    ws_dir = load_workspace_dir()
    ws_dir.mkdir(parents=True, exist_ok=True)
    cpp_file = ws_dir / f"{pid}.cpp"
    created = False
    if not cpp_file.exists():
        purl = resolve_problem_url(pid)
        header = f"// {pid} - {purl}\n" if purl else f"// {pid}\n"
        tpl_path = REPO_ROOT / "template" / "main.cpp"
        if tpl_path.exists():
            cpp_file.write_text(header + tpl_path.read_text(encoding="utf-8-sig"), encoding="utf-8")
        else:
            cpp_file.write_text(
                header + "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    ios::sync_with_stdio(false);\n    cin.tie(nullptr);\n\n    return 0;\n}\n",
                encoding="utf-8",
            )
        created = True

    code_bin = find_code_bin()
    if code_bin:
        in_vscode = bool(os.environ.get("VSCODE_PID") or os.environ.get("TERM_PROGRAM", "").lower() == "vscode")
        cmd = [code_bin, "-r", str(cpp_file)] if in_vscode else [code_bin, str(ws_dir), str(cpp_file)]
        subprocess.Popen(cmd)
        action_lbl = "作成して開きました" if created else "開きました"
        print(f"💻 {cpp_file.name} を{action_lbl}: {cpp_file}")
    else:
        print(f"✓ ファイル準備完了: {cpp_file}（`code` コマンドが見つからないため手動で開いてください）")
    return 0


def cmd_today(base: str) -> int:
    data = get_json(base, "/api/data")
    today_plan = (data.get("daily_plan") or {}).get("today") or {}
    items = today_plan.get("items") or []
    theme = today_plan.get("theme") or "Today's Mission"
    done_cnt = sum(1 for x in items if x.get("done"))
    print(f"🎯 {theme} ({done_cnt}/{len(items)} 完了)")
    if not items:
        print("  (今日のミッション項目はありません)")
    for i, it in enumerate(items, 1):
        mark = "✓" if it.get("done") else "・"
        pid = it.get("problem_id") or "-"
        title = it.get("title") or ""
        diff = it.get("difficulty")
        diff_s = f" [Diff {diff}]" if diff is not None else ""
        print(f"  {mark} {i}. {pid} {title}{diff_s}")

    pats = data.get("pattern_book") or []
    jst = datetime.timezone(datetime.timedelta(hours=9))
    today_iso = datetime.datetime.now(jst).strftime("%Y-%m-%d")
    due_cnt = sum(1 for p in pats if p and p.get("id") and (not p.get("next_review_date") or str(p["next_review_date"]) <= today_iso))
    print(f"\n⚡ 今日の3分フラッシュ復習（典型図鑑）: {due_cnt} 件")
    return 0


def cmd_solved(base: str, pid: str, purl: str, memo: str = "") -> int:
    res = post_json(base, "/api/weakness", {
        "id": f"vscode-solved-{pid}-{os.getpid()}",
        "problem_id": pid,
        "url": purl,
        "status": "AC済",
        "tags": [],
        "memo": memo or "✓ 解いた！（VS Code から記録）",
        "prevention": "",
        "elapsed_sec": 0,
    })
    if res.get("ok"):
        hrs = ((res.get("weekly") or {}).get("hours_logged"))
        hrs_msg = f" / 今週累計: {hrs}h" if hrs is not None else ""
        print(f"✓ {pid} を「解いた！」として記録しました{hrs_msg}")
        return 0
    print("記録に失敗しました:", res)
    return 1


def cmd_diff_feedback(base: str, pid: str, felt_diff: int, note: str = "") -> int:
    res = post_json(base, "/api/diff_feedback", {
        "problem_id": pid,
        "felt_diff": felt_diff,
        "note": note,
    })
    if res.get("ok"):
        cal = res.get("calibration") or {}
        cnt = cal.get("count", 0)
        ho = ""
        if cal.get("holdout_active"):
            ho = f" (Holdout MAE: {cal.get('holdout_mae_before')} -> {cal.get('holdout_mae_after')})"
        print(f"🎯 {pid} の体感Diffを {res.get('felt_diff')} として記録しました [累計 {cnt}件]{ho}")
        return 0
    print("体感Diff記録に失敗しました:", res)
    return 1


def cmd_ai_diff(base: str, pid: str, purl: str, force: bool = False) -> int:
    print(f"🤖 {pid} の AI 3軸Diff査定（知識・発想・実装）を実行中...")
    res = post_json(base, "/api/ai/estimate_diff", {
        "problem_id": pid,
        "url": purl,
        "force": force,
    })
    if res.get("ok") and res.get("estimate"):
        est = res["estimate"]
        tag = "キャッシュ" if res.get("cached") else est.get("model", "gemini")
        print(
            f"🤖 {pid} 現代ABC換算査定: {est.get('modern_abc_diff')} "
            f"(知識:{est.get('knowledge')}/5 発想:{est.get('insight')}/5 実装:{est.get('impl')}/5) [{tag}]"
        )
        if est.get("reason"):
            print(f"   根拠: {est['reason']}")
        return 0
    print("AI査定に失敗しました:", res.get("error") or res)
    return 1


def cmd_ai(base: str, fp: Path, level: str, symptom: str, note: str = "") -> int:
    pid = infer_problem_id(fp)
    purl = resolve_problem_url(pid)
    code_text = fp.read_text(encoding="utf-8", errors="replace")[:24000]
    print(f"🤖 {pid} ({fp.name}) の AI フィードバックを取得中... [{symptom} / {level}]\n")
    res = post_json(base, "/api/ai/feedback", {
        "problem_id": pid,
        "problem_url": purl,
        "hint_level": level,
        "symptom": symptom,
        "user_note": note or f"VS Code ({fp.name}) からの相談",
        "code_snippet": code_text,
    })
    if res.get("mode") == "live" and res.get("feedback"):
        print(f"=== AI アドバイス ({res.get('model', 'gemini')}) ===\n")
        print(res["feedback"])
        return 0
    print(res.get("message") or "AI相談メモに保存しました。")
    return 0


def print_help() -> int:
    print(
        """AtCoder Coach CLI (atc)
使い方:
  atc <problem_id>         問題 .cpp をテンプレ作成（既存なら開く）して VS Code で開く (例: atc abc350_d)
  atc h [lv1|lv2|lv3]      直近 .cpp の AI ヒント取得（省略時 lv1）
  atc h2 / atc h3          直近 .cpp の Lv2 / Lv3 ヒント取得
  atc wa [lv1|lv2|lv3]     直近 .cpp の WA 原因ヒント取得
  atc tle [lv1|lv2|lv3]    直近 .cpp の TLE 原因ヒント取得
  atc ok [pid] [メモ] [--diff 数値]  「✓ 解いた！」を記録（体感Diff同時記録可）
  atc diff [pid] <数値|ai>           体感Diffを登録、または AI 3軸査定を実行
  atc today                Today's Mission とフラッシュ復習件数を表示
  atc help                 このヘルプを表示"""
    )
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    argv = sys.argv[1:]
    if not argv or argv[0] in ("help", "-h", "--help"):
        return print_help()

    cmd = argv[0].lower()

    # Legacy VS Code Tasks compatibility: `ai --file ...` / `solved --file ...`
    if cmd in ("ai", "solved"):
        parser = argparse.ArgumentParser(description="AtCoder Coach VS Code Helper")
        parser.add_argument("action", choices=["ai", "solved"])
        parser.add_argument("--file", default="")
        parser.add_argument("--level", default="lv1")
        parser.add_argument("--symptom", default="stuck")
        parser.add_argument("--note", default="")
        args = parser.parse_args(argv)
        fp = resolve_target_file(args.file or None)
        if not fp:
            print("[Error] 対象の .cpp ファイルが見つかりません。")
            return 1
        base = detect_server_base()
        if not base:
            print("[Error] AtCoder Coach サーバーが起動していません。`py scripts\\server.py --port 8000` を起動してください。")
            return 1
        pid = infer_problem_id(fp)
        purl = resolve_problem_url(pid)
        if args.action == "solved":
            return cmd_solved(base, pid, purl, args.note)
        return cmd_ai(base, fp, args.level, args.symptom, args.note)

    # Shorthand CLI (`atc ...`)
    if cmd == "open":
        return open_problem(argv[1] if len(argv) > 1 else "")

    if PID_RE.match(cmd):
        return open_problem(cmd)

    base = detect_server_base()
    if not base:
        print("[Error] AtCoder Coach サーバーが起動していません。`py scripts\\server.py --port 8000` を起動してください。")
        return 1

    if cmd == "today":
        return cmd_today(base)

    if cmd in ("h", "hint", "h2", "h3", "wa", "tle"):
        fp = resolve_target_file(None)
        if not fp:
            print("[Error] 対象の .cpp ファイルが見つかりません。")
            return 1
        level = "lv2" if cmd == "h2" else ("lv3" if cmd == "h3" else "lv1")
        symptom = "wa" if cmd == "wa" else ("tle" if cmd == "tle" else "stuck")
        rest = argv[1:]
        if rest and rest[0].lower() in ("lv1", "lv2", "lv3"):
            level = rest[0].lower()
            rest = rest[1:]
        note = " ".join(rest).strip()
        return cmd_ai(base, fp, level, symptom, note)

    if cmd == "ok":
        rest = list(argv[1:])
        felt_diff = None
        cleaned = []
        i = 0
        while i < len(rest):
            if rest[i] in ("--diff", "-d") and i + 1 < len(rest):
                try:
                    felt_diff = int(round(float(rest[i + 1])))
                except ValueError:
                    pass
                i += 2
                continue
            cleaned.append(rest[i])
            i += 1
        pid = ""
        if cleaned and PID_RE.match(cleaned[0].lower()):
            pid = cleaned[0].lower()
            cleaned = cleaned[1:]
        else:
            fp = resolve_target_file(None)
            if not fp:
                print("[Error] 対象の .cpp ファイルが見つかりません（問題IDを直接指定してください: atc ok abc350_d）。")
                return 1
            pid = infer_problem_id(fp)
        purl = resolve_problem_url(pid)
        memo = " ".join(cleaned).strip()
        rc = cmd_solved(base, pid, purl, memo)
        if rc == 0 and felt_diff is not None:
            cmd_diff_feedback(base, pid, felt_diff, memo)
        return rc

    if cmd == "diff":
        rest = list(argv[1:])
        pid = ""
        if rest and PID_RE.match(rest[0].lower()):
            pid = rest[0].lower()
            rest = rest[1:]
        else:
            fp = resolve_target_file(None)
            if not fp:
                print("[Error] 対象の .cpp ファイルが見つかりません（例: atc diff dp_q 1200 / atc diff dp_q ai）。")
                return 1
            pid = infer_problem_id(fp)
        if not rest:
            print("使い方: atc diff [problem_id] <体感数値 | ai>")
            return 1
        arg0 = rest[0].lower()
        if arg0 in ("ai", "est", "estimate"):
            force = "--force" in rest or "-f" in rest
            return cmd_ai_diff(base, pid, resolve_problem_url(pid), force=force)
        try:
            val = int(round(float(arg0)))
        except ValueError:
            print(f"[Error] Diff数値または `ai` を指定してください: {rest[0]}")
            return 1
        note = " ".join(rest[1:]).strip()
        return cmd_diff_feedback(base, pid, val, note)

    print(f"[Error] 不明なコマンドです: {argv[0]}")
    return print_help()


if __name__ == "__main__":
    raise SystemExit(main())
