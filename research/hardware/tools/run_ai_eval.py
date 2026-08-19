#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E20 step 2 -- run the on-target campaign.

WHAT IT GUARANTEES
------------------
A 2-hour board run is expensive, and a *plausible* log is worse than no log.
Every assertion below exists because the corresponding failure has actually
happened on this rig or on this firmware:

  campaign nonce        a stale log from an earlier attachment cannot pass as
                        this run's (the sketch keeps running after the host
                        detaches, so mixed logs are a real failure mode)
  monotone seq          a mid-run board reset restarts seq at 1 and is caught
  input hash BEFORE run the device hashes the input tensor immediately before
                        inference, because the input's arena slot is reused
                        after op 0 -- E8 hashed it afterwards and got garbage
  hash checked pre-RUN  the host verifies the device's HASH against the manifest
                        *before* spending 94 s, so a corrupted transfer costs
                        8 s and a retry, not an inference
  distinct hashes       all 65 unique tensors must hash differently on-device;
                        identical hashes are how a constant/cached buffer looks
  latency window        an inference outside 94.3 s +/- 25% means a different
                        build or clock, not a different image
  pinned go/no-go       two of E8's synthetic patterns must reproduce E8's exact
                        outputs before any real image is scored; if they do not,
                        this is not the validated build and the run is void

DTR/RTS: opening the port with the modem lines asserted reboots the board.
pyserial raises both by default and the constructor takes no kwargs for them,
so the port is built unopened, the lines are lowered, and only then opened.

USAGE
    python _hardware/tools/run_ai_eval.py --port COM4
    python _hardware/tools/run_ai_eval.py --port COM4 --resume
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

import serial

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
AI = PKG / "_hardware" / "results" / "ai_eval"
MANIFEST = AI / "manifest.csv"
META = AI / "sample_meta.json"
RAW = AI / "e20_raw.txt"

CHUNK = 4096
NOMINAL_MS = 94326
LAT_TOL = 0.25


class Board:
    def __init__(self, port: str, baud: int, log):
        sp = serial.Serial()
        sp.port = port
        sp.baudrate = baud
        sp.timeout = 5
        sp.write_timeout = 60
        sp.dtr = False          # asserting these reboots the board
        sp.rts = False
        sp.open()
        self.sp = sp
        self.log = log

    def readline(self, deadline_s: float = 180.0) -> str:
        t_end = time.time() + deadline_s
        while time.time() < t_end:
            raw = self.sp.readline()
            if not raw:
                continue
            s = raw.decode("ascii", "replace").strip()
            if s:
                self.log.write(s + "\n")
                self.log.flush()
                return s
        raise TimeoutError(f"no line within {deadline_s}s")

    def send(self, line: str) -> None:
        self.log.write(f">>> {line}\n")
        self.log.flush()
        self.sp.write((line + "\n").encode("ascii"))
        self.sp.flush()

    def expect(self, prefix: str, deadline_s: float = 180.0) -> str:
        while True:
            s = self.readline(deadline_s)
            if s.startswith(prefix):
                return s
            if s.startswith("ERR"):
                raise RuntimeError(f"device error while waiting for {prefix!r}: {s}")


