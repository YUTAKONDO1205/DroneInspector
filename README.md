# DroneInspector

開発者: 近藤悠太 (近畿大学 工学部)

狭小インフラ空間を対象にした、Sony Spresense ベースの点検支援システム。
機体側で画像取得・画質評価・分類・証跡保存・BLE 通知を行い、
**使えないフレームを黙って通さない** ことを設計の中心に置いている。

> **English summary.** Runtime-supervised robotic infrastructure inspection on a
> Sony Spresense (Cortex-M4F). The firmware pairs a frozen image-quality gate with
> an explicit five-state supervisor, a bounded retry, a latched safe stop, and an
> evidence store whose index is rebuilt by scanning rather than persisted. Every
> design choice here traces to a measurement in [`research/`](research/).

---

## なぜ画質ゲートが要るのか

遠隔点検はトンネル・配管・危険構造物にカメラを置く。そこには、使えないフレームを
弾く人がいない。分類器はぼけた画像・白飛びした画像・低コントラストな画像にも
スコアを返すので、**入力の棄却も委譲もないまま陰性と判定された損傷は silent miss
になる**。

品質ゲートも、モデル出力の棄却も、どちらも既知の手法である。このリポジトリが持って
いるのは、それらが監督制御の判断へどう伝播するかを固定した証拠の上で 1 層ずつ
入れ替えて測った結果と、その結果に合わせて書いたファームウェアである。

測ってみると、6 つの候補改善のうち **5 つが、それを動機づけている直感とは違う
振る舞いをした**。詳細は [`research/README.md`](research/README.md)。

---

## 構成

```text
DroneInspector/
├── DroneInspector.ino
├── src/
│   ├── app/          ループ本体、ラッチ解除コマンド
│   ├── core/         設定・型・小道具
│   ├── model/        モデルのバイト配列
│   └── modules/
│       ├── camera/       撮像 (YUV422 / JPEG)
│       ├── quality/      画質指標 q  (Eq.1)
│       ├── classifier/   TensorFlow Lite Micro
│       ├── supervisor/   5 状態の監督制御
│       ├── evidence/     1 レコード 1 不変ファイルのストア
│       ├── storage/      microSD・イベント CSV
│       ├── imu/          IMU
│       ├── ble/          BLE 通知
│       └── logger/       シリアルログ
├── docs/ARCHITECTURE.md  設計の根拠と限界
├── tools/
│   ├── replay_supervisor.py   SD の証跡から判定を再生する
│   └── test/                  ホスト側テスト
├── research/          測定と解析の一次資料
├── img/
├── model_create.py, uav_model.py
└── crack_classifier_mobilenetv2.tflite
```

## 動作

```
撮像 (227x227 グレースケール)
  → ハッシュ
  → 画質 q  (Eq.1)
  → 分類 score
  → 証跡コミット (1 レコード 1 不変ファイル)
  → 監督制御 (5 状態)
      ├─ 受理     → BLE 通知
      ├─ 再撮像   → N_max = 2 で飽和
      └─ 安全停止 → ラッチ。解除コマンドが来るまで点検しない
```

守っている不変条件:

- すべての frame ID が監査の対象になる
- 棄却は N_max = 2 で飽和する。回復試行は無限に続かない
- 再撮像をまたいで保持するのは (q, score, frame_id) のタプル 1 組
- **コミット済みの観測しかタプル候補にならない**
- 安全ラッチに入ったあとは、受理し得る良いフレームでも通常状態へ戻らない
- **スコアが無い観測は受理しない**

これらは `tools/test/` でホスト実行して確認している。

## 使用ハードウェア

- Sony Spresense メインボード (CXD5602, Cortex-M4F)
- Sony HDR Camera Board
- Spresense Multi-IMU Add-on Board `CXD5602PWBIMU1J`
- NUS firmware 書き込み済み BLE1507 (nRF52832)
- microSD カード

## 使用ソフトウェア

- Arduino for Spresense (core 3.4.5 で確認)
- TensorFlow Lite for Microcontrollers
- Camera / SDHCI / File ライブラリ
- `Serial2` 経由の BLE UART 通信

## Quick Start

初見の方向けに、まず動作確認まで進むための最短手順をまとめる。

1. Arduino IDE に `Arduino for Spresense` を導入する
2. このスケッチで使うライブラリ (`Camera`, `SDHCI`, `TensorFlow Lite for Microcontrollers`) を利用可能な状態にする
3. Spresense 本体にカメラボードと Multi-IMU Add-on Board を接続し、microSD カードと
   NUS firmware 書き込み済み BLE1507 を準備する
4. `DroneInspector.ino` を Arduino IDE で開く
5. Spresense のボード設定とシリアルポートを選び、スケッチを書き込む
6. シリアルモニタを開き、storage / camera / IMU / BLE / classifier / evidence / supervisor の
   初期化ログと、起動時の索引再構築 (`evidence index rebuilt: indexed=... ms=...`) を確認する

