#!/usr/bin/env python3
"""E17 -- ファイルシステム原子性の一般的性質を, 実機の生ログから再計算する.

先行実験が押さえた範囲:
  E10  ウォッチドッグ 5 回.  半端なファイルは残らなかった.  n=5, 手続き1種.
  E13  実ケーブル抜き 18 回. 「開けるが中身が違う」は 0 だったが,
       レコードと索引が 18/18 で食い違った.  n=18, 手続き1種.

どちらも「この手続きを, この故障で, この回数」の話であって, 手続きに依存しない
性質にはなっていない.  ここで決めるのは次の5点である:

  Q1 中断は書き込み窓のどこに落ちても同じ結果になるか      (delay 掃引)
  Q2 生き残る長さは任意のバイト境界か, 量子化するか        (残存長の分布)
  Q3 rename は原子的か = 耐久コミットの原始操作があるか    (mode 2)
  Q4 E13 の 18/18 を消せる手続きが実在するか               (mode 1 対 mode 3)
  Q5 中断は無関係なファイルやマウントを壊すか              (カナリア + fs_mounted)

故障はウォッチドッグであり, レール電圧の喪失ではない.  E13 より弱い故障の
代わりに, 中断位置が指定でき, 人手が要らないので n が桁で増える.  この実験は
E13 を置き換えない.  結論もそう書く.

入力:  results/e17atomic_raw.txt
出力:  results/atomic_report.json  + 標準出力の要約
"""

import json
import math
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(os.path.dirname(HERE), "results")
RAW = os.path.join(RES, "e17atomic_raw.txt")

MODE_NAME = {0: "single", 1: "twofile", 2: "rename", 3: "applog"}


def parse(path):
    """#TRIAL ごとに区切り, #E17CHK_BEGIN..#E17CHK_END の key=value だけを拾う.

    SEED/INIT ブロックにも mode= や bytes= が出るので, CHK の中だけを見る.
    ここを緩めると, 種まきの値を判定結果として数えることになる.
    """
    trials, calib = [], []
    cur, in_chk = None, False
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip().lstrip("﻿")
            if not line:
                continue

            m = re.match(r"#CALIB mode=(\d+) bytes=(\d+) us_total=(\d+) span_ms=(\d+)", line)
            if m:
                calib.append({"mode": int(m.group(1)), "bytes": int(m.group(2)),
                              "us_total": int(m.group(3)), "span_ms": int(m.group(4))})
                continue

            m = re.match(r"#TRIAL mode=(\d+) bytes=(\d+) t=(\d+)/(\d+) delay_ms=(\d+)", line)
            if m:
                cur = {"mode": int(m.group(1)), "bytes": int(m.group(2)),
                       "t": int(m.group(3)), "delay_ms": int(m.group(5)),
                       "outcome": None, "chk": {}}
                trials.append(cur)
                in_chk = False
                continue

            if cur is None:
                continue

            m = re.match(r"#ARMOUT .*outcome=(\S+)", line)
            if m:
                cur["outcome"] = m.group(1)
                continue

            if line.startswith("#E17CHK_BEGIN"):
                in_chk = True
                continue
            if line.startswith("#E17CHK_END"):
                in_chk = False
                continue
            if not in_chk:
                continue

            m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
            if m:
                k, v = m.group(1), m.group(2).strip()
                try:
                    cur["chk"][k] = int(v)
                except ValueError:
                    cur["chk"][k] = v
    return trials, calib


def gcd_all(vals):
    g = 0
    for v in vals:
        g = math.gcd(g, int(v))
    return g


def surviving_bytes(tr):
    """その試行で「中断された当のファイル」に残っていたバイト数."""
    c, mode = tr["chk"], tr["mode"]
    if mode in (0, 1):
        return c.get("rec_bytes")
    if mode == 2:
        # rename 手続きでは一時ファイルが書きかけになる.
        return c.get("tmp_bytes")
    if mode == 3:
        return c.get("log_bytes")
    return None


def classify_pair(c, want):
    """mode 1: レコードと索引が食い違ったか.  E13 の分類に合わせる.

      dangling_index  索引が指すレコードが無い / 壊れている
      orphan_record   完全なレコードが残ったのに索引が古い or 無い
      agree           両者が同じ世代を指している
    """
    rec_ok = c.get("rec_verdict") == "valid"
    rec_seq = c.get("rec_seq")
    jrn = c.get("jrn", "absent")
    jrn_seq = c.get("jrn_seq", 0)

    if jrn == "present" and jrn_seq == want and rec_ok and rec_seq == want:
        return "agree"
    if jrn == "absent" and not rec_ok:
        return "agree"                      # どちらも新世代を持っていない
    if jrn == "present" and jrn_seq == want and (not rec_ok or rec_seq != want):
        return "dangling_index"
    if rec_ok and rec_seq == want and (jrn != "present" or jrn_seq != want):
        return "orphan_record"
    return "other"


