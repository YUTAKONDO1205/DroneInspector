# IEEE ISR/SIAS 2026 — 詳細解析と改訂設計

作成: 2026-08-06 ／ 対象: 本リポジトリの設計3文書＋会議資料、および同一PC上の関連実装資産

---

## いま効く3点

**1. 締切が2つある。** PaperPlaza は **8月20日**、会議公式サイトは **8月28日 23:59 AoE**（JST 8/29 20:59）。PaperPlaza には投稿受付ボタンが既に出ているが、公式サイトは今も「ポータル未公表」のまま。**計画は 8/20 前提で組んだ。** 今日中に事務局へ問い合わせること（文面は [`03_実行計画.md`](03_実行計画.md) §3）。

**2. 実機は推論を1回も実行していない。** `camera_module.cpp:132` の `captureInferenceFrame()` が空バッファを返すため、`runInference()` が呼ばれず `confidence` は常に 0.0。現在の DroneInspector の実挙動は Baseline A（All-data）であり、実機ログから `damage_score` は1件も得られない。**「実機ログで評価した」とは書けない。**

**3. 論文の主結果になる実測値が出た。** TensorFlow を導入し、学習時と同一の分割（test split 3,000枚、学習未使用）でスコアを実測した。

- **品質ゲートは見落としを 3.12% → 0.22% に減らす。** 劣化8条件・Positive 4,000観測で、認識の見落とし125件のうち116件（92.8%）を `q < q_min` が検知
- **代償は再観測率で、劣化条件では観測の 84.3% が再観測に回る**（clean では 6.2%）
- `q_image` の合成式を確定し、校正 split / holdout split を分離して校正: **`q_min = 0.98`、clean 通過率 92.8%**

> **論文の主張は「Recall が上がった」ではなく「見落としの尾を大きく減らせるが、代償は再観測率であり `q_min` がその交換レートを決める」。** トレードオフを両方出す方が強い。

実測の過程で自分の設計欠陥を4つ発見し、直している:
- **`q_image` が「ぼけ」ではなく「ひび割れの有無」を測っていた**（Positive の q 中央値 0.9996 / Negative 0.6324）。正規化基準を平滑面の低パーセンタイルへ移した（[`01_解析レポート.md`](01_解析レポート.md) §3.2）
- **ただしクラス交絡は除去できていない。** clean 通過率の差は 7.7pt に縮んだが、**劣化条件での検出率のクラス間差は最大 60.0pt**。「交絡を除去した」という旧記述は撤回した（§3.5）
- **`q_min` の探索が上限 0.95 で打ち切られ、採用値が探索境界に張り付いていた。** 1.0 まで広げて再校正し **0.95 → 0.98** に訂正（§3.4）
- **clean 条件では分類器が飽和しており（AUC 1.0000、FN 1件/1500）、θ をどこに置いても保存率が約50%から動かない。** iso-cost 比較は劣化条件でしか成立しない（§3'.1）

**評価データの制約（開示必須）**: 40,000パッチは **458枚の元画像**から生成されており、パッチ単位のランダム分割では同一表面由来のリークを防げない。ファイル名に元画像情報が無く **group split は実行不可能**。分類器の絶対性能を主張に使わないこと。

---

## 文書

| ファイル | 中身 |
|---|---|
| [`01_解析レポート.md`](01_解析レポート.md) | 会議適合性・内的整合性・実行環境・非技術リスク。**記述ごとに [実証] / [未確認] / [要問合せ] を明示** |
| [`02_改訂設計.md`](02_改訂設計.md) | **設計の中核**。決定的な27遷移（Inspection 20＋Communication 7、並列）、`q_image` 確定仕様、観測系列ジェネレータ仕様、指標の形式定義、Stateflow I/O 表、iso-cost ベースライン、統計設計 |
| [`03_実行計画.md`](03_実行計画.md) | 8/20 締切前提の再ベースライン工程。G1/G2/G3 ゲートと縮退経路 |
| [`04_abstract_skeleton.md`](04_abstract_skeleton.md) | Extended Abstract の器（語数配分・英文案・投稿前チェックリスト18項） |
| [`tools/quality_calibration.py`](tools/quality_calibration.py) | `q_image` の実測校正（既定 Python で動く） |
| [`tools/generate_scores.py`](tools/generate_scores.py) | 学習時と同一の分割を再現し test split をスコアリング（要 `.venv-tf`） |
| [`tools/generate_joint_table.py`](tools/generate_joint_table.py) | 劣化条件下の `(q_image, damage_score, label)` 同時表 ＝ **MIL ログ再生の入力そのもの** |
| [`results/`](results/) | `quality_metrics.csv` / `quality_calibration.json` / `scores.csv`(3,000行) / `threshold_sweep.csv` / `joint_table.csv`(9,000行) |

