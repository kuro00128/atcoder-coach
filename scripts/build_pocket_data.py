#!/usr/bin/env python3
"""Build pocket_my_reviews.json for AtCoder Pocket Tactics v2.

Reads:
  - data/weakness_logs.json (if present)
  - data/dashboard_state.json -> weakness_logs (fallback / merged)
  - *.cpreview files under data/, inbox/, data/imported/, and configured inbox_dir

Prioritizes '初見×' (kind == 'giveup' or 解説AC / editorial-assisted) first,
then newest date descending. Also expands `what_if` / `what_ifs` fields into
`type: "whatif"` cards.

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
from typing import Any

JST = timezone(timedelta(hours=9))
REPO_ROOT = Path(__file__).resolve().parent.parent


def _read_json_or_b64(path: Path) -> Any:
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    # Support base64-wrapped payloads (with optional prefix header)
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


def _infer_atcoder_url(problem_id: str, explicit_url: str = "") -> str:
    if explicit_url and explicit_url.startswith(("http://", "https://")):
        return explicit_url
    pid = problem_id.strip().lower()
    m = re.match(r"^([a-z0-9-]+?)_([a-z0-9]+)$", pid)
    if m and not pid.startswith(("custom_", "wi-", "pf-", "bg-")):
        contest = m.group(1)
        return f"https://atcoder.jp/contests/{contest}/tasks/{pid}"
    return ""


def _is_giveup_record(rec: dict[str, Any]) -> bool:
    kind = str(rec.get("kind") or rec.get("type") or rec.get("symptom") or "").strip().lower()
    if kind in {"giveup", "editorial", "unsolved", "wa_giveup", "tle_giveup"}:
        return True
    if bool(rec.get("is_giveup")) or bool(rec.get("used_editorial")) or bool(rec.get("ai_review_used_editorial")):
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


def _extract_timestamp_key(rec: dict[str, Any]) -> str:
    for key in ("updated_at", "created_at", "ai_review_updated_at", "reviewed_at", "submitted_at", "date"):
        val = str(rec.get(key) or "").strip()
        if val:
            return val
    return ""


def _clean_tags(rec: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    for key in ("genre_tags", "tags", "topics"):
        val = rec.get(key)
        if isinstance(val, list):
            for t in val:
                ts = str(t).strip()
                if ts and ts not in {"AC済", "Review済"} and ts not in tags:
                    tags.append(ts)
    topic = str(rec.get("topic") or "").strip()
    if topic and topic not in tags:
        tags.append(topic)
    return tags[:6] or ["実戦復習"]


def _extract_one_line_rule(rec: dict[str, Any]) -> str:
    for key in ("one_line_rule", "rule", "next_rule", "prevention", "lesson"):
        val = str(rec.get(key) or "").strip()
        if val:
            first_line = val.splitlines()[0].strip()
            if first_line:
                return first_line
    ai_rev = str(rec.get("ai_review") or rec.get("feedback") or "").strip()
    if ai_rev:
        # Prefer explicit bullet "- **教訓**:\n  - <content>"
        m_bullet = re.search(r"\*\*(?:教訓|再発防止|1行教訓)\*\*[：:\s]*\n+\s*[-*・]\s*([^\n]+)", ai_rev)
        if m_bullet:
            return m_bullet.group(1).strip().strip("*")
        # Next prefer paragraph under "### ...教訓" that isn't a sub-header ending with ":"
        m_sec = re.search(r"###[^\n]*(?:教訓|再発防止)[^\n]*\n+([\s\S]+)", ai_rev)
        if m_sec:
            for ln in m_sec.group(1).splitlines():
                cand = ln.strip().lstrip("-*・ ").strip().strip("*")
                if cand and not cand.endswith((":", "：")) and len(cand) >= 10:
                    return cand
    return ""


def _extract_core_insight(rec: dict[str, Any], one_line: str) -> str:
    for key in ("core", "insight", "editorial", "summary", "feedback"):
        val = str(rec.get(key) or "").strip()
        if val:
            return val
    ai_rev = str(rec.get("ai_review") or "").strip()
    if ai_rev:
        cleaned = re.sub(r"^###\s*(.+)$", r"【\1】", ai_rev, flags=re.M)
        return cleaned
    next_rule = str(rec.get("next_rule") or rec.get("memo") or "").strip()
    return next_rule or one_line


def _normalize_constraints(raw_cons: Any, diff_val: int | None) -> list[str]:
    if isinstance(raw_cons, list):
        items = [str(x).strip().lstrip("-・* ").strip() for x in raw_cons if str(x).strip()]
        if items:
            return items
    elif isinstance(raw_cons, str) and raw_cons.strip():
        items = [
            ln.strip().lstrip("-・* ").strip()
            for ln in raw_cons.splitlines()
            if ln.strip()
        ]
        if items:
            return items
    return ["元問題の制約に準拠（↗ 問題リンク参照）"]


def _normalize_sample(rec: dict[str, Any]) -> dict[str, str]:
    samp = rec.get("sample")
    if isinstance(samp, dict) and (samp.get("input") or samp.get("output")):
        return {
            "input": str(samp.get("input") or "-"),
            "output": str(samp.get("output") or "-"),
            "note": str(samp.get("note") or samp.get("explanation") or ""),
        }
    samples = rec.get("samples")
    if isinstance(samples, list) and samples and isinstance(samples[0], dict):
        s0 = samples[0]
        return {
            "input": str(s0.get("input") or "-"),
            "output": str(s0.get("output") or "-"),
            "note": str(s0.get("note") or s0.get("explanation") or ""),
        }
    return {
        "input": str(rec.get("sample_input") or "-"),
        "output": str(rec.get("sample_output") or "-"),
        "note": str(rec.get("sample_note") or "問題ページの入出力例を参照"),
    }


def _build_cards_from_record(rec: dict[str, Any]) -> tuple[bool, str, list[dict[str, Any]]]:
    pid = str(rec.get("problem_id") or rec.get("id") or "").strip()
    title = str(rec.get("title") or pid or "実戦復習カード").strip()
    one_line = _extract_one_line_rule(rec)
    stmt_raw = str(rec.get("statement") or rec.get("prompt") or "").strip()
    ai_rev = str(rec.get("ai_review") or rec.get("feedback") or "").strip()

    # Skip purely automatic solved-timer logs that have no statement, no lesson, and no review
    if not stmt_raw and not one_line and not ai_rev:
        return False, "", []

    is_giveup = _is_giveup_record(rec)
    ts_key = _extract_timestamp_key(rec)
    diff_raw = rec.get("difficulty") if rec.get("difficulty") is not None else rec.get("felt_diff")
    try:
        diff_val = int(round(float(diff_raw))) if diff_raw is not None else 1500
    except (TypeError, ValueError):
        diff_val = 1500

    url = _infer_atcoder_url(pid, str(rec.get("url") or rec.get("problem_url") or ""))
    tags = _clean_tags(rec)
    core = _extract_core_insight(rec, one_line)
    if not one_line:
        one_line = core.splitlines()[0][:100] if core else f"{title} の初動と言い換えを再現する"

    hint1 = str(rec.get("hint1") or rec.get("hint") or "").strip()
    if not hint1:
        hint1 = "制約のサイズと求める値（最小化・数え上げ・判定）から、状態を落とせる不変量や単調性を探ってみましょう。"

    if not stmt_raw:
        stmt_raw = (
            "自分の実戦復習ログからの出題です（問題本文未添付のログは ID伏せ OFF または解答表示後に問題リンクから参照できます）。"
            "過去の敗因・最初の60秒で立てるべき正しい方針と計算量の見積もりを思い出してください。"
        )

    card_type = str(rec.get("type") or "").strip().lower()
    if card_type not in {"whatif", "proof", "giveup", "bugline"}:
        card_type = "giveup"

    base_id = pid if pid.startswith(("wi-", "pf-", "gu-", "bg-", "my-")) else f"my-{pid or abs(hash(title)) % 1000000}"
    main_card: dict[str, Any] = {
        "id": base_id,
        "type": card_type,
        "isGiveup": is_giveup,
        "sourceId": pid or base_id,
        "sourceTitle": title,
        "title": title,
        "diff": diff_val,
        "url": url,
        "tags": tags,
        "statement": stmt_raw,
        "constraints": _normalize_constraints(rec.get("constraints"), diff_val),
        "sample": _normalize_sample(rec),
        "hint1": hint1,
        "core": core,
        "oneLineRule": one_line,
        "updatedAt": ts_key,
    }
    if card_type == "bugline" and isinstance(rec.get("codeLines"), list):
        main_card["codeLines"] = [str(x) for x in rec["codeLines"]]
        main_card["bugLine"] = int(rec.get("bugLine") or 0)
        main_card["fixLine"] = str(rec.get("fixLine") or "")

    cards: list[dict[str, Any]] = [main_card]

    # Expand what_if / what_ifs into type: "whatif" cards
    what_if_items: list[Any] = []
    if rec.get("what_if"):
        if isinstance(rec["what_if"], list):
            what_if_items.extend(rec["what_if"])
        else:
            what_if_items.append(rec["what_if"])
    if isinstance(rec.get("what_ifs"), list):
        what_if_items.extend(rec["what_ifs"])

    for idx, wi in enumerate(what_if_items, 1):
        if isinstance(wi, str) and wi.strip():
            wi_stmt = wi.strip()
            wi_title = f"{title} [What-if #{idx}]"
            wi_hint = "元の解法がどの制約変化で壊れるかを特定し、計算量を1段落とすデータ構造・言い換えを考えましょう。"
            wi_core = f"元問題（{title}）からの発展考察：{wi_stmt}"
            wi_rule = one_line
            wi_cons = _normalize_constraints(rec.get("constraints"), diff_val)
        elif isinstance(wi, dict):
            wi_stmt = str(wi.get("statement") or wi.get("question") or wi.get("prompt") or "").strip()
            if not wi_stmt:
                continue
            wi_title = str(wi.get("title") or f"{title} [What-if #{idx}]").strip()
            wi_hint = str(wi.get("hint1") or wi.get("hint") or hint1).strip()
            wi_core = str(wi.get("core") or wi.get("answer") or wi.get("explanation") or core).strip()
            wi_rule = str(wi.get("one_line_rule") or wi.get("oneLineRule") or wi.get("rule") or one_line).strip()
            wi_cons = _normalize_constraints(wi.get("constraints") or rec.get("constraints"), diff_val)
        else:
            continue

        cards.append(
            {
                "id": f"my-whatif-{pid or base_id}-{idx}",
                "type": "whatif",
                "isGiveup": is_giveup,
                "sourceId": pid or base_id,
                "sourceTitle": title,
                "title": wi_title,
                "diff": int(wi.get("diff", diff_val)) if isinstance(wi, dict) else diff_val,
                "url": url,
                "tags": (wi.get("tags") if isinstance(wi, dict) and isinstance(wi.get("tags"), list) else tags),
                "statement": wi_stmt,
                "constraints": wi_cons,
                "sample": _normalize_sample(wi if isinstance(wi, dict) else rec),
                "hint1": wi_hint,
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

    # Build & sort: 初見× (is_giveup=True) first, then newest timestamp descending
    scored_groups: list[tuple[int, str, int, list[dict[str, Any]]]] = []
    for idx, rec in enumerate(raw_records):
        is_gu, ts_key, cards = _build_cards_from_record(rec)
        if not cards:
            continue
        # Higher tuple sorts first when reversed: (1 if is_gu else 0, ts_key, -idx)
        scored_groups.append((1 if is_gu else 0, ts_key, -idx, cards))

    scored_groups.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)

    seen_ids: set[str] = set()
    final_cards: list[dict[str, Any]] = []
    for _prio, _ts, _neg_i, grp in scored_groups:
        for card in grp:
            cid = str(card["id"])
            if cid in seen_ids:
                continue
            seen_ids.add(cid)
            final_cards.append(card)

    payload = {
        "format": "atcoder_pocket_v2_reviews",
        "version": 2,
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