def block(trials, mode, size):
    sel = [t for t in trials if t["mode"] == mode and t["bytes"] == size]
    if not sel:
        return None
    reset = [t for t in sel if t["outcome"] == "reset"]
    got_chk = [t for t in reset if t["chk"]]

    out = {
        "mode": mode, "mode_name": MODE_NAME[mode], "bytes": size,
        "trials": len(sel),
        "interrupted": len(reset),
        "survived_uninterrupted": sum(1 for t in sel if t["outcome"] == "survived"),
        "lost": sum(1 for t in sel if t["outcome"] not in ("reset", "survived")),
        "checked": len(got_chk),
        "delay_ms_range": [min(t["delay_ms"] for t in sel), max(t["delay_ms"] for t in sel)],
    }
    if not got_chk:
        return out

    # Q5 -- 巻き添え被害とマウント
    out["fs_mount_failures"] = sum(1 for t in got_chk if t["chk"].get("fs_mounted") != 1)
    out["canary_damage_trials"] = sum(
        1 for t in got_chk
        if (t["chk"].get("canary_bad", 0) or t["chk"].get("canary_missing", 0)
            or t["chk"].get("canary_short", 0)))
    out["canary_ok_all"] = sum(1 for t in got_chk if t["chk"].get("canary_ok") == 4)
    free = [t["chk"].get("spif_free") for t in got_chk if t["chk"].get("spif_free") is not None]
    out["spif_free_distinct"] = len(set(free))
    out["spif_free_values"] = sorted(set(free))[:6]

    # Q1/Q2 -- 中断位置ごとの結果と, 残存長の量子化
    vk = {0: "rec_verdict", 1: "rec_verdict", 2: "fin_verdict", 3: "log_verdict"}[mode]
    out["verdicts"] = dict(Counter(t["chk"].get(vk, "missing") for t in got_chk))
    # 証拠ストアで最悪なのは消えることではなく, 半端なものが正規に見えること.
    out["openable_but_wrong"] = out["verdicts"].get("crc_mismatch", 0)
    out["truncated_but_openable"] = out["verdicts"].get("payload_short", 0)

    sb = [surviving_bytes(t) for t in got_chk]
    sb = [x for x in sb if isinstance(x, int) and x > 0]
    out["surviving_bytes_distinct"] = sorted(set(sb))[:24]
    out["surviving_bytes_n_distinct"] = len(set(sb))
    out["surviving_bytes_gcd"] = gcd_all(sb) if sb else None
    out["surviving_bytes_nonzero_trials"] = len(sb)

    # 中断位置と結果の対応. 「どこで切っても同じ」かを見るための生の対.
    out["by_delay"] = [
        {"delay_ms": t["delay_ms"], "verdict": t["chk"].get(vk),
         "surviving_bytes": surviving_bytes(t)}
        for t in sorted(got_chk, key=lambda z: z["delay_ms"])
    ]

    if mode == 1:
        pair = Counter(classify_pair(t["chk"], t["chk"].get("want_seq")) for t in got_chk)
        out["index_record_agreement"] = dict(pair)
        out["disagreements"] = sum(v for k, v in pair.items() if k != "agree")

    if mode == 2:
        out["fin_generation"] = dict(Counter(
            t["chk"].get("fin_generation", "n/a") for t in got_chk))
        out["tmp_leftover_trials"] = sum(
            1 for t in got_chk if isinstance(t["chk"].get("tmp_bytes"), int)
            and t["chk"]["tmp_bytes"] > 0)
        # rename が原子的なら, 確定先は必ず「古い版まるごと」か「新版まるごと」.
        bad = sum(1 for t in got_chk
                  if t["chk"].get("fin_verdict") not in ("valid", "absent"))
        out["fin_neither_whole_old_nor_whole_new"] = bad

    if mode == 3:
        out["log_records"] = dict(Counter(t["chk"].get("log_records") for t in got_chk))
        out["mid_corrupt_trials"] = sum(1 for t in got_chk if t["chk"].get("log_mid_corrupt") == 1)
        out["tail_bytes_distinct"] = sorted(set(
            t["chk"].get("log_tail_bytes") for t in got_chk
            if isinstance(t["chk"].get("log_tail_bytes"), int)))[:12]
        out["generation"] = dict(Counter(t["chk"].get("log_generation", "n/a") for t in got_chk))
        # 追記ログは自己記述なので, 索引と食い違う相手がそもそも無い.
        out["disagreements"] = 0

    return out


