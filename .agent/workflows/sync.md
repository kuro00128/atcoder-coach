---
description: AtCoder Problemsの最新データを同期し、data/curriculum.mdの今週の演習リストを更新して進捗報告を行う
---

# `/sync` ワークフロー手順

`AGENTS.md` の設定に従い、以下の手順でローカルキャッシュと週次カリキュラムを最新化してください。

1. **最新データの同期・集計を実行する**
   - ワークスペースルートで `git remote` を確認し、リモートが設定済みであれば `--push` 付きで実行する（未設定の場合は `--push` なしで実行。Windowsで `python` が使えない場合は `Python313\python.exe` を使用）：
     ```bash
     # Gitリモート設定済みの場合（GitHub Pages の docs/index.html も自動プッシュ）
     python scripts/coach_cli.py sync --push

     # Gitリモート未設定の場合
     python scripts/coach_cli.py sync
     ```
   - `data/cache/` の差分更新と、`data/latest_sync.md`・`data/cache/summary_kurooo.json`・`data/cache/dashboard_data.json`・`data/dashboard_state.json`・`dashboard.html`・`docs/index.html` の出力が成功したことを確認する。

2. **未ACの推奨問題リストを抽出する**
   - 緑・水Diffの穴埋め候補（Attempted優先）：
     ```bash
     python scripts/coach_cli.py unsolved --min-diff 800 --max-diff 1599 --limit 8 --contest-prefix abc --attempted-first
     ```
   - 青Diffの定着・演習候補（Attempted優先）：
     ```bash
     python scripts/coach_cli.py unsolved --min-diff 1600 --max-diff 1999 --limit 6 --contest-prefix abc --attempted-first
     ```

3. **`data/curriculum.md` と `data/weakness_log.md` を最新状態に更新する**
   - `data/latest_sync.md`（および `data/cache/summary_kurooo.json`）と照合し、`data/curriculum.md` の以下を更新する：
     - 「最終同期」日時を更新する。
     - 「A. 最優先：直近ABC（467〜487）の未AC（D〜F）回収」のうち、すでにAC済みになった問題にチェック `[x]` を付ける（`data/weakness_log.md` の優先回収リストの進捗も `AC済` に更新する）。
     - `<!-- SYNC_UNSOLVED_GREEN_CYAN_START -->` 〜 `<!-- SYNC_UNSOLVED_GREEN_CYAN_END -->` を、ステップ2の緑・水Diff抽出結果のチェックリスト（問題ID・Diff・状態・URL付き）に差し替える。
     - `<!-- SYNC_UNSOLVED_BLUE_START -->` 〜 `<!-- SYNC_UNSOLVED_BLUE_END -->` を、ステップ2の青Diff抽出結果のチェックリストに差し替える。

4. **ユーザーへ進捗レポートを提示する**
   - 以下の項目を簡潔にまとめて報告する：
     - 今回増えた提出・Unique AC数と現在のStreak・直近7日/30日ペース
     - 緑・水・青Diffそれぞれの現在AC数・未AC数・消化率
     - 直近ABC（467〜487）D〜Fの残り未AC状況
     - 更新された今週の最優先演習3〜5問の提案
   - **`data/review_queue.json` の確認と `/auto-review` 提案**: `status == "pending"` の自動検知問題（苦戦AC / 未AC / 高難度AC）が残っている場合は、件数と上位対象問題IDを示し、**「`/auto-review` を実行すると提出コードの自動レビューと弱点記録ができます」**と必ず提案すること。
