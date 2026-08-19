# E20 — the deployed classifier evaluated on the target

All numbers in this file were produced on the actual board (Sony Spresense
CXD5602, Cortex-M4F, COM4) on 2026-08-13 and recomputed from the committed
artifacts in `results/ai_eval/`. The firmware was built and flashed by
`arduino-cli` (Spresense core 3.4.5) through `tools/flash.ps1`; nothing was done
through the IDE.

---

## 0. The gap this closes, stated exactly

Three facts about the onboard classifier were true before E20, and together they
left a hole the paper had to declare rather than fill:

| | what it established | on what inputs |
|---|---|---|
| **E7** | full-integer int8 MobileNetV2 does not fit SRAM (2,259,279 B = 1.44×) but fits flash (0.54×) | — |
| **E8** | the board reproduces the host reference interpreter **bit-exactly** | **4 synthetic tensors** (all −128, all 127, two LCG patterns) × 3 builds = 12 comparisons |
| **E19** | the deployed full-integer artifact changes **13,638 of 66,222** supervisory decisions, and its 1/256 output grid makes the δ=0.50 accept region unreachable | 9,000 rows — **scored on the host**, with the `BUILTIN_REF` resolver |

So the artifact's *task* behaviour had never been observed on the processor that
executes it. The board had never scored a crack image.

An earlier draft of this file claimed `check_ondevice.py` forbade the Japanese
phrase 「この9,000枚を基板が」. **That was checked on 2026-08-13 and is false** —
no gate in the package forbade any form of that overclaim, and no gate referenced
an E20 artifact at all. `_extended_abstract/tools/check_e20.py` was added to
close both holes: it recomputes every E20 literal in both manuscripts against the
artifacts, refuses a truncated campaign, and forbids the "the board scored the
9,000" family of sentences outright.

E20 does not close it by brute force — at 94.3 s per inference, scoring 9,000
rows on the board would take 9.8 days. It closes it by **measuring the identity**
between board and host on a designed sample, and then saying exactly what that
identity does and does not license.

---

## 1. Sample design — frozen before any board time was spent

`tools/make_ai_eval_sample.py`, seed 20260813, manifest SHA-256
`3ece7ac5368e45f104e6090f96cc3bb0201ab533c1d74acbea53b8b6a3cbe282`.
66 inferences over 65 unique (uid, condition) rows:

| arm | n | selection | what each inference buys |
|---|---:|---|---|
| **U** unbiased | 36 | 2 per (9 conditions × 2 labels), seeded | a confusion matrix over a *stated* stimulus — the paper's own 1,000×9 recipe in miniature — with exact intervals |
| **M** new misses | 14 | rows where the checkpoint calls the damaged patch positive and the deployed artifact does not (δ=0.30) | converts a host-inferred **deployment-induced miss** into one observed on the vehicle processor. Note these are *not* silent misses — see §4.3; every one is referred by the supervisor |
| **B** boundary | 15 | 5 at the 255/256 output ceiling, 5 closest to δ=0.30, 5 with the largest checkpoint-vs-int8 gap | probes the arithmetic where it is most fragile, and makes the unreachable-accept result physical |
| **A** anchor | 1 | one U row re-scored last | catches board-state drift across the ~2 h run |

The arms are drawn in priority order B → M → U through an idempotent selector,
so no row is counted twice, and the sample was written to disk and hashed
**before the first inference**. That ordering matters: it is what makes the
result non-cherry-picked. Whatever the matrix said, it was going to be reported.

**Arm U is deliberately condition-balanced, not clean-only.** A clean-only
sample would have produced a near-perfect matrix that says nothing, because the
deployment cost is concentrated in degraded imagery (§4.3).

---

## 2. Preprocessing identity — the check that ran before any board time

E19's numbers were produced in an earlier session. If the decode path had
drifted at all — OpenCV version, resize kernel, degradation RNG — then "the
board agrees with the host" would have been measured against bytes that are not
the bytes E19 scored, and the whole equivalence claim would be **silently
vacuous**.

So every regenerated tensor was re-scored with the same `BUILTIN_REF`
interpreter and required to reproduce the archived `out_int8` exactly:

> **65 / 65 rows reproduce the E19 log exactly.** The decode path has not
> drifted, and the board is scoring the same bytes E19 scored.

This cost zero board time and would have aborted the campaign had it failed.

---

## 3. What the board was made to prove about itself

