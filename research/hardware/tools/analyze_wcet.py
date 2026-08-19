#!/usr/bin/env python3
"""E16 -- 監督判断経路の実行時間を, 実機の生ログから再計算する.

原稿が「WCET は未確立」と書いてきた項目に対して, ここで決めたいのは
1つの数ではなく順序である:

  1. 実行時間は入力に依存するか.  依存するなら, 観測した最大値は入力集合の
     性質であって経路の性質ではない.  この場合 "measured max" を WCET と
     呼ぶのは誤りになる.
  2. 依存するとして, その原因は算術の選択 (double か float か) か.
  3. 判断経路のうち締切を決めているのは採点段か撮像段か.
  4. 締切監視は実装できるか. できるとして, 検出方式ごとに何が違うか.

いずれも既存成果物 (recapture3_raw.txt の us_score, parity_device_raw.txt の
us_double/us_float) が示唆していたが, n=1 か交絡ありだった.  ここは統制した
入力での測り直しである.

入力:  results/e16dep_raw.txt  e16cap_raw.txt  e16int_raw.txt
       e16wdg_raw.txt  e16wdghw_raw.txt
       (参考として results/recapture3_raw.txt, results/parity_device_raw.txt)
出力:  results/wcet_report.json  + 標準出力の要約
"""

import json
import os
import re
import statistics as st
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(os.path.dirname(HERE), "results")


def read(name):
    p = os.path.join(RES, name)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


def summarize(vals):
    """1つの計測列を要約する.  spread_pct は中央値に対する (max-min)."""
    if not vals:
        return None
    med = st.median(vals)
    return {
        "n": len(vals),
        "min": min(vals),
        "median": med,
        "max": max(vals),
        "mean": round(st.mean(vals), 1),
        "sd": round(st.pstdev(vals), 1) if len(vals) > 1 else 0.0,
        "spread_pct": round(100.0 * (max(vals) - min(vals)) / med, 4) if med else None,
    }


# --------------------------------------------------------------- Arm A
def arm_dep(txt):
    """入力依存性.

    rep ごとのノイズと入力ごとの差を混ぜないため, まず入力ごとに中央値を取り,
    その**中央値の広がり**を入力依存性とする.  rep 内の広がりは別に出して,
    「入力差がノイズより大きいか」を比較できるようにする.
    """
    if not txt:
        return None
    pat = re.compile(
        r"DEP src=(\S+) name=(\S+) rep=(\d+) hash=([0-9A-Fa-f]+) clip_cnt=(\d+) "
        r"dK=([0-9a-f]{16}) dV=([0-9a-f]{16}) dC=([0-9a-f]{16}) dQ=([0-9a-f]{16}) "
        r"fQ=([0-9a-f]{8}) us_double=(\d+) us_float=(\d+)"
    )
    by = {}
    hashes = {}
    for m in pat.finditer(txt):
        src, name, _rep, h, cc, dK, dV, dC, dQ, fQ, ud, uf = m.groups()
        key = (src, name)
        by.setdefault(key, {
            "double": [], "float": [], "clip_cnt": int(cc),
            # 浮動小数はビット列で受け取り, ホスト側で復元する.  組込 printf の
            # 実装差に結論を依存させないための約束 (E1 と同じ).
            "K": struct.unpack(">d", bytes.fromhex(dK))[0],
            "V": struct.unpack(">d", bytes.fromhex(dV))[0],
            "C": struct.unpack(">d", bytes.fromhex(dC))[0],
            "Q": struct.unpack(">d", bytes.fromhex(dQ))[0],
            "fQ": struct.unpack(">f", bytes.fromhex(fQ))[0],
        })
        by[key]["double"].append(int(ud))
        by[key]["float"].append(int(uf))
        hashes.setdefault(key, set()).add(h)
    if not by:
        return None

    inputs = []
    for (src, name), d in by.items():
        # 入力ハッシュが1つでないなら, 同じ名前で違うバッファを測っている.
        # 黙って平均すると意味が壊れるので, 事実として残す.
        inputs.append({
            "src": src,
            "name": name,
            "input_hash_unique": len(hashes[(src, name)]) == 1,
            "clip_cnt": d["clip_cnt"],
            "lap_var": d["V"], "rms_contrast": d["C"],
            "clip_frac": d["K"], "q": d["Q"], "q_float": d["fQ"],
            "double": summarize(d["double"]),
            "float": summarize(d["float"]),
        })
    inputs.sort(key=lambda r: r["double"]["median"])

    out = {"inputs": inputs}
    for path in ("double", "float"):
        meds = [r[path]["median"] for r in inputs]
        # rep 内の広がりの中央値 = 同一入力を繰り返したときの揺れ
        rep_spreads = [r[path]["max"] - r[path]["min"] for r in inputs]
        lo = min(inputs, key=lambda r: r[path]["median"])
        hi = max(inputs, key=lambda r: r[path]["median"])
        out[path] = {
            "across_inputs": summarize(meds),
            "within_input_range_median_us": st.median(rep_spreads),
            "observed_max_us": max(r[path]["max"] for r in inputs),
            "observed_min_us": min(r[path]["min"] for r in inputs),
            "fastest_input": lo["name"],
            "slowest_input": hi["name"],
            "input_effect_us": hi[path]["median"] - lo[path]["median"],
        }
        # 入力差がrep内の揺れの何倍か. 1 を大きく超えれば「入力依存」と言える.
        rs = st.median(rep_spreads)
        out[path]["input_effect_over_rep_noise"] = (
            round(out[path]["input_effect_us"] / rs, 1) if rs else None
        )
    if out["float"]["across_inputs"]["median"]:
        out["double_over_float_ratio"] = round(
            out["double"]["across_inputs"]["median"] / out["float"]["across_inputs"]["median"], 3
        )
    return out


