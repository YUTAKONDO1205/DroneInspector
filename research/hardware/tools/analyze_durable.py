#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E13 -- reduce the durability runs to one report, with their checks.

E10 established that completed 1 KB writes verify by read-back CRC and that a
watchdog reset mid-write leaves nothing behind.  Three things it could not say,
and this experiment measures:

  image payloads   1 KB is not what an inspection evidence store holds.  Real
                   camera JPEGs are written and read back at three capture
                   resolutions, so the per-record write window is measured on
                   the payload that actually ships.
  endurance        E10 exercised 600 cycles.  That bounds nothing beyond 600.
  loss of power    a watchdog reset stops execution; it does not remove rail
                   voltage during a flash program cycle.  Here a human pulls the
                   USB cable while the commit loop is running, and the surviving
                   state is classified after the board reboots.

The classification is the point of the power-cut arm.  For an evidence store the
worst outcome is not losing a record, it is keeping a record that looks whole and
is not.  So a record carries its own header (magic, seq, length, payload CRC) and
the post-reboot verdict separates:

  absent / header_short / bad_magic   nothing usable survived      (safe)
  payload_short / crc_mismatch        an openable but wrong record (dangerous)
  valid                               a complete record            (safe)

and, separately, whether the record and the journal that indexes it disagree --
a torn commit across two files, which is invisible to a single-file check:

  consistent      index names the record that is there
  orphan_record   the record survived, the index that names it did not
  dangling_index  the index names a record that is no longer there
  stale_index     the index names an earlier record than the one present
  both_absent     nothing survived; nothing to disagree

The write-cost model is fitted on the CAMERA arms only (4.5 / 22 / 98 KB) and
then extrapolated down to 1 KB, where two independent measurements exist: this
experiment's own endurance arm, and E10's earlier run under different firmware.
Fitting on the 1 KB point too would make that an interpolation and prove nothing.

Checks
  D1  every camera-JPEG write verified by read-back CRC
  D2  every camera frame distinct (no stale non-sensor buffer counted as a write)
  D3  stored bytes == JPEG bytes for every record (whole payload, not a prefix)
  D4  endurance run completed with no CRC failure and no failure onset
  D5  the camera-fitted cost model extrapolates to both independent 1 KB points
  P1  the filesystem remounts after every real power cut
  P2  no power cut left an openable-but-wrong record
  P3  torn multi-file commits are counted, not assumed absent

Usage
    python _hardware\tools\analyze_durable.py
