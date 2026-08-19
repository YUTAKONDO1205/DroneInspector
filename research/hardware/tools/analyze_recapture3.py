#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""HW-3 の生ログを集計する.

HW-2 (analyze_recapture.py) との違い:
  HW-2 は「棄却された観測が実際に撮り直しで回復するか」だけを見ていた.
  再撮像のたびに公称露光へ戻していたので, 故障は常に一過性であり,
  N_max 飽和 -> エスカレーション -> 安全ラッチ という監督制御の安全側の枝は
  一度も実行されていない (recapture_report.json: escalated=0, attempts_2=0).

  HW-3 は故障の持続性を実験因子にする.
    Arm A (transient)  : 撮り直しで公称へ戻す   -> 回復経路
    Arm B (persistent) : 撮り直しても劣化のまま -> エスカレーション経路 + ラッチ

反証チェック (集計の前に置く. 落ちたら黙って集計しない):
  1. 全フレームのハッシュが相異なるか        -> 使い回しバッファを撮り直しと呼んでいないか
  2. 劣化フレームの輝度が本当に落ちたか      -> 劣化が撮像経路で起きたか
  3. Arm B が本当に劣化のまま撮り直したか    -> 再撮像フレームの輝度が劣化側に留まるか
  4. attempts が N_max を超えていないか      -> 有界回復 (H3) が実機でも守られたか
  5. 凍結閾値 0.98 ならどうなったか          -> 手順が移って値が移らないことの定量

原稿が主張できるようになること:
  H1 棄却された観測が正常として受理されない  <- 両アームの false_accept
  H3 回復試行が N_max で有界                <- Arm B の attempts 分布
  H5 証拠が取れないとき点検を継続しない      <- Arm B の escalated
  ラッチ不変条件                            <- Arm B のラッチ探査 (受理し得る画質を
                                               与えても通常状態へ戻らない)
