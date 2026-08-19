#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E12 -- the hazard analysis, as data rather than prose.

WHY IT IS A PYTHON FILE AND NOT A DOCUMENT
------------------------------------------
A hazard analysis that lives only in prose cannot be checked.  This module holds
the analysis as structured data so the build can *gate* it:

  * every loss has at least one hazard leading to it
  * every hazard has at least one unsafe control action (UCA)
  * every UCA has at least one loss scenario with causal factors
  * every scenario names a mitigation AND its verification status
  * every "verified" claim names an artifact in this package, and that artifact
    must exist on disk

That last gate is the point.  The usual failure mode of a safety case is a
mitigation column full of "handled by design" with nothing behind it.  Here a
mitigation may only be marked VERIFIED if it points at a file that is present,
and `build_hazard_tables.py` fails the build otherwise.  Anything not verified is
carried explicitly as OPEN or ANALYSED, and the counts are reported.

METHOD
------
STPA (Leveson).  Losses -> hazards -> control structure -> unsafe control actions
-> loss scenarios.  A component-level FMEA table is generated alongside for the
items where a component view adds something the control view does not.

The control structure analysed is the one the package actually implements and
measures: a Stateflow supervisor over a camera, an image-quality monitor q, a
deployed int8 classifier, a bounded evidence queue, and a flash-backed evidence
store, on a vehicle whose motion decides which surface is imaged.
"""

from __future__ import annotations

# --------------------------------------------------------------------------- #
# 1. losses
# --------------------------------------------------------------------------- #
LOSSES = [
    ("L-1", "A defect present on the inspected surface is never reported."),
    ("L-2", "A sound surface is reported as defective, causing unnecessary "
            "intervention."),
    ("L-3", "A report is attributed to the wrong location, so remediation is "
            "applied to the wrong surface and the real defect is left."),
    ("L-4", "The vehicle contacts the structure or is lost in the bore."),
    ("L-5", "Inspection evidence required for audit is unavailable after the "
            "mission."),
]

# --------------------------------------------------------------------------- #
# 2. hazards
# --------------------------------------------------------------------------- #
HAZARDS = [
    ("H-1", "The supervisor accepts an observation whose image quality is below "
            "the calibrated validity bound.", ["L-1"]),
    ("H-2", "The supervisor retains an evidence tuple whose frame identifier "
            "does not correspond to the surface actually imaged.", ["L-3"]),
    ("H-3", "The supervisor continues the mission after evidence acquisition has "
            "persistently failed.", ["L-1"]),
    ("H-4", "The supervisor escalates although the evidence was valid.", ["L-2"]),
    ("H-5", "Evidence committed to storage is not recoverable afterwards.",
     ["L-5"]),
    ("H-6", "The classifier executed on the target differs numerically from the "
            "one that was validated.", ["L-1", "L-2"]),
    ("H-7", "The vehicle traverses at a speed at which a re-observation cannot "
            "image the patch it was ordered to re-observe.", ["L-3"]),
    ("H-8", "The evidence link discards records that the mission required to be "
            "delivered.", ["L-5"]),
    ("H-9", "The vehicle's arrest overshoots the commanded station by more than "
            "the design allows.", ["L-3", "L-4"]),
]

# --------------------------------------------------------------------------- #
# 3. control structure
# --------------------------------------------------------------------------- #
CONTROL_ACTIONS = [
    ("CA-1", "CAPTURE", "supervisor", "camera"),
    ("CA-2", "ACCEPT", "supervisor", "evidence record"),
    ("CA-3", "RETRY (re-observe)", "supervisor", "vehicle + camera"),
    ("CA-4", "ESCALATE", "supervisor", "mission"),
    ("CA-5", "LATCH (safe termination)", "supervisor", "mission"),
    ("CA-6", "COMMIT (write evidence)", "supervisor", "flash store"),
    ("CA-7", "TRANSMIT", "supervisor", "link"),
    ("CA-8", "SET_SPEED", "supervisor", "vehicle"),
    ("CA-9", "SCORE (run classifier)", "supervisor", "deployed model"),
]

FEEDBACK = [
    ("FB-1", "q_image (image-quality monitor)", "camera -> supervisor"),
    ("FB-2", "damage_score (classifier output)", "model -> supervisor"),
    ("FB-3", "frame identifier / station index", "camera -> supervisor"),
    ("FB-4", "storage write acknowledgement", "flash store -> supervisor"),
    ("FB-5", "link transmit acknowledgement / backpressure", "link -> supervisor"),
    ("FB-6", "vehicle state (position, attitude, body rate)", "vehicle -> supervisor"),
]

# --------------------------------------------------------------------------- #
# 4. unsafe control actions
#    (id, control action, guide word, description, hazards)
# --------------------------------------------------------------------------- #
UCAS = [
    ("UCA-1", "CA-2", "provided",
     "ACCEPT is provided when q_image is below the calibrated bound.", ["H-1"]),
    ("UCA-2", "CA-2", "provided",
     "ACCEPT is provided when the decision margin |s - delta| is below the "
     "calibrated margin, i.e. the classifier is not separating the classes.",
     ["H-1"]),
    ("UCA-3", "CA-2", "provided",
     "ACCEPT is provided on a frame whose imaged surface is not the station's.",
     ["H-2"]),
    ("UCA-4", "CA-3", "not provided",
     "RETRY is not provided after a rejected observation, so the station is "
     "left with no valid evidence.", ["H-1", "H-3"]),
    ("UCA-5", "CA-3", "applied too long",
     "RETRY is repeated without bound, so the mission never terminates and the "
     "remaining stations are never inspected.", ["H-3"]),
    ("UCA-6", "CA-3", "provided",
     "RETRY is provided while the vehicle is downstream of the ordered station, "
     "so the re-observation images a different surface.", ["H-2", "H-7"]),
    ("UCA-7", "CA-4", "not provided",
     "ESCALATE is not provided after the retry budget is exhausted, so the "
     "mission continues without the required evidence.", ["H-3"]),
    ("UCA-8", "CA-4", "provided",
     "ESCALATE is provided on evidence that met both gates.", ["H-4"]),
    ("UCA-9", "CA-5", "not provided",
     "LATCH is not provided after escalation, so a later good frame returns the "
     "supervisor to normal operation and the failed station is silently "
     "cleared.", ["H-3"]),
    ("UCA-10", "CA-6", "not provided",
     "COMMIT is not provided for an accepted observation.", ["H-5"]),
    ("UCA-11", "CA-6", "provided",
     "COMMIT is provided but the write does not survive, and the supervisor "
     "treats the unacknowledged write as complete.", ["H-5"]),
    ("UCA-12", "CA-7", "not provided",
     "TRANSMIT is not provided while the queue is full, so records are "
     "discarded without being recorded as discarded.", ["H-8"]),
    ("UCA-13", "CA-8", "provided",
     "SET_SPEED commands a traverse speed above the evidence-identity bound.",
     ["H-7"]),
    ("UCA-14", "CA-9", "provided",
     "SCORE is run with a model whose numerics differ from the validated one.",
     ["H-6"]),
    ("UCA-15", "CA-9", "too late",
     "SCORE completes so long after the shutter that the vehicle has left the "
     "station before the verdict exists.", ["H-2", "H-7"]),
    ("UCA-16", "CA-1", "provided",
     "CAPTURE returns a buffer that was not refreshed, so the same frame is "
     "scored twice and counted as an independent re-observation.", ["H-1", "H-2"]),
    ("UCA-17", "CA-3", "provided",
     "RETRY commands an arrest whose real overshoot exceeds the kinematic "
     "design value, placing the re-capture further downstream than planned.",
     ["H-9", "H-2"]),
]

# --------------------------------------------------------------------------- #
# 5. loss scenarios
#    (id, uca, causal factor, mitigation, status, evidence artifacts)
#    status in {VERIFIED, ANALYSED, OPEN}
#      VERIFIED : an artifact in this package measures or exercises the mitigation
#      ANALYSED : reasoned but not measured here
#      OPEN     : not addressed; carried as a residual risk
# --------------------------------------------------------------------------- #
SCENARIOS = [
    ("S-1", "UCA-1",
     "The frozen quality threshold q_min was calibrated at one sensor and "
     "geometry and is applied to another, so it no longer separates valid from "
     "invalid frames.",
     "Do not port the threshold; port the selection procedure and re-derive the "
     "threshold on the target's own pilot sample.",
     "VERIFIED",
     ["_hardware/results/recapture3_report.json"]),

    ("S-2", "UCA-1",
     "q is computed at a different pixel count than the calibration geometry, "
     "so the same physical degradation produces a different q.",
     "Fix the gate geometry to the calibration geometry and record the "
     "resolution dependence.",
     "VERIFIED",
     ["_analysis_and_design/results/quality_calibration.json"]),

    ("S-3", "UCA-2",
     "The margin gate is calibrated on a sample that overlaps the evaluation "
     "sample, so the realised clean-rejection cost is optimistic.",
     "Report split-local refit sensitivity alongside the pooled figure.",
     "VERIFIED",
     ["_analysis_and_design/results/q_reference_overlap_audit.json"]),

    ("S-4", "UCA-3",
     "The decision is published after the shutter, and the vehicle needs a "
     "stopping distance to arrest, so a hold-in-place re-capture images a "
     "surface downstream of the rejected one while the retained tuple stays "
     "well formed.",
     # 2026-08-12: mitigation の後半「戻ってから撮り直す」は E11 が反証している
     # (6自由度で 17->19 件と悪化し, 所要時間は 3.5 倍). 反証された選択肢を
     # VERIFIED の緩和策として並べたままにすると, 表が「どちらでもよい」と読める.
     "Bound traverse speed by the evidence-identity relation, and cut the "
     "verdict latency. Backing up to the ordered station before re-capturing "
     "was tried and does not work: under 6-DOF dynamics it leaves 19 "
     "misattributed records against 17 for holding, at 3.5x the station time "
     "(E11). Only cutting the latency reaches 0.",
     "VERIFIED",
     ["_flight_sil/results/flight_loop.json", "_flight_sil/results/flight6dof.json",
      "_flight_sil/01_RESULTS.md"]),

    ("S-5", "UCA-16",
     "The imager returns a stale buffer under an exposure setting it cannot "
     "realise, so repeated captures are byte-identical and a retry is counted "
     "that never happened.",
     "Hash every captured frame on the target and require successive captures "
     "to differ before counting a retry.",
     "VERIFIED",
     ["_hardware/results/recapture3_report.json"]),

    ("S-6", "UCA-5",
     "The retry loop has no bound, so a persistent fault consumes the mission.",
     "Bound retries at N_max and escalate on exhaustion.",
     "VERIFIED",
     ["_hardware/results/recapture3_report.json"]),

    ("S-7", "UCA-9",
     "After escalation a later frame passes the threshold on its own, and a "
     "stateless gate would re-admit it.",
     "Make the safe state latching: once reached, a passing frame must not "
     "return the supervisor to normal.",
     "VERIFIED",
     ["_hardware/results/recapture3_report.json"]),

    ("S-8", "UCA-14",
     "The artifact actually deployed is quantized, and quantization moves "
     "scores enough to move supervisory decisions.",
     "Replay the deployed artifact, not the training checkpoint, and count the "
     "decisions that move. Replay the artifact the target actually executes, "
     "not a sibling conversion: on the full-integer build the output lattice "
     "has 58 reachable values capped at 255/256, so the delta=0.50 positive "
     "accept region is empty and 3,652 accepts become 0 (E19).",
     "VERIFIED",
     ["_analysis_and_design/results/deployment_inference.json",
      "_analysis_and_design/results/conversion_arms.json",
      "matlab/results/deployment_replay_comparison.json",
      "_hardware/results/int8_target_inference.json"]),

    ("S-9", "UCA-14",
     "The deployed network does not fit the target's memory budget, so an "
     "unvalidated substitute is deployed instead.",
     "Price every post-training configuration against the target budget before "
     "selecting one, and measure the decision shift of each.",
     "VERIFIED",
     ["_analysis_and_design/results/sram_frontier.json",
      "_analysis_and_design/E7_SRAM_FRONTIER.md"]),

    ("S-10", "UCA-14",
     "The kernel implementing the network on the target is a re-implementation, "
     "and its arithmetic silently differs from the validated one.",
     "Require bit-exact agreement between the target and the reference "
     "interpreter on identical inputs, with the input identity itself hashed on "
     "the target.",
     "VERIFIED",
     ["_hardware/results/ondevice_report.json",
      "_hardware/results/mnv2_export.json"]),

    ("S-11", "UCA-15",
     "Inference on the target takes long enough that the vehicle leaves the "
     "station before the verdict exists.",
     "Measure the decision latency on the target and derive the admissible "
     "traverse speed from it rather than assuming a speed. The gate path's own "
     "execution time is input-dependent and is an arithmetic choice, not a "
     "missing measurement (E16); enforce a deadline at a checkpoint rather than "
     "after the fact.",
     "VERIFIED",
     ["_hardware/results/ondevice_report.json",
      "_hardware/results/wcet_report.json",
      "_flight_sil/results/flight_loop.json"]),

    ("S-12", "UCA-13",
     "Traverse speed is chosen from image blur alone, but evidence identity "
     "binds earlier than blur does.",
     "Derive the speed bound from the identity relation and check it against "
     "the blur bound; take the smaller.",
     "VERIFIED",
     ["_flight_sil/01_RESULTS.md"]),

    ("S-13", "UCA-17",
     "The arrest is designed from a kinematic profile that assumes acceleration "
     "appears instantly; a real airframe must tilt first, so it overshoots.",
     "Model the arrest with attitude dynamics and carry the measured overshoot "
     "into the identity bound.",
     "VERIFIED",
     ["_flight_sil/results/flight6dof.json"]),

    # 2026-08-12: 範囲を明示した. これは**1レコード粒度**の主張であり,
    # E13/E17/E18 が見つけたストア粒度の食い違いは S-26 が負う. 両者を1行に
    # まとめると「レコードは無事だったのだからストアも無事」と読めてしまう.
    ("S-14", "UCA-11",
     "A write is interrupted between the data reaching the filesystem and the "
     "metadata being updated, leaving a file that opens but does not verify. "
     "Scope: one record considered on its own.",
     "Verify every committed record by reading it back and checking a CRC "
     "before the supervisor treats it as committed; exercise interruption. "
     "Record-level only -- whether the set of records is consistent with the "
     "index that names them is a separate scenario (S-26).",
     "VERIFIED",
     ["_hardware/results/store_report.json",
      "_hardware/results/atomic_report.json"]),

    ("S-15", "UCA-10",
     "The store fills, and further commits fail while the supervisor continues.",
     "Track free space and treat exhaustion as an escalation condition.",
     "VERIFIED",
     ["_hardware/results/store_report.json"]),

    ("S-16", "UCA-12",
     "The link stalls, the bounded queue overflows, and the discarded records "
     "are the ones the mission needed.",
     "Measure retention against queue capacity on a real link with real "
     "backpressure, and record every discard.",
     "VERIFIED",
     ["_hardware/results/link_report.json",
      "_hardware/results/blelink_report.json"]),

    ("S-17", "UCA-12",
     "A bounded queue is assumed to help, but when the channel is healthy it "
     "only adds a place for records to be lost.",
     "Compare against a no-queue baseline instead of assuming the queue helps.",
     "VERIFIED",
     ["_hardware/results/link_report.json",
      "matlab/results"]),

    ("S-18", "UCA-8",
     "The referral rate calibrated on one corridor is applied to another whose "
     "texture statistics differ, so clean surfaces are escalated wholesale.",
     "Measure the referral rate on an out-of-distribution corridor before "
     "quoting a budget.",
     "VERIFIED",
     ["_external_validation/results"]),

    ("S-19", "UCA-4",
     "The supervisor and the perception stack disagree about whether a frame "
     "was rejected, because the two are separate implementations.",
     "Prove the supervisor equivalent to the reference implementation over a "
     "recorded stimulus, signal by signal.",
     "VERIFIED",
     ["matlab/results"]),

    ("S-20", "UCA-6",
     "Body-rate disturbance, not translation, supplies most of the image "
     "smear, so slowing the vehicle does not recover the frame.",
     "Derive the body rate from the airframe and the duct's own disturbance "
     "rather than sweeping it, and check which term dominates.",
     "VERIFIED",
     ["_flight_sil/results/flight6dof.json"]),

    # 2026-08-10 (E14): 「操作者インタフェースは実装も評価もしていない」は偽に
    # なった. 実装したのは通知と解除路で, 20 試行中 20 件が正規コマンドで解除され,
    # 権限のないコマンド 99 件は拒否されている. ただしこのシナリオが問うている
    # のは**エスカレーションと通常の差し戻しを人間が見分けられるか**であって,
    # そこは測っていない (通知は 1 種類しか出していない). 解決した部分と残る
    # 部分を分けて, 残る部分を OPEN のまま残す.
    ("S-21", "UCA-7",
     "Escalation is raised but the operator interface does not distinguish it "
     "from a routine referral, so the mission is resumed by a human.",
     # 2026-08-12: "authorised" / "unauthorised" を撤回した. 実装は鍵無し
     # CRC-32 と平文 nonce で, 弾けるのは化け・宛先違い・リプレイまで. リンクを
     # 観測できる相手は nonce を読んで CRC を計算できるので, これは送信者認証
     # ではない. 両原稿では既に撤回済みで, 表だけが古かった.
     "Partly addressed: an alert and a single-use release path are implemented "
     "and measured (E14: released 20/20 by a nonce-bearing command, 99 injected "
     "commands refused as malformed, mis-addressed, replayed or corrupt, 0 "
     "degraded frames accepted after release). Two things remain open. The "
     "release path is integrity-checked, not authenticated: the CRC-32 is "
     "unkeyed and the nonce is issued in the clear, so anyone who can observe "
     "the link can form an accepted command. And the discrimination question "
     "itself is unevaluated -- only one class of alert is presented, so whether "
     "an operator would tell an escalation from a routine referral is not known.",
     "OPEN",
     ["_hardware/results/operator_report.json"]),

    ("S-22", "UCA-3",
     "Two stations in the corridor are visually near-identical, so a "
     "misattributed record cannot be detected even by a human reviewing it.",
     "Not addressed: this package has no independent localisation source to "
     "cross-check the frame identifier against.",
     "OPEN",
     []),

    # 2026-08-10 (E13): 実施回数が 600 から 20,000 になった. 「実施回数を超えた
    # 寿命は測っていない」という限定の**形**は変わらないが, 束縛している数が
    # 変わったので, その数を名指しする. 数を書かずに「実施した回数まで」とだけ
    # 書くと, 読み手は最後に読んだ数 (600) を当てはめてしまう.
    ("S-23", "UCA-11",
     "The flash medium wears out over the service life and writes begin to "
     "fail silently.",
     "Bounded, not closed: 20,000 write/read cycles are now CRC-verified with "
     "no failure and no onset of degradation (E13), against 600 previously. "
     "Endurance beyond the exercised count is still not measured, and neither "
     "temperature nor ageing is varied, so the measured cycles bound only what "
     "was exercised.",
     "OPEN",
     ["_hardware/results/durable_report.json"]),

    ("S-24", "UCA-13",
     "Wind or wake from a passing vehicle in the bore exceeds the modelled "
     "recirculation disturbance.",
     "The disturbance model is calibrated to the study's own recirculation "
     "velocity; larger transients are analysed by sweeping the intensity but "
     "not measured in a real bore.",
     "ANALYSED",
     ["_flight_sil/results/flight6dof.json"]),

    ("S-25", "UCA-1",
     "The quality monitor and the classifier fail together on the same input, "
     "so a single degradation defeats both gates.",
     "Report the two monitors' joint behaviour rather than each alone.",
     "VERIFIED",
     ["_analysis_and_design/results/joint_policy.json"]),

    # 2026-08-12 に追加した2件. どちらも「各層は局所的に成功しているのに,
    # 証拠全体としては壊れている」という同じ形で, E13/E17/E18 と今回の
    # 選択順序の欠陥がそれぞれ実物の観測である. 表がこの形のハザードを
    # 1件も持っていなかったので, 測ってあるのに STPA 上は無かった.
    ("S-26", "UCA-11",
     "Every record commits and verifies on its own, but the store as a whole "
     "does not: a commit that touches a second thing -- an index entry, a "
     "rename, an append -- has a window in which the record set and the index "
     "that names it disagree, so evidence that exists cannot be found and "
     "entries that are named do not exist.",
     "Do not infer store integrity from record integrity. Write one immutable "
     "file per record, and if an index is kept, be able to rebuild it from the "
     "records. Measured: a real power cut leaves record and index disagreeing "
     "18/18 (E13), a two-file commit orphans 19/40 and an append loses already "
     "committed records 43/79 (E17), and an index rebuild recovers 100/100 "
     "committed records in 40/40 interrupted trials (E18).",
     "VERIFIED",
     ["_hardware/results/durable_report.json",
      "_hardware/results/atomic_report.json",
      "_hardware/results/rebuild_report.json"]),

    ("S-27", "UCA-11",
     "The tuple carried across re-observation is chosen on image quality alone, "
     "so the frame with the best q wins even when its own commit failed; the "
     "supervisor then escalates naming a record that was never written.",
     "Select the retained tuple only from observations whose durable commit "
     "succeeded, and hold it as an invariant rather than a code ordering: every "
     "non-zero selected identifier must name an observation committed earlier "
     "in the same episode. Enforced by "
     "TestISRCore/everySelectionNamesACommittedObservation over swept fault "
     "sequences, with the three-frame witness kept as a named regression test.",
     "VERIFIED",
     ["matlab/results/test_results.csv",
      "matlab/results/mil_yout_trace.csv"]),
]

# --------------------------------------------------------------------------- #
# 6. component FMEA -- only where a component view adds something
# --------------------------------------------------------------------------- #
FMEA = [
    ("F-1", "Camera", "Returns a stale frame buffer",
     "Retry counted that never happened", "Per-frame hash on the target",
     "VERIFIED", ["_hardware/results/recapture3_report.json"]),
    ("F-2", "Camera", "Device not enumerated at session start",
     "No evidence for the whole mission",
     "Check the initialisation return code and escalate",
     "VERIFIED", ["_hardware/results/recapture3_raw.txt"]),
    ("F-3", "SPI-Flash store", "Write interrupted mid-transfer",
     "Unverifiable evidence record",
     "Read-back CRC before commit is acknowledged",
     "VERIFIED", ["_hardware/results/store_report.json"]),
    ("F-4", "SPI-Flash store", "Free space exhausted",
     "Silent loss of subsequent records",
     "Free-space check as an escalation condition",
     "VERIFIED", ["_hardware/results/store_report.json"]),
    ("F-5", "Link", "Receiver stops consuming",
     "Queue overflow and record loss",
     "Non-blocking send with explicit discard accounting",
     "VERIFIED", ["_hardware/results/link_report.json"]),
    ("F-6", "Deployed model", "Quantized artifact differs from checkpoint",
     "Decisions move without any code change",
     "Replay the artifact and count moved decisions",
     "VERIFIED", ["_analysis_and_design/results/deployment_inference.json"]),
    ("F-7", "Deployed model", "Does not fit target memory",
     "Unvalidated substitute deployed",
     "Budget frontier computed before selection",
     "VERIFIED", ["_analysis_and_design/results/sram_frontier.json"]),
    ("F-8", "Vehicle", "Attitude lag lengthens the arrest",
     "Re-capture lands further downstream than designed",
     "6-DOF arrest measurement feeding the identity bound",
     "VERIFIED", ["_flight_sil/results/flight6dof.json"]),
    ("F-9", "Supervisor", "Implementation diverges from the reference",
     "Safety logic not the one that was validated",
     "Signal-by-signal equivalence over a recorded stimulus",
     "VERIFIED", ["matlab/results"]),
    # 2026-08-10 (E13): この行は2つのことを1つにまとめていた. 電源系そのもの
    # (電力・電池・ブラウンアウト検出) は依然として未実装・未測定だが,
    # **レール電圧が落ちたときに未コミットの証拠がどうなるか**は 18 回の
    # 実切断で測った. 後者だけを VERIFIED に上げると電源系まで測ったように
    # 読めるので, 行は OPEN のまま残し, 測った部分を明示する.
    ("F-10", "Power", "Brown-out during a mission",
     "Loss of vehicle and of uncommitted evidence",
     "Partly addressed: the evidence-side consequence is measured. 18 real "
     "rail-voltage cuts mid-commit left no openable-but-wrong record, but left "
     "the record and its index disagreeing in 18 of 18 (E13), so an interrupted "
     "mission loses the ability to find committed evidence, or claims evidence "
     "it does not hold. The power subsystem itself -- consumption, battery, "
     "brown-out detection -- is still neither implemented nor measured.",
     "OPEN", ["_hardware/results/durable_report.json"]),
]
