#!/usr/bin/env python3
"""E18 -- 索引を保存しないストアの復元手続きを, 実機の生ログから再計算する.

なぜこの実験が要るのか:

  E13  実ケーブル抜き 18 回.  record+index の 2 ファイル手続きは 18/18 で
       レコードと索引が食い違った.
  E17  中断位置を掃引して 316 回.  2 つ目の物に触る手続きは全て損失窓を持ち,
       1 レコード 1 不変ファイルだけが観測された損失窓を持たなかった.

E17 はそこから「索引は保存するのではなく再構築せよ」という設計上の帰結を
出したが, 02_E16_E17_RESULTS.md §2.3 に明記したとおり **復元手続きそのものは
測っていない**.  帰結は結果ではない.  E18 が測るのはその復元である:

  Q1 コミット済み N 件は中断後に全部戻るか      (recovered / missing)
  Q2 実体のない索引項目が出るか                  (phantom)
  Q3 名前が指す ID と中身が食い違うものが出るか  (name_seq_mismatch /
                                                  content_mismatch)
  Q4 復元にいくらかかるか                        (rebuild_us)

Q3 が本命である.  CRC が通ることは「そのファイルが自分自身と整合している」
までしか言わない.  索引を名前から作る以上, 名前と中身が同じレコードを指して
いることは別に確かめる必要がある -- 原稿の主張 (local integrity は
referential integrity ではない) が, ここでは検証手続きの形で出てくる.

故障はウォッチドッグであり, レール電圧の喪失ではない (E10/E17 と同じ限界).
実電源断を見たのは E13 の 18 回だけで, それが当てたのは 2 ファイル手続きのみ.
この実験はそれを置き換えない.

入力:  results/e18rebuild_raw.txt
出力:  results/rebuild_report.json  + 標準出力の要約
"""

import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(os.path.dirname(HERE), "results")
RAW = os.path.join(RES, "e18rebuild_raw.txt")

INT_KEYS = (
    "expected target bytes fs_mounted spif_free dir_entries ev_files "
    "index_entries quarantined bad_magic short_record crc_mismatch "
    "name_seq_mismatch content_mismatch recovered missing duplicate_ids "
    "phantom out_of_range scan_bytes rebuild_us canary_ok canary_bad "
    "canary_missing canary_short"
).split()


def parse(path):
    """#TRIAL ごとに区切り, #E18SCAN_BEGIN..#E18SCAN_END の key=value だけを拾う.

    INIT/SEED ブロックにも spif_free= や canary_ok= が出るので, SCAN の中だけを
    見る. ここを緩めると, 種まき時点の値を復元結果として数えることになる.
    """
    trials, calib = [], None
    cur, in_scan = None, False
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip().lstrip("﻿")
            if not line:
                continue

            m = re.match(r"#CALIB us_per_record=(\d+) span_ms=(\d+)", line)
            if m:
                calib = {"us_per_record": int(m.group(1)),
                         "span_ms": int(m.group(2))}
                continue

            m = re.match(r"#TRIAL t=(\d+)/(\d+) records=(\d+) bytes=(\d+) delay_ms=(\d+)", line)
            if m:
                if cur:
                    trials.append(cur)
                cur = {"t": int(m.group(1)), "trials": int(m.group(2)),
                       "records": int(m.group(3)), "bytes": int(m.group(4)),
                       "delay_ms": int(m.group(5)), "outcome": None,
                       "panic_lines": None, "scan": {}}
                in_scan = False
                continue

            if cur is None:
                continue

            m = re.match(r"#ARMOUT t=\d+ delay_ms=\d+ outcome=(\S+)", line)
            if m:
                cur["outcome"] = m.group(1)
                continue
            m = re.match(r"#HOST_panic_lines=(\d+)", line)
            if m:
                cur["panic_lines"] = int(m.group(1))
                continue

            if line == "#E18SCAN_BEGIN":
                in_scan = True
                continue
            if line == "#E18SCAN_END":
                in_scan = False
                continue
            if in_scan and "=" in line:
                k, v = line.split("=", 1)
                if k in INT_KEYS:
                    try:
                        cur["scan"][k] = int(v)
                    except ValueError:
                        cur["scan"][k] = v
                else:
                    cur["scan"][k] = v
    if cur:
        trials.append(cur)
    return trials, calib