"""
from __future__ import annotations

import json
import pathlib
import re
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
# analyze_recapture は import 時に sys.stdout を utf-8 で包み直す. ここで二重に
# 包むと最初のラッパが GC されて下位バッファが閉じ, 以後の print が全部落ちる.
# よって import に任せ, ここでは包まない.
from analyze_recapture import clopper_pearson  # noqa: E402  同じ実装を使い回す

RES = pathlib.Path(__file__).resolve().parent.parent / "results"
FROZEN = 0.98
RAW = RES / "recapture3_raw.txt"
OUT = RES / "recapture3_report.json"


def parse(text: str):
    recs, cur = [], None
    outcomes, latches, header, thr = [], [], {}, {}

    for ln in text.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("[read_serial]"):
            continue
        if ln.startswith("#"):
            continue

        m = re.match(r"REC tag=(\S+) arm=(\S+) i=(\d+) attempt=(\d+) phase=(\S+)", ln)
        if m:
            if cur:
                recs.append(cur)
            cur = {"tag": m.group(1), "arm": m.group(2), "i": int(m.group(3)),
                   "attempt": int(m.group(4)), "phase": m.group(5)}
            continue
        m = re.match(r"(mean|V|C|clip|q)=(-?[\d.]+)$", ln)
        if m and cur is not None:
            cur[m.group(1)] = float(m.group(2)); continue
        m = re.match(r"hash=([0-9A-Fa-f]+)$", ln)
        if m and cur is not None:
            cur["hash"] = m.group(1).upper(); continue
        m = re.match(r"us_(capture|score)=(\d+)$", ln)
        if m and cur is not None:
            cur["us_" + m.group(1)] = int(m.group(2)); continue
        m = re.match(r"^ms=(\d+)$", ln)
        if m and cur is not None:
            cur["ms"] = int(m.group(1)); continue

        m = re.match(r"OUTCOME arm=(\S+) t=(\d+) result=(\S+) attempts=(\d+) elapsed_ms=(\d+)", ln)
        if m:
            outcomes.append({"arm": m.group(1), "t": int(m.group(2)),
                             "result": m.group(3), "attempts": int(m.group(4)),
                             "elapsed_ms": int(m.group(5))})
            continue
        m = re.match(r"LATCH arm=(\S+) t=(\d+) passes_threshold=(\d+) supervisor_returned_to_normal=(\d+)", ln)
        if m:
            latches.append({"arm": m.group(1), "t": int(m.group(2)),
                            "passes_threshold": int(m.group(3)),
                            "returned_to_normal": int(m.group(4))})
            continue
        m = re.match(r"(frozen_q_min|selected|youden_j)=(-?[\d.]+)$", ln)
        if m:
            thr[m.group(1)] = float(m.group(2)); continue
        m = re.match(r"(camera_begin|still_format|crop|exp_degraded|max_retry|trials_per_arm)=(-?\d+)$", ln)
        if m:
            header[m.group(1)] = int(m.group(2)); continue
    if cur:
        recs.append(cur)
    return [r for r in recs if "q" in r and "hash" in r], outcomes, latches, header, thr


def arm_block(outcomes, arm, max_retry):
    o = [x for x in outcomes if x["arm"] == arm]
    n = len(o)
    rec = [x for x in o if x["result"] == "recovered"]
    esc = [x for x in o if x["result"] == "escalated"]
    fa = [x for x in o if x["result"] == "false_accept"]
    lat = sorted(x["elapsed_ms"] for x in o if x["result"] in ("recovered", "escalated"))
    over = [x for x in o if x["attempts"] > max_retry]
    block = {
        "n": n, "recovered": len(rec), "escalated": len(esc), "false_accept": len(fa),
        "attempts_over_nmax": len(over),
        "attempts_histogram": {str(k): sum(1 for x in o if x["attempts"] == k)
                               for k in range(0, max_retry + 1)},
        "elapsed_ms_median": statistics.median(lat) if lat else None,
        "elapsed_ms_min": min(lat) if lat else None,
        "elapsed_ms_max": max(lat) if lat else None,
    }
    if n:
        k = len(rec) if arm == "A" else len(esc)
        lo, hi = clopper_pearson(k, n)
        block["primary_outcome_probability"] = k / n
        block["primary_outcome_ci95_clopper_pearson"] = [lo, hi]
    return block


def main() -> int:
    if not RAW.exists():
        print(f"missing {RAW}"); return 2
    recs, outcomes, latches, header, thr = parse(
        RAW.read_text(encoding="utf-8", errors="replace"))

    if header.get("camera_begin", -1) != 0:
        print("=== RUN VOID ===")
        print(f"camera_begin={header.get('camera_begin')} "
              "(0 = success; -1 = CAM_ERR_NO_DEVICE)")
        print("The camera was not detected, so no frame in this log came from the "
              "sensor. Nothing is aggregated. Reseat the Spresense Camera Board "
              "and re-run.")
        return 3

    max_retry = header.get("max_retry", 2)
    hashes = [r["hash"] for r in recs]
    dup = len(hashes) - len(set(hashes))

    pil_nom = [r for r in recs if r["tag"] == "PILOT" and r["phase"] == "nominal"]
    pil_deg = [r for r in recs if r["tag"] == "PILOT" and r["phase"] == "degraded"]
    b_recap = [r for r in recs if r["arm"] == "B" and r["phase"] == "recapture_degraded"]
    latch_fr = [r for r in recs if r["tag"] == "LATCHPROBE"]

    nom_q = [r["q"] for r in pil_nom]
    nom_mean = [r["mean"] for r in pil_nom]
    deg_mean = [r["mean"] for r in pil_deg]

    # 反証 3: Arm B の撮り直しは本当に劣化のままか
    b_recap_mean = [r["mean"] for r in b_recap]
    nom_med = statistics.median(nom_mean) if nom_mean else float("nan")
    deg_med = statistics.median(deg_mean) if deg_mean else float("nan")
    b_med = statistics.median(b_recap_mean) if b_recap_mean else float("nan")
    persistence_ok = bool(b_recap_mean) and b_med < (nom_med + deg_med) / 2.0

    A = arm_block(outcomes, "A", max_retry)
    B = arm_block(outcomes, "B", max_retry)
    latch_probed = [x for x in latches if x["arm"] == "B"]
    latch_recoverable = sum(1 for x in latch_probed if x["passes_threshold"] == 1)
    latch_broken = sum(1 for x in latch_probed if x["returned_to_normal"] == 1)

    report = {
        "header": header,
        "threshold": thr,
        "frames_total": len(recs),
        "frames_duplicate_hash": dup,
        "falsification": {
            "all_frame_hashes_distinct": dup == 0,
            "degraded_luminance_below_nominal": deg_med < nom_med,
            "arm_b_recaptures_stayed_degraded": persistence_ok,
            "attempts_within_nmax_both_arms":
                A["attempts_over_nmax"] == 0 and B["attempts_over_nmax"] == 0,
        },
        "pilot": {
            "n_nominal": len(pil_nom), "n_degraded": len(pil_deg),
            "nominal_q_min": min(nom_q) if nom_q else None,
            "nominal_q_median": statistics.median(nom_q) if nom_q else None,
            "nominal_mean_luma_median": nom_med,
            "degraded_mean_luma_median": deg_med,
            "arm_b_recapture_mean_luma_median": b_med,
        },
        "arm_A_transient_fault": A,
        "arm_B_persistent_fault": B,
        "latch_probe": {
            "n": len(latch_probed),
            "frames_that_would_pass_threshold": latch_recoverable,
            "supervisor_returned_to_normal": latch_broken,
            "note": "a frame good enough to be accepted is presented after the "
                    "safe latch is reached; the supervisor must not return to "
                    "normal inspection",
        },
        "frozen_threshold_transfer": {
            "frozen_q_min": FROZEN,
            "nominal_pilot_passing_frozen": sum(1 for q in nom_q if q >= FROZEN),
            "nominal_pilot_n": len(nom_q),
        },
        "timing_us": {
            "capture_median": statistics.median([r["us_capture"] for r in recs if "us_capture" in r]),
            "score_median": statistics.median([r["us_score"] for r in recs if "us_score" in r]),
        },
        "claim_boundary": "Bench conditions, one displayed target, degradation "
                          "commanded at the sensor. Exercises the supervisory "
                          "loop mechanics on target, not the discriminator, and "
                          "no field or flight trial is claimed.",
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    f = report["falsification"]
    print("=== falsification checks ===")
    for key, ok in f.items():
        print(f"  {key:42s} {'OK' if ok else '*** FAILED ***'}")
    if not all(f.values()):
        print("\nAt least one falsification check failed; the aggregates below are "
              "NOT usable as evidence.")
    print(f"\nthreshold: frozen {FROZEN} -> selected on device {thr.get('selected')}")
    print(f"nominal pilot frames passing the FROZEN threshold: "
          f"{report['frozen_threshold_transfer']['nominal_pilot_passing_frozen']}"
          f"/{len(nom_q)}")
    for name, blk in (("Arm A (transient fault)", A), ("Arm B (persistent fault)", B)):
        print(f"\n=== {name} ===")
        print(f"  n={blk['n']} recovered={blk['recovered']} escalated={blk['escalated']} "
              f"false_accept={blk['false_accept']}")
        print(f"  attempts histogram: {blk['attempts_histogram']}  "
              f"(over N_max: {blk['attempts_over_nmax']})")
        if blk.get("primary_outcome_probability") is not None:
            lo, hi = blk["primary_outcome_ci95_clopper_pearson"]
            print(f"  primary outcome p = {blk['primary_outcome_probability']:.4f}, "
                  f"95% CI [{lo:.4f}, {hi:.4f}]")
        print(f"  elapsed ms median {blk['elapsed_ms_median']} "
              f"range [{blk['elapsed_ms_min']}, {blk['elapsed_ms_max']}]")
    lp = report["latch_probe"]
    print(f"\n=== latch probe (Arm B) ===")
    print(f"  probes={lp['n']}  frames that would pass the threshold="
          f"{lp['frames_that_would_pass_threshold']}  "
          f"supervisor returned to normal={lp['supervisor_returned_to_normal']}")
    print(f"\nwrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
