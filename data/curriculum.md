# AtCoder 学習カリキュラム & 週次タスク（`kurooo`）

- **開始時現在地**: Rate `1469`（Highest `1562` / 水色・3級） / Unique AC `3,647` / 青Diff `251`
- **確保時間**: 週 `15〜20` 時間
- **ゴール**:
  - **目標1（2027年3月末）**: 青色（Rate `1600`）到達
  - **目標2（2027年12月末）**: 黄色（Rate `2000`）到達

---

## 1. 長期ロードマップ（Phase 1〜4）

### Phase 1（2026年12月〜2027年1月）：大崩れ撲滅 & 土台穴埋め
**到達目標**: Rate `1550+` 安定・Perf下限を `1350〜1400` 以上に引き上げる
- **最優先テーマ**:
  1. 直近ABC（`ABC467〜487`）の未AC（D〜F）を全回収し、詰まりパターンを `data/weakness_log.md` に言語化する。
  2. 緑・水Diff（`800〜1599`）の未ACから苦手ジャンルを集中穴埋め（特に本番で25分以上詰まる系統）。
  3. 本番ルール定着（D・Eで15分詰まったらアプローチを切り替える／提出前コーナーケースチェック）。
- **週次時間配分目安（15〜20h）**:
  - 本番＋即復習（ABC/ARC）：`4h`
  - 緑・水Diff穴埋め＋直近ABC未AC回収：`6〜8h`
  - 青Diff下位〜中位（`1600〜1750`）演習：`4〜6h`
  - バチャ（スピード・安定感訓練）：`2h`

### Phase 2（2027年2月〜2027年3月末）：年度内入青（Rate 1600）達成
**到達目標**: **Rate `1600`（青色）到達**・ABC F問題の再現性ある完答
- **最優先テーマ**:
  1. 青Diff（`1600〜1850`）を中心に演習し、ABC-Fを本番35〜45分以内に解き切る型を作る。
  2. 週1〜2回のABC本番形式バチャ（特にD〜Fの立ち回りとペナルティ削減を重視）。
  3. `data/weakness_log.md` の頻出敗因を `/similar` で3〜5問ずつ集中潰し込み。
- **週次時間配分目安（15〜20h）**:
  - 本番＋即復習：`4h`
  - 青Diff（`1600〜1850`）演習＆復習：`8〜10h`
  - 苦手潰し（`/similar`）・水Diff取りこぼし回収：`3〜4h`
  - バチャ（ABC E–Fセット等）：`2h`

### Phase 3（2027年4月〜2027年8月）：青定着 & 青Diff上位（1750〜1999）の完全定着
**到達目標**: Rate `1800+`（青中位〜上位）・青Diff消化率 `75%+`
- **最優先テーマ**:
  1. 青Diff上位（`1750〜1999`）を主戦場にし、典型アルゴリズムの複合（DP+データ構造、グラフ変形、数学・数え上げ、ゲーム・構築）を高速処理できるようにする。
  2. ARC-B/C（水上位〜青Diff）を取り入れ、アドホック考察力・証明力を鍛える。
  3. ABC-Gの下位（`1900〜2100`）にも週2〜3問ペースで着手し始める。
- **週次時間配分目安（15〜20h）**:
  - 本番＋復習（ABC/ARC）：`5h`
  - 青Diff上位（`1750〜1999`）集中演習：`8〜10h`
  - ARC考察演習＋黄Diff入口（`2000〜2100`）：`4〜5h`

### Phase 4（2027年9月〜2027年12月末）：入黄（Rate 2000）達成
**到達目標**: **Rate `2000`（黄色）到達**・安定して青上位〜黄パフォ（`1900〜2150`）を出力
- **最優先テーマ**:
  1. 黄Diff（`2000〜2300`）とABC-G / ARC-C, Dの実戦演習を主軸にする。
  2. 「考察に30分かけて方針を確定させてから15分でバグなく書く」高精度実装力を磨く。
  3. 過去問バチャで時間配分（A〜Eを30分以内で抜けてF/Gに70分残す）を徹底。
- **週次時間配分目安（15〜20h）**:
  - 本番＋復習：`5h`
  - 黄Diff（`2000〜2300`）＆ABC-G演習：`9〜11h`
  - 青上位の取りこぼし復習・スピード維持バチャ：`3〜4h`

---

## 2. 今週のタスクチェックリスト（`/sync` で最新化）

- **対象週**: `2026-12-09 〜 2026-12-15`（Phase 1）
- **最終同期**: `2026-12-09 14:22:23 JST`（Unique AC `3,647` / 緑 `349/473` / 水 `365/528` / 青 `251/511`）

