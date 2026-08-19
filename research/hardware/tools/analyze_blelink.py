#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E15 -- the same store-and-forward question as E9, over a real radio link.

E9 measured a wired interface (USB-CDC) and found that the naive implementation
reports delivery it cannot know about: 4,000 records "delivered", 0 discards,
1,478 actually received.  The manuscript therefore keeps "a wireless or field
link" in its untested list.  Here the evidence path is a BLE GATT link -- the
vehicle is the peripheral (BLE1507 / nRF52832 add-on), the ground station a BLE
central on the host -- and the control channel stays wired, because what is under
test is the data path, not the experiment's own plumbing.

Two arms mirror E9 exactly:

  unack  the vehicle treats "the notify call returned true" as delivery.
  ack    a record stays queued until the CENTRAL writes back an acknowledgement.

and both are run across a real link loss produced by physically unplugging the
central's radio, which is the wireless analogue of E9 closing the port.

The quantity that matters is the *silent* window: records the vehicle counted as
sent while nothing could receive them, and did not record as discarded.  On the
wired link that window was unbounded because the CDC stack never reported link
state.  A connection-oriented radio link has a supervision timeout, so the
window should be bounded -- by how much is what this measures.

Checks
  W1  the unacknowledged arm's delivery claim is tested against the receiver
  W2  the silent window is quantified in records and in milliseconds
  W3  in the acknowledged arm, device-acked == receiver-received
  W4  no duplicate delivery despite retransmission
  W5  acked + dropped == produced (nothing unaccounted for)

Usage
    python _hardware\tools\analyze_blelink.py
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
R = PKG / "_hardware" / "results"

S_RE = re.compile(r"^S (\d+) (\d) (\d) (\d+)$")


def read_serial(path: Path) -> dict:
    """e15_run.py が書く '<host_t>\\t<line>' 形式を読む."""
    sends: list[dict] = []
    kv: dict = {}
    if not path.exists():
        return {"sends": sends, "kv": kv}
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "\t" not in raw:
            continue
        ht, line = raw.split("\t", 1)
        line = line.strip()
        m = S_RE.match(line)
        if m:
            sends.append({"host_t": float(ht), "id": int(m.group(1)),
                          "ok": int(m.group(2)), "sub": int(m.group(3)),
                          "dev_ms": int(m.group(4))})
            continue
        m2 = re.match(r"^(\w+)=(-?\d+)$", line)
        if m2:
            kv.setdefault(m2.group(1), int(m2.group(2)))
    return {"sends": sends, "kv": kv}


