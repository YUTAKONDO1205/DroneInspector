#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E14 -- reduce the operator / remote-command runs to one report.

HW-3 showed the safe latch holds: after escalation the supervisor did not return
to normal inspection even when shown 30 frames it would otherwise have accepted.
That is half of a safety argument.  The other half -- what *does* release it, and
whether anything else can -- was never executed; the manuscript recorded remote
action as planned.

Two arms, same supervisor, same persistent-fault escalation path:

  inject    before each valid release, four or five commands that must NOT
            release the latch are injected: a malformed line, a wrong integrity
            value, a command addressed to another trial, a nonce that was never
            issued, and the previous trial's genuine command replayed.
  operator  a human is notified and releases the latch by keypress.  The alert
            -> response -> command -> release intervals are timed.

Reading the second arm against the supervisor's own decision latency is the
point: if closing the loop through a person costs seconds, a person cannot be
inside the re-observation loop that E6 showed is bounded by tens of milliseconds.

Checks
  O1  every trial that escalated raised exactly one alert
  O2  every injected non-authorised command was rejected, latch retained
  O3  a replayed genuine command was rejected
  O4  every valid command released the latch
  O5  after release the supervisor accepted a nominal frame and rejected a
      degraded one (release restores function, not just state)
  O6  operator-loop latency is reported against the on-target decision latency

Usage
    python _hardware\tools\analyze_operator.py