"""

from __future__ import annotations

import json
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
R = PKG / "_hardware" / "results"

CAM_RE = re.compile(
    r"CAMREC c=(\d+) jpeg_bytes=(\d+) stored_bytes=(\d+) hash=([0-9A-Fa-f]+) "
    r"ok=(\d) fk=(\d+) us_write=(\d+) us_read=(\d+)")


def kvs(path: Path) -> dict:
    d: dict = {}
    if not path.exists():
        return d
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^﻿?(\w+)=(-?\d+)\s*$", line.strip())
        if m:
            d.setdefault(m.group(1), int(m.group(2)))
            continue
        m2 = re.match(r"^﻿?(\w+)=(\S+)\s*$", line.strip())
        if m2:
            d.setdefault(m2.group(1), m2.group(2))
    return d


def cam_arm(path: Path) -> dict | None:
    if not path.exists():
        return None
    txt = path.read_text(encoding="utf-8", errors="replace")
    recs = [{"c": int(m[0]), "jpeg_bytes": int(m[1]), "stored_bytes": int(m[2]),
             "hash": m[3].upper(), "ok": int(m[4]), "fk": int(m[5]),
             "us_write": int(m[6]), "us_read": int(m[7])}
            for m in CAM_RE.findall(txt)]
    if not recs:
        return None
    d = kvs(path)
    d["records"] = recs
    d["n_records"] = len(recs)
    d["distinct_hashes"] = len({r["hash"] for r in recs})
    d["truncated"] = sum(1 for r in recs if r["stored_bytes"] != r["jpeg_bytes"])
    d["us_write_median"] = statistics.median(r["us_write"] for r in recs)
    d["us_read_median"] = statistics.median(r["us_read"] for r in recs)
    return d


def fit_affine(points: list[tuple[float, float]]) -> tuple[float, float]:
    """least squares y = a + b x -- 固定費と1バイトあたりの費用を分ける."""
    n = len(points)
    sx = sum(p[0] for p in points)
    sy = sum(p[1] for p in points)
    sxx = sum(p[0] * p[0] for p in points)
    sxy = sum(p[0] * p[1] for p in points)
    den = n * sxx - sx * sx
    b = (n * sxy - sx * sy) / den
    a = (sy - b * sx) / n
    return a, b


def parse_power(path: Path) -> dict:
    """power_cut.ps1 のログを試行単位に切り分ける.

    1試行 = #TRIALCHK ... #E13CHK_END までの判定 + その後の #LASTPHASE.
    判定は「直前の試行の切断が何を残したか」なので, TRIALCHK n の中身は
    試行 n-1 の結果であることに注意する (最後の final がいちばん新しい)."""
    if not path.exists():
        return {}
    lines = [l.rstrip("\n") for l in
             path.read_text(encoding="utf-8", errors="replace").splitlines()]
    blocks: list[dict] = []
    cur: dict | None = None
    phases: list[str] = []
    for line in lines:
        s = line.strip().lstrip("﻿")
        if s.startswith("#TRIALCHK"):
            cur = {"label": s.split(None, 1)[1] if " " in s else "?", "kv": {}}
            continue
        if cur is not None:
            m = re.match(r"^(\w+)=(\S+)$", s)
            if m:
                v = m.group(2)
                cur["kv"][m.group(1)] = int(v) if re.fullmatch(r"-?\d+", v) else v
            if "#E13CHK_END" in s:
                blocks.append(cur)
                cur = None
            continue
        if s.startswith("#LASTPHASE"):
            phases.append(s.split(None, 1)[1] if " " in s else "unknown")
    return {"checks": blocks, "cut_phases": phases}


def main() -> int:
    checks: list[dict] = []

    def check(name, ok, detail):
        checks.append({"name": name, "pass": bool(ok), "detail": detail})
        print(f"  [{'ok  ' if ok else 'FAIL'}] {name}: {detail}")
        return ok

    # ------------------------------------------------------- image payloads
    print("[E13 image payloads: real camera JPEG]")
    cams = {}
    for res in ("320x240", "640x480", "1280x960"):
        a = cam_arm(R / f"e13cam_{res}_raw.txt")
        if a:
            cams[res] = a
            print(f"  {res:9s} n={a['n_records']:3d} "
                  f"jpeg {a['jpeg_min']:6d}-{a['jpeg_max']:6d} B "
                  f"(mean {a['jpeg_mean']:6d}) "
                  f"write {a['us_write_median'] / 1000:7.1f} ms "
                  f"read {a['us_read_median'] / 1000:6.1f} ms "
                  f"ok={a['ok']} crc_fail={a['crc_fail']} "
                  f"distinct_hashes={a['distinct_hashes']}/{a['n_records']}")

    total_cam = sum(a["n_records"] for a in cams.values())
    fails = sum(a["open_fail"] + a["write_fail"] + a["read_fail"]
                + a["short_fail"] + a["crc_fail"] for a in cams.values())
    check("D1 every camera-JPEG write verified by read-back CRC",
          bool(cams) and fails == 0,
          f"{total_cam} JPEGs across {len(cams)} capture resolutions, "
          f"{fails} failures")
    nd = [(k, a["distinct_hashes"], a["n_records"]) for k, a in cams.items()
          if a["distinct_hashes"] != a["n_records"]]
    check("D2 every camera frame distinct", bool(cams) and not nd,
          "no repeated frame hash" if not nd else f"repeats: {nd}")
    tr = [(k, a["truncated"]) for k, a in cams.items() if a["truncated"]]
    check("D3 stored bytes == JPEG bytes for every record",
          bool(cams) and not tr,
          "whole payload stored" if not tr else f"truncated: {tr}")

    # ------------------------------------------------------------ endurance
    print("\n[E13 endurance]")
    end = kvs(R / "e13end_1k_raw.txt")
    if end:
        print(f"  cycles={end.get('cycles')} bytes={end.get('bytes')} "
              f"ok={end.get('ok')} crc_fail={end.get('crc_fail')} "
              f"write_fail={end.get('write_fail')} "
              f"first_fail_at={end.get('first_fail_at')}")
        print(f"  per-record write+close: "
              f"{end.get('us_write_min', 0) / 1000:.1f} / "
              f"{end.get('us_write_mean', 0) / 1000:.1f} / "
              f"{end.get('us_write_max', 0) / 1000:.1f} ms (min/mean/max)")
    check("D4 endurance run completed with no failure",
          bool(end) and end.get("ok") == end.get("cycles")
          and end.get("first_fail_at") == -1,
          f"{end.get('ok', 0)} of {end.get('cycles', 0)} cycles verified, "
          f"first failure at {end.get('first_fail_at', 'n/a')}")

    # ------------------------------------- write cost as a function of size
    #
    # フィットには**カメラ側の3点だけ**を使う (4.5 / 22 / 98 KB). 1 KB を
    # フィットに入れてしまうと, 1 KB の「予測」がほぼ内挿になり, 外挿として
    # 検証したことにならない. 1 KB は 2 つの独立な実測 (E13 の耐久アームと,
    # 別ファームウェアで走った E10) と突き合わせる外挿点として残す.
    pts = [(float(a["jpeg_mean"]), float(a["us_write_median"]))
           for a in cams.values()]
    fit = None
    preds: dict = {}
    if len(pts) >= 3:
        a0, b0 = fit_affine(pts)
        fit = {"fixed_us": a0, "per_byte_us": b0,
               "fitted_on": "camera arms only",
               "points": [{"bytes": p[0], "us": p[1]} for p in pts]}
        pred1k = a0 + b0 * 1024.0
        fit["predicted_1024B_us"] = pred1k
        print(f"\n  write cost = {a0 / 1000:.1f} ms + {b0:.4f} us/B "
              f"({1e6 / b0 / 1024:.0f} KiB/s marginal), fitted on "
              f"{len(pts)} camera points only")
        print(f"  extrapolated to 1 KB: {pred1k / 1000:.1f} ms")
        if end:
            m = float(end["us_write_mean"])
            preds["E13_endurance_1k"] = {"measured_us": m, "predicted_us": pred1k,
                                         "rel_err": abs(pred1k - m) / m}
            print(f"    vs E13 endurance arm (same firmware): "
                  f"{m / 1000:.1f} ms measured -> "
                  f"{100 * preds['E13_endurance_1k']['rel_err']:.1f}% off")
        sr = R / "store_report.json"
        if sr.exists():
            j = json.loads(sr.read_text(encoding="utf-8"))
            m = j.get("mean_write_us")
            if m:
                preds["E10_1k"] = {"measured_us": m, "predicted_us": pred1k,
                                   "rel_err": abs(pred1k - m) / m}
                print(f"    vs E10 (different firmware, earlier run): "
                      f"{m / 1000:.1f} ms measured -> "
                      f"{100 * preds['E10_1k']['rel_err']:.1f}% off")
        if fit and pred1k:
            print(f"  => the 1 KB record E10 timed is "
                  f"{100 * a0 / pred1k:.0f}% fixed filesystem cost")
    check("D5 the image-payload cost model extrapolates to both independent "
          "1 KB measurements",
          bool(preds) and all(v["rel_err"] < 0.10 for v in preds.values()),
          "no 1 KB point available" if not preds
          else ", ".join(f"{k}: {100 * v['rel_err']:.1f}%"
                         for k, v in preds.items()))

    # ---------------------------------------------------------- power cuts
    print("\n[E13 real loss of rail voltage]")
    pw_arms = {}
    for tag in ("1k", "img"):
        p = parse_power(R / f"e13pwr_{tag}_raw.txt")
        if p.get("checks"):
            pw_arms[tag] = p
    verdicts: list[str] = []
    index_states: list[str] = []
    mounted_all = True

    def index_state(kv: dict) -> str:
        """レコードと, それを指すジャーナル (索引) の整合を分類する.

        1ファイルの健全性 (verdict) だけを見ると, **2ファイルにまたがる
        コミットが裂けた**ことを見落とす. 証拠ストアでは索引と本体の
        不一致こそが監査の穴になるので, 別軸として数える."""
        has_rec = str(kv.get("verdict")) == "valid"
        rseq = kv.get("record_seq")
        jseq = kv.get("journal_seq")
        if not has_rec and jseq is None:
            return "both_absent"        # 何も残らない. 裂けていない
        if not has_rec and jseq is not None:
            return "dangling_index"     # 索引だけ残り, 指す先が無い
        if has_rec and jseq is None:
            return "orphan_record"      # 本体だけ残り, 索引が無い
        if jseq == rseq:
            return "consistent"
        return "stale_index"            # 索引が古い記録を指す

    for tag, p in pw_arms.items():
        # 最初の TRIALCHK は「切断前の初期状態」なので集計から外す.
        after = p["checks"][1:]
        for b in after:
            v = str(b["kv"].get("verdict", "?"))
            verdicts.append(v)
            index_states.append(index_state(b["kv"]))
            if b["kv"].get("fs_mounted") != 1:
                mounted_all = False
        print(f"  arm {tag}: {len(after)} cuts")
        print(f"    verdicts     = {[str(b['kv'].get('verdict')) for b in after]}")
        print(f"    index states = {[index_state(b['kv']) for b in after]}")
        # #LASTPHASE はホストが最後に受け取れた行から作った目安であって,
        # 切断点そのものではない. ケーブルを抜くとドライバのバッファに
        # 残っていた行は失われるので, 実際の切断点はこれより後になりうる.
        # 権威は再起動後の判定であって, この目安ではない.
        print(f"    last-seen phase (host-side, lags the true cut point) = "
              f"{p.get('cut_phases')}")

    torn = sum(1 for s in index_states
               if s in ("dangling_index", "orphan_record", "stale_index"))
    dangerous = [v for v in verdicts if v in ("crc_mismatch", "payload_short")]
    check("P1 filesystem remounts after every real power cut",
          bool(verdicts) and mounted_all,
          f"{len(verdicts)} cuts, all remounted" if verdicts else "no cuts recorded")
    check("P2 no power cut left an openable-but-wrong record",
          bool(verdicts) and not dangerous,
          f"{len(verdicts)} cuts, {len(dangerous)} openable-but-wrong")
    tally = {s: index_states.count(s) for s in sorted(set(index_states))}
    check("P3 torn multi-file commits counted",
          bool(verdicts),
          f"{torn} of {len(verdicts)} cuts left record and index disagreeing "
          f"{tally}")

    report = {
        "experiment": "E13 evidence-store durability: image payloads, extended "
                      "endurance, and real loss of rail voltage",
        "medium": "on-board SPI-Flash, SmartFS, mount /mnt/spif",
        "image_payload_arms": {k: {kk: vv for kk, vv in v.items()
                                   if kk != "records"}
                               for k, v in cams.items()},
        "image_payload_records": {k: v["records"] for k, v in cams.items()},
        "endurance_arm": end,
        "write_cost_model": fit,
        "one_kb_extrapolation_checks": preds,
        "power_cut_arms": pw_arms,
        "power_cut_verdicts": verdicts,
        "power_cut_index_states": index_states,
        "power_cut_torn_commits": torn,
        "power_cut_method": "a human pulls the USB cable while the commit loop "
                            "is running. This removes rail voltage, which the "
                            "E10 watchdog reset did not.",
        "checks": checks,
        "not_established": "endurance beyond the exercised cycle count; "
                           "temperature and ageing are not varied.",
    }
    (R / "durable_report.json").write_text(json.dumps(report, indent=2),
                                           encoding="utf-8")

    ok = all(c["pass"] for c in checks)
    print(f"\n[done] checks_pass={ok} -> durable_report.json")
    return 0 if ok else 4


if __name__ == "__main__":
    raise SystemExit(main())
