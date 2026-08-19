#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""HW-1: 実機が出した q と ホスト (cv2/numpy) の正解値を突き合わせる.

実機は浮動小数を IEEE754 のビット列 (16進) で出している. 組込 printf の
%e 実装差で結果が変わらないようにするため. ここで struct.unpack して厳密に戻す.

出力: _hardware/results/parity_report.json  (原稿に載せる数値はここからしか取らない)
"""
from __future__ import annotations

import io
import json
import math
import pathlib
import re
import struct
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

HERE = pathlib.Path(__file__).resolve().parent
HW = HERE.parent
RES = HW / "results"


def d(bits_hex: str) -> float:
    return struct.unpack(">d", bytes.fromhex(bits_hex))[0]


def f(bits_hex: str) -> float:
    return struct.unpack(">f", bytes.fromhex(bits_hex))[0]


LINE = re.compile(
    r"FX name=(?P<name>\S+) w=(?P<w>\d+) h=(?P<h>\d+) "
    r"dV=(?P<dV>[0-9a-f]{16}) dC=(?P<dC>[0-9a-f]{16}) dK=(?P<dK>[0-9a-f]{16}) dQ=(?P<dQ>[0-9a-f]{16}) "
    r"fV=(?P<fV>[0-9a-f]{8}) fC=(?P<fC>[0-9a-f]{8}) fK=(?P<fK>[0-9a-f]{8}) fQ=(?P<fQ>[0-9a-f]{8}) "
    r"us_double=(?P<usd>\d+) us_float=(?P<usf>\d+)"
)


def rel(a: float, b: float) -> float:
    """相対差. 両方 0 のときだけ 0, 片方 0 なら絶対差を返す (0 除算を作らない)."""
    if a == b:
        return 0.0
    den = max(abs(a), abs(b))
    return abs(a - b) / den if den > 0 else abs(a - b)


def main() -> int:
    exp = json.loads((RES / "parity_expected.json").read_text(encoding="utf-8"))
    by_name = {x["name"]: x for x in exp["fixtures"]}

    raw = (RES / "parity_device_raw.txt").read_text(encoding="utf-8", errors="replace")

    rows = []
    for m in LINE.finditer(raw):
        g = m.groupdict()
        e = by_name[g["name"]]
        dev = {"lap_var": d(g["dV"]), "rms_contrast": d(g["dC"]),
               "clip_frac": d(g["dK"]), "q_image": d(g["dQ"])}
        devf = {"lap_var": f(g["fV"]), "rms_contrast": f(g["fC"]),
                "clip_frac": f(g["fK"]), "q_image": f(g["fQ"])}
        rows.append({
            "name": g["name"],
            "kind": e["kind"],
            "uid": e.get("uid"),
            "condition": e.get("condition"),
            "w": int(g["w"]), "h": int(g["h"]),
            "host": {k: e[k] for k in ("lap_var", "rms_contrast", "clip_frac", "q_image")},
            "device_double": dev,
            "device_float": devf,
            "abs_dq_double": abs(dev["q_image"] - e["q_image"]),
            "abs_dq_float": abs(devf["q_image"] - e["q_image"]),
            "rel_dV_double": rel(dev["lap_var"], e["lap_var"]),
            "rel_dC_double": rel(dev["rms_contrast"], e["rms_contrast"]),
            "rel_dV_float": rel(devf["lap_var"], e["lap_var"]),
            "us_double": int(g["usd"]),
            "us_float": int(g["usf"]),
        })

    if not rows:
        print("no FX lines parsed -- check parity_device_raw.txt")
        return 1

    golden = [r for r in rows if r["kind"] == "golden"]
    data = [r for r in rows if r["kind"] == "dataset"]

    # golden は手計算できる値なので, ここが合わないと以降の比較に意味がない.
    golden_exact = all(r["abs_dq_double"] == 0.0 for r in golden)

    max_dq_d = max(r["abs_dq_double"] for r in rows)
    max_dq_f = max(r["abs_dq_float"] for r in rows)
    max_dq_d_data = max(r["abs_dq_double"] for r in data)
    max_dq_f_data = max(r["abs_dq_float"] for r in data)

    # q_min=0.98 をまたぐ判定が反転したものがあるか (これが実務上の唯一の関心事)
    QMIN = exp["q_min"]
    flips_d = [r["name"] for r in rows
               if (r["host"]["q_image"] < QMIN) != (r["device_double"]["q_image"] < QMIN)]
    flips_f = [r["name"] for r in rows
               if (r["host"]["q_image"] < QMIN) != (r["device_float"]["q_image"] < QMIN)]

    us_d = [r["us_double"] for r in data]
    us_f = [r["us_float"] for r in data]

    report = {
        "fixtures": len(rows),
        "golden": len(golden),
        "dataset": len(data),
        "golden_bit_exact_double": golden_exact,
        "q_min": QMIN,
        "max_abs_dq_double_all": max_dq_d,
        "max_abs_dq_float_all": max_dq_f,
        "max_abs_dq_double_dataset": max_dq_d_data,
        "max_abs_dq_float_dataset": max_dq_f_data,
        "gate_decision_flips_double": flips_d,
        "gate_decision_flips_float": flips_f,
        "median_us_double_227": sorted(us_d)[len(us_d) // 2],
        "median_us_float_227": sorted(us_f)[len(us_f) // 2],
        "rows": rows,
        "provenance": {
            "device": "Sony Spresense CXD5602 (ARM Cortex-M4F), Spresense Arduino core 3.4.5, "
                      "gcc-arm-none-eabi 9.2.1",
            "host": f"OpenCV {exp['opencv']}, NumPy {exp['numpy']}, float64",
            "input": "identical decoded 8-bit grayscale byte arrays compiled into the firmware; "
                     "no image decoder is compared",
        },
    }
    (RES / "parity_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"fixtures            : {len(rows)}  (golden {len(golden)}, dataset {len(data)})")
    print(f"golden bit-exact    : {golden_exact}")
    print()
    hdr = f"{'fixture':34s} {'host q':>12s} {'dev q (f64)':>14s} {'|dq| f64':>10s} {'|dq| f32':>10s}"
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        print(f"{r['name']:34s} {r['host']['q_image']:12.9f} "
              f"{r['device_double']['q_image']:14.9f} "
              f"{r['abs_dq_double']:10.3e} {r['abs_dq_float']:10.3e}")
    print()
    print(f"max |dq| double (all / dataset) : {max_dq_d:.3e} / {max_dq_d_data:.3e}")
    print(f"max |dq| float  (all / dataset) : {max_dq_f:.3e} / {max_dq_f_data:.3e}")
    print(f"gate flips at q_min={QMIN}      : double {flips_d or 'none'}, float {flips_f or 'none'}")
    print(f"median on-device time (227x227) : double {report['median_us_double_227']} us, "
          f"float {report['median_us_float_227']} us")
    print(f"\nwrote {RES / 'parity_report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