The firmware is **derived**, not written: `tools/make_aieval_firmware.py` copies
QOnDevice's kernel and plan code byte for byte (prefix SHA-256
`2a0c9fbd8dc6bca2ee6dba3c04f78de0a38cf7e79d0c08f3861a55b1f530b609`) and replaces
only the experiment driver. "Same arithmetic as E8" is therefore checkable, not
asserted.

On top of that, every one of these ran as a live assertion during the campaign,
because a *plausible* log is worse than no log:

| guard | why it exists |
|---|---|
| **pinned go/no-go** before any real image | two of E8's synthetic patterns must reproduce E8's exact outputs, or the run is void — this is the build-lineage check |
| **input hash taken before inference** | the input tensor's arena slot is reused after op 0; E8 hashed it *afterwards* and got garbage. The hash is computed immediately before `runInference()` |
| **hash verified before RUN** | a corrupted transfer costs 8 s and a retransmit, not a 94 s inference |
| **campaign nonce + monotone seq** | the sketch keeps running after the host detaches, so a stale log from a previous attachment could otherwise pass as this run's |
| **all 65 unique input hashes distinct** | identical hashes are how a cached or constant buffer looks — the same class of failure that voided two camera runs in HW-2 |
| **anchor repeat** | board-state drift across 2 h |
| **latency band 94.3 s ± 25 %** | a cheap canary for a different build or clock |

**Inputs are staged as pre-quantized int8 tensors, not as images.** JPEG decode
is host-side and codec-dependent; shipping the tensor makes the comparison
cleanly about the artifact's arithmetic. The consequence must be stated in the
paper: **E20 exercises the inference path, not the camera or decoder path.**

One design note worth recording: the transfer is 76,800 B per image at ~10.5 kB/s
over USB-CDC, so ~7.3 s per image against 94.3 s of inference. Streaming
per-image was chosen over staging 22-image packs in flash because the wall-clock
is the same and a corrupted transfer is caught before the expensive part.

---

## 4. Results

*Generated from `results/ai_eval/e20_report.json` by `tools/write_e20_section.py`. Do not edit by hand.*

### 4.1 The identity result — what the campaign was for

**66 of 66 inferences returned an int8 output bit-identical to the host `BUILTIN_REF` interpreter on the same artifact.**

- distinct on-device input hashes: **65** (every unique tensor hashed differently on the board)
- anchor repeat reproduced its first run: **True**
- latency median **93,688 ms** (min 93,687, max 93,689) against E8's 94,326 ms
- integrity problems raised by the analyser: **none**

Before any natural image, two of E8's synthetic patterns were re-run and required to reproduce E8's recorded outputs exactly. They did, so this is the build E8 validated.

**What this licenses, exactly.** The kernels are hand-transcribed reference integer arithmetic whose control flow is input-independent — the only data-dependent branches are the saturation clamps and the `SaturatingRoundingDoublingHighMul` overflow guard (checked by reading the kernel source, not assumed). Divergence would therefore be a systematic transcription bug, not a per-input accident. So the 9,000-row host replay may be read as the deployed artifact's arithmetic. **It does not license saying the board scored 9,000 images: it scored 65.**

### 4.2 The on-target confusion matrix (arm U, n = 36)

Arm U is the pre-registered condition-balanced sample — the paper's own 1,000×9 stimulus in miniature. It is the IEEE-letter-style number, reported with an exact interval rather than a point estimate.

| | δ=0.30 | δ=0.50 |
|---|---|---|
| on target (deployed int8) | TP 17 · FN 1 · FP 0 · TN 18 → accuracy 0.972, recall 0.944 | TP 17 · FN 1 · FP 0 · TN 18 → accuracy 0.972, recall 0.944 |
| checkpoint, same images | TP 17 · FN 1 · FP 0 · TN 18 → accuracy 0.972, recall 0.944 | TP 17 · FN 1 · FP 0 · TN 18 → accuracy 0.972, recall 0.944 |
| accuracy 95% CI (Clopper–Pearson) | [0.855, 0.999] | [0.855, 0.999] |
| recall 95% CI | [0.727, 0.999] | [0.727, 0.999] |

**The two rows are identical, and that is the honest finding at this N.** The deployment cost measured over the full stimulus is ~2.3 accuracy points; 36 images cannot resolve it. Reporting arm U alone would have said 'the deployed model is as good as the checkpoint', which is false. That is why arms M and B exist.

