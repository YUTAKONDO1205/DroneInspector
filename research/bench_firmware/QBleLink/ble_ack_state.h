// 型だけを分離したヘッダ.
//
// なぜ .ino 本体に置かないか: Arduino のビルダは .ino の先頭に関数プロトタイプを
// 自動挿入する. その挿入位置は struct 定義より前になるため, 引数型に struct を
// 使うと "expected primary-expression before 'int'" で落ちる. include なら
// 前処理で先に入る. (QRecapture3/q_metrics.h と同じ回避)
#pragma once

#include <stdint.h>

struct AckState {
  bool inflight;
  uint32_t inflight_id;
  uint32_t inflight_t;
  long acked;
  long resends;
  long send_fail;
};
