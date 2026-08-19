# E16–E17 — worst-case execution time, and the general properties of filesystem atomicity

All numbers below were produced on the actual board (Sony Spresense, CXD5602,
Cortex-M4F, with the Spresense camera board) on 2026-08-11 and are recomputed
from the committed artifacts in `results/` by `tools/analyze_wcet.py` and
`tools/analyze_atomic.py`. Firmware was built and flashed from `arduino-cli`
(Spresense core 3.4.5) by `tools/flash.ps1`. The board enumerated as **COM4**.

**Why these two.** After E13–E15 the manuscripts still carried two items as
unestablished, and they were the last two that a bench could actually close:

| was unestablished | now |
|---|---|
| WCET of the supervisory decision path | E16 — 360 timed gate executions over 18 controlled inputs, plus capture, interference, and three deadline-enforcement mechanisms |
| filesystem atomicity | E17 — reset injected at a commanded offset into four commit protocols, swept across the write window |

The three items that remain untested are unchanged and are still not claimed:
**power consumption** (no instrument), **an actual flight** (no airframe), and
**field accuracy** (no site).

---

## 1. E16 — WCET of the supervisory decision path

`firmware/QWcet`, artifacts `results/e16dep_raw.txt`, `e16cap_raw.txt`,
`e16int_raw.txt`, `e16wdg_raw.txt`, `e16wdghw_raw.txt`, report
`results/wcet_report.json`.

What was missing was not a number. E5 already reported a median: the board
scores a 227×227 crop in **275 ms**. A supervisory deadline needs an upper
bound, and an upper bound is only a property of the code if execution time does
not depend on the input. If it does depend on the input, then any "observed
maximum" is a property of the input set that happened to be exercised. So the
first question is not *how large* but *whether*.

### 1.1 The gate is input-dependent in double precision, and constant-time in float

The timed function is the same `computeDouble` / `computeFloat` used by
`QParity` (E1) and `QRecapture3` (E5) — not a re-implementation. Twelve
synthetic 227×227 patterns chosen to move the two candidate mechanisms
independently (how often the clipping branch is taken, and how much variety
there is in the accumulated magnitudes) were timed alongside the six real
227×227 image fixtures burned into E1. 20 repetitions each, 360 timed
executions per arithmetic path.

| | double | float |
|---|---:|---:|
| slowest input (per-input median) | **294,208 µs** (`fx_n_00017_clean`) | 79,985 µs |
| fastest input (per-input median) | **194,363 µs** (`zeros`) | 79,955 µs |
| slowest / fastest | **1.514×** | **1.00038×** |
| range as % of the median input | **39.01 %** | **0.04 %** |
| repeat range within one input (median) | 50 µs | 41 µs |
| input effect ÷ repeat noise | **1,997×** | **0.7×** |
| all 360 samples, min–max | 194,362 – 294,234 µs | 79,954 – 80,004 µs |

Read the last two rows together. In double precision the difference between
inputs is three orders of magnitude larger than the run-to-run noise, so the
input is what sets the time. In float the difference between inputs is *smaller
than* the noise of repeating one input — there is no input effect to measure.
The float path is also **3.201×** faster.

**The variation lives in the arithmetic, not in the branch.** The clipping
branch (`v <= 5 || v >= 250`) does not explain the ordering: `zeros` and `clip5`
both take it on all 51,529 pixels yet differ by 14.9 ms, and the four slowest
inputs take it on between 0 and 62 pixels. Swapping only the arithmetic — same
loops, same bounds, same branch — removes the input dependence entirely. Since
the Cortex-M4F's FPU is single-precision, the `double` path runs in software
while the `float` path runs in hardware, which is where the two results point.
The pattern across inputs is consistent with the cost of the software routines
depending on the operands (uniform frames, whose deviations are exactly zero,
are the fastest; textured frames the slowest), but this experiment measured
execution time, not cycles per operation, so that last step is an explanation of
the ordering rather than a measurement of it.

