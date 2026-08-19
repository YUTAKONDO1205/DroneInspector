# MATLAB / Simulink 再現パッケージ

このディレクトリは MATLAB R2024a / Simulink で実行可能な検証実装です。`run_all` はモデルをソースから再生成し、2つの判定境界、5故障種、各120試行（合計1,200試行）を実際に `models/inspection_mil.slx` へ入力します。公開CSV/JSONの集計値は `SimulationOutput.yout` のルートoutportだけから算出します。`+isr/policyStep.m` と `+isr/queueStep.m` は全step照合用の独立oracleであり、その戻り値を公開集計には使用しません。

## 実行

```powershell
& 'C:\Program Files\MATLAB\R2024a\bin\matlab.exe' -batch "cd('C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package\matlab'); run_all"
```

個別実行も可能です。

```matlab
buildInspectionMIL;   % .slxをソースから再生成してcompile
runParity;            % delta=.30/.50と保存済み解析値の照合
runFaultCampaign;     % actual Simulink 1,200-trial campaign
exportDiagrams;       % 600 dpi PNG + vector PDF
runtests("tests");
```

必要製品は MATLAB R2024a、Simulink、Stateflow です。`inspection_mil.slx` は deterministic MATLAB Function block を使用します。Simulink Test、SIL、実機実行、コード生成は主張しません。

### 2026-08-08 (v5) 追加分

`inspection_mil.slx` はそのままで、以下を**非破壊で追加**しました。既存の 1,200 試行キャンペーンの結果は変わりません。

```matlab
buildStateflowSupervisor;   % inspection_mil をコピーし監督ブロックだけ Stateflow chart に差し替え
runStateflowEquivalence;    % 記録済み stimulus を再生し、記録済み trace と全32信号×全stepで照合
runStoreForwardSweep;       % 通信不通率 0/0.25/0.50/0.75/1.00 × Qmax 16/8 + no-queue baseline
runDeploymentReplay;        % TFLite 配備形式のスコアを再生し監督判断の変化を測定
runPerceptionSpeedMIL;      % 認識確信度ベース速度制御 vs 定速走査（40条件）
exportStateflowDiagram;     % faithful / print の2系統（exportDiagrams と同じ規約）
```

| モデル | 監督制御の実装 | ルート出力 |
|---|---|---|
| `models/inspection_mil.slx` | deterministic MATLAB Function block | 32 |
| `models/inspection_sf.slx` | **Stateflow chart**（5状態・20遷移・1ジャンクション、MATLAB action language、DISCRETE） | 33（`state_id` を追加） |
| `models/perception_speed.slx` | 速度→撮像条件→監視→速度 の閉ループ（Unit Delay で閉じる） | 15 |

`inspection_sf.slx` は `inspection_mil.slx` を `save_system` でリネーム複製し、ブロック「05 Deterministic Supervisor」だけを差し替えて生成します。したがって q 回路・余裕モニタ・融合OR・記録ルータ・Gilbert–Elliott リンク・有界FIFO は**バイト単位で同一の構成**であり、出力差が出れば監督制御の実装差に帰着します。

**等価性の主張範囲**: `results/mil_stimulus_index.csv` の 67,422 行という**1本の固定 stimulus 上で**、`results/mil_yout_trace.csv` と全32信号・全step一致（最大絶対差 2.22×10⁻¹⁵）です。未見入力に対する等価性の証明ではありません。コード生成・SIL・実機実行も行っていません。

**新規に主張しないこと**（v5で追加した分）:

- store-and-forward の保持率は**モデル上の**リンク・キュー・記録に対する値です。無線も filesystem write も実行していません。ACK は queue 状態に依存しない Bernoulli(0.85) としてモデル内で link とAND を取っています。
- 配備形式の比較は **host CPU (x86 + XNNPACK)** 上の実行です。Spresense 上の latency・電力・camera→tensor 変換は測定していません。ファームウェアの撮像経路は JPEG を返し classifier は RAW RGB を要求するため、現状の実機では推論が成立しません。
- 速度制御は「速度が実測劣化条件を選ぶ」モデルであり、機体力学・質量・推力・電力・実距離・実時間は一切含みません。時間は基準速度で1地点間隔を通過する時間を単位とする無次元量です。

