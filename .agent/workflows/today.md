---
description: 本日の Today's Mission（曜日テーマ × 時間モード × 分野別フォーカス × 有益既AC復習SR + 未AC演習）を生成・提示する
---

# `/today` ワークフロー（日次カリキュラム & 分野別フォーカス & Spaced Repetition 復習）

ユーザーから `/today [light|standard|heavy] [balanced|dp|ds|graph|math|adhoc|special] [--regenerate]` が実行されたら、以下の手順を順番に実施してください。
（例：`/today standard dp`、`/today light math`、「今日はDP特化で2時間やりたい」）

## 1. 時間モード・分野フォーカスの決定と CLI 実行
- **時間モード**: `light`（1h） / `standard`（2h、デフォルト） / `heavy`（3.5h）
- **分野フォーカス**:
  - `balanced`（バランス・通常、デフォルト）
  - `dp`（DP特化）
  - `ds`（データ構造・クエリ特化）
  - `graph`（グラフ・木・フロー特化）
  - `math`（数え上げ・数学特化）
  - `adhoc`（考察・貪欲・構築特化）
  - `special`（文字列・ビット・幾何特化）
- 以下のコマンドを実行して `data/daily_plan.json` を生成・取得する（Windows 環境で `python` が使えない場合は `Python313\python.exe` を使用）：
  ```bash
  python scripts/coach_cli.py daily --mode <mode> --focus <focus>
  ```
- ユーザーが「再編成して」「別の問題にして」と依頼した場合は `--regenerate` を付けて再実行する。

## 2. 本日のミッション提示（ネタバレなし）
出力結果をもとに、以下を簡潔に提示する：
1. **今日の曜日テーマ ＆ 選択中の分野フォーカス**（例：`水曜: D〜F実戦スピード強化デー` × `DP特化`）と合計目安時間
2. **本日の演習メニュー一覧**（種別：`既AC復習(SR)` / `未AC演習`、問題ID、タイトル、Diff、目標時間、**なぜ今日有益か（選定理由）**、問題URL）
3. **バグDNA Top 3 からの1行リマインダー**（`data/cache/dashboard_data.json` の `bug_dna.top3` を参照）

## 3. 完了後の Spaced Repetition 記録と Web 同期
- ユーザーが既AC枠の完了報告をしたら、手応えに応じて `[余裕 +90日]` / `[少し詰まった +21日]` / `[解けず +7日]` のいずれかを `data/daily_plan.json`（または Web ダッシュボード Tab 1）に記録する。
- 最後に必要であれば `python scripts/coach_cli.py sync --offline` で `dashboard.html`・`docs/index.html`・`docs/data.json` を最新化する。