# --------------------------------------------------------------- Arm B
def arm_cap(txt):
    """撮像段.  冷えた1回目と定常を分ける."""
    if not txt:
        return None
    if "VOID" in txt:
        return {"void": True,
                "reason": re.search(r"VOID reason=(\S+)", txt).group(1)}
    rows = re.findall(
        r"CAP i=(\d+) avail=(\d+) hash=([0-9A-Fa-f]+) us_capture=(\d+) us_crop=(\d+)", txt)
    if not rows:
        return None
    caps = [int(r[3]) for r in rows]
    crops = [int(r[4]) for r in rows if int(r[4]) > 0]
    hashes = [r[2] for r in rows]
    beg = re.search(r"us_begin=(\d+)", txt)
    return {
        "n": len(rows),
        "unavailable": sum(1 for r in rows if r[1] == "0"),
        # 同一ハッシュの連続はセンサが定数バッファを返した証拠になる (既知の罠).
        "distinct_frame_hashes": len(set(hashes)),
        "us_begin": int(beg.group(1)) if beg else None,
        "capture_all": summarize(caps),
        "capture_first": caps[0],
        "capture_steady": summarize(caps[1:]) if len(caps) > 1 else None,
        "crop": summarize(crops) if crops else None,
    }


# --------------------------------------------------------------- Arm C
def arm_int(txt):
    if not txt:
        return None
    out = {}
    for env in ("quiet", "stream"):
        v = [int(x) for x in re.findall(r"INT env=%s rep=\d+ us_double=(\d+)" % env, txt)]
        out[env] = summarize(v) if v else None
    if out.get("quiet") and out.get("stream"):
        out["stream_over_quiet_median"] = round(
            out["stream"]["median"] / out["quiet"]["median"], 4)
        out["stream_max_over_quiet_max"] = round(
            out["stream"]["max"] / out["quiet"]["max"], 4)
    out["camera_ok"] = "VOID" not in txt
    return out


