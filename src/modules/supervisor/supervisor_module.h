#pragma once

#include "../../core/types.h"

// ============================================================
// 監督制御 (supervisor)
// ============================================================
// research/matlab/buildStateflowSupervisor.m の Stateflow チャートと
// 同じ 5 状態・同じ遷移順序を実機側に持ち込んだもの。
//
// モデル側で確認されている不変条件 (research/matlab/results/stateflow_equivalence.json):
//   - すべての frame ID が監査の対象になる
//   - 棄却は N_max = 2 で飽和する。回復試行は無限に続かない
//   - 再撮像をまたいで保持する (q, score, frame_id) は 1 組だけ
//   - SAFE_TERMINATION はラッチである。自力で通常状態へ戻らない
//
// 実機側で確認できていること (research/hardware/docs/01_E13_E15_RESULTS.md ほか):
//   - 60 試行 252 フレームで偽受理 0 件
//   - 持続故障で 30/30 エスカレーション、ラッチは 30 プローブ全部で保持
//   - 解除コマンドは 20/20 で通り、以後劣化フレームの受理は 0 件
//
// ラッチ解除の限界 (誇張しないこと):
//   完全性検査は鍵なし CRC-32 で、ナンスは同じ経路に平文で出る。
//   破損・誤アドレス・再送は弾けるが、これは **送信元認証ではない**。
//   経路を読める者は受理されるコマンドを組み立てられる。

void supervisorInit();

// 1 観測を評価して次状態を返す。
SupervisorOutput supervisorStep(const Observation& obs);

SupervisorState supervisorState();
bool supervisorIsLatched();

// エスカレーション時に発行される単回限りのナンス。0 は未発行。
uint32_t supervisorPendingNonce();

// ラッチ解除。nonce は発行済みのものと一致し、crc は
// supervisorReleaseCrc(nonce) と一致する必要がある。単回限り。
// 戻り値: 解除できたか。
bool supervisorRelease(uint32_t nonce, uint32_t crc);

// 解除コマンドの完全性検査値。鍵なし CRC-32。
uint32_t supervisorReleaseCrc(uint32_t nonce);

const char* supervisorStateName(SupervisorState s);
const char* supervisorTransitionName(SupervisorTransition t);
const char* supervisorReasonName(RejectReason r);