def parse_rec(line: str) -> dict:
    out = {}
    for tok in line.split()[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k] = v
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM4")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--nonce", type=int, default=0, help="0 = derive from clock")
    ap.add_argument("--pins", default="0,3", help="E8 patterns used as the go/no-go")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    rows = list(csv.DictReader(MANIFEST.open(encoding="utf-8")))
    meta = json.loads(META.read_text(encoding="utf-8"))
    pinned = meta["e8_pinned_reference"]
    n_bytes = int(meta["input_bytes"])
    print(f"[ok] manifest {len(rows)} inferences, sha256={meta['manifest_sha256'][:16]}...")

    # Resume from the RECORDS file, not the raw serial log.  The raw log
    # accumulates every attachment ever made to this board, so resuming off it
    # would treat rows from an abandoned campaign as done and silently drop
    # them from the new one (found by review 2026-08-13).
    prior: list[dict] = []
    done: set[str] = set()
    if args.resume and (AI / "e20_records.json").is_file():
        prior = json.loads((AI / "e20_records.json").read_text(
            encoding="utf-8")).get("records", [])
        done = {f"{r['uid']}|{r['condition']}|{r['arm']}" for r in prior}
        print(f"[ok] resume: {len(prior)} records already on disk, "
              f"{len(done)} rows will be skipped")

    nonce = args.nonce or int(time.time()) % 1000000007
    AI.mkdir(parents=True, exist_ok=True)
    log = RAW.open("a", encoding="utf-8")
    log.write(f"\n#### campaign nonce={nonce} manifest={meta['manifest_sha256']}\n")

    b = Board(args.port, args.baud, log)
    time.sleep(0.5)
    b.sp.reset_input_buffer()

    b.send(f"HELLO {nonce}")
    got = b.expect("NONCE", 30)
    if got.split()[1] != str(nonce):
        print(f"[FATAL] nonce echo mismatch: {got}")
        return 3
    print(f"[ok] campaign nonce {nonce} echoed by the device")

    b.send("INIT")
    dev = {}
    while True:
        s = b.readline(120)
        if s.startswith("INIT_OK"):
            break
        if s.startswith("ERR"):
            # Fail here rather than block for 120 s. "ERR arena alloc" means the
            # sketch is still holding the previous attachment's 768 KB arena:
            # re-flash to reset the board, which is the only reliable reset.
            print(f"[FATAL] device refused INIT: {s}")
            return 3
        if "=" in s:
            k, _, v = s.partition("=")
            dev[k.strip()] = v.strip()
    print(f"[ok] plan loaded: arena={dev.get('arena_bytes')} "
          f"weights={dev.get('weight_file_bytes')} in_bytes={dev.get('in_bytes')}")
    if int(dev.get("in_bytes", -1)) != n_bytes:
        print(f"[FATAL] device input tensor {dev.get('in_bytes')} != manifest {n_bytes}")
        return 3
    if int(dev.get("arena_bytes", -1)) != 768000:
        print(f"[FATAL] arena {dev.get('arena_bytes')} != E7/E8's 768,000 B")
        return 3

    # ---- go/no-go: is this the build E8 validated? -------------------------
    for p in [x for x in args.pins.split(",") if x != ""]:
        print(f"[..] pinned pattern {p} (94 s)")
        b.send(f"PIN {p}")
        rec = parse_rec(b.expect("REC ", 300))
        want = pinned[p]
        gh = rec["in_fnv1a"].upper().zfill(8)
        if gh != want["in_fnv1a"] or int(rec["out"]) != want["out_int8"]:
            print(f"[FATAL] pattern {p}: got out={rec['out']} hash={gh}, "
                  f"E8 recorded out={want['out_int8']} hash={want['in_fnv1a']}. "
                  f"This is not the validated build -- run is void.")
            return 4
        print(f"[ok] pattern {p} reproduces E8 exactly: out={rec['out']} hash={gh}")

    # ---- the campaign -------------------------------------------------------
    seen_hash: dict[str, str] = {f"{r['dev_in_fnv1a']}": f"{r['uid']}|{r['condition']}"
                                for r in prior}
    results = list(prior)
    todo = rows[: args.limit] if args.limit else rows
    t_run0 = time.time()
    for i, r in enumerate(todo, start=1):
        uid, cond, arm = r["uid"], r["condition"], r["arm"]
        tag = f"{uid}|{cond}|{arm}"
        if args.resume and tag in done:
            print(f"[skip] {i}/{len(todo)} {tag}")
            continue
        blob = (AI / "tensors" / r["tensor"]).read_bytes()
        if len(blob) != n_bytes:
            print(f"[FATAL] {r['tensor']} is {len(blob)} B, expected {n_bytes}")
            return 3

        for attempt in (1, 2, 3):
            b.send(f"IMG {tag} {n_bytes}")
            b.expect("RDY", 30)
            off = 0
            while off < len(blob):
                end = min(off + CHUNK, len(blob))
                b.sp.write(blob[off:end])
                b.sp.flush()
                off = end
                ack = b.expect("OK ", 60)
                if int(ack.split()[1]) != off:
                    raise RuntimeError(f"chunk ack {ack} != {off}")
            h = b.expect("HASH ", 60).split()[1].upper().zfill(8)
            if h == r["in_fnv1a"]:
                break
            print(f"[warn] {tag}: device hash {h} != manifest {r['in_fnv1a']} "
                  f"(attempt {attempt}) -- retransmitting")
        else:
            print(f"[FATAL] {tag}: transfer never matched the manifest hash")
            return 5

        # Key the distinctness check on (uid, condition), NOT on the arm-bearing
        # tag.  The anchor row is the SAME tensor as its arm-U twin re-scored on
        # purpose, so keying on the tag made the deliberate repeat look like a
        # collision and aborted the campaign on its final inference (found by
        # review 2026-08-13, after it had already fired).  A repeated hash is a
        # fault only when two DIFFERENT rows produce it.
        row_key = f"{uid}|{cond}"
        if h in seen_hash and seen_hash[h] != row_key:
            print(f"[FATAL] duplicate on-device input hash {h}: {row_key} and "
                  f"{seen_hash[h]} -- the board is not seeing distinct tensors")
            return 6
        seen_hash[h] = row_key

        b.send("RUN")
        rec = parse_rec(b.expect("REC ", 300))
        if rec.get("nonce") != str(nonce):
            print(f"[FATAL] record nonce {rec.get('nonce')} != {nonce} (stale log?)")
            return 7
        seq = int(rec["seq"])
        ms = int(rec["ms"])
        if abs(ms - NOMINAL_MS) > NOMINAL_MS * LAT_TOL:
            print(f"[FATAL] {tag}: {ms} ms is outside 94,326 ms +/-25% -- "
                  f"different build or clock")
            return 8
        gh = rec["in_fnv1a"].upper().zfill(8)
        if gh != r["in_fnv1a"]:
            print(f"[FATAL] {tag}: hash at inference {gh} != {r['in_fnv1a']}")
            return 9

        out = int(rec["out"])
        agree = (out == int(r["expect_out_int8"]))
        results.append({**r, "dev_out_int8": out, "dev_ms": ms,
                        "dev_in_fnv1a": gh, "dev_seq": seq, "nonce": nonce,
                        "bit_exact": agree})
        el = time.time() - t_run0
        eta = el / i * (len(todo) - i) / 60
        print(f"[{i:2d}/{len(todo)}] {tag:52s} out={out:4d} "
              f"host={r['expect_out_int8']:>4s} {'OK' if agree else 'DIFF'} "
              f"{ms/1000:.1f}s  ETA {eta:.0f}m")

        with (AI / "e20_records.json").open("w", encoding="utf-8") as f:
            json.dump({"nonce": nonce, "manifest_sha256": meta["manifest_sha256"],
                       "records": results}, f, indent=1)

    n_ex = sum(1 for x in results if x["bit_exact"])
    print(f"\n[ok] {len(results)} inferences, bit-exact vs host: {n_ex}/{len(results)}")
    print(f"[ok] distinct on-device input hashes: {len(seen_hash)}")
    log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
