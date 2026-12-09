---
description: 本日の Today's Mission（曜日テーマ × 時間モード × 有益既AC復習SR + 未AC演習）を生成・提示する
---

# `/today` ワークフロー（日次カリキュラム & Spaced Repetition 復習）

ユーザーから `/today`（任意引数: `light` / `standard` / `heavy`、`--regenerate`）が実行されたら、以下の手順を順番に実施してください。

## 1. モード決定と CLI 実行
- ユーザーが時間モードを指定している場合はそのモード（`light` = 1h / `standard` = 2h / `heavy` = 3.5h）、未指定なら `standard` を使用する。
- 以下のコマンドを実行して `data/daily_plan.json` を生成・取得する（Windows 環境で `python` が使えない場合は `Python313\python.exe` を使用）：
  ```bash
  python scripts/coach_cli.py daily --mode <mode>
  ```
- ユーザーが「再編成して」「別の問題にして」と依頼した場合は `--regenerate` を付けて再実行する。

## 2. 本日のミッション提示（ネタバレなし）
出力結果をもとに、以下を簡潔に提示する：
1. **今日の曜日テーマ**（月:週末復習 / 火:青主戦場 / 水:D〜Fスピード / 木:緑〜水穴埋め / 金:本番前調整 / 土:ABC本番 / 日:ARC・黄入門）と合計目安時間
2. **本日の演習メニュー一覧**（種別：`既AC復習(SR)` / `未AC演習`、問題ID、タイトル、Diff、目標時間、**なぜ今日有益か（選定理由）**、問題URL）
3. **バグDNA Top 3 からの1行リマインダー**（`data/cache/dashboard_data.json` の `bug_dna.top3` を参照）

## 3. 完了後の Spaced Repetition 記録と Web 同期
- ユーザーが既AC枠の完了報告をしたら、手応えに応じて `[余裕 +90日]` / `[少し詰まった +21日]` / `[解けず +7日]` のいずれかを `data/daily_plan.json`（または Web ダッシュボード Tab 1）に記録する。
- 最後に必要であれば `python scripts/coach_cli.py sync --offline` で `dashboard.html`・`docs/index.html`・`docs/data.json` を最新化する。
