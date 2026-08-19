#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""HW-2 の生ログを集計して原稿に載せる数値を出す.

方針: 「回復した」を主張する前に, 主張を壊しにいく検査を先に通す.
  1. 全フレームのハッシュが相異なるか   -> 使い回しバッファを「再撮像」と呼んでいないか
  2. 劣化フレームの輝度が本当に落ちたか -> 劣化が撮像経路で起きたか (計算上の細工でない)
  3. 凍結閾値 0.98 ならどうなったか     -> 手順が移って値が移らないことの定量
どれか落ちたら, その旨を出力に出す (黙って集計しない).
"""
from __future__ import annotations

import io
import json
import math
import pathlib
import re
import statistics
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

RES = pathlib.Path(__file__).resolve().parent.parent / "results"
FROZEN = 0.98


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """二項比率の正確信頼区間. k=n のとき正規近似は幅0になって嘘をつくので使わない."""
    def betainv_lo(k, n):
        if k == 0:
            return 0.0
        # scipy 無しで解く: 二分法で I_x(k, n-k+1) = alpha/2
        lo, hi = 0.0, 1.0
        for _ in range(200):
            mid = (lo + hi) / 2
            if betacdf(mid, k, n - k + 1) > alpha / 2:
                hi = mid
            else:
                lo = mid
        return lo

    def betainv_hi(k, n):
        if k == n:
            return 1.0
        lo, hi = 0.0, 1.0
        for _ in range(200):
            mid = (lo + hi) / 2
            if betacdf(mid, k + 1, n - k) < 1 - alpha / 2:
                lo = mid
            else:
                hi = mid
        return hi

    def betacdf(x, a, b):
        # 正則不完全ベータ関数 (連分数). n<=100 程度なら十分.
        if x <= 0:
            return 0.0
        if x >= 1:
            return 1.0
        lbeta = math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)
        front = math.exp(math.log(x) * a + math.log(1 - x) * b - lbeta) / a
        f, c, d = 1.0, 1.0, 0.0
        for i in range(0, 200):
            m = i // 2
            if i == 0:
                num = 1.0
            elif i % 2 == 0:
                num = (m * (b - m) * x) / ((a + 2 * m - 1) * (a + 2 * m))
            else:
                num = -((a + m) * (a + b + m) * x) / ((a + 2 * m) * (a + 2 * m + 1))
            d = 1.0 + num * d
            if abs(d) < 1e-30:
                d = 1e-30
            d = 1.0 / d
            c = 1.0 + num / c
            if abs(c) < 1e-30:
                c = 1e-30
            f *= c * d
            if abs(1.0 - c * d) < 1e-12:
                break
        return front * (f - 1.0)

    return betainv_lo(k, n), betainv_hi(k, n)


def main() -> int:
    raw = (RES / "recapture2_raw.txt").read_text(encoding="utf-8", errors="replace")
    lines = raw.splitlines()

    recs, cur = [], None
    outcomes = []
    header = {}
    thr = {}
    section = None

    for ln in lines:
        ln = ln.strip()
        if ln.startswith("#"):
            section = ln
            continue
        m = re.match(r"REC tag=(\S+) i=(\d+) attempt=(\d+) phase=(\S+)", ln)
        if m:
            if cur:
                recs.append(cur)
            cur = {"tag": m.group(1), "i": int(m.group(2)),
                   "attempt": int(m.group(3)), "phase": m.group(4)}
            continue
        m = re.match(r"(mean|V|C|clip|q)=(-?[\d.]+)$", ln)
        if m and cur is not None:
            cur[m.group(1)] = float(m.group(2))
            continue
        m = re.match(r"hash=([0-9A-F]+)$", ln)
        if m and cur is not None:
            cur["hash"] = m.group(1)
            continue
        m = re.match(r"us_(capture|score)=(\d+)$", ln)
        if m and cur is not None:
            cur["us_" + m.group(1)] = int(m.group(2))
            continue
        m = re.match(r"^ms=(\d+)$", ln)
        if m and cur is not None:
            cur["ms"] = int(m.group(1))
            continue
        m = re.match(r"OUTCOME t=(\d+) result=(\S+) attempts=(\d+) recovery_ms=(\d+)", ln)
        if m:
            outcomes.append({"t": int(m.group(1)), "result": m.group(2),
                             "attempts": int(m.group(3)), "recovery_ms": int(m.group(4))})
            continue
        m = re.match(r"(frozen_q_min|selected|youden_j)=(-?[\d.]+)$", ln)
        if m:
            thr[m.group(1)] = float(m.group(2))
            continue
        m = re.match(r"(camera_begin|still_format|crop|exp_degraded|max_retry)=(-?\d+)$", ln)
        if m:
            header[m.group(1)] = int(m.group(2))
    if cur:
        recs.append(cur)

    recs = [r for r in recs if "q" in r and "hash" in r]
    pilot_nom = [r for r in recs if r["tag"] == "PILOT" and r["phase"] == "nominal"]
    pilot_deg = [r for r in recs if r["tag"] == "PILOT" and r["phase"] == "degraded"]
    tr_deg = [r for r in recs if r["tag"] == "TRIAL" and r["phase"] == "degraded"]
    tr_rec = [r for r in recs if r["tag"] == "TRIAL" and r["phase"] == "recapture"]

    # ---- 反証 1: フレームは毎回本物か ----
    hashes = [r["hash"] for r in recs]
    dup = len(hashes) - len(set(hashes))
    # 特に劣化フレームは前回 40 枚全部同一だった. 個別に見る.
    deg_h = [r["hash"] for r in pilot_deg + tr_deg]
    deg_dup = len(deg_h) - len(set(deg_h))

    # ---- 反証 2: 劣化は撮像経路で起きたか ----
    nom_mean = [r["mean"] for r in pilot_nom]
    deg_mean = [r["mean"] for r in pilot_deg + tr_deg]

    # ---- 反証 3: 凍結閾値ならどうなったか ----
    nom_q = [r["q"] for r in pilot_nom]
    deg_q = [r["q"] for r in pilot_deg + tr_deg]
    rec_q = [r["q"] for r in tr_rec]
    nom_pass_frozen = sum(1 for q in nom_q if q >= FROZEN)
    rec_pass_frozen = sum(1 for q in rec_q if q >= FROZEN)

    recovered = [o for o in outcomes if o["result"] == "recovered"]
    escalated = [o for o in outcomes if o["result"] == "escalated"]
    false_acc = [o for o in outcomes if o["result"] == "false_accept"]
    n = len(outcomes)
    k = len(recovered)
    lo, hi = clopper_pearson(k, n) if n else (0.0, 0.0)

    lat = sorted(o["recovery_ms"] for o in recovered)
    att = [o["attempts"] for o in recovered]

    report = {
        "header": header,
        "threshold": thr,
        "frames_total": len(recs),
        "frames_duplicate_hash": dup,
        "degraded_frames": len(deg_h),
        "degraded_duplicate_hash": deg_dup,
        "pilot": {
            "n_nominal": len(pilot_nom), "n_degraded": len(pilot_deg),
            "nominal_q_min": min(nom_q) if nom_q else None,
            "nominal_q_median": statistics.median(nom_q) if nom_q else None,
            "nominal_q_max": max(nom_q) if nom_q else None,
            "degraded_q_min": min(r["q"] for r in pilot_deg) if pilot_deg else None,
            "degraded_q_median": statistics.median([r["q"] for r in pilot_deg]) if pilot_deg else None,
            "degraded_q_max": max(r["q"] for r in pilot_deg) if pilot_deg else None,
            "nominal_mean_luma_median": statistics.median(nom_mean) if nom_mean else None,
            "degraded_mean_luma_median": statistics.median(deg_mean) if deg_mean else None,
        },
        "trials": {
            "n": n, "recovered": k, "escalated": len(escalated),
            "false_accept": len(false_acc),
            "recovery_probability": k / n if n else None,
            "recovery_ci95_clopper_pearson": [lo, hi],
            "attempts_1": sum(1 for a in att if a == 1),
            "attempts_2": sum(1 for a in att if a == 2),
            "recovery_ms_median": statistics.median(lat) if lat else None,
            "recovery_ms_min": min(lat) if lat else None,
            "recovery_ms_max": max(lat) if lat else None,
        },
        "frozen_threshold_transfer": {
            "frozen_q_min": FROZEN,
            "nominal_pilot_passing_frozen": nom_pass_frozen,
            "nominal_pilot_n": len(nom_q),
            "recapture_frames_passing_frozen": rec_pass_frozen,
            "recapture_frames_n": len(rec_q),
        },
        "timing_us": {
            "capture_median": statistics.median([r["us_capture"] for r in recs if "us_capture" in r]),
            "score_median": statistics.median([r["us_score"] for r in recs if "us_score" in r]),
        },
    }
    (RES / "recapture_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("=== falsification checks ===")
    print(f"frames total / duplicate hashes      : {len(recs)} / {dup}"
          f"   {'OK' if dup == 0 else '*** STALE BUFFER SUSPECTED ***'}")
    print(f"degraded frames / duplicate hashes   : {len(deg_h)} / {deg_dup}"
          f"   {'OK' if deg_dup == 0 else '*** NOT SENSOR OUTPUT ***'}")
    # 注意: 輝度が落ちてハッシュが全て異なることが示すのは
    # 「実センサ読み出しである」ことまで. 劣化は露光をセンサに命令して作っているので,
    # 光学的劣化そのものではなく, その代理である. ここを「optical」と書かない.
    print(f"median luminance nominal vs degraded : "
          f"{statistics.median(nom_mean):.2f} vs {statistics.median(deg_mean):.2f}"
          f"   {'OK (live readout, commanded at sensor)' if statistics.median(deg_mean) < statistics.median(nom_mean) else '*** NO LUMINANCE DROP ***'}")
    print()
    print("=== pilot (threshold selection set) ===")
    print(f"nominal  n={len(pilot_nom):2d}  q min/med/max = "
          f"{min(nom_q):.6f} / {statistics.median(nom_q):.6f} / {max(nom_q):.6f}")
    dq = [r["q"] for r in pilot_deg]
    print(f"degraded n={len(pilot_deg):2d}  q min/med/max = "
          f"{min(dq):.6f} / {statistics.median(dq):.6f} / {max(dq):.6f}")
    print(f"frozen q_min={FROZEN}  -> selected on device = {thr.get('selected')} "
          f"(Youden J = {thr.get('youden_j')})")
    print(f"nominal pilot frames passing the FROZEN threshold: {nom_pass_frozen}/{len(nom_q)}")
    print()
    print("=== closed-loop trials ===")
    print(f"trials={n}  recovered={k}  escalated={len(escalated)}  false_accept={len(false_acc)}")
    print(f"recovery probability = {k}/{n} = {k/n:.4f}, 95% CI [{lo:.4f}, {hi:.4f}]")
    print(f"attempts: 1 -> {report['trials']['attempts_1']}, 2 -> {report['trials']['attempts_2']}")
    print(f"reject->accept latency ms: median {report['trials']['recovery_ms_median']}, "
          f"range [{report['trials']['recovery_ms_min']}, {report['trials']['recovery_ms_max']}]")
    print(f"on-device: capture median {report['timing_us']['capture_median']} us, "
          f"q median {report['timing_us']['score_median']} us")
    print(f"\nwrote {RES / 'recapture_report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
