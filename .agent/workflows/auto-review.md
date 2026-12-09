---
description: data/review_queue.jsonの未レビュー問題の提出コードとユーザーコメントを抽出し、最優先回答・AIフィードバック・類題提示を自動実行する
---

# `/auto-review` ワークフロー手順

`AGENTS.md` の指導方針および `template/main.cpp` の保有ライブラリ一覧を基準に、自動検知された要復習問題のコードレビューと弱点記録を一括で行います。

1. **未レビュー対象（最大3件）の抽出**
   - `data/review_queue.json` を読み込み、`status == "pending"` の項目を **最大3件** 取得する（ユーザーが特定の問題IDを指定した場合はそれを優先、未指定なら `未AC` → `苦戦AC` → `高難度AC` の優先度または新着順で最大3件選ぶ）。
   - `pending` の項目が0件の場合はその旨を報告して終了する。

2. **ソースコードとテンプレート外ユーザーコメントの取得（`fetch-code` 優先 → `@browser` フォールバック）**
   - 対象の各問題について、以下の順で提出コードと `#pragma region ... #pragma endregion` 以降のユーザーコメント（`//`, `/* ... */`）を取得する：
     1. ワークスペース内に `<problem_id>` を含むローカルC++ソースファイル（例：`**/*<problem_id>*.cpp`）がある場合は、`python scripts/coach_cli.py fetch-code --file <path> --format json` でコメントとユーザー領域コードを抽出する。
     2. ローカルに該当ファイルがない場合は、`data/review_queue.json` の **`latest_non_ac_url`** と **`ac_url`** に対して `python scripts/coach_cli.py fetch-code --url <submission_url> --format json` を実行する（リクエスト間隔1秒以上はCLI側で自動制御）。
     3. `fetch-code` が失敗した場合（`fallback_browser: true` 等）は、`browser` サブエージェント（`@browser`、閲覧のみ・ログイン操作なし）で対象の提出URLを開き、コード本文と `#pragma endregion` 以降のコメントを読み取る。

3. **ユーザーコメント最優先回答 & フィードバック生成（`AGENTS.md` & `template/main.cpp` 基準）**
   - **最優先：テンプレート外ユーザーコメントへの直接回答**:
     - `comments` に記載がある場合は、そこに含まれる `[迷い]` `[詰まり]` `[解説AC]` `[修正]` `[質問]` などの意図・疑問点・思考ログに対して、**最初に直接かつ的確に回答・フィードバック**する。
   - **標準の3観点レビュー**:
     1. **なぜ WA / TLE / RE になったか**: 非AC提出とAC提出の差分も含め、考察漏れ・コーナーケース（`N=1`、同値、0/負数、オーバーフロー、グラフ特殊ケース等）・実装ミス・テンプレート固有の罠（`mint`の法、`rle`空配列、`comb_init`サイズ、`intersect`端点等）を特定する。（高難度ACでWA 0回の場合は、解法評価とさらなる時短・安全化の改善点を挙げる）
     2. **既存保有ライブラリの活用提案**: `template/main.cpp` の保有ライブラリ（`RollingHash`, `UnionFind<T>`, `bsearch`, `rle`, `Point`/`cross`/`dot`/`intersect`, `comb_init`/`nCr`/`nPr`/`nHr`, ACL `dsu`/`fenwick_tree`/`segtree`/`lazy_segtree`/`modint` 等）を使えばもっと短く安全に書けた箇所を具体的に示す。
     3. **次に同じ罠を踏まないための1行教訓**: 次回の本番で即座に思い出せる短い1行ルールにまとめる。
   - **解説AC・発想不足・類題希望時の自動類題提示**:
     - ユーザーコメントに「`解説AC`」「`発想が出なかった`」「`思いつかなかった`」「`類題希望`」などの記述がある（または `fetch-code` の `suggest_similar == true`）場合は、レビュー後に自動で以下を実行する：
       ```bash
       python scripts/coach_cli.py similar --problem <problem_id> --range 150 --limit 6 --attempted-first
       ```
     - 抽出結果から **2〜3問を厳選し、ネタバレなしの狙いを添えて提示**する。

4. **結果の永続化とダッシュボード反映**
   - `data/review_queue.json` の対象レコードを更新する：
     - `status`: `"reviewed"`
     - `reviewed_at`: 現在日時（`YYYY-MM-DD HH:MM JST`）
     - `user_comments`: 抽出したユーザーコメント配列（例：`["L238: [解説AC] 逆から見る発想が出なかった"]`）
     - `feedback`:
       ```json
       {
         "cause_tags": ["考察漏れ", "実装バグ", "コーナーケース", "時間配分" から該当タグ],
         "comment_reply": "ユーザーコメントの疑問・迷いへの直接回答（コメントがある場合）",
         "why_wa_tle": "WA/TLE原因または解法評価の要約",
         "library_suggestion": "template/main.cpp / ACL の活用提案",
         "one_line_lesson": "次に同じ罠を踏まないための1行教訓",
         "similar_problems": [
           { "id": "abcXXX_x", "title": "...", "difficulty": 1650, "url": "..." }
         ]
       }
       ```
   - ユーザーコメントに現れた思考の癖や重要な再発傾向は、`data/weakness_log.md`（および `data/dashboard_state.json` の `weakness_logs`）にも1〜3行で追記する。
   - `python scripts/coach_cli.py sync --offline`（Gitリモート設定済みなら `sync --push`）を実行し、`data/cache/dashboard_data.json`・`dashboard.html`・`docs/index.html` へ即時反映する。

5. **ユーザーへの報告**
   - レビューした最大3問について、「ユーザーコメントへの回答 → 原因・ライブラリ活用案・1行教訓 →（該当時は）自動抽出した類題2〜3問」を分かりやすく報告し、残りの `pending` 件数を伝える。