**The worst case is an ordinary inspection image, not an adversarial one.** All
six real fixtures land in the top seven of eighteen; every synthetic corner case
(all-zero, all-max, checkerboard, half/half, impulse) is *faster* than every
real photograph. A test campaign built from corner cases would have
**underestimated** the bound. The slowest input overall is a clean crack image.

| input | clip px | median double | median float |
|---|---:|---:|---:|
| zeros | 51,529 | 194,363 | 79,985 |
| mid128 | 0 | 208,919 | 79,964 |
| max255 / clip5 / clip250 | 51,529 | 209,255 | 79,955–79,964 |
| impulse | 51,529 | 211,910 | 79,985 |
| halves | 51,529 | 225,521 | 79,973 |
| checker8 | 51,529 | 240,523 | 79,955 |
| ramp | 1,362 | 242,244 | 79,955 |
| sparse_clip1 | 486 | 269,648 | 79,964 |
| checker1 | 51,529 | 274,867 | 79,955 |
| **fx_p_00006_motion_blur_25** | 0 | **287,388** | 79,979 |
| **fx_p_00006_underexpose_035** | 0 | **287,989** | 79,979 |
| **fx_n_00017_gauss_blur_k15** | 0 | **289,210** | 79,955 |
| **fx_n_00017_lowcontrast_030** | 0 | **291,151** | 79,973 |
| **fx_p_00006_clean** | 0 | **291,864** | 79,985 |
| rand | 2,499 | 292,627 | 79,979 |
| **fx_n_00017_clean** | 62 | **294,208** | 79,979 |

This is a design choice, not a defect to fix silently. E1 established that the
double path reproduces the host to 9.0×10⁻¹⁴ and moves no gate decision; the
float path is what makes the deadline predictable. **Numerical reproducibility
and timing predictability are bought against each other**, and the measured
exchange rate is 3.2× throughput and a 39 % input-dependent range against
1.00038× — with the caveat that E1 also measured where float and double disagree
(`fx_p_00006_underexpose_035`: q = 0.866148 double vs 0.866076 float).

**Caveat.** This is measurement-based timing analysis. No static analysis of the
binary was done and no interference model is claimed, so the observed maximum
over these 18 inputs is not a proven worst case. What is established is the
ordering — that in double the bound is an input-set property and in float it is
not — and that is what the deadline argument actually needs.

### 1.2 Capture is flat, but its first frame is not

120 consecutive captures at 320×240 YUV422, all 120 available, **120 distinct
frame hashes** (a run of identical hashes is how this sensor reports a setting it
cannot honour, so this is checked, not assumed).

| | µs |
|---|---:|
| `theCamera.begin()` | 1,049,590 |
| first capture after begin | **516,744** |
| steady captures (n=119) | 233,424 – **233,516** – 233,718 |
| steady spread | **0.126 %** |
| centre 227×227 crop | 3,997 |

The first capture costs **2.21×** the steady one. This corrects a reading of the
E5 closed-loop artifact, where `us_capture` ran 164,944–521,097 µs — a 168 %
spread that invites the conclusion that capture is wildly variable. Isolated, it
is flat to 0.13 %, and the spread was the cold first frame mixed in with the
steady ones. For a deadline this matters in the opposite direction from the
gate: capture needs a **start-up** allowance, not an input allowance.

### 1.3 Camera streaming does not perturb the gate

Same input (`rand`, hash B04B19C1), 20 repetitions with the camera stopped and 20
with it streaming at 30 fps.

| | min | median | max |
|---|---:|---:|---:|
| quiet | 292,597 | 292,621 | 292,647 |
| streaming | 292,597 | 292,627 | 292,647 |

Median inflation **0.00 %**, max inflation **0.00 %**. On this single-core target
the camera's interrupts and DMA are not a measurable interference source for the
gate. This is a negative result and is reported as one.

### 1.4 Deadline enforcement: three mechanisms, measured

