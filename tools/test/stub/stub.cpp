#include <Arduino.h>

SerialStub Serial;

// 単調増加する時刻。ナンス生成が毎回違う値になることだけを保証する。
static unsigned long g_ms = 0;
unsigned long millis() {
  g_ms += 7;
  return g_ms;
}