# --------------------------------------------------------------- Arm D
def arm_wdg(txt, hwtxt):
    if not txt:
        return None
    out = {}
    b = re.search(r"budget_us=(\d+)", txt)
    o = re.search(r"overrun_passes=(\d+)", txt)
    out["budget_us"] = int(b.group(1)) if b else None
    out["overrun_passes"] = int(o.group(1)) if o else None

    ovh = re.findall(r"WDGOVH rep=\d+ us_plain=(\d+) us_ckpt=(\d+) ckpt_completed=(\d+)", txt)
    if ovh:
        plain = [int(a) for a, _, _ in ovh]
        ckpt = [int(b_) for _, b_, _ in ovh]
        out["checkpoint_overhead"] = {
            "plain": summarize(plain),
            "ckpt": summarize(ckpt),
            "overhead_us_median": st.median(ckpt) - st.median(plain),
            "overhead_pct_median": round(
                100.0 * (st.median(ckpt) - st.median(plain)) / st.median(plain), 3),
            "all_completed": all(c == "1" for _, _, c in ovh),
        }

    post = re.findall(
        r"WDGPOST rep=\d+ us_elapsed=(\d+) deadline_miss=(\d+) us_late=(\d+) verdict=(\S+)", txt)
    if post:
        late = [int(x[2]) for x in post]
        out["post"] = {
            "n": len(post),
            "detected": sum(1 for x in post if x[1] == "1"),
            "capture_fail": sum(1 for x in post if x[3] == "CAPTURE_FAIL"),
            "elapsed": summarize([int(x[0]) for x in post]),
            # post 方式の代償: 検出した時点で既にこれだけ締切を過ぎている.
            "us_late_past_deadline": summarize(late),
        }

    ck = re.findall(
        r"WDGCKPT rep=\d+ us_elapsed=(\d+) aborted_at_row=(-?\d+) us_over_budget=(\d+) verdict=(\S+)", txt)
    if ck:
        out["ckpt"] = {
            "n": len(ck),
            "capture_fail": sum(1 for x in ck if x[3] == "CAPTURE_FAIL"),
            "accepted": sum(1 for x in ck if x[3] == "ACCEPT"),
            "elapsed": summarize([int(x[0]) for x in ck]),
            # ckpt 方式の代償: 検査は行境界でしか走らないので, 予算をこれだけ超える.
            "us_over_budget": summarize([int(x[2]) for x in ck]),
            "abort_rows": sorted(set(int(x[1]) for x in ck)),
        }

    if out.get("post") and out.get("ckpt"):
        pl = out["post"]["us_late_past_deadline"]["max"]
        cl = out["ckpt"]["us_over_budget"]["max"]
        out["worst_overshoot_us"] = {"post": pl, "ckpt": cl,
                                     "ckpt_better_by": pl - cl}

    if hwtxt:
        out["hw"] = {
            "survived": "survived=1" in hwtxt,
            "rebooted": "#HOST_rebooted=1" in hwtxt,
            "budget_ms": int(re.search(r"budget_ms=(\d+)", hwtxt).group(1))
            if re.search(r"budget_ms=(\d+)", hwtxt) else None,
        }
    return out


# ------------------------------------------------------- 既存成果物との突合
def legacy():
    """先行実験のログから同じ量を取り直す.  E16 の結論が既存の測定と整合するか
    (あるいは既存の測定を訂正するのか) を, 同じ表の中で見えるようにする."""
    out = {}
    t = read("recapture3_raw.txt")
    if t:
        blocks = re.findall(
            r"REC tag=\S+ arm=\S+ i=\d+ attempt=\d+ phase=(\S+)(.*?)us_score=(\d+)",
            t, re.S)
        sc = [int(b[2]) for b in blocks]
        by_phase = {}
        for ph, _, us in blocks:
            by_phase.setdefault(ph, []).append(int(us))
        out["recapture3_us_score"] = summarize(sc)
        out["recapture3_by_phase"] = {k: summarize(v) for k, v in sorted(by_phase.items())}
        cap = [int(x) for x in re.findall(r"us_capture=(\d+)", t)]
        out["recapture3_us_capture"] = summarize(cap)
    t = read("parity_device_raw.txt")
    if t:
        rows = re.findall(r"FX name=(\S+) w=(\d+) h=(\d+).*?us_double=(\d+) us_float=(\d+)", t)
        big = [(r[0], int(r[3]), int(r[4])) for r in rows if r[1] == "227"]
        if big:
            out["parity_227_double"] = summarize([b[1] for b in big])
            out["parity_227_float"] = summarize([b[2] for b in big])
    return out