再現:
```
python tools/quality_calibration.py --per-class 300 --ref-pct 5 --calib-seed 42 --eval-seed 7
.venv-tf\Scripts\python.exe tools/generate_scores.py
.venv-tf\Scripts\python.exe tools/generate_joint_table.py --n 1000
```

> `.venv-tf/` は約2GB。git 管理下に置かないこと（`.gitignore` に追加する）。

---

## 実行環境の実力（自分で起動して確認した結果）

| | 状態 |
|---|---|
| MATLAB R2024a + Simulink 24.1 | ✅ 稼働 |
| **Stateflow** | ✅ **稼働**（`ver` には出ないが `add_block('sflib/Chart')` と `sim()` が成功） |
| Image Processing Toolbox | ✅ |
| **Embedded Coder** | ❌ **ライセンスが無い** → C/C++生成・SIL は実行不可能。設計から外した |
| Simulink Test / Coverage / Design Verifier / Fault Analyzer | ❌ 未導入 → 故障注入は自前実装 |
| 既定 Python 3.14: numpy / cv2 4.13.0 / scipy / pandas / PyMuPDF | ✅ 品質評価・故障注入は今日動く |
| **TensorFlow 2.20.0 / Keras 3.15.1** | ✅ **導入済み**（`.venv-tf`、anaconda3 3.12.7 ベース、CPU）。学習済み `.keras` の読込・推論を確認 |
| モデル入力サイズ | ✅ **160×160×3 で確定**（`crack_v11/python_backend/settings.py` の `INPUT_SIZE=(224,224)` は誤り） |
| データセット | ✅ Positive 20,000 / Negative 20,000 枚が実在 |
| Simulink モデル `.slx` | ✅ [`../matlab/models/inspection_mil.slx`](../matlab/models/inspection_mil.slx) をソース生成。18入力・32 root outport、1,200 reset-bounded trialを実際の `SimulationOutput.yout` から集計し、13/13テストPASS。MATLAB Function block実装でありStateflow chartではない |

---

## 設計の主な変更点

| 原設計 | 改訂 | 理由 |
|---|---|---|
| 付録A 遷移表（非決定・未定義穴あり） | **決定的な27遷移**（Inspection 20 ＋ Communication 7、[`02_改訂設計.md`](02_改訂設計.md) §3） | `HUMAN_REVIEW/OBSERVATION` の二重遷移先、ガード `true`、`q<q_min && count>=N_max` の未定義穴、**撮影失敗の遷移欠落**、**MATLAB で反転する連鎖比較**を除去 |
| Store-and-Forward が逐次状態 | **通信を並列リージョンへ分離** | 逐次だと**通信断中に点検が止まり**、H2（断中の証拠保持率）が測定不能になる |
| `q_image` 合成式なし・`q_min=0.65` | **式を確定・`q_min=0.98`（実測、探索範囲を 1.0 まで拡大して再校正）** | 未定義の値にゲートが掛かっていた。クラス交絡は **縮小したが除去できていない**（劣化条件で最大 60.0pt） |
| `HUMAN_REVIEW`（状態/行動/フラグの三様、出口ゼロ） | **状態を廃止し `human_review_required` フラグに一本化** | 吸収状態だと点検が止まる。commit 後の状態は何もしていなかった |
| 正常終了の遷移が無い | `COMPLETED` を新設 | MIL では観測系列が有限なので必ず踏む |
| 貢献C1に「不確かさ」 | *quality- and score-aware* へ言い換え | `u_model` を参照する分岐が仕様に1つも無い |
| Baseline B = 固定閾値 | **iso-cost（同一通信量）での θ 掃引比較** | 単一動作点比較はストローマン |
| 統計手法の指定なし | n・信頼区間・Rule of Three を明記 | n=10 で「全試行成功」は95%上限26%で潰される |
| Embedded Coder で C/C++ 生成・SIL | **削除** | ライセンスが無く実行不可能 |
| Energy / Location Error / 実時間500ms | **削除**（Limitations へ） | 測定環境・正解値・実時間の検証手段が無い |

---

## 注意（サブエージェントの報告の扱い）

本解析は Fable による方針設計 → Opus 7体（解析3・反証3・クリティック1）→ **メインによる一次資料での裏取り** の順で行った。

サブエージェントの60件の指摘のうち3レンズ反証を59件が生き残ったが、**生存率が高すぎ、実際に誤りが混じっていた**。特に「投稿ポータルは公表済みで締切は8/28」という報告はメインの取得と食い違い（PaperPlaza の表示は8/20）、「締切TZが AoE と Pacific Time で矛盾」は該当文言を再現できなかった。

そのため本書は**生存件数ではなく、メインが自分で再現できた事実**で構成し、再現できなかったものは [未確認] を付けるか落とした。採用しなかった主張の一覧は [`01_解析レポート.md`](01_解析レポート.md) §8 にある。