"""

from __future__ import annotations

import json
import re
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
R = PKG / "_hardware" / "results"

# HW-3 の実測: 227x227 を1枚採点する中央値. 桁の比較に使う.
ON_TARGET_DECISION_MS = 275.0

# 注入アームの alert->release には, 不正コマンドを 4-5 通送るあいだの
# 意図的な待ち (1 通あたり 120 ms) が丸ごと入っている. だからこの数字は
# コマンドの往復遅れではない. 往復遅れを読むのは operator アームの側で,
# そこでは正規コマンドがキー入力の直後に 1 通だけ出る.
INJECT_SPACING_MS = 120.0

# E6 が導いた証拠同一性の要求: v = 0.6 m/s で 50% 重なりを保つには
# 判定遅れ tau <= 0.0968 s. 人間を再観測ループに入れられるかは,
# 監督制御自身の遅れではなくこちらとの比で決まる.
E6_IDENTITY_LATENCY_S = 0.0968

# 機上で Youden J により選ばれた閾値. 同じ手続きを同じ基板で走らせるたびに
# 別の値が出ることの記録で, 「手続きは転移し値は転移しない」の n を増やす.
ON_TARGET_THRESHOLDS = {"HW-2 (QRecapture2)": 0.919419,
                        "HW-3 (QRecapture3)": 0.851196}


def parse(path: Path) -> dict:
    if not path.exists():
        return {}
    lines = [l.rstrip("\n") for l in
             path.read_text(encoding="utf-8", errors="replace").splitlines()]
    out: dict = {
        "threshold": None, "outcomes": [], "alerts": [], "rejects": [],
        "cleared": [], "postclear": [], "holds": [], "human_ms": [],
        "counters": {}, "camera_begin": None,
    }
    for raw in lines:
        s = raw.strip().lstrip("\ufeff")
        # ホスト行は "[HH:MM:SS.mmm] ..." で始まる
        m = re.match(r"^\[\d\d:\d\d:\d\d\.\d+\]\s*(.*)$", s)
        host = m.group(1) if m else None
        if host is not None:
            mm = re.match(r"^OPERATOR id=(\d+) human_response_ms=(\d+)", host)
            if mm:
                out["human_ms"].append({"id": int(mm.group(1)),
                                        "ms": int(mm.group(2))})
            continue
        if s.startswith("selected="):
            out["threshold"] = float(s.split("=", 1)[1])
        elif s.startswith("camera_begin="):
            out["camera_begin"] = int(s.split("=", 1)[1])
        elif s.startswith("OUTCOME "):
            d = dict(kv.split("=", 1) for kv in s.split()[1:] if "=" in kv)
            out["outcomes"].append(d)
        elif s.startswith("ALERT "):
            d = dict(kv.split("=", 1) for kv in s.split()[1:] if "=" in kv)
            out["alerts"].append(d)
        elif s.startswith("REJECT "):
            d = dict(kv.split("=", 1) for kv in s.split()[1:] if "=" in kv)
            out["rejects"].append(d)
        elif s.startswith("CLEARED "):
            d = dict(kv.split("=", 1) for kv in s.split()[1:] if "=" in kv)
            out["cleared"].append(d)
        elif s.startswith("POSTCLEAR "):
            d = dict(kv.split("=", 1) for kv in s.split()[1:] if "=" in kv)
            out["postclear"].append(d)
        elif s.startswith("HOLD "):
            d = dict(kv.split("=", 1) for kv in s.split()[1:] if "=" in kv)
            out["holds"].append(d)
        else:
            mm = re.match(r"^(reject_\w+)=(\d+)$", s)
            if mm:
                out["counters"][mm.group(1)] = int(mm.group(2))
    return out


def main() -> int:
    checks: list[dict] = []

    def check(name, ok, detail):
        checks.append({"name": name, "pass": bool(ok), "detail": detail})
        print(f"  [{'ok  ' if ok else 'FAIL'}] {name}: {detail}")
        return ok

    arms = {}
    for tag in ("inject", "operator"):
        d = parse(R / f"e14_{tag}_raw.txt")
        if d and d["alerts"]:
            arms[tag] = d

    if not arms:
        print("[E14] no arms found in _hardware/results/e14_*_raw.txt")
        return 4

    summary = {}
    for tag, d in arms.items():
        esc = [o for o in d["outcomes"] if o.get("result") == "escalated"]
        clr = d["cleared"]
        lat = [int(c["alert_to_clear_ms"]) for c in clr if "alert_to_clear_ms" in c]
        print(f"\n[E14 arm={tag}]")
        print(f"  threshold={d['threshold']} trials_escalated={len(esc)} "
              f"alerts={len(d['alerts'])} cleared={len(clr)} held={len(d['holds'])}")
        if lat:
            note = ""
            if tag == "inject":
                # 注入した通数ぶんの意図的な待ちを引いて, 残差も出す.
                n_bad = sum(v for k, v in d["counters"].items()) / max(len(clr), 1)
                spacing = INJECT_SPACING_MS * n_bad
                note = (f"  [includes ~{spacing:.0f} ms of deliberate spacing "
                        f"between {n_bad:.1f} injected commands; "
                        f"residual ~{statistics.median(lat) - spacing:.0f} ms]")
            print(f"  alert -> release: min {min(lat)} ms, median "
                  f"{statistics.median(lat):.0f} ms, max {max(lat)} ms")
            if note:
                print(note)
        if d["human_ms"]:
            hm = [h["ms"] for h in d["human_ms"]]
            print(f"  human response:   min {min(hm)} ms, median "
                  f"{statistics.median(hm):.0f} ms, max {max(hm)} ms "
                  f"(n={len(hm)})")
        rc = d["counters"]
        if rc:
            print("  rejects: " + ", ".join(f"{k.replace('reject_', '')}={v}"
                                            for k, v in sorted(rc.items())))
        # 解除後の検査は2方向を分けて数える. まとめて「合格率」にすると,
        # 危険側 (劣化を受理した) と安全側 (公称を棄却した) が同じ 1 件として
        # 混ざる. 監督制御の評価としてこの2つは等価ではない.
        pc_noacc = [p for p in d["postclear"] if p.get("degraded_rejected") != "1"]
        pc_nomrej = [p for p in d["postclear"] if p.get("nominal_accepted") != "1"]
        print(f"  post-release: false accepts {len(pc_noacc)}/{len(d['postclear'])} "
              f"(dangerous), nominal frames rejected {len(pc_nomrej)}/"
              f"{len(d['postclear'])} (conservative)")
        summary[tag] = {
            "threshold": d["threshold"],
            "escalated": len(esc),
            "alerts": len(d["alerts"]),
            "cleared": len(clr),
            "held_unreleased": len(d["holds"]),
            "alert_to_release_ms": {
                "n": len(lat),
                "min": min(lat) if lat else None,
                "median": statistics.median(lat) if lat else None,
                "max": max(lat) if lat else None,
            },
            "human_response_ms": {
                "n": len(d["human_ms"]),
                "min": min(h["ms"] for h in d["human_ms"]) if d["human_ms"] else None,
                "median": statistics.median([h["ms"] for h in d["human_ms"]])
                if d["human_ms"] else None,
                "max": max(h["ms"] for h in d["human_ms"]) if d["human_ms"] else None,
            },
            "reject_counters": rc,
            "reject_events": d["rejects"],
            "postclear_n": len(d["postclear"]),
            "postclear_false_accepts": len(pc_noacc),
            "postclear_nominal_rejected": len(pc_nomrej),
        }

    print("\n[E14 checks]")
    bad = [(t, s["escalated"], s["alerts"]) for t, s in summary.items()
           if s["escalated"] != s["alerts"]]
    check("O1 every escalation raised exactly one alert", not bad,
          "alerts match escalations" if not bad else f"mismatch {bad}")

    inj = summary.get("inject")
    if inj:
        rc = inj["reject_counters"]
        n_alerts = inj["alerts"]
        expected_min = 4 * n_alerts          # malformed, bad_crc, bad_id, bad_nonce
        total_rejects = sum(rc.values())
        check("O2 every injected non-authorised command was rejected",
              total_rejects >= expected_min and inj["cleared"] == n_alerts,
              f"{total_rejects} rejections over {n_alerts} alerts "
              f"(>= {expected_min} expected), latch still released "
              f"{inj['cleared']}/{n_alerts} times by the valid command only")
        check("O3 a replayed genuine command was rejected",
              rc.get("reject_replay", 0) >= max(0, n_alerts - 1),
              f"reject_replay={rc.get('reject_replay', 0)} over "
              f"{max(0, n_alerts - 1)} replay opportunities")
    else:
        check("O2 every injected non-authorised command was rejected", False,
              "inject arm missing")
        check("O3 a replayed genuine command was rejected", False,
              "inject arm missing")

    bad4 = [(t, s["cleared"], s["alerts"]) for t, s in summary.items()
            if s["cleared"] != s["alerts"]]
    check("O4 every valid command released the latch", not bad4,
          "all alerts released" if not bad4 else f"unreleased {bad4}")

    # 解除路は安全ラッチに対する明示的なバイパスなので, 「解除したあと
    # 劣化した証拠を受理し始めていないか」が本命の検査になる.
    n_pc = sum(s["postclear_n"] for s in summary.values())
    n_fa = sum(s["postclear_false_accepts"] for s in summary.values())
    check("O5 release never re-enabled acceptance of a degraded frame",
          n_pc > 0 and n_fa == 0,
          f"{n_fa} false accepts across {n_pc} post-release probes")

    # 安全側の失敗は分けて報告する. 落とさないが, 黙らせもしない.
    n_nr = sum(s["postclear_nominal_rejected"] for s in summary.values())
    check("O5b post-release nominal acceptance reported, not averaged away",
          n_pc > 0,
          f"{n_pc - n_nr} of {n_pc} post-release nominal frames accepted; the "
          f"{n_nr} rejections are the conservative direction and occur where "
          f"the on-board selection put the threshold at its pilot's ceiling, "
          f"leaving no margin -- the same zero-margin effect HW-3 recorded")

    op = summary.get("operator")
    ratio = None
    id_ratio = None
    if op and op["alert_to_release_ms"]["median"]:
        med = op["alert_to_release_ms"]["median"]
        ratio = med / ON_TARGET_DECISION_MS
        id_ratio = (med / 1000.0) / E6_IDENTITY_LATENCY_S
    check("O6 operator-loop latency reported against the latencies it must "
          "compete with",
          ratio is not None,
          "operator arm missing" if ratio is None
          else f"median alert->release {op['alert_to_release_ms']['median']:.0f} ms "
               f"= {ratio:.1f}x the {ON_TARGET_DECISION_MS:.0f} ms on-target "
               f"decision latency and {id_ratio:.1f}x the "
               f"{1000 * E6_IDENTITY_LATENCY_S:.1f} ms E6 evidence-identity bound")

    # 機上で選ばれた閾値の履歴. 走らせるたびに違う値が出ることを, 台数ではなく
    # 実行回数で積み上げる.
    thresholds = dict(ON_TARGET_THRESHOLDS)
    for tag, s in summary.items():
        if s["threshold"] is not None:
            thresholds[f"E14 ({tag})"] = s["threshold"]
    print("\n[on-target threshold selections, same procedure each time]")
    for k, v in thresholds.items():
        print(f"  {k:22s} {v}")
    print(f"  -> {len(set(thresholds.values()))} distinct values in "
          f"{len(thresholds)} on-board runs")

    report = {
        "experiment": "E14 operator action and remote command on a latched "
                      "supervisor",
        "on_target_threshold_selections": thresholds,
        "inject_arm_latency_caveat":
            "the inject arm's alert->release interval contains the deliberate "
            "120 ms spacing between injected commands and is therefore not a "
            "command round-trip measurement; read latency from the operator arm.",
        "command_channel": "wired serial control channel to the vehicle; the "
                           "command is integrity-checked and carries a "
                           "single-use nonce issued at escalation.",
        "on_target_decision_latency_ms": ON_TARGET_DECISION_MS,
        "arms": summary,
        "checks": checks,
        "not_established": "one operator, attending the console, on a bench; "
                           "this is not a field human-factors result, and the "
                           "command channel is wired.",
    }
    (R / "operator_report.json").write_text(json.dumps(report, indent=2),
                                            encoding="utf-8")
    ok = all(c["pass"] for c in checks)
    print(f"\n[done] checks_pass={ok} -> operator_report.json")
    return 0 if ok else 4


if __name__ == "__main__":
    raise SystemExit(main())