The supplementary material (`_supplementary/drone_deployment/05_cyber_physical_integration.md`)
lists a WCET watchdog over gate+classifier as **"Proposed only"** — no artefact
implemented it. Three mechanisms are implemented and measured here against the
same injected overrun (4 gate passes, ≈1.17 s, against a 350 ms budget).

| mechanism | detects? | verdict | how far past the deadline |
|---|---|---|---:|
| `post` — check elapsed after the gate returns | 20/20 | CAPTURE_FAIL 20/20 | **820,468 – 820,499 µs** |
| `ckpt` — check at each row inside the gate | 20/20 | CAPTURE_FAIL 20/20 | **91 – 153 µs** |
| `hw` — hardware watchdog over the gate | yes | NuttX assertion panic → reboot | n/a (fail-stop) |

* **`post` is nearly useless as enforcement.** It reports the miss correctly, but
  by the time it can, the supervisor is 0.82 s past its deadline — the whole
  overrun has already been spent. It detects; it does not enforce.
* **`ckpt` enforces to 153 µs**, i.e. **5,363× tighter** worst-case overshoot
  than `post`, because it can abandon the computation mid-frame. It aborted at
  row 231 in all 20 trials (row 231 = row 4 of the second, variance pass), which
  is itself evidence that the abort point is deterministic. Its price on the
  nominal path is **+5,207 µs, 1.779 %** — measured by running plain and
  checkpointed gates alternately on the same input, 20 times each, with the
  checkpointed run completing every time.
* **`hw` is fail-stop, not graceful.** On this core `Watchdog.start()` expiring
  does not produce a clean reset that a supervisor can handle: it raises a NuttX
  assertion panic (`_assert: Assertion failed panic`), dumps registers, stacks
  and the task table, and reboots. `survived=1` was never printed. It bounds the
  overrun, but it destroys the supervisor state rather than transitioning it,
  so it cannot implement "deadline miss → CAPTURE_FAIL"; it can only implement
  "deadline miss → the vehicle restarts".

So a deadline **can** be enforced on this target, and the only mechanism that
enforces it *and* leaves the supervisor able to act is the in-loop checkpoint,
at a measured cost of 1.8 % on the nominal path.

### 1.5 Build note: two dropped stores, and why the timings are still sound

In this sketch's build, `computeDouble()` returns a `Metrics` whose **last two
fields (`clip_frac`, `q`) are not stored** — the optimizer drops those two
`O(1)` tail assignments, and reading them yields stale caller locals. The first
two fields are stored and are correct: `lap_var` and `rms_contrast` for
`fx_n_00017_clean` come back as 51.227040 and 0.066878, **bit-identical to E1's
committed `parity_device_raw.txt`**. Since both `O(n)` passes over all 51,529
pixels are demonstrably executed and exact, and what is dropped is one division
and one `pow()` call against a 200 ms total, `us_double` is unaffected.

