// 型だけを分離したヘッダ.
//
// なぜ .ino 本体に置かないか: Arduino のビルダは .ino の先頭に関数プロトタイプを
// 自動挿入する. その挿入位置は struct 定義より前になるため, 戻り値型に struct を
// 使うと "does not name a type" で落ちる. include なら前処理で先に入る.
#pragma once

struct Metrics {
  double lap_var;
  double rms_contrast;
  double clip_frac;
  double q;
};

struct MetricsF {
  float lap_var;
  float rms_contrast;
  float clip_frac;
  float q;
};
