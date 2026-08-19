// ホスト側で監督制御と品質ゲートの不変条件を確認する。
//
// 実機ライブラリには依存しない。Arduino.h は tools/test/stub/ の最小実装で置き換える。
// ここで確認するのは、原稿と research/ が主張している不変条件そのもの:
//
//   1. 棄却は N_max = 2 で飽和する。再撮像は無限に続かない
//   2. 安全ラッチに入ったあとは、受理し得る良いフレームでも通常状態へ戻らない
//   3. 解除コマンドは単回限りである。同じものを再送しても通らない
//   4. 分類器のスコアが無い観測は受理されない (silent miss を作らない)
//   5. コミットに失敗したフレームは、保持するタプルの候補にならない
//   6. q はホスト実装と一致する
//
// ビルドと実行: tools/test/run_tests.ps1

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "../../src/core/config.h"
#include "../../src/core/types.h"
#include "../../src/modules/quality/quality_module.h"
#include "../../src/modules/supervisor/supervisor_module.h"

static int g_failures = 0;
static int g_checks = 0;

static void check(bool cond, const char* what) {
  ++g_checks;
  if (!cond) {
    ++g_failures;
    std::printf("  FAIL  %s\n", what);
  } else {
    std::printf("  ok    %s\n", what);
  }
}

static Observation goodObs(uint32_t id, float q, float score) {
  Observation o;
  o.frame_id = id;
  o.capture_ok = true;
  o.storage_ok = true;
  o.q = q;
  o.score = score;
  o.score_valid = true;
  o.frame_hash = 0x1234u + id;
  o.ts_ms = id * 1000u;
  return o;
}

// ------------------------------------------------------------
static void testAcceptPositive() {
  std::printf("[1] 良いフレームは受理される\n");
  supervisorInit();

  // delta = 0.30, m_min = 0.298584 なので、余裕を確保するには
  // score >= 0.30 + 0.298584 = 0.598584 が要る。
  const SupervisorOutput out = supervisorStep(goodObs(1, 1.0f, 0.95f));

  check(out.transition == SUP_TR_ACCEPT_POSITIVE, "ACCEPT_POSITIVE へ遷移する");
  check(out.damage_event, "damage_event が立つ");
  check(!out.fused_reject, "棄却されない");
  check(out.state == SUP_NORMAL_INSPECTION, "通常状態へ戻る");
}

// ------------------------------------------------------------
static void testMarginRejectNearBoundary() {
  std::printf("[2] 判断の余裕が足りないフレームは棄却される\n");
  supervisorInit();

  // score = 0.35 -> |0.35 - 0.30| = 0.05 < 0.298584
  const SupervisorOutput out = supervisorStep(goodObs(1, 1.0f, 0.35f));

  check(out.margin_reject, "margin_reject が立つ");
  check(!out.quality_reject, "画質側は棄却しない");
  check(out.reason == REJ_LOW_MARGIN, "理由は LOW_DECISION_MARGIN");
  check(out.transition == SUP_TR_REOBSERVE, "再撮像へ回る");
}

// ------------------------------------------------------------
static void testRetrySaturates() {
  std::printf("[3] 再撮像は N_max = 2 で飽和する\n");
  supervisorInit();

  const SupervisorOutput a = supervisorStep(goodObs(1, 0.5f, 0.95f));
  const SupervisorOutput b = supervisorStep(goodObs(2, 0.5f, 0.95f));
  const SupervisorOutput c = supervisorStep(goodObs(3, 0.5f, 0.95f));

  check(a.transition == SUP_TR_REOBSERVE && a.retry_count == 1, "1 回目は再撮像");
  check(b.transition == SUP_TR_REOBSERVE && b.retry_count == 2, "2 回目も再撮像");
  check(c.transition == SUP_TR_ESCALATE, "3 回目でエスカレーションする");
  check(c.retry_count <= SUP_N_MAX, "retry は N_max を超えない");
  check(c.human_review, "人へ回る");
  check(supervisorPendingNonce() != 0, "解除用ナンスが発行される");

  // 系列が閉じたので、次の良いフレームは通常どおり受理される。
  const SupervisorOutput d = supervisorStep(goodObs(4, 1.0f, 0.95f));
  check(d.transition == SUP_TR_ACCEPT_POSITIVE, "エスカレーション後は系列が閉じている");
}

// ------------------------------------------------------------
static void testScoreMissingIsNeverAccepted() {
  std::printf("[4] スコアの無い観測は受理されない\n");
  supervisorInit();

  Observation o = goodObs(1, 1.0f, 0.0f);
  o.score_valid = false;   // 分類器が答えていない

  const SupervisorOutput out = supervisorStep(o);

  check(out.fused_reject, "棄却される");
  check(out.reason == REJ_SCORE_MISSING, "理由は SCORE_MISSING");
  check(!out.damage_event, "damage_event は立たない");
  check(out.transition != SUP_TR_ACCEPT_NEGATIVE, "黙って陰性受理しない");
}

// ------------------------------------------------------------
static void testUncommittedFrameNeverSelected() {
  std::printf("[5] コミットに失敗したフレームは保持タプルに入らない\n");
  supervisorInit();

  // まず低画質だがコミット済みのフレームで再撮像に入る。
  supervisorStep(goodObs(10, 0.50f, 0.95f));

  // 次のフレームは画質は最高だが、保存に失敗している。
  Observation bad = goodObs(11, 1.00f, 0.95f);
  bad.storage_ok = false;
  const SupervisorOutput out = supervisorStep(bad);

  check(out.reason == REJ_STORAGE_FAILED, "保存失敗として扱われる");
  check(out.selected_frame_id != 11u,
        "ストアに無いフレーム 11 は選ばれない");
  check(out.selected_frame_id == 10u,
        "選ばれているのはコミット済みのフレーム 10");
}