def read_ble(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append({"t": float(r["t"]), "ok": int(r["ok"]),
                         "reason": r["reason"], "id": int(r["id"]),
                         "len": int(r["len"])})
    return rows


def read_events(path: Path) -> list[tuple[float, str]]:
    if not path.exists():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "\t" in raw:
            t, e = raw.split("\t", 1)
            out.append((float(t), e.strip()))
    return out


def longest_gap(sent_ok_ids: list[int], received: set[int],
                t_by_id: dict[int, float]) -> dict:
    """送信成功と記録されたのに受信されなかった id の, 最長の連続区間.

    「黙って消えた窓」はここでいう連続区間そのもの. 件数だけでなく
    ホスト時計での長さも出すのは, 有線の窓 (無制限) と桁で比べるため."""
    best = {"records": 0, "first_id": None, "last_id": None, "ms": 0.0}
    cur_first = None
    cur_last = None
    for i in sent_ok_ids:
        if i not in received:
            if cur_first is None:
                cur_first = i
            cur_last = i
        else:
            if cur_first is not None:
                n = sum(1 for j in sent_ok_ids if cur_first <= j <= cur_last
                        and j not in received)
                if n > best["records"]:
                    best = {"records": n, "first_id": cur_first,
                            "last_id": cur_last,
                            "ms": 1000.0 * (t_by_id.get(cur_last, 0.0)
                                            - t_by_id.get(cur_first, 0.0))}
                cur_first = cur_last = None
    if cur_first is not None:
        n = sum(1 for j in sent_ok_ids if cur_first <= j <= cur_last
                and j not in received)
        if n > best["records"]:
            best = {"records": n, "first_id": cur_first, "last_id": cur_last,
                    "ms": 1000.0 * (t_by_id.get(cur_last, 0.0)
                                    - t_by_id.get(cur_first, 0.0))}
    return best


def main() -> int:
    checks: list[dict] = []

    def check(name, ok, detail):
        checks.append({"name": name, "pass": bool(ok), "detail": detail})
        print(f"  [{'ok  ' if ok else 'FAIL'}] {name}: {detail}")
        return ok

    arms: dict[str, dict] = {}
    for tag in ("unack", "unack_outage", "ack", "ack_slow", "ack_outage"):
        ser = read_serial(R / f"e15_{tag}_serial.txt")
        ble = read_ble(R / f"e15_{tag}_ble.csv")
        ev = read_events(R / f"e15_{tag}_events.txt")
        if not ser["kv"] and not ble:
            continue
        got = [r for r in ble if r["ok"]]
        uniq = {r["id"] for r in got}
        sends = ser["sends"]
        ok_ids = [s["id"] for s in sends if s["ok"] == 1]
        t_by_id = {s["id"]: s["host_t"] for s in sends}
        gap = longest_gap(ok_ids, uniq, t_by_id) if ok_ids else {}
        a = {
            "kv": ser["kv"],
            "n_send_lines": len(sends),
            "send_ok": len(ok_ids),
            "send_fail": sum(1 for s in sends if s["ok"] == 0),
            "notifications_received": len(ble),
            "crc_valid": len(got),
            "crc_bad": len(ble) - len(got),
            "unique_received": len(uniq),
            "duplicates": len(got) - len(uniq),
            "silent_loss": max(0, len(ok_ids) - len(uniq)) if ok_ids else None,
            "longest_silent_window": gap,
            "events": [{"t": t, "e": e} for t, e in ev],
        }
        arms[tag] = a
        # ACK アームは 1 件ごとの S 行を出さないので, 送信失敗は装置側の
        # カウンタから読む. ここを S 行から数えると常に 0 になり,
        # 「失敗が無かった」と読めてしまう.
        if tag.startswith("ack"):
            # 注意: リンク処理を生成周期から切り離したので, この計数は
            # **レコード数ではなく送信試行回数**になる. 断の間は空きループが
            # 全速で writeNotify を叩き続けるため数百万に達する. レコードの
            # 会計に使ってはならない (使うのは acked / dropped / residual).
            a["failed_transmit_attempts"] = ser["kv"].get("send_fail", 0)
            a["send_fail"] = None
            a["send_ok"] = None
        # 実際に持続した配信率. 断のあるアームでは断の時間も分母に入るので
        # 「リンクが持続できる率」にならない. 健全アームだけで出す.
        el = ser["kv"].get("elapsed_ms")
        ack_n = ser["kv"].get("acked")
        if el and ack_n and "outage" not in tag:
            a["sustained_acked_per_s"] = 1000.0 * ack_n / el
            a["ms_per_acked_record"] = el / ack_n

        print(f"\n[E15 arm={tag}]")
        print(f"  device: produced={ser['kv'].get('produced', ser['kv'].get('n'))} "
              f"send_ok={a['send_ok']} send_fail={a['send_fail']} "
              f"acked={ser['kv'].get('acked')} dropped={ser['kv'].get('dropped_full')} "
              f"peak_queue={ser['kv'].get('peak_queue')} "
              f"resends={ser['kv'].get('resends')}")
        if "sustained_acked_per_s" in a:
            print(f"  sustained: {a['sustained_acked_per_s']:.2f} acked records/s "
                  f"({a['ms_per_acked_record']:.0f} ms per acknowledged record) "
                  f"over {el / 1000:.1f} s")
        if tag.startswith("ack"):
            print(f"  residual in queue at cutoff: "
                  f"{ser['kv'].get('residual_in_queue')}; failed transmit "
                  f"ATTEMPTS (not records): {a['failed_transmit_attempts']}")
        print(f"  receiver: notifications={a['notifications_received']} "
              f"crc_valid={a['crc_valid']} crc_bad={a['crc_bad']} "
              f"unique={a['unique_received']} duplicates={a['duplicates']}")
        if gap.get("records"):
            print(f"  longest silent window: {gap['records']} records, "
                  f"{gap['ms']:.0f} ms (ids {gap['first_id']}..{gap['last_id']})")
        for t, e in ev:
            if "DISCONNECT" in e or "connected" in e or "subscribed" in e:
                print(f"    [{t:7.2f}] {e}")

    if not arms:
        print("[E15] no arms found in _hardware/results/e15_*")
        return 4

    print("\n[E15 checks]")
    un = {k: v for k, v in arms.items() if k.startswith("unack")}
    ac = {k: v for k, v in arms.items() if k.startswith("ack")}

    claim_tested = [(k, v["send_ok"], v["unique_received"]) for k, v in un.items()]
    check("W1 the unacknowledged arm's delivery claim is tested against the receiver",
          bool(claim_tested),
          "; ".join(f"{k}: device counted {s} sent, receiver holds {r}"
                    for k, s, r in claim_tested))

    windows = [(k, v["longest_silent_window"]) for k, v in un.items()
               if v["longest_silent_window"].get("records")]
    check("W2 the silent window is quantified", bool(un),
          "; ".join(f"{k}: {w['records']} records / {w['ms']:.0f} ms"
                    for k, w in windows) if windows
          else "no silent window observed in the unacknowledged arms")

    bad3 = [(k, v["kv"].get("acked"), v["unique_received"]) for k, v in ac.items()
            if v["kv"].get("acked") != v["unique_received"]]
    check("W3 acknowledged arm: device-acked == receiver-received",
          bool(ac) and not bad3,
          f"{len(ac)} arms agree" if ac and not bad3 else f"mismatch {bad3}")

    dupes = sum(v["duplicates"] for v in ac.values())
    resends = sum(v["kv"].get("resends", 0) for v in ac.values())
    check("W4 no duplicate delivery despite retransmission",
          bool(ac) and dupes == 0,
          f"{dupes} duplicates across {resends} retransmissions")

    # 会計の主張は「キューが空になる」ではなく「1件も行方不明にならない」.
    # 打ち切り時にキューに残っている分は行方不明ではないので, 残量も足す.
    # (E9 の有線アームは全部掃け切ったので acked + dropped で閉じていたが,
    #  無線の断アームは 120 秒の掃き出し上限で打ち切られる.)
    def balance(v):
        return (v["kv"].get("acked", 0) + v["kv"].get("dropped_full", 0)
                + v["kv"].get("residual_in_queue", 0))

    bad5 = [(k, balance(v), v["kv"].get("produced")) for k, v in ac.items()
            if balance(v) != v["kv"].get("produced")]
    resid = {k: v["kv"].get("residual_in_queue", 0) for k, v in ac.items()}
    check("W5 acked + dropped + still-queued == produced (nothing unaccounted)",
          bool(ac) and not bad5,
          f"all {len(ac)} arms balance; residual at cutoff {resid}"
          if ac and not bad5 else f"unbalanced {bad5}")

    report = {
        "experiment": "E15 store-and-forward over a real wireless link",
        "link": "Bluetooth Low Energy GATT. Vehicle = peripheral on a BLE1507 "
                "(nRF52832) add-on board; ground station = BLE central on the "
                "host. The wired serial channel carries experiment control only.",
        "outage_method": "the central's radio is physically unplugged mid-run, "
                         "which is an ungraceful loss: the peripheral does not "
                         "learn of it until link supervision expires.",
        "arms": arms,
        "checks": checks,
        "not_established": "indoor bench range, one radio pair, no field "
                           "environment, no multipath or interference "
                           "characterisation, and no image payload over the "
                           "radio.",
    }
    (R / "blelink_report.json").write_text(json.dumps(report, indent=2),
                                           encoding="utf-8")
    ok = all(c["pass"] for c in checks)
    print(f"\n[done] checks_pass={ok} -> blelink_report.json")
    return 0 if ok else 4


if __name__ == "__main__":
    raise SystemExit(main())
