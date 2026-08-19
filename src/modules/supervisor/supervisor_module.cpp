#include "supervisor_module.h"

#include <Arduino.h>
#include <math.h>
#include <stdint.h>

#include "../../core/config.h"

namespace {

  SupervisorState g_state = SUP_NORMAL_INSPECTION;
  uint8_t g_retry = 0;
  uint8_t g_captureFails = 0;
  uint8_t g_storageFails = 0;
  bool g_latched = false;

  // 再撮像をまたいで保持する組。独立した最大値ではなく タプル を保つ。
  bool g_bestValid = false;
  float g_bestQ = -1.0f;
  float g_bestScore = 0.0f;
  uint32_t g_bestFrameId = 0;

  uint32_t g_nonce = 0;
  uint32_t g_nonceCounter = 0;

  uint32_t crc32Bytes(const uint8_t* d, size_t n) {
    uint32_t crc = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; ++i) {
      crc ^= d[i];
      for (int k = 0; k < 8; ++k) {
        crc = (crc >> 1) ^ (0xEDB88320u & (-static_cast<int32_t>(crc & 1)));
      }
    }
    return ~crc;
  }

  void closeFamily() {
    g_retry = 0;
    g_bestValid = false;
    g_bestQ = -1.0f;
    g_bestScore = 0.0f;
    g_bestFrameId = 0;
  }

  // コミット済みの観測だけを候補にする。
  // 保存に失敗したフレームを選ぶと、ストアに存在しない証拠を指す組が残る。
  void updateBest(const Observation& obs) {
    if (!g_bestValid || obs.q > g_bestQ) {
      g_bestValid = true;
      g_bestQ = obs.q;
      g_bestScore = obs.score;
      g_bestFrameId = obs.frame_id;
    }
  }

  void fillSelection(SupervisorOutput& out) {
    out.selected_valid = g_bestValid;
    out.selected_q = g_bestQ;
    out.selected_score = g_bestScore;
    out.selected_frame_id = g_bestFrameId;
  }

  void issueNonce() {
    // 単回限りのナンス。0 は「未発行」の意味に予約する。
    ++g_nonceCounter;
    g_nonce = 0x9E3779B9u * g_nonceCounter + static_cast<uint32_t>(millis());
    if (g_nonce == 0) g_nonce = 1;
  }

}  // namespace

void supervisorInit() {
  g_state = SUP_NORMAL_INSPECTION;
  g_retry = 0;
  g_captureFails = 0;
  g_storageFails = 0;
  g_latched = false;
  g_nonce = 0;
  g_nonceCounter = 0;
  closeFamily();
}

SupervisorOutput supervisorStep(const Observation& obs) {
  SupervisorOutput out;
  out.state = g_state;
  out.retry_count = g_retry;

  // ------------------------------------------------------------
  // 0. ラッチ。到達後は入力を評価しない。
  //    受理し得る良いフレームが来ても通常状態へは戻らない。
  // ------------------------------------------------------------
  if (g_latched) {
    out.state = SUP_SAFE_TERMINATION;
    out.transition = SUP_TR_LATCHED;
    out.human_review = true;
    out.latched = true;
    fillSelection(out);
    return out;
  }

  // ------------------------------------------------------------
  // 1. 撮像が成立していない。
  // ------------------------------------------------------------
  if (!obs.capture_ok) {
    ++g_captureFails;
    out.human_review = true;
    out.reason = REJ_CAPTURE_FAILED;

    if (g_captureFails >= SUP_CAPTURE_FAIL_MAX) {
      g_state = SUP_SAFE_TERMINATION;
      g_latched = true;
      issueNonce();
      out.transition = SUP_TR_CAPTURE_FAIL;
      out.latched = true;
      closeFamily();
    } else {
      g_state = SUP_CAPTURE_RECOVERY;
      out.transition = SUP_TR_CAPTURE_FAIL;
    }

    out.state = g_state;
    fillSelection(out);
    return out;
  }
  g_captureFails = 0;

  // ------------------------------------------------------------
  // 2. 証跡のコミットが成立していない。
  //    ここで return するので、保存に失敗したフレームは
  //    再撮像が持ち越すタプルの候補に一度も入らない。
  // ------------------------------------------------------------
  if (!obs.storage_ok) {
    ++g_storageFails;
    out.human_review = true;
    out.reason = REJ_STORAGE_FAILED;

    if (g_storageFails >= SUP_STORAGE_FAIL_MAX) {
      g_state = SUP_SAFE_TERMINATION;
      g_latched = true;
      issueNonce();
      out.transition = SUP_TR_STORAGE_FAIL;
      out.latched = true;
      closeFamily();
    } else {
      g_state = SUP_STORAGE_RECOVERY;
      out.transition = SUP_TR_STORAGE_FAIL;
    }

    out.state = g_state;
    fillSelection(out);
    return out;
  }
  g_storageFails = 0;

  // ------------------------------------------------------------
  // 3. コミット済みなのでタプル候補になる。
  // ------------------------------------------------------------
  updateBest(obs);

  // ------------------------------------------------------------
  // 4. 二つの棄却器。Eq.(2)
  //      r = 1[ q < q_min  OR  |s - delta| < m_min ]
  //    delta = 0.5 のときだけ、この余裕は max(s, 1-s) の閾値処理と一致する。
  //    delta = 0.30 では校正済み事後確率ではなく判断余裕のヒューリスティック。
  // ------------------------------------------------------------
  const float delta = CONF_THRESHOLD;
  const float margin = fabsf(obs.score - delta);

  out.quality_reject = (obs.q < Q_MIN);
  out.margin_reject = obs.score_valid && (margin < MARGIN_M_MIN);
  out.class_positive = obs.score_valid && (obs.score >= delta);

  // スコアが無いまま「陰性」として受理すると、それは silent miss を
  // 作る経路になる。分類器が答えていない観測は受理しない。
  out.fused_reject = out.quality_reject || out.margin_reject || !obs.score_valid;

  if (out.fused_reject) {
    if (!obs.score_valid) {
      out.reason = REJ_SCORE_MISSING;
      out.human_review = true;
    } else if (out.quality_reject && out.margin_reject) {
      out.reason = REJ_QUALITY_AND_MARGIN;
    } else if (out.quality_reject) {
      out.reason = REJ_LOW_QUALITY;
    } else {
      out.reason = REJ_LOW_MARGIN;
    }

    if (g_retry < SUP_N_MAX) {
      // 再撮像。飽和加算なので N_max を超えない。
      ++g_retry;
      g_state = SUP_REOBSERVATION;
      out.transition = SUP_TR_REOBSERVE;
      out.state = g_state;
      out.retry_count = g_retry;
      fillSelection(out);
      return out;
    }

    // 飽和した。人へ回して観測系列を閉じる。
    // 理由がすでに立っているときは上書きしない。
    // 「再試行が尽きた」より「スコアが無かった」の方が具体的で、
    // ログを読む側が最初に知りたいのはそちらである。
    if (out.reason != REJ_SCORE_MISSING) {
      out.reason = REJ_RETRY_EXHAUSTED;
    }
    out.human_review = true;
    out.transition = SUP_TR_ESCALATE;
    issueNonce();
    fillSelection(out);
    g_state = SUP_NORMAL_INSPECTION;
    out.state = g_state;
    closeFamily();
    out.retry_count = 0;
    return out;
  }

  // ------------------------------------------------------------
  // 5. 受理。
  // ------------------------------------------------------------
  if (out.class_positive) {
    out.damage_event = true;
    out.transition = SUP_TR_ACCEPT_POSITIVE;
  } else {
    out.transition = SUP_TR_ACCEPT_NEGATIVE;
  }

  fillSelection(out);
  g_state = SUP_NORMAL_INSPECTION;
  out.state = g_state;
  closeFamily();
  out.retry_count = 0;
  return out;
}