def main():
    if not os.path.exists(RAW):
        print("missing %s -- run tools/rebuild_run.ps1 first" % RAW)
        return 2
    trials, calib = parse(RAW)
    if not trials:
        print("no #TRIAL blocks in %s" % RAW)
        return 2

    reset = [t for t in trials if t["outcome"] == "reset" and t["scan"]]
    survived = [t for t in trials if t["outcome"] == "survived"]
    if not reset:
        print("no interrupted trial produced a scan")
        return 2

    def col(key):
        return [t["scan"].get(key) for t in reset]

    expected = sorted({t["scan"]["expected"] for t in reset})
    target_states = Counter(t["scan"].get("target_state") for t in reset)

    # 復元の完全性: コミット済み N 件が戻り, 実体のない項目が出ず,
    # 名前と中身が食い違わない試行の数.
    def clean(t):
        s = t["scan"]
        return (s["recovered"] == s["expected"] and s["missing"] == 0
                and s["phantom"] == 0 and s["duplicate_ids"] == 0
                and s["name_seq_mismatch"] == 0 and s["content_mismatch"] == 0
                and s["out_of_range"] == 0)

    rebuild_us = sorted(col("rebuild_us"))
    scan_bytes = sorted(set(col("scan_bytes")))

    rep = {
        "experiment": "E18",
        "what": ("recovery of an evidence store whose index is rebuilt from a "
                 "directory scan rather than stored"),
        "target": "Sony Spresense CXD5602, SPI-Flash SmartFS at /mnt/spif",
        "protocol": (
            "One immutable file per record, the record identity in the file "
            "name (ev%06lu.bin) and a CRC over the payload inside it. "
            "close() is the commit point. Nothing else is written: there is no "
            "stored index to disagree with the records."
        ),
        "recovery_procedure": (
            "After the reboot: directory scan; for every ev*.bin, parse the id "
            "from the NAME, verify header magic, declared length and payload "
            "CRC, then check that the id in the name equals the sequence in "
            "the header AND that the payload is the one that id generates. "
            "Only records passing all of that enter the rebuilt index."
        ),
        "fault_model": (
            "Watchdog reset fired at a host-specified delay into the commit of "
            "record N+1, after N records had been committed and closed. "
            "Execution stops mid-write; rail voltage is NOT removed. This is "
            "E10/E17's fault model, not E13's. It does not replace E13's 18 "
            "cable pulls."
        ),
        "totals": {
            "trials": len(trials),
            "interrupted": len(reset),
            "uninterrupted": len(survived),
            "records_per_trial": expected[0] if len(expected) == 1 else expected,
            "record_bytes": sorted({t["bytes"] for t in reset}),
            "delay_ms_range": [min(t["delay_ms"] for t in reset),
                               max(t["delay_ms"] for t in reset)],
            "committed_records_recovered": sum(col("recovered")),
            "committed_records_expected": sum(col("expected")),
            "trials_fully_recovered": sum(1 for t in reset
                                          if t["scan"]["recovered"] == t["scan"]["expected"]),
            "trials_clean": sum(1 for t in reset if clean(t)),
            "phantom_entries": sum(col("phantom")),
            "missing_records": sum(col("missing")),
            "duplicate_ids": sum(col("duplicate_ids")),
            "name_seq_mismatches": sum(col("name_seq_mismatch")),
            "content_mismatches": sum(col("content_mismatch")),
            "quarantined": sum(col("quarantined")),
            "out_of_range": sum(col("out_of_range")),
            "mount_failures": sum(1 for t in reset if t["scan"].get("fs_mounted") != 1),
            "canary_damage_trials": sum(
                1 for t in reset
                if (t["scan"].get("canary_bad", 0) or t["scan"].get("canary_missing", 0)
                    or t["scan"].get("canary_short", 0))),
        },
        "interrupted_record": {
            "states": dict(target_states),
            "note": ("The record being written when the reset landed is allowed "
                     "to be absent or to be a complete valid record. What must "
                     "never happen is a partial record that passes the checks; "
                     "'quarantined' counts a file that was present and failed "
                     "them."),
        },
        "rebuild_cost": {
            "min_us": rebuild_us[0],
            "median_us": rebuild_us[len(rebuild_us) // 2],
            "max_us": rebuild_us[-1],
            "scan_bytes": scan_bytes,
            "directory_entries": sorted(set(col("dir_entries"))),
            "record_files": sorted(set(col("ev_files"))),
            "note": ("The directory holds other experiments' files as well, and "
                     "the Arduino File API opens every entry to iterate, so this "
                     "is the cost of scanning the whole directory, not of the "
                     "records alone."),
        },
        "calibration": calib,
        "limits": (
            "One store size, one record size, one filesystem, one fault class. "
            "The interruption is an assertion panic and reboot, not a loss of "
            "rail voltage. Recovery was measured after a single interruption "
            "per trial, not after repeated or nested ones."
        ),
        "trials": [{"t": t["t"], "delay_ms": t["delay_ms"], "outcome": t["outcome"],
                    **{k: t["scan"].get(k) for k in
                       ("recovered", "missing", "phantom", "duplicate_ids",
                        "name_seq_mismatch", "content_mismatch", "quarantined",
                        "target_state", "rebuild_us", "dir_entries", "ev_files")}}
                   for t in reset],
    }

    outp = os.path.join(RES, "rebuild_report.json")
    with open(outp, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2, ensure_ascii=False)

    tt = rep["totals"]
    print("=" * 78)
    print("E18 -- rebuilding the index from a directory scan")
    print("=" * 78)
    print("trials=%d  interrupted=%d  uninterrupted=%d  delay %d-%d ms"
          % (tt["trials"], tt["interrupted"], tt["uninterrupted"],
             tt["delay_ms_range"][0], tt["delay_ms_range"][1]))
    print("committed records recovered: %d / %d   (%d/%d trials complete)"
          % (tt["committed_records_recovered"], tt["committed_records_expected"],
             tt["trials_fully_recovered"], tt["interrupted"]))
    print("phantom=%d  missing=%d  duplicate=%d  name/seq mismatch=%d  "
          "content mismatch=%d  quarantined=%d"
          % (tt["phantom_entries"], tt["missing_records"], tt["duplicate_ids"],
             tt["name_seq_mismatches"], tt["content_mismatches"], tt["quarantined"]))
    print("mount failures=%d  canary damage=%d"
          % (tt["mount_failures"], tt["canary_damage_trials"]))
    print("interrupted record: %s" % rep["interrupted_record"]["states"])
    rc = rep["rebuild_cost"]
    print("rebuild %.3f-%.3f s (median %.3f), %s dir entries, %s record files, %s B read"
          % (rc["min_us"] / 1e6, rc["max_us"] / 1e6, rc["median_us"] / 1e6,
             rc["directory_entries"], rc["record_files"], rc["scan_bytes"]))
    print("\nwrote %s" % outp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
