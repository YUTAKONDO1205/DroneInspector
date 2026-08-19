"""microSD から回収した証跡レコードを読み、監督制御の判定を再生する。

なぜ再生できるのか
------------------
証跡レコード (.REC) に入っているのは **観測** だけである。監督制御の判定は
入っていない。コミットは監督制御より前に走るので、順序上そこには書けない
(src/modules/evidence/evidence_store.cpp の formatMeta のコメントを参照)。

代わりに、監督制御は観測列の純関数として設計されている。レコードを frame_id
順に読めば、機体上で起きたのと同じ状態遷移がホスト側で復元できる。
判定が知りたければ再生すればよく、機体に書かせる必要はない。

このスクリプトができること
--------------------------
1. .REC のヘッダ検証 (magic / CRC-32 / 名前と中身の一致) — 実機の索引再構築と
   同じ順序で判定する
2. q の再計算 — 保存された画素から計算し直し、機体が記録した q と突き合わせる
   (実機とホストの数値一致を、実運用のデータでそのまま点検できる)
3. 監督制御の再生 — 状態、遷移、棄却理由、再撮像回数を復元する

使い方
------
    python tools/replay_supervisor.py <SDカードの EV ディレクトリ>
    python tools/replay_supervisor.py EV --csv out.csv
"""

from __future__ import annotations

import argparse
import binascii
import math
import os
import struct
import sys

# --- src/core/config.h と一致させること ------------------------------------
V_REF = 10.142954279589901
C_REF = 0.019227809594786666
T_CLIP = 0.1
EPS = 1e-9
CLIP_LOW = 5
CLIP_HIGH = 250
PATCH = 227

DELTA = 0.30          # CONF_THRESHOLD
M_MIN = 0.298584      # MARGIN_M_MIN
Q_MIN = 0.98
N_MAX = 2
CAPTURE_FAIL_MAX = 2
STORAGE_FAIL_MAX = 2

MAGIC = 0x31525645     # 'EVR1'
HEADER = 16


# ---------------------------------------------------------------------------
# レコードの読み出し
# ---------------------------------------------------------------------------
class Record:
    def __init__(self, path: str) -> None:
        self.path = path
        self.name_id = None
        self.header_id = None
        self.status = "ok"
        self.meta = {}
        self.pixels = b""

        base = os.path.basename(path)
        stem = os.path.splitext(base)[0]
        if stem.isdigit():
            self.name_id = int(stem)

        with open(path, "rb") as f:
            raw = f.read()

        if len(raw) < HEADER:
            self.status = "short_record"
            return

        magic, header_id, length, crc = struct.unpack("<IIII", raw[:HEADER])
        self.header_id = header_id

        if magic != MAGIC:
            self.status = "bad_magic"
            return
        # 参照完全性は局所完全性と別物である。CRC が通ることは
        # 「このファイルが壊れていない」であって「その ID のレコードである」ではない。
        if self.name_id is not None and header_id != self.name_id:
            self.status = "name_mismatch"
            return

        payload = raw[HEADER:HEADER + length]
        if len(payload) != length:
            self.status = "short_record"
            return
        if binascii.crc32(payload) & 0xFFFFFFFF != crc:
            self.status = "crc_mismatch"
            return

        nl = payload.find(b"\n")
        if nl < 0:
            self.status = "no_metadata"
            return

        for token in payload[:nl].decode("ascii", "replace").split():
            if "=" in token:
                k, v = token.split("=", 1)
                self.meta[k] = v

        self.pixels = payload[nl + 1:]

    @property
    def frame_id(self) -> int:
        return int(self.meta.get("frame", self.name_id or -1))

    @property
    def q(self) -> float:
        return float(self.meta.get("q", "nan"))

    @property
    def score(self) -> float:
        return float(self.meta.get("conf", "nan"))

    @property
    def score_valid(self) -> bool:
        return self.meta.get("sval", "0") == "1"


# ---------------------------------------------------------------------------
# q の再計算
# ---------------------------------------------------------------------------
def recompute_q(pixels: bytes, side: int = PATCH):
    n = side * side
    if len(pixels) != n:
        return None

    px = list(pixels)

    def reflect101(i, m):
        if i < 0:
            return -i
        if i >= m:
            return 2 * m - i - 2
        return i

    lap = [0] * n
    sum_g = 0
    sum_l = 0
    clipped = 0
    for y in range(side):
        for x in range(side):
            v = px[y * side + x]
            sum_g += v
            if v <= CLIP_LOW or v >= CLIP_HIGH:
                clipped += 1
            lv = (px[reflect101(y - 1, side) * side + x]
                  + px[reflect101(y + 1, side) * side + x]
                  + px[y * side + reflect101(x - 1, side)]
                  + px[y * side + reflect101(x + 1, side)]
                  - 4 * v)
            lap[y * side + x] = lv
            sum_l += lv

    mean_g = sum_g / n
    mean_l = sum_l / n
    acc_g = sum((px[i] - mean_g) ** 2 for i in range(n))
    acc_l = sum((lap[i] - mean_l) ** 2 for i in range(n))

    lap_var = acc_l / n
    rms_c = math.sqrt(acc_g / n) / 255.0
    clip_f = clipped / n

    sharp = max(min(1.0, lap_var / V_REF), EPS)
    contr = max(min(1.0, rms_c / C_REF), EPS)
    expo = max(max(0.0, 1.0 - clip_f / T_CLIP), EPS)
    return (sharp * contr * expo) ** (1.0 / 3.0)