def main():
    rep = {
        "experiment": "E16",
        "what": "worst-case execution time of the supervisory decision path",
        "target": "Sony Spresense CXD5602 / Cortex-M4F, Spresense core 3.4.5",
        "caveat": (
            "Measurement-based timing analysis. An observed maximum over the "
            "inputs exercised here is not a proof of a worst-case bound; no "
            "static analysis of the binary was performed and no interference "
            "model is claimed. What is established is the ordering: whether "
            "execution time depends on the input at all, which arithmetic "
            "choice causes it, which stage dominates, and what deadline "
            "enforcement costs."
        ),
        "arm_A_input_dependence": arm_dep(read("e16dep_raw.txt")),
        "arm_B_capture": arm_cap(read("e16cap_raw.txt")),
        "arm_C_interference": arm_int(read("e16int_raw.txt")),
        "arm_D_deadline": arm_wdg(read("e16wdg_raw.txt"), read("e16wdghw_raw.txt")),
        "legacy_recomputed": legacy(),
    }

    outp = os.path.join(RES, "wcet_report.json")
    with open(outp, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2, ensure_ascii=False)

    # ---------------------------------------------------------- 要約
    print("=" * 74)
    print("E16 -- WCET of the supervisory decision path")
    print("=" * 74)

    a = rep["arm_A_input_dependence"]
    if a:
        print("\n[A] input dependence, 227x227 gate, per-input medians")
        for path in ("double", "float"):
            d = a[path]
            ai = d["across_inputs"]
            print("  %-6s  n_inputs=%-3d min=%8d  med=%8d  max=%8d  spread=%6.2f%%"
                  % (path, ai["n"], ai["min"], int(ai["median"]), ai["max"], ai["spread_pct"]))
            print("          slowest=%-26s fastest=%-26s"
                  % (d["slowest_input"], d["fastest_input"]))
            print("          input effect %d us = %s x the within-input rep noise (%d us)"
                  % (d["input_effect_us"], d["input_effect_over_rep_noise"],
                     d["within_input_range_median_us"]))
        if "double_over_float_ratio" in a:
            print("  double / float = %.3f x" % a["double_over_float_ratio"])

    b = rep["arm_B_capture"]
    if b and not b.get("void"):
        print("\n[B] capture stage")
        print("  n=%d  unavailable=%d  distinct_hashes=%d  us_begin=%s"
              % (b["n"], b["unavailable"], b["distinct_frame_hashes"], b["us_begin"]))
        print("  first capture   = %d us" % b["capture_first"])
        if b["unavailable"] == b["n"]:
            print("  VOID: every frame unavailable -- nothing was captured")
        elif b["capture_steady"] and b["capture_steady"]["spread_pct"] is not None:
            s = b["capture_steady"]
            print("  steady captures = min %d  med %d  max %d  (spread %.2f%%)"
                  % (s["min"], int(s["median"]), s["max"], s["spread_pct"]))
    elif b:
        print("\n[B] capture stage: VOID (%s)" % b.get("reason"))

    c = rep["arm_C_interference"]
    if c and c.get("quiet"):
        print("\n[C] interference on the gate (same input)")
        for env in ("quiet", "stream"):
            if c.get(env):
                s = c[env]
                print("  %-7s min %d  med %d  max %d" % (env, s["min"], int(s["median"]), s["max"]))
        if "stream_over_quiet_median" in c:
            print("  camera streaming inflates the median by %.2f%%, the max by %.2f%%"
                  % (100 * (c["stream_over_quiet_median"] - 1),
                     100 * (c["stream_max_over_quiet_max"] - 1)))

    d = rep["arm_D_deadline"]
    if d:
        print("\n[D] deadline enforcement (budget %s us, overrun %s extra passes)"
              % (d.get("budget_us"), d.get("overrun_passes")))
        if d.get("checkpoint_overhead"):
            o = d["checkpoint_overhead"]
            print("  in-loop deadline check costs %+d us (%.3f%%) on the nominal path"
                  % (o["overhead_us_median"], o["overhead_pct_median"]))
        if d.get("post"):
            p = d["post"]
            print("  post : detected %d/%d, but already %d-%d us past the deadline when it did"
                  % (p["detected"], p["n"], p["us_late_past_deadline"]["min"],
                     p["us_late_past_deadline"]["max"]))
        if d.get("ckpt"):
            k = d["ckpt"]
            print("  ckpt : CAPTURE_FAIL %d/%d, overshoot %d-%d us, aborted at rows %s"
                  % (k["capture_fail"], k["n"], k["us_over_budget"]["min"],
                     k["us_over_budget"]["max"], k["abort_rows"][:6]))
        if d.get("hw"):
            h = d["hw"]
            print("  hw   : budget %s ms -> survived=%s rebooted=%s (enforcement is fail-stop)"
                  % (h["budget_ms"], h["survived"], h["rebooted"]))

    lg = rep["legacy_recomputed"]
    if lg.get("recapture3_us_score"):
        s = lg["recapture3_us_score"]
        print("\n[legacy] recapture3 us_score n=%d min=%d med=%d max=%d spread=%.2f%%"
              % (s["n"], s["min"], int(s["median"]), s["max"], s["spread_pct"]))
        for ph, v in lg["recapture3_by_phase"].items():
            print("           %-28s n=%3d min=%d med=%d max=%d"
                  % (ph, v["n"], v["min"], int(v["median"]), v["max"]))
    if lg.get("parity_227_double"):
        pd, pf = lg["parity_227_double"], lg["parity_227_float"]
        print("[legacy] parity 227x227 double n=%d min=%d max=%d spread=%.2f%%"
              % (pd["n"], pd["min"], pd["max"], pd["spread_pct"]))
        print("[legacy] parity 227x227 float  n=%d min=%d max=%d spread=%.2f%%"
              % (pf["n"], pf["min"], pf["max"], pf["spread_pct"]))

    print("\nwrote %s" % outp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