SupervisorState supervisorState() {
  return g_state;
}

bool supervisorIsLatched() {
  return g_latched;
}

uint32_t supervisorPendingNonce() {
  return g_nonce;
}

uint32_t supervisorReleaseCrc(uint32_t nonce) {
  // 鍵なし CRC-32。破損検出であって認証ではない。
  uint8_t b[4];
  b[0] = static_cast<uint8_t>(nonce & 0xFF);
  b[1] = static_cast<uint8_t>((nonce >> 8) & 0xFF);
  b[2] = static_cast<uint8_t>((nonce >> 16) & 0xFF);
  b[3] = static_cast<uint8_t>((nonce >> 24) & 0xFF);
  return crc32Bytes(b, sizeof(b));
}

bool supervisorRelease(uint32_t nonce, uint32_t crc) {
#if !SUP_RELEASE_ENABLED
  (void)nonce;
  (void)crc;
  return false;
#else
  if (!g_latched) {
    return false;
  }
  if (g_nonce == 0 || nonce != g_nonce) {
    return false;               // 未発行 / 使用済み / 別のナンス
  }
  if (crc != supervisorReleaseCrc(nonce)) {
    return false;               // 破損または誤り
  }

  g_nonce = 0;                  // 単回限り。同じコマンドの再送は通らない
  g_latched = false;
  g_state = SUP_NORMAL_INSPECTION;
  g_captureFails = 0;
  g_storageFails = 0;
  closeFamily();
  return true;
#endif
}

const char* supervisorStateName(SupervisorState s) {
  switch (s) {
    case SUP_NORMAL_INSPECTION: return "NORMAL_INSPECTION";
    case SUP_REOBSERVATION:     return "REOBSERVATION";
    case SUP_CAPTURE_RECOVERY:  return "CAPTURE_RECOVERY";
    case SUP_STORAGE_RECOVERY:  return "STORAGE_RECOVERY";
    case SUP_SAFE_TERMINATION:  return "SAFE_TERMINATION";
    default:                    return "UNKNOWN";
  }
}

const char* supervisorTransitionName(SupervisorTransition t) {
  switch (t) {
    case SUP_TR_ACCEPT_NEGATIVE: return "ACCEPT_NEGATIVE";
    case SUP_TR_ACCEPT_POSITIVE: return "ACCEPT_POSITIVE";
    case SUP_TR_REOBSERVE:       return "REOBSERVE";
    case SUP_TR_ESCALATE:        return "ESCALATE";
    case SUP_TR_CAPTURE_FAIL:    return "CAPTURE_FAIL";
    case SUP_TR_STORAGE_FAIL:    return "STORAGE_FAIL";
    case SUP_TR_LATCHED:         return "LATCHED";
    case SUP_TR_RELEASED:        return "RELEASED";
    default:                     return "NONE";
  }
}

const char* supervisorReasonName(RejectReason r) {
  switch (r) {
    case REJ_LOW_QUALITY:         return "LOW_QUALITY";
    case REJ_LOW_MARGIN:          return "LOW_DECISION_MARGIN";
    case REJ_QUALITY_AND_MARGIN:  return "QUALITY_AND_MARGIN";
    case REJ_CAPTURE_FAILED:      return "CAPTURE_FAILED";
    case REJ_STORAGE_FAILED:      return "STORAGE_FAILED";
    case REJ_RETRY_EXHAUSTED:     return "RETRY_EXHAUSTED";
    default:                      return "NONE";
  }
}