補足:

- 変換済みの `src/model/model_data.cpp` / `model_data.h` を同梱しているので、
  既定構成の動作確認だけなら Python スクリプトの実行は要らない
- モデルを差し替えたときだけ `model_create.py` で C++ 配列を再生成する

## ビルド

Arduino IDE で `DroneInspector.ino` を開く。または arduino-cli:

```bash
arduino-cli compile -b SPRESENSE:spresense:spresense .
```

TensorFlow Lite Micro ライブラリを入れていない環境ではリンクに失敗する。
分類器を外した構成での確認もできる (`src/modules/classifier/classifier_module.cpp`
をスタブに差し替える)。

> **注意:** Arduino のビルダがコンパイルするのはスケッチ直下と `src/` 以下だけである。
> 新しい `.cpp` は必ず `src/` の下に置くこと。

## ホスト側テスト

監督制御と画質ゲートは実機ライブラリに依存しない純粋なロジックなので、
ホストでビルドして走らせられる。

```powershell
pwsh tools/test/run_tests.ps1
```

MSVC または g++ と Python 3 が要る。q はホスト参照実装 (float64) と突き合わせる。

## 証跡の読み出し

SD カードの `EV/` を回収して:

```bash
python tools/replay_supervisor.py /path/to/SD/EV --csv replay.csv
python tools/replay_supervisor.py /path/to/SD/EV --check-q   # q を計算し直す
```

証跡レコードに入っているのは観測だけで、監督制御の判定は入っていない。
コミットは監督制御より前に走るので、順序上そこには書けないからである。
代わりに監督制御は観測列の純関数として設計してあり、判定は再生できる。

## 設定

主要なパラメータは `src/core/config.h` にある。

| | 既定値 | 出どころ |
|---|---|---|
| `QUALITY_GATE_ENABLED` | `true` | 切ると初期版の JPEG 保存経路に戻る |
| `Q_V_REF` / `Q_C_REF` | 10.142954… / 0.019227… | 校正 split (seed 42) の clean negative p5 |
| `Q_MIN` | 0.98 | 同 split で Youden J 最大 |
| `CONF_THRESHOLD` (δ) | 0.30 | — |
| `MARGIN_M_MIN` | 0.298584 | δ=0.30 での事後フィット |
| `SUP_N_MAX` | 2 | 再撮像の飽和回数 |

**閾値は移植しない。** `Q_MIN = 0.98` は撮像系に依存する。実機のカメラで表示ターゲット
を撮ると、この凍結値は公称フレームを 15 枚中 0 枚しか通さなかった。
別のカメラ・別の被写体に移すときは、値ではなく手順を移して選び直すこと
(`research/bench_firmware/QRecapture3`)。

## 主張していないこと

このリポジトリが支えていない主張を、支えているように読ませないための一覧。

- **飛行・現場試験** — 実機の検証は台上条件のみ。表示した対象 1 つ、屋内の無線ペア 1 組
- **消費電力** — 測定していない。オンターゲット推論の 94.3 s に対する電力は不明
- **現場精度** — 現場サイトでの評価はしていない
- **送信元認証** — ラッチ解除の完全性検査は鍵なし CRC-32 で、ナンスは平文で出る。
  破損・誤アドレス・再送は弾けるが、経路を読める者は受理されるコマンドを組み立てられる
- **学習の再現** — チェックポイントと学習マニフェストは同梱していない
- **原子性の証明** — 316 回の中断掃引は「観測された範囲で損失窓がない」であって証明ではない
- **分類器の実機入力経路** — 未実装。有効にしない限りすべての観測が人へ回る

## モデル変換フロー

`uav_model.py` に Colab ベースの MobileNetV2 学習フローが入っている。
学習からファームウェア組み込みまでの流れ:

1. `uav_model.py` で学習し、`.tflite` を出力する
2. リポジトリ直下に `crack_classifier_mobilenetv2.tflite` として配置する
3. C++ 配列を再生成する

```bash
python model_create.py
```

出力先は `src/model/` である。Arduino のビルダは `src/` 以下しかコンパイルしないので、
ここ以外に置くと生成しても一度もビルドに入らない。

`mdoel_create.py` は typo ではなく、古い参照や手元スクリプトとの互換のために残している
エイリアスで、内部では `model_create.py` を呼び出す。

## 今後の課題

- 227×227 グレースケール (ゲート) と 160×160 RGB (分類器) をつなぐ入力経路
- 配備モデルに合わせた tensor arena とメモリ使用量の調整
- 消費電力の実測
- 機体の製作と実飛行

## ライセンス

MIT License — [`LICENSE`](LICENSE) を参照。

外部データセットはこのリポジトリに含まれておらず、それぞれの提供元の条件に従う。
取得元と固定リビジョンは [`research/external_validation/SOURCES.md`](research/external_validation/SOURCES.md)。