def main():
    if not os.path.exists(RAW):
        print("missing %s -- run tools/atomic_run.ps1 first" % RAW)
        return 2
    trials, calib = parse(RAW)
    if not trials:
        print("no #TRIAL blocks in %s" % RAW)
        return 2

    modes = sorted(set(t["mode"] for t in trials))
    sizes = sorted(set(t["bytes"] for t in trials))
    blocks = [b for b in (block(trials, m, s) for s in sizes for m in modes) if b]

    checked = [t for t in trials if t["outcome"] == "reset" and t["chk"]]
    rep = {
        "experiment": "E17",
        "what": "general properties of filesystem atomicity on the on-board store",
        "target": "Sony Spresense CXD5602, SPI-Flash SmartFS at /mnt/spif",
        "fault_model": (
            "Watchdog reset fired at a host-specified delay into the commit "
            "procedure. Execution stops mid-write; rail voltage is NOT removed. "
            "This is the E10 fault model with the interruption point under "
            "control, not the E13 one. It does not replace E13's 18 cable pulls; "
            "it trades fault severity for controllable position and larger n."
        ),
        "totals": {
            "trials": len(trials),
            "interrupted": len(checked),
            "uninterrupted": sum(1 for t in trials if t["outcome"] == "survived"),
            "openable_but_wrong": sum(
                1 for t in checked
                if t["chk"].get("rec_verdict") == "crc_mismatch"
                or t["chk"].get("fin_verdict") == "crc_mismatch"),
            "mount_failures": sum(1 for t in checked if t["chk"].get("fs_mounted") != 1),
            "canary_damage_trials": sum(
                1 for t in checked
                if (t["chk"].get("canary_bad", 0) or t["chk"].get("canary_missing", 0)
                    or t["chk"].get("canary_short", 0))),
        },
        "calibration": calib,
        "blocks": blocks,
    }

    outp = os.path.join(RES, "atomic_report.json")
    with open(outp, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2, ensure_ascii=False)

    tt = rep["totals"]
    print("=" * 78)
    print("E17 -- filesystem atomicity, general properties")
    print("=" * 78)
    print("trials=%d  interrupted=%d  uninterrupted=%d" %
          (tt["trials"], tt["interrupted"], tt["uninterrupted"]))
    print("openable-but-wrong records: %d   mount failures: %d   canary damage: %d"
          % (tt["openable_but_wrong"], tt["mount_failures"], tt["canary_damage_trials"]))

    for b in blocks:
        print("\n-- mode=%d (%s)  bytes=%d  interrupted %d/%d  delay %d-%d ms"
              % (b["mode"], b["mode_name"], b["bytes"], b["interrupted"],
                 b["trials"], b["delay_ms_range"][0], b["delay_ms_range"][1]))
        if not b.get("verdicts"):
            continue
        print("   verdicts: %s" % b["verdicts"])
        print("   surviving bytes: %d distinct values, gcd=%s, nonzero in %d trials"
              % (b["surviving_bytes_n_distinct"], b["surviving_bytes_gcd"],
                 b["surviving_bytes_nonzero_trials"]))
        if b["surviving_bytes_n_distinct"]:
            print("     values: %s" % b["surviving_bytes_distinct"])
        print("   canaries intact in %d/%d, mount failures %d, distinct free-space values %d"
              % (b["canary_ok_all"], b["checked"], b["fs_mount_failures"],
                 b["spif_free_distinct"]))
        if "index_record_agreement" in b:
            print("   index vs record: %s  -> %d disagreements"
                  % (b["index_record_agreement"], b["disagreements"]))
        if "fin_generation" in b:
            print("   committed generation: %s   tmp leftovers: %d   torn commits: %d"
                  % (b["fin_generation"], b["tmp_leftover_trials"],
                     b["fin_neither_whole_old_nor_whole_new"]))
        if "log_records" in b:
            print("   recoverable records: %s   mid-log corruption: %d   tail bytes: %s"
                  % (b["log_records"], b["mid_corrupt_trials"], b["tail_bytes_distinct"]))

    print("\nwrote %s" % outp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
