// ホスト側テスト用の最小 Arduino スタブ。
// 実機ライブラリを持ち込まずに、監督制御と品質ゲートの純粋なロジックだけを
// ホストでビルド・実行するために使う。実機の挙動を再現するものではない。
#pragma once

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

unsigned long millis();

#define HEX 16

class SerialStub {
 public:
  void begin(unsigned long) {}
  operator bool() const { return true; }
  int available() { return 0; }
  int read() { return -1; }
  void flush() {}

  size_t print(const char*) { return 0; }
  size_t print(int) { return 0; }
  size_t print(unsigned) { return 0; }
  size_t print(long) { return 0; }
  size_t print(unsigned long) { return 0; }
  size_t print(double) { return 0; }
  size_t print(unsigned long, int) { return 0; }

  size_t println(const char*) { return 0; }
  size_t println(int) { return 0; }
  size_t println(unsigned) { return 0; }
  size_t println(long) { return 0; }
  size_t println(unsigned long) { return 0; }
  size_t println(double) { return 0; }
  size_t println(unsigned long, int) { return 0; }
  size_t println() { return 0; }
};

extern SerialStub Serial;