# ---------------------------------------------------------------------------
# 監督制御の再生
# src/modules/supervisor/supervisor_module.cpp と同じ順序で判定する。
# ---------------------------------------------------------------------------
class Supervisor:
    def __init__(self) -> None:
        self.state = "NORMAL_INSPECTION"
        self.retry = 0
        self.capture_fails = 0
        self.storage_fails = 0
        self.latched = False
        self.best = None      # (q, score, frame_id)

    def step(self, *, capture_ok, storage_ok, q, score, score_valid, frame_id):
        if self.latched:
            return {"state": "SAFE_TERMINATION", "transition": "LATCHED",
                    "reason": "NONE", "retry": self.retry, "damage": False}

        if not capture_ok:
            self.capture_fails += 1
            if self.capture_fails >= CAPTURE_FAIL_MAX:
                self.state, self.latched = "SAFE_TERMINATION", True
                self._close()
            else:
                self.state = "CAPTURE_RECOVERY"
            return {"state": self.state, "transition": "CAPTURE_FAIL",
                    "reason": "CAPTURE_FAILED", "retry": self.retry, "damage": False}
        self.capture_fails = 0

        if not storage_ok:
            self.storage_fails += 1
            if self.storage_fails >= STORAGE_FAIL_MAX:
                self.state, self.latched = "SAFE_TERMINATION", True
                self._close()
            else:
                self.state = "STORAGE_RECOVERY"
            return {"state": self.state, "transition": "STORAGE_FAIL",
                    "reason": "STORAGE_FAILED", "retry": self.retry, "damage": False}
        self.storage_fails = 0

        # コミット済みなのでタプル候補になる。
        if self.best is None or q > self.best[0]:
            self.best = (q, score, frame_id)

        quality_reject = q < Q_MIN
        margin_reject = score_valid and abs(score - DELTA) < M_MIN
        class_positive = score_valid and score >= DELTA
        fused = quality_reject or margin_reject or not score_valid

        if fused:
            if not score_valid:
                reason = "SCORE_MISSING"
            elif quality_reject and margin_reject:
                reason = "QUALITY_AND_MARGIN"
            elif quality_reject:
                reason = "LOW_QUALITY"
            else:
                reason = "LOW_DECISION_MARGIN"

            if self.retry < N_MAX:
                self.retry += 1
                self.state = "REOBSERVATION"
                return {"state": self.state, "transition": "REOBSERVE",
                        "reason": reason, "retry": self.retry, "damage": False}

            if reason != "SCORE_MISSING":
                reason = "RETRY_EXHAUSTED"
            self._close()
            self.state = "NORMAL_INSPECTION"
            return {"state": self.state, "transition": "ESCALATE",
                    "reason": reason, "retry": 0, "damage": False}

        transition = "ACCEPT_POSITIVE" if class_positive else "ACCEPT_NEGATIVE"
        self._close()
        self.state = "NORMAL_INSPECTION"
        return {"state": self.state, "transition": transition,
                "reason": "NONE", "retry": 0, "damage": class_positive}

    def _close(self):
        self.retry = 0
        self.best = None


# ---------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("evidence_dir", help="SD カードの EV ディレクトリ")
    ap.add_argument("--csv", help="再生結果の書き出し先")
    ap.add_argument("--check-q", action="store_true",
                    help="保存画素から q を計算し直して突き合わせる (遅い)")
    args = ap.parse_args()

    paths = sorted(
        os.path.join(args.evidence_dir, n)
        for n in os.listdir(args.evidence_dir)
        if n.lower().endswith(".rec")
    )
    if not paths:
        print(f"{args.evidence_dir} にレコードがない", file=sys.stderr)
        return 1

    records = [Record(p) for p in paths]
    healthy = [r for r in records if r.status == "ok"]
    healthy.sort(key=lambda r: r.frame_id)

    status_counts = {}
    for r in records:
        status_counts[r.status] = status_counts.get(r.status, 0) + 1

    print(f"records            : {len(records)}")
    for k, v in sorted(status_counts.items()):
        print(f"  {k:<18}: {v}")

    worst_q = 0.0
    rows = []
    sup = Supervisor()

    for r in healthy:
        q = r.q
        if args.check_q and r.pixels:
            rq = recompute_q(r.pixels)
            if rq is not None:
                worst_q = max(worst_q, abs(rq - q))

        out = sup.step(capture_ok=True, storage_ok=True, q=q,
                       score=r.score, score_valid=r.score_valid,
                       frame_id=r.frame_id)
        rows.append((r.frame_id, q, r.score, int(r.score_valid),
                     out["state"], out["transition"], out["reason"],
                     out["retry"], int(out["damage"])))

    accepted = sum(1 for row in rows if row[8])
    escalated = sum(1 for row in rows if row[5] == "ESCALATE")
    reobserved = sum(1 for row in rows if row[5] == "REOBSERVE")

    print()
    print(f"replayed           : {len(rows)}")
    print(f"  accepted damage  : {accepted}")
    print(f"  re-observations  : {reobserved}")
    print(f"  escalations      : {escalated}")
    print(f"  final state      : {sup.state}"
          f"{' (LATCHED)' if sup.latched else ''}")
    if args.check_q:
        print(f"  max |q_dev-q_host|: {worst_q:.3e}")

    if args.csv:
        with open(args.csv, "w", encoding="utf-8", newline="") as f:
            f.write("frame_id,q,score,score_valid,state,transition,reason,"
                    "retry,damage_event\n")
            for row in rows:
                f.write(",".join(str(x) for x in row) + "\n")
        print(f"\nwrote {args.csv}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