The reported metric values are therefore reconstructed in the caller from
`lap_var`, `rms_contrast` and an independently counted clip count, using the
same order and the same `eps` as `quality_calibration.py`. This is checked, not
assumed: for all six real fixtures the reconstructed values match E1 exactly
(`fx_n_00017_clean` q = 0.995973 vs E1's 0.995973119; `fx_p_00006_underexpose_035`
q = 0.866148 double / 0.866076 float vs E1's 0.866147690 / 0.866076).

`E16DBG` dumps the raw 32 bytes of the returned struct and is kept in the
firmware as the evidence for the paragraph above.

### 1.6 Reproduction

```powershell
powershell -File tools\flash.ps1 -Sketch firmware\QWcet -Port COM4
powershell -File tools\wcet_run.ps1 -Port COM4 -Reps 20 -CapN 120 `
          -WdgTrials 20 -BudgetUs 350000 -Overrun 3 -WdgHwMs 200
python tools\analyze_wcet.py
```

`wcet_run.ps1` takes `-SkipCamera` if no camera board is fitted; arms A and D
do not need one. The camera arm sets **both** `begin()` and
`setStillPictureImageFormat()` — with only the former, `begin()` returns 0 and
every frame still comes back unavailable (observed: 120/120).

---

## 2. E17 — filesystem atomicity, general properties

`firmware/QAtomic`, artifact `results/e17atomic_raw.txt`, report
`results/atomic_report.json`.

E10 interrupted one commit procedure five times; E13 interrupted the same one
eighteen times with real cable pulls. Both answered "what happened to this
procedure under this fault, this many times." Neither answers what a designer
actually needs: **which operations are atomic on this filesystem**, and
therefore which commit protocol is safe to build an evidence store on.

**Fault model.** A watchdog is armed at a host-commanded delay and the commit
procedure is then run, so the interruption lands at a *chosen* offset in the
write window rather than wherever a human happened to pull a cable. On this core
the expiry is not a clean reset: it raises a NuttX assertion panic, dumps
registers and the task table, and reboots. Execution stops mid-write; **rail
voltage is not removed**. This is E10's fault class with the interruption point
under control, not E13's. It does not replace E13's cable pulls — it trades
fault severity for a controllable position and an order of magnitude more
trials.

**Design.** Four commit protocols × two payload sizes (1 KB and 96 KB) × 40
delays swept across the measured protocol duration = **320 trials, 316 of them
actually interrupted** (4 finished before the watchdog fired and are counted
separately, not as interruptions). Four untouched canary files with known CRCs
are rewritten before every trial and verified after, so collateral damage is
separated from damage to the file being written.

### 2.1 What held everywhere

Across all **316** interruptions, at every offset, in every protocol:

| | |
|---|---:|
| records that opened and verified **wrongly** | **0** |
| filesystem mount failures after reboot | **0** |
| trials with any canary damaged, missing or short | **0** |
| files left at a **partial** length | **0** |

The last row is the general property the manuscripts were missing. Every
surviving file, in every trial, was either absent or an exact whole number of
complete records — the only sizes ever observed were 1,040 B (one 1 KB record),
98,320 B (one 96 KB record), 3,144 and 4,192 B (three and four 1 KB log
records), and 196,656 B (two 96 KB log records). **No intermediate length
occurred once.** So on this store an interruption cannot manufacture a
half-record that looks like a record: content atomicity holds at record
granularity, and `close()` is the commit point.

### 2.2 What does *not* hold: every protocol that touches more than one thing

Sweeping the interruption point turns each protocol into a phase map, and the
boundaries are sharp and monotone in the delay — not scattered.

| protocol | payload | states as the interruption moves later | bad window |
|---|---|---|---:|
| **single** (one self-describing file) | 1 KB | absent (1–70 ms) → valid (72–80 ms) | **none** |
| | 96 KB | absent (1–617 ms) → valid (633 ms) | **none** |
| **twofile** (record + index) | 1 KB | neither (1–67) → **record, no index (71–140)** → both (144–152) | **19/40** |
| | 96 KB | neither (1–621) → **record, no index (639–694)** → both (712) | 4/39 |
| **rename** (write tmp, then rename) | 1 KB | old intact (1–67) → old + tmp (72–82) → **destination gone (87–198)** | **23/40** |
| | 96 KB | old intact (1–603) → old + tmp (623–743) → **destination gone (763–783)** | 2/40 |
| **applog** (append + commit trailer) | 1 KB | 3 records (1–27) → **whole log gone (29–69)** → 4 records (71–79) | **21/39** |
| | 96 KB | 2 records (1–277) → **whole log gone (293–634)** | 22/40 |

Three findings follow, and only the first was already known.

**(a) The two-file commit tears, and the window is now measured.** E13 reported
18 of 18 disagreements and could say nothing about when. Here the disagreement
is confined to the interval between the record's commit point and the index's:
71–140 ms of a 150 ms protocol at 1 KB, catching **19 of 40** interruptions.
Every one is an *orphan record* — the record is complete and correct, the index
does not mention it. At 96 KB the same window is 639–694 ms of 710 ms and
catches only 4 of 39, because the write phase dominates and most interruptions
land before anything is committed. So the exposure is not a constant; it is the
fraction of the procedure that sits between the two commit points, and it gets
**worse for small records**, which is the opposite of the intuition that big
writes are riskier.

**(b) `rename()` exists but does not give an atomic commit.** `rename()` returns
0 on SmartFS, so the usual durable-commit idiom is available in the API. It does
not behave atomically. It never left a torn file — **0 torn commits in 80
interruptions** — but it has a window in which it has already destroyed the
destination and not yet put the new file there: 87–198 ms of a 196 ms procedure
at 1 KB, hitting **23 of 40** interruptions. In those trials the evidence store
held *neither* the old record nor the new one, only a staging file under a name
the recovery path has no reason to trust. A protocol that writes to `tmp` and
renames is therefore **less** safe here than one that just writes the final file
once.

**(c) An interrupted append can destroy records that were already committed.**
This is the most consequential result. In the append-log protocol, three (or
two, at 96 KB) records were written and closed by earlier, *completed*
write→close cycles before the interrupted append began. In **43 of 79**
interruptions the entire log file was gone after reboot — not truncated back to
the last good record, gone. Free space confirms it rather than the absence of
the file alone: in a representative trial the store held 3,223,552 B free before
seeding, 3,219,456 B after three successful appends, and **3,227,648 B after the
reset**, i.e. back to the empty-store baseline with the log's space reclaimed.

The record framing itself was never the problem: whenever the log survived, it
scanned to a clean whole number of records, with **0 mid-log corruption and 0
trailing bytes** in every trial. The self-indexing design does what it was meant
to do — there is no separate index to disagree with, so **0 disagreements in 79
interruptions** against the two-file protocol's 23. But durability of the
already-committed prefix is not something appending to an existing file
preserves on this filesystem.

### 2.3 What this means for the evidence store

Only one of the four protocols has no bad window at all: **write one immutable
file, once, and treat `close()` as the commit**. Every protocol that updates a
second thing (an index), or updates a name (rename), or extends an existing file
(append) has a window that caught between **5.0 % and 57.5 % of interruptions**
(2/40 for rename at 96 KB up to 23/40 for rename at 1 KB) and left the store
either inconsistent or short of data — even though no individual file was ever
torn.

The design implication is concrete and is the answer to the open item E13 left
("a store that indexes its evidence must commit the index with the record or
rebuild it"): on this filesystem the index must be **rebuildable, not stored**.
One immutable file per record, with the record's identity in its own name and a
CRC inside it, makes recovery a directory scan and removes all three failure
windows above. That claim is supported here for the write path; it is not
itself measured as a whole protocol, and is stated as a design consequence
rather than a result.

**Limits.** The interruption is an assertion panic and reboot, not a loss of
rail voltage — E13's 18 cable pulls remain the only rail-voltage evidence in the
package, and they covered only the two-file protocol. The rename and append
protocols have therefore **not** been tested under rail-voltage loss. Sweep
resolution is one step per 40th of the protocol (2 ms at 1 KB, 16–20 ms at
96 KB), so window edges are located to that resolution and no finer. Endurance,
wear and ageing are not addressed here; E13's 20,000 cycles remain the only
bound, and it bounds only what was exercised.

### 2.4 Reproduction

```powershell
powershell -File tools\flash.ps1 -Sketch firmware\QAtomic -Port COM4
powershell -File tools\atomic_run.ps1 -Port COM4 -Trials 40 `
          -Modes "0,1,2,3" -Sizes "1024,98304"
python tools\analyze_atomic.py
```

Note the quoted list arguments. Passing `-Modes 0,1,2,3` unquoted through
`powershell -File` binds them as a single string and the commas are dropped, so
the run silently executes `mode=123 bytes=102498304`; that happened once here
and the affected run was discarded.
