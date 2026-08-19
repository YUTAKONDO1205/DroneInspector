#pragma once

#include "../../core/types.h"

// ============================================================
// 証跡ストア (evidence store)
// ============================================================
// なぜ「画像を保存して CSV に追記する」をやめたか。
//
// 実測 (research/hardware/docs/01_E13_E15_RESULTS.md §3):
//   走行中の commit ループで実際に USB ケーブルを引き抜くこと 18 回。
//   record + index の 2 ファイル手続きは **18 回すべて** で
//   レコードと索引が食い違った状態を残した。
//
// 実測 (research/hardware/docs/02_E16_E17_RESULTS.md §2):
//   中断位置を掃引して 316 回。2 つ目の物に触る手続きはすべて損失窓を持ち、
//   観測された損失窓を持たなかったのは **1 レコード 1 不変ファイル** だけ。
//   ただし 316 回は証明ではない。「観測された範囲で」以上は主張しない。
//
// 実測 (research/hardware/docs/03_E18_RESULTS.md):
//   索引を保存せずディレクトリ走査で作り直す手続きを 40 回。
//   4,000/4,000 のコミット済みレコードを復元、幽霊項目 0、重複 0、
//   名前と中身が食い違うレコード 0。中断されたレコードは 37 回不在・3 回完全で、
//   途中まで書かれた状態は一度も出なかった。走査の代償はこの規模で 2.69 s。
//
// したがってここでの約束:
//   - 1 レコード = 1 ファイル。書き込みは 1 回、close() がコミット点。
//   - ファイルは自己完結する。メタデータも画素もその 1 ファイルに入る。
//   - 索引 (index.csv) は **派生物** である。壊れたら捨てて作り直す。
//   - 復元は「ヘッダ検証 -> CRC 検証 -> 名前と中身の一致」の順で判定する。
//     CRC が通ることは「そのファイルが壊れていない」であって
//     「その ID のレコードである」ではない。局所完全性と参照完全性は別物。
//
// ファイル形式:
//   offset 0  : magic  uint32  'EVR1' (0x31525645)
//   offset 4  : frame_id uint32
//   offset 8  : payload_len uint32
//   offset 12 : payload_crc32 uint32
//   offset 16 : メタデータ行 (ASCII, LF 終端) + グレースケール画素
//   payload_crc32 は offset 16 以降すべてに対する CRC-32。

void evidenceInit();
bool isEvidenceReady();

// 1 レコードをコミットする。触る物は 1 つだけ。
// gray が nullptr なら画素なしのメタデータのみのレコードになる。
bool evidenceCommit(const EventRecord& rec, const uint8_t* gray, size_t gray_len);

// ディレクトリを走査して索引を作り直す。
// 起動時に 1 回呼べば、前回の異常終了で索引がどうなっていても整合が取れる。
EvidenceScanResult evidenceRebuildIndex();

// 最後の走査結果。
EvidenceScanResult evidenceLastScan();
