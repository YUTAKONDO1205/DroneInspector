#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
Derive the E20 campaign firmware from the E8 firmware.

WHY DERIVE INSTEAD OF WRITE
---------------------------
The whole point of E20 is that the board runs *the arithmetic E8 validated*.  If
QAiEval were written by hand, "same kernels" would be an assertion.  Here the
kernel/plan half of QOnDevice.ino is copied **byte for byte** up to the driver
boundary, and only the experiment driver below it is replaced.  The script
prints the SHA-256 of the copied prefix so the claim is checkable.

The driver is replaced rather than extended because E8's driver scores four
synthetic patterns generated on-device; E20 needs to score tensors supplied by
the host, with a campaign nonce and a monotone sequence number so a stale or
replayed log cannot pass as a fresh one.

USAGE
    python _hardware/tools/make_aieval_firmware.py
"""

from __future__ import annotations

import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
SRC = PKG / "_hardware" / "firmware" / "QOnDevice" / "QOnDevice.ino"
DST_DIR = PKG / "_hardware" / "firmware" / "QAiEval"
DST = DST_DIR / "QAiEval.ino"

# Everything from this marker down is E8's driver and is replaced.
BOUNDARY = "static void runExperiment() {"

DRIVER = r'''
// ---------------------------------------------------------------- E20 driver
//
// E8 の driver は端末生成の 4 パターンを走らせるだけだった. E20 はホストが
// 送る **実画像テンソル** を走らせる. 上の推論コアは E8 から 1 バイトも
// 変えていない (make_aieval_firmware.py が prefix の SHA-256 を記録する).
//
// プロトコル (行指向コマンド + 生バイナリ):
//   HELLO <nonce>      -> NONCE <nonce>     campaign nonce を記録
//   INIT               -> ... INIT_OK       benchMac + loadPlan
//   PIN <p>            -> REC ...           E8 の合成パターン (build 同一性の検査)
//   IMG <uid> <nbytes> -> RDY / OK <n> ... / HASH <hex>
//   RUN                -> REC ...           直前に受けたテンソルを推論
//
// 記録は 1 行 1 レコード. nonce と seq が入っているので、
//  - 途中でリセットが入れば seq が 1 に戻って露見する
//  - 古いログを混ぜれば nonce が食い違って露見する
// 入力ハッシュは **推論の直前** に取る (E8 で踏んだ罠: 入力テンソルの
// アリーナ領域は op 0 の後に再利用されるので, 推論後に読むと別物になる).

static uint32_t g_nonce = 0;
static uint32_t g_seq = 0;
static char g_uid[64] = {0};
static bool g_ready = false;

static uint32_t hashInput() {
  const TensorRec ti = g_ten[g_hdr.in_tensor];
  const int8_t* x = (const int8_t*)tbuf(g_hdr.in_tensor);
  uint32_t h = 2166136261u;
  for (int i = 0; i < ti.nbytes; ++i) { h ^= (uint8_t)x[i]; h *= 16777619u; }
  return h;
}

static void emitRecord(const char* uid) {
  // 入力ハッシュは推論の *前*.
  const uint32_t h = hashInput();
  const uint32_t t0 = millis();
  const bool ok = runInference();
  const uint32_t ms = millis() - t0;
  if (!ok) { Serial.println("ERR inference"); Serial.flush(); return; }

  const int8_t* y = (const int8_t*)tbuf(g_hdr.out_tensor);
  Serial.print("REC seq="); Serial.print(++g_seq);
  Serial.print(" nonce="); Serial.print(g_nonce);
  Serial.print(" uid="); Serial.print(uid);
  Serial.print(" in_fnv1a="); Serial.print(h, HEX);
  Serial.print(" out="); Serial.print((int)y[0]);
  Serial.print(" ms="); Serial.println(ms);
  Serial.flush();
}

// ホストからテンソルを受ける. チャンクごとに OK を返して流量を絞る:
// 待たずに送ると USB-CDC のほうが速く, 静かに壊れたテンソルができる.
static void recvTensor(long nbytes) {
  const TensorRec ti = g_ten[g_hdr.in_tensor];
  if (nbytes != (long)ti.nbytes) {
    Serial.print("ERR size expected="); Serial.println((long)ti.nbytes);
    Serial.flush(); return;
  }
  uint8_t* x = (uint8_t*)tbuf(g_hdr.in_tensor);
  Serial.println("RDY"); Serial.flush();

  long got = 0;
  while (got < nbytes) {
    const int want = (int)((nbytes - got) < 4096 ? (nbytes - got) : 4096);
    const int n = (int)Serial.readBytes((char*)(x + got), want);
    if (n <= 0) { Serial.println("ERR timeout"); Serial.flush(); return; }
    got += n;
    Serial.print("OK "); Serial.println(got); Serial.flush();
  }
  Serial.print("HASH "); Serial.println(hashInput(), HEX); Serial.flush();
  g_ready = true;
}

static bool readLine(char* buf, int cap) {
  int n = 0;
  const uint32_t deadline = millis() + 60000u;
  while (millis() < deadline) {
    if (Serial.available() <= 0) continue;
    const int c = Serial.read();
    if (c < 0) continue;
    if (c == '\n') { buf[n] = 0; return true; }
    if (c == '\r') continue;
    if (n < cap - 1) buf[n++] = (char)c;
  }
  return false;
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(30000);
  while (!Serial && millis() < 3000) { ; }
  Serial.println("#AIEVAL v1");
  Serial.flush();
}

void loop() {
  static char line[128];
  if (Serial.available() <= 0) { delay(5); return; }
  if (!readLine(line, sizeof(line))) return;

  if (strncmp(line, "HELLO ", 6) == 0) {
    g_nonce = (uint32_t)strtoul(line + 6, NULL, 10);
    g_seq = 0;
    Serial.print("NONCE "); Serial.println(g_nonce); Serial.flush();

  } else if (strcmp(line, "INIT") == 0) {
    Serial.println("#INIT_BEGIN"); Serial.flush();
    // INIT は冪等でなければならない. ホストは DTR/RTS を落として開くので
    // 接続しても基板はリセットされず, スケッチは前の接続の割り当てを
    // 保持したまま走り続けている. そこで無条件に loadPlan() を呼ぶと
    // 768 KB のアリーナを二重確保しようとして "ERR arena alloc" で落ちる
    // (実際に落ちた). 確保済みなら再確保せず, 同じ kv を返す.
    if (g_arena) {
      kv("already_init", 1);
      kv("arena_bytes", g_hdr.arena_bytes);
      kv("weight_file_bytes", (long)g_wf.size());
      kv("in_bytes", (long)g_ten[g_hdr.in_tensor].nbytes);
      Serial.println("INIT_OK"); Serial.flush(); return;
    }
    Flash.begin();
    benchMac();
    if (!loadPlan()) { Serial.println("ERR plan"); Serial.flush(); return; }
    kv("in_bytes", (long)g_ten[g_hdr.in_tensor].nbytes);
    Serial.println("INIT_OK"); Serial.flush();

  } else if (strncmp(line, "PIN ", 4) == 0) {
    const int p = atoi(line + 4);
    fillInput(p);
    char nm[16]; snprintf(nm, sizeof(nm), "PIN%d", p);
    emitRecord(nm);

  } else if (strncmp(line, "IMG ", 4) == 0) {
    char* sp = strchr(line + 4, ' ');
    if (!sp) { Serial.println("ERR img args"); Serial.flush(); return; }
    *sp = 0;
    snprintf(g_uid, sizeof(g_uid), "%s", line + 4);
    g_ready = false;
    recvTensor(strtol(sp + 1, NULL, 10));

  } else if (strcmp(line, "RUN") == 0) {
    if (!g_ready) { Serial.println("ERR no tensor"); Serial.flush(); return; }
    emitRecord(g_uid);
    g_ready = false;

  } else if (strlen(line) > 0) {
    Serial.print("ERR unknown "); Serial.println(line); Serial.flush();
  }
}
'''


def main() -> int:
    src = SRC.read_text(encoding="utf-8")
    idx = src.find(BOUNDARY)
    if idx < 0:
        print(f"[FATAL] boundary marker not found in {SRC}")
        return 2
    prefix = src[:idx]
    h = hashlib.sha256(prefix.encode("utf-8")).hexdigest()

    DST_DIR.mkdir(parents=True, exist_ok=True)
    header = (
        "// QAiEval -- E20: the deployed classifier scored on the board, on real\n"
        "// inspection imagery.  DERIVED FILE -- do not edit by hand.\n"
        "//\n"
        "// Everything above the E20 driver is copied byte for byte from\n"
        "// firmware/QOnDevice/QOnDevice.ino (E8), so the arithmetic here is the\n"
        f"// arithmetic E8 validated 12/12 bit-exact.  prefix sha256={h}\n"
        "// Regenerate with tools/make_aieval_firmware.py.\n\n"
    )
    DST.write_text(header + prefix + DRIVER, encoding="utf-8")

    print(f"[ok] copied {len(prefix):,} chars of E8 kernel/plan code")
    print(f"[ok] prefix sha256 = {h}")
    print(f"[ok] wrote {DST} ({DST.stat().st_size:,} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