### A. 最優先：直近ABC（467〜487）の未AC（D〜F）回収
- [ ] [`abc487_d`](https://atcoder.jp/contests/abc487/tasks/abc487_d) D. Two stamps（Diff `1200` 水 / Unsolved）— 最優先でDの取りこぼし要因を確認
- [ ] [`abc469_d`](https://atcoder.jp/contests/abc469/tasks/abc469_d) D. The Big Two（Diff `1102` 緑 / Unsolved）— D問題の抜け漏れを回収
- [ ] [`abc474_e`](https://atcoder.jp/contests/abc474/tasks/abc474_e) E. One Time Coupon（Diff `1153` 緑 / Attempted）— 実装・考察の詰まり箇所を解消
- [ ] [`abc478_e`](https://atcoder.jp/contests/abc478/tasks/abc478_e) E. lt and le（Diff `1376` 水 / Attempted）— 25分詰まりパターンの原因分析
- [ ] [`abc467_e`](https://atcoder.jp/contests/abc467/tasks/abc467_e) E. Adjacent Sums (hard)（Diff `1694` 青 / Unsolved）
- [ ] [`abc487_f`](https://atcoder.jp/contests/abc487/tasks/abc487_f) F. Uninchet（Diff `1723` 青 / Attempted）— 途中考察とWA/TLE原因を `/review` で検証
- [ ] [`abc470_e`](https://atcoder.jp/contests/abc470/tasks/abc470_e) E. Concentration（Diff `2096` 黄 / Unsolved）— 背伸び枠（考察重視）
- [ ] [`abc482_f`](https://atcoder.jp/contests/abc482/tasks/abc482_f) F. Mod M Divisor（Diff `2277` 黄 / Attempted）— 背伸び枠（途中コードの検証）

### B. 緑・水Diff（800〜1599）穴埋め（目標：週5〜8問）
<!-- SYNC_UNSOLVED_GREEN_CYAN_START -->
- [ ] [`abc478_e`](https://atcoder.jp/contests/abc478/tasks/abc478_e) E. lt and le（Diff `1376` 水 / Attempted）
- [ ] [`abc474_e`](https://atcoder.jp/contests/abc474/tasks/abc474_e) E. One Time Coupon（Diff `1153` 緑 / Attempted）
- [ ] [`abc449_e`](https://atcoder.jp/contests/abc449/tasks/abc449_e) E. A += v（Diff `1556` 水 / Attempted）
- [ ] [`abc417_d`](https://atcoder.jp/contests/abc417/tasks/abc417_d) D. Takahashi's Expectation（Diff `1230` 水 / Attempted）
- [ ] [`abc292_f`](https://atcoder.jp/contests/abc292/tasks/abc292_f) F. Regular Triangle Inside a Rectangle（Diff `1522` 水 / Attempted）
- [ ] [`abc274_d`](https://atcoder.jp/contests/abc274/tasks/abc274_d) D. Robot Arms 2（Diff `916` 緑 / Attempted）
- [ ] [`arc092_a`](https://atcoder.jp/contests/abc091/tasks/arc092_a) C. 2D Plane 2N Points（Diff `1268` 水 / Attempted）
- [ ] [`abc487_d`](https://atcoder.jp/contests/abc487/tasks/abc487_d) D. Two stamps（Diff `1200` 水 / Unsolved）
<!-- SYNC_UNSOLVED_GREEN_CYAN_END -->

### C. 青Diff（1600〜1999）演習（目標：週4〜6問）
<!-- SYNC_UNSOLVED_BLUE_START -->
- [ ] [`abc487_f`](https://atcoder.jp/contests/abc487/tasks/abc487_f) F. Uninchet（Diff `1723` 青 / Attempted）
- [ ] [`abc441_g`](https://atcoder.jp/contests/abc441/tasks/abc441_g) G. Takoyaki and Flip（Diff `1985` 青 / Attempted）
- [ ] [`abc438_f`](https://atcoder.jp/contests/abc438/tasks/abc438_f) F. Sum of Mex（Diff `1852` 青 / Attempted）
- [ ] [`abc380_f`](https://atcoder.jp/contests/abc380/tasks/abc380_f) F. Exchange Game（Diff `1769` 青 / Attempted）
- [ ] [`abc353_g`](https://atcoder.jp/contests/abc353/tasks/abc353_g) G. Merchant Takahashi（Diff `1765` 青 / Attempted）
- [ ] [`abc249_e`](https://atcoder.jp/contests/abc249/tasks/abc249_e) E. RLE（Diff `1970` 青 / Attempted）
<!-- SYNC_UNSOLVED_BLUE_END -->

### D. 週次ルーティン
- [ ] 土曜 ABC 参加 ＋ 終了後24時間以内に未AC1〜2問を復習し `/review` を実施
- [ ] 週1回バチャ（ABC過去問 or 苦手帯セット）でスピードと実装精度を確認
- [ ] 週末に `data/weakness_log.md` を見直し、頻出弱点1テーマを `/similar` で3〜5問演習

---

## 3. ライブラリ拡充タスク（青 1600 〜 黄 2000 向け・優先度順）

現在のテンプレート（[template/main.cpp](../template/main.cpp) / `atcoder-library`）に不足しており、整備しておくと本番の実装時間とバグ率を大幅に下げられるライブラリ候補です。フェーズに合わせて `lib/*.hpp` ＋ verify を追加します。

### Priority S：最優先（Phase 1〜2・年度内入青 1600 までに整備）
- [ ] **既存テンプレートの安全化パッチ**
  - `rle` 先頭に `if (s.empty()) return res;` を追加（空配列UB防止）
  - `intersect` の端点接触・同一直線上重なり対応版（`intersect_closed`）の検討
  - `powmod` の `__int128` 対応（大きい法でのオーバーフロー防止）
- [ ] **座標圧縮ヘルパー (`Compress<T>`)**
  - `add` / `build` / `id(x)` / `operator[]` の薄ラッパー。ABC D〜F・`fenwick_tree`/`segtree` 前処理での時短＆バグ防止
- [ ] **`lazy_segtree` 定番モノイド・スニペット集**
  - 区間加算・区間和 / 区間加算・区間min・max / 区間代入・区間和 / アフィン変換（`ax + b`）の定義セット。本番で `mapping`/`composition` をゼロから書く20分ロスとバグを撲滅
- [ ] **LCA / ダブリング（木上の `k` 個先祖先・距離・パス集約）**
  - 構築 `O(N log N)`・クエリ `O(log N)`。ABC E〜F・青Diffの木問題で最頻出
- [ ] **強連結成分分解（ACL `scc_graph`）＋ 縮約DAGラッパー**
  - `#include <atcoder/scc>` を使い、トポロジカル順の成分ID・成分サイズ・縮約後DAG（重複辺除去済み）を1関数で生成
- [ ] **最短経路テンプレート（Dijkstra / 01-BFS / 経路復元）**
  - `priority_queue` の符号ミス・`dist[v] < d` スキップ忘れを防ぐ定型関数

### Priority A：準優先（Phase 2〜3・青定着〜青上位 1750–1999 で効く主力）
- [ ] **行列累乗 (`Matrix<T>`)**
  - `mint` / `ll` での行列積・累乗（漸化式・DP遷移・歩数数え上げ高速化）。必要に応じ `(min, +)` トロピカル半環も応用可能
- [ ] **文字列アルゴリズム（ACL `z_algorithm` / `suffix_array` / `lcp_array`）の定型スニペット**
  - `#include <atcoder/string>` を前提に、既存 `RollingHash` との使い分け指針と典型クエリ（部分文字列数え上げ・LCP RMQ等）を整備
- [ ] **オイラーツアー（部分木区間 `[in[v], out[v])`）ヘルパー**
  - 木の部分木更新・取得を既存の `fenwick_tree` / `lazy_segtree` へ即接続できるようにする
- [ ] **高速素因数分解（SPF / エラトステネスの篩）＆ 約数列挙**
  - 整数・数論問題（ABC D〜F）での `O(log A)` 素因数分解と約数生成を定型化
- [ ] **ACL フロー・2-SAT（`mf_graph` / `mcf_graph` / `two_sat`）典型パターン集**
  - 燃やす埋める・二部マッチング・最小費用流の辺の張り方テンプレート

### Priority B：発展（Phase 3〜4・入黄 2000 到達に向けた上級ツール）
- [ ] **重軽分解（HLD）＆ 全方位木DP（`Rerooting`）テンプレート**
  - 木上のパス更新/取得・全頂点根DPを青上位〜黄Diff本番で機械的に実装する
- [ ] **XOR基底（Linear Basis）＆ 凸包（Andrew's Monotone Chain）**
  - 既存 `Point`/`cross` を活かした凸包と、ビット演算系青上位〜黄Diff向けの線形基底
- [ ] **Mo's Algorithm テンプレート / 凸包トリック（CHT・Li Chao Tree）**
  - クエリ平方分割とDP高速化（黄Diff・ABC-G / ARC-D の定番）
- [ ] **ACL `convolution`（NTT）活用スニペット / 最小FPS（多項式操作）**
  - 数え上げ系F/G問題での多項式乗算・分割統治NTTの定型化
