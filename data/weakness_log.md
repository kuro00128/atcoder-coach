# 敗因・弱点カルテ（`weakness_log.md`）

`kurooo` の本番失速（Perf 900〜1200台）防止と入青・入黄に向けた継続的な弱点ログです。
問題解説・コードレビュー（`/review`）を行うたびに、**必ず1〜3行で傾向と再発防止策を追記・更新**します。

---

## 敗因カテゴリ凡例
- `[考察]` 言い換え・着眼点・不変量・貪欲/DPの状態設計のミス
- `[知識]` 典型アルゴリズム・データ構造の未習得または適用漏れ
- `[実装]` 添字・境界・オーバーフロー・コーナーケース・複雑な分岐によるバグ
- `[時間]` 方針固着・実装泥沼化による25分以上のロス・問題スキップ判断ミス

---

## 1. 優先回収リスト（直近ABC 467〜487 の未AC対象）

| 問題ID | タイトル (Diff) | 初期状態 | 進捗 | ジャンル / 敗因カテゴリ | 詰まった原因・再発防止メモ |
|---|---|---|---|---|---|
| [`abc487_d`](https://atcoder.jp/contests/abc487/tasks/abc487_d) | D. Two stamps (`1200` 水) | Unsolved | 未着手 | 未分析 | 直近ABCのD取りこぼし。本番で詰まった/解けなかった原因を `/review` で記録予定 |
| [`abc487_f`](https://atcoder.jp/contests/abc487/tasks/abc487_f) | F. Uninchet (`1723` 青) | Attempted | 未回収 | 未分析 | 提出あり未AC。WA/TLE箇所または方針ミスを `/review` で分析予定 |
| [`abc482_f`](https://atcoder.jp/contests/abc482/tasks/abc482_f) | F. Mod M Divisor (`2277` 黄) | Attempted | 未回収 | 未分析 | 提出あり未AC。黄Diff帯の考察・実装ギャップを切り分けて記録予定 |
| [`abc478_e`](https://atcoder.jp/contests/abc478/tasks/abc478_e) | E. lt and le (`1376` 水) | Attempted | 未回収 | 未分析 | 提出あり未AC。水DiffのEでの詰まりパターンを特定予定 |
| [`abc474_e`](https://atcoder.jp/contests/abc474/tasks/abc474_e) | E. One Time Coupon (`1153` 緑) | Attempted | 未回収 | 未分析 | 提出あり未AC。緑Diff帯の取りこぼし原因を最優先で解消予定 |
| [`abc470_e`](https://atcoder.jp/contests/abc470/tasks/abc470_e) | E. Concentration (`2096` 黄) | Unsolved | 未着手 | 未分析 | E未AC（黄Diff回）。初見での着眼点と計算量見積もりを確認予定 |
| [`abc469_d`](https://atcoder.jp/contests/abc469/tasks/abc469_d) | D. The Big Two (`1102` 緑) | Unsolved | 未着手 | 未分析 | D取りこぼし（緑Diff）。下振れ防止のため最優先で確認予定 |
| [`abc467_e`](https://atcoder.jp/contests/abc467/tasks/abc467_e) | E. Adjacent Sums (hard) (`1694` 青) | Unsolved | 未着手 | 未分析 | E未AC（青Diff下位）。苦手分野に該当するか確認予定 |

---

## 2. 弱点傾向サマリー（頻出パターン）
- （初期状態）**パフォーマンスの振れ幅が大きい**：青パフォ（1700〜1800台）が出る回と緑下位〜茶上位（889〜1216）に沈む回が混在。まずは上記D・E未ACの共通原因（考察の偏り／実装事故／時間配分）を3〜5件分析してここに集約する。

---

## 3. セッション別ログ（新しいものを上に追記）

<!-- フォーマット例:
### YYYY-MM-DD | `<problem_id>`（Diff / カテゴリ）
- **現象・原因**: ...
- **再発防止策**: ...
-->

### 2026-12-09 | `abc126_f`（Diff 1770 青 / 実装バグ / コーナーケース）
- **現象・原因**: 青上位(1770)を0WAで対称構成AC。32bitシフト (1 << M) と endl の混在を別問題での潜在バグ要因として記録。
- **再発防止策**: ビットシフトは制約が小さくても常に 1LL << M で書き、出力の改行もすべて '\n' に統一する。

### 2026-12-09 | `abc127_e`（Diff 1938 青 / コーナーケース / 実装バグ）
- **現象・原因**: 青上位(1938)を主客転倒＋comb_init/nCrで簡潔に完答。ans += (N-d)*M*M*d が ll のまま乗算される点と comb_init(1e6+10) の固定値指定を改善ポイントとして記録。
- **再発防止策**: mint への加算式は右辺先頭を必ず mint(...) にキャストし、comb_init はマジックナンバーではなく comb_init(N * M) で確保する。

### 2026-12-09 | `abc127_f`（Diff 2003 黄 / 実装バグ / 時間配分）
- **現象・原因**: 黄Diff(2003)を座圧＋ACL segtree::max_rightで完答。コメント通りmax_rightの書き方に詰まり、グローバル変数tarと固定サイズMAX=2e5+10を使用していた。
- **再発防止策**: ACL segtree::max_right はグローバル変数ではなくラムダ渡し＋サイズは comp.size() 動的確保で書く（中央値＋絶対値和は2本heapも想起）。