新規成果物: `results/stateflow_equivalence.json`、`stateflow_state_occupancy*.csv`、`store_forward_sweep.{csv,json}`、`deployment_replay.{json}`、`deployment_replay_transitions.csv`、`deployment_replay_by_configuration.csv`、`perception_speed_tradeoff.{csv,json}`、`diagrams/stateflow_supervisor.{png,pdf}`（および `diagrams/print/`）。TFLite 側のログは `_analysis_and_design/results/deployment_inference.{csv,json}`（生成は `tools/deployment_inference.py`）。

## モデル入出力

`buildInspectionMIL.m` は18列のルート入力を持つモデルを生成します。

```text
[frameId, V, C, fclip, score, delta, marginMin,
 obsValid, storageOk, metadataOk, uGE, ackPulse,
 ackTimeoutPulse, queueMax, pGB, pBG, reset, familyEpisodeId]
```

- `V`, `C`, `fclip` は `components_1000.csv` を `joint_table.csv` と `uid+condition` で1対1結合した実測タプルです。
- `ackTimeoutPulse` はACKとは独立です。同一stepで両方が真ならFIFO内でACKが勝ちます。
- `queueMax` は通常16、overflow故障では8です。
- `pGB` / `pBG` はGilbert–Elliottリンクの実行時入力です。
- `reset` は各trialの直前に1stepだけ真となり、supervisor、FIFO、linkのpersistent stateを全て初期化します。
- `frameId` は重複検出用、`familyEpisodeId` はtrial内で単調増加するinspection episode識別子です。

モデルは32ルートoutportを公開します。主要出力は `q_image`、`consume`、`audit_record`、`image_retained`、`complete_retained`、`transition_id`、`queue_len`、`queue_overflow`、`queue_sent_count`、`ack_wins`、`link_available`、`active_family_id`、`family_violation`、`duplicate_tuple_violation` です。全32信号を全モデルstepでstandalone oracleと照合します。

品質式と監視式は次のとおりです。

```text
q_image = [min(1,V/V_ref) min(1,C/C_ref)
           max(0,1-fclip/T_clip)]^(1/3)
class_positive = (score >= delta)
decision_margin = abs(score-delta)
margin_reject = (decision_margin < margin_min)
fused_reject = (q_image < 0.98) OR margin_reject
```

`V_ref=10.142954279589901`、`C_ref=0.019227809594786666`、`T_clip=0.1`です。legacy `max(score,1-score)` はdelta=.50固定境界の比較出力であり、任意deltaへ一般化していません。

## episode・retry・duplicateの意味

新しいinspection eventでdataset patch UIDを1つ選び、新しいtrial-local episode IDを付与します。`REOBSERVE`、`CAPTURE_RETRY`、`STORAGE_RETRY`中は同じdataset patch UIDの9 conditionから実在する `(V,C,fclip,score)` タプルを再サンプルします。`ACCEPT_POSITIVE`、`ACCEPT_NEGATIVE`、`ESCALATE`後にだけ次のepisodeへ進みます。これはデータセット内のpatch familyを使う模擬再観測であり、物理カメラによる再撮影ではありません。

25stepごとのduplicateは直前の `frameId, dataset patch UID, condition, V, C, fclip, score` をそのまま再送します。モデルは消費済みframeを無視し、`duplicate_tuple_violation` でタプル不一致も監査します。`family_violation` と併せて最終値が0であることをassertします。retry状態を無関係なpatchへ持ち越しません。

## 故障キャンペーン

設定は `delta=.30, margin_min=.298584` と `delta=.50, margin_min=.498244` です。5故障種はcapture、storage、metadata、link outage、queue overflowです。両deltaは同じseed列を使います。

