#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""露光スイープの生ログを読める形にする.

見たいのは2点だけ:
  1. 平均輝度が露光命令に追随しているか  -> setAbsoluteExposure が効いているか
  2. 同一設定の3枚でフレームハッシュが違うか -> 本物のセンサ出力か
     (同一なら未更新バッファ. それを「劣化フレーム」として測ってはいけない)
"""
from __future__ import annotations

import collections
import io
import pathlib
import re
import struct
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

RES = pathlib.Path(__file__).resolve().parent.parent / "results"


def d(h: str) -> float:
    return struct.unpack(">d", bytes.fromhex(h))[0]


LINE = re.compile(
    r"PROBE exp=(?P<exp>\S+) err=(?P<err>-?\d+) rep=(?P<rep>\d+) "
    r"mean=(?P<mean>[0-9a-f]{16}) min=(?P<min>\d+) max=(?P<max>\d+) "
    r"V=(?P<V>[0-9a-f]{16}) C=(?P<C>[0-9a-f]{16}) K=(?P<K>[0-9a-f]{16}) Q=(?P<Q>[0-9a-f]{16}) "
    r"chk=(?P<chk>[0-9A-F]+)"
)


def main() -> int:
    raw = (RES / "exposure_probe_raw.txt").read_text(encoding="utf-8", errors="replace")
    rows = []
    for m in LINE.finditer(raw):
        g = m.groupdict()
        rows.append({
            "exp": g["exp"], "err": int(g["err"]), "rep": int(g["rep"]),
            "mean": d(g["mean"]), "min": int(g["min"]), "max": int(g["max"]),
            "V": d(g["V"]), "C": d(g["C"]), "K": d(g["K"]), "Q": d(g["Q"]),
            "chk": g["chk"],
        })
    if not rows:
        print("no PROBE lines parsed")
        return 1

    by_exp: dict[str, list] = collections.OrderedDict()
    for r in rows:
        by_exp.setdefault(r["exp"], []).append(r)

    hdr = (f"{'exp':>6s} {'err':>4s} {'mean':>8s} {'min':>4s} {'max':>4s} "
           f"{'V':>10s} {'C':>9s} {'clip':>7s} {'q':>9s} {'distinct/3':>11s}")
    print(hdr)
    print("-" * len(hdr))
    for exp, rs in by_exp.items():
        chks = {r["chk"] for r in rs}
        a = rs[0]
        print(f"{exp:>6s} {a['err']:>4d} {a['mean']:8.2f} {a['min']:>4d} {a['max']:>4d} "
              f"{a['V']:10.4f} {a['C']:9.6f} {a['K']:7.4f} {a['Q']:9.6f} "
              f"{len(chks):>6d}/{len(rs):<4d}")

    print()
    frozen = [e for e, rs in by_exp.items() if len({r['chk'] for r in rs}) == 1]
    live = [e for e, rs in by_exp.items() if len({r['chk'] for r in rs}) > 1]
    print(f"identical-frame (suspect, NOT sensor output) : {frozen or 'none'}")
    print(f"distinct-frame  (real sensor output)         : {live or 'none'}")

    # 露光に輝度が追随しているか
    means = [(e, rs[0]["mean"]) for e, rs in by_exp.items() if e != "AE"]
    if means:
        print(f"\nmean luminance across exposures: "
              f"{min(m for _, m in means):.2f} .. {max(m for _, m in means):.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