// ------------------------------------------------------------
static void testLatchHolds() {
  std::printf("[6] 安全ラッチは良いフレームでも解けない\n");
  supervisorInit();

  Observation fail = goodObs(1, 1.0f, 0.95f);
  fail.capture_ok = false;

  const SupervisorOutput a = supervisorStep(fail);
  check(a.state == SUP_CAPTURE_RECOVERY, "1 回目は撮像回復状態");
  check(!a.latched, "まだラッチしていない");

  fail.frame_id = 2;
  const SupervisorOutput b = supervisorStep(fail);
  check(b.state == SUP_SAFE_TERMINATION, "2 回目で安全停止に入る");
  check(b.latched, "ラッチする");

  // ここからが不変条件の本体。受理し得る完璧なフレームを 30 枚入れる。
  bool escaped = false;
  for (uint32_t i = 0; i < 30; ++i) {
    const SupervisorOutput p = supervisorStep(goodObs(100 + i, 1.0f, 0.99f));
    if (p.state != SUP_SAFE_TERMINATION || p.damage_event) {
      escaped = true;
    }
  }
  check(!escaped, "30 枚の完璧なフレームでもラッチは保持される");
  check(supervisorIsLatched(), "ラッチ状態のまま");
}

// ------------------------------------------------------------
static void testReleaseIsSingleUse() {
  std::printf("[7] 解除コマンドは単回限り\n");
  supervisorInit();

  Observation fail = goodObs(1, 1.0f, 0.95f);
  fail.capture_ok = false;
  supervisorStep(fail);
  fail.frame_id = 2;
  supervisorStep(fail);
  check(supervisorIsLatched(), "ラッチしている");

  const uint32_t nonce = supervisorPendingNonce();
  check(nonce != 0, "ナンスが発行されている");

  check(!supervisorRelease(nonce, 0xDEADBEEFu), "CRC が違えば通らない");
  check(!supervisorRelease(nonce + 1u, supervisorReleaseCrc(nonce + 1u)),
        "発行していないナンスは通らない");
  check(supervisorIsLatched(), "拒否してもラッチは保持される");

  check(supervisorRelease(nonce, supervisorReleaseCrc(nonce)), "正しい組で解除できる");
  check(!supervisorIsLatched(), "解除された");

  check(!supervisorRelease(nonce, supervisorReleaseCrc(nonce)),
        "同じコマンドの再送は通らない");
}

// ------------------------------------------------------------
// ホスト参照実装との一致。
// 参照値は tools/test/q_reference.py が同じ画素から float64 で計算したもの。
static void testQualityAgainstReference(const char* refPath) {
  std::printf("[8] q がホスト参照実装と一致する\n");

  FILE* f = std::fopen(refPath, "rb");
  if (f == nullptr) {
    std::printf("  SKIP  参照ファイルが無い: %s\n", refPath);
    return;
  }

  int n = 0;
  if (std::fscanf(f, "%d", &n) != 1 || n <= 0) {
    std::fclose(f);
    std::printf("  FAIL  参照ファイルが読めない\n");
    ++g_failures;
    ++g_checks;
    return;
  }

  const int side = Q_PATCH_SIZE;
  uint8_t* px = static_cast<uint8_t*>(std::malloc(static_cast<size_t>(side) * side));

  double worst = 0.0;
  for (int c = 0; c < n; ++c) {
    // 各ケースは「seed 値」1 つで表現する。画素はホスト側と同じ規則で作る。
    unsigned long seed = 0;
    double refQ = 0.0, refV = 0.0, refC = 0.0, refK = 0.0;
    if (std::fscanf(f, "%lu %lf %lf %lf %lf", &seed, &refV, &refC, &refK, &refQ) != 5) {
      break;
    }

    uint32_t s = static_cast<uint32_t>(seed);
    for (int i = 0; i < side * side; ++i) {
      s = s * 1664525u + 1013904223u;          // ホスト側と同じ LCG
      px[i] = static_cast<uint8_t>((s >> 16) & 0xFF);
    }

    const QualityMetrics m = computeQualityDouble(px, side, side);
    const double d = std::fabs(static_cast<double>(m.q) - refQ);
    if (d > worst) worst = d;
  }

  std::free(px);
  std::fclose(f);

  std::printf("  最大差 |q_device - q_host| = %.3e\n", worst);
  check(worst < 1e-6, "q の差は 1e-6 未満");
}

// ------------------------------------------------------------
int main(int argc, char** argv) {
  std::printf("DroneInspector supervisor / quality gate tests\n");
  std::printf("delta=%.4f  m_min=%.6f  q_min=%.4f  N_max=%d\n\n",
              CONF_THRESHOLD, MARGIN_M_MIN, Q_MIN, SUP_N_MAX);

  testAcceptPositive();
  testMarginRejectNearBoundary();
  testRetrySaturates();
  testScoreMissingIsNeverAccepted();
  testUncommittedFrameNeverSelected();
  testLatchHolds();
  testReleaseIsSingleUse();
  testQualityAgainstReference(argc > 1 ? argv[1] : "q_reference.txt");

  std::printf("\n%d checks, %d failures\n", g_checks, g_failures);
  return g_failures == 0 ? 0 : 1;
}