全trialをreset境界付きで1本の固定step入力へ連結します。本実行前に短いSimulationInput logging smokeを実行するため、summary上のmodel simulation countは2です。trial CSVの `simulink_reset_row`、`simulink_start_row`、`simulink_row_count` がfull yout trace内の区間を示します。reset行はtrial/transition集計から除外し、safe termination後のpaddingは生成しません。

`audit_image_retained` と `audit_complete_retained` は、それぞれモデル内のstorage-success、storage+metadata-successの結果フラグです。画像payloadやrecord payloadを保存せず、filesystem writeも実行しないため、実ファイル保持数として解釈できません。

## 出力と来歴証拠

- `results/fault_trials.csv`: 1,200 trialのyout由来集計とモデル行offset
- `results/fault_summary.csv`, `fault_configuration_summary.csv`: 故障別・設定別集計
- `results/transition_counts.csv`: yout `transition_id`だけから算出した遷移数
- `results/fault_summary.json`: execution engine、model SHA-256、全step parity、episode監査
- `results/mil_stimulus_index.csv`: 全reset/live行のmetadataと18入力
- `results/mil_yout_trace.csv`: 全reset/live行の32 outport trace
- `results/parity.csv`, `parity_summary.json`: delta感度と品質式の照合
- `results/test_results.csv`: `matlab.unittest` 結果
- `results/summary.json`: 実行環境、主要値、全成果物SHA-256 manifest

`mil_stimulus_index.csv` と `mil_yout_trace.csv` のSHA-256は `fault_summary.json` に記録します。

### モデルSHA-256の扱い（2026-08-08 追記）

`fault_summary.json` の `model_sha256` は、**その実行で使ったモデルファイルの識別子であって、
再現可能な内容指紋ではありません。** `buildInspectionMIL` は同一ソースから生成しても
`.slx` のバイト列が一致しません（同一セッション内で2回生成して直接確認: 異なるSHA-256）。
`.slx` はzipで、内部エントリのタイムスタンプは1980-01-01に正規化されているので、原因は
タイムスタンプ以外の非決定的なバイトです。

一方で**中身は決定的**です。同じ入力で再実行したとき、公開集計値、全32 outportのtrace、
`diagrams/` のPNGはいずれもバイト一致で再現しました。したがって
「モデルhashが実行ごとに変わる」ことは結果の再現性の問題ではありません。
hashを再現性の根拠として引用しないでください。

## 図のエクスポート（faithful / print の2系統）

`exportDiagrams(modelPath, outputDir, fontSize)` は2通りの出力を持ちます。

- `fontSize = 0`（既定）— **faithful**。モデル本来のブロック名と10 ptラベルのまま。
  出力先は `diagrams/`。これがパッケージの記録用です。
- `fontSize > 0` — **print variant**。出力先は `diagrams/print/`（`run_all` は24を使用）。
  回路は横長（3.5:1 と 2:1）なので、IEEE 1段幅 215 pt に置くと既定ラベルは
  cap高で約2 ptになり印刷では読めません。print variantはラベルを拡大し、拡大により
  衝突するブロック名を式(1)(2)と同じ記号へ短縮し、アイコンが演算を示すブロック
  （飽和・積・`|u|`・定数・比較器）の名前を隠します。

どちらも**配線・パラメータ・ブロック位置・トポロジは同一**で、変わるのは表示ラベルと
字の大きさだけです。変更はすべてメモリ上で行い `close_system(mdl,0)` で破棄するため、
`models/inspection_mil.slx` はこの関数では書き換わりません（実行前後のSHA-256一致で確認済み）。
論文の Fig. 2 は print variant を使い、その旨をキャプションに明記しています。

## 主張しないこと

- decision-margin閾値はclean 1,000行へのpost-hoc budget matchであり、held-out性能推定ではありません。
- 故障、通信、storage/metadata成功は合成入力です。
- dataset patch conditionの再サンプルは物理再撮影ではありません。
- 画像・metadata payloadの永続化、実時間、SIL、コード生成、消費電力、実機性能を測定していません。