### 4.3 What deployment actually costs, and who pays it

Arm M targeted the rows where the checkpoint calls a damaged patch positive and the deployed artifact does not: **14 of 14** were reproduced on the board at δ=0.30.

Over the full 9,000-row replay (now readable as the deployed arithmetic, §4.1), at δ=0.30:

| | misses of 4,500 positives | referred | silent |
|---|---:|---:|---:|
| checkpoint | 88 | 87 | **1** |
| deployed int8 | 203 | 202 | **1** |

**All 116 additional misses are referred — 106 by the quality gate, which does not look at the classifier output at all, and the remaining 10 by the abstention margin. None reaches the record as an accepted negative.** The silent miss is literally the same patch in both (`P_01521.jpg`, lowcontrast_0.30, q = 1 — the quality metric saturates on a texture-rich crack and rates an unusable frame as perfect).

So the task-level cost of deployment quantization is real (2.31× the misses) and is absorbed by the runtime supervisor rather than by the classifier. In a study whose recurring result is that local correctness does not compose, this is the case where it does.

One caveat that must travel with this: at δ=0.30 the fitted m_min = 0.298584 makes the abstention band nearly the whole interval below δ, so 'referred by the margin' is close to automatic for any miss. The load-bearing half is the **106 caught by the gate**, which is classifier-output-independent.

### 4.4 The output ceiling, measured on the board

The highest output the board produced across the campaign is **127** → **0.996094**, against the **0.998244** the δ=0.50 accept condition requires. Accept region reachable on hardware: **False**. The campaign observed 22 distinct output levels.

E19 established this in host replay. Arm B establishes it on the processor that executes the artifact: the supervisory threshold is unreachable in hardware, not merely in simulation.

## 5. Three observations that are not results, but must not be lost

### 5.1 The board's SPI-flash had been cleared since E8

`loadPlan()` failed with `ERR no mnv2p.bin` on first contact: the model plan and
weight blob were no longer on the board (the rig has been re-flashed many times
for E13–E19). Both were re-uploaded from the committed host blobs
(`mnv2_plan.bin` 12,648 B, `mnv2_weights.bin` 2,396,736 B) and the device's
**read-back CRC-32 matched the host** on both (`48C53712`, `586BA56B`). Those
sizes are exactly E8's recorded `weight_file_bytes`, so the network streamed in
E20 is the network streamed in E8.

### 5.2 One attachment before the reporting run failed to allocate the arena

The raw log contains an aborted attachment in which `loadPlan()` printed
**`ERR arena alloc`** and the run stopped. It is not a hardware fault and not a
memory shortage: the host opens the port with DTR/RTS deasserted so the board is
deliberately *not* reset, and the sketch from the previous attachment was still
holding the 768,000 B arena. A second unconditional `loadPlan()` therefore tried
to allocate it twice.

Two fixes, both in place: `INIT` is now idempotent on the device (it returns the
existing plan rather than re-allocating), and the host runner fails immediately
on any `ERR` during `INIT` instead of blocking for 120 s. The reporting run was
started from a fresh `arduino-cli` upload, which is the only reliable reset.

This is recorded rather than quietly dropped because the log holds four
attachments in total and a reader counting `REC` lines would otherwise
over-count: only the attachment whose nonce matches `e20_records.json` is the
reporting run.

### 5.3 The tight-loop MAC rate is build-dependent, and the paper quotes E8's

`benchMac()` is byte-identical between the E8 and E20 firmwares, yet it measures
**14,134,470 MAC/s** in the E20 build against E8's **11,966,880 MAC/s** — an 18 %
difference on the same board, reproducible across E20 runs. The bench loop is
unchanged, so this is code/data placement, not a clock or a workload change.

This matters because the manuscript's "12.8 s of multiply–accumulate arithmetic"
and "still 132×" are derived from E8's rate. At the E20 build's rate the same
network's arithmetic floor is **10.8 s** and the ratio is **112×**.

**The paper's numbers are not changed by this**, for two reasons: they are
correctly attributed to E8's build, and the claim they support — that kernel
optimization alone cannot close a 96.8 ms budget — survives at either value
(112× is no more reachable than 132×). But the number should be read as a
property of a build, not of the board, and this file is where that is recorded.

The *inference* latency, by contrast, is stable across builds: E20 measures a
median of ~93.7 s against E8's 94,326 ms, well inside the within-run spread.
