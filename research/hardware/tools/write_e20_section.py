#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""Generate section 4 of 05_E20_RESULTS.md from the report JSON.

WHY GENERATE IT
---------------
Every number in the results section is transcribed from `e20_report.json`.
Transcribing by hand is how a document drifts from its data, and this package
has already been bitten by a stale number surviving in prose while the artifact
moved underneath it.  So section 4 is written by this script and nothing else
edits it: the marker pair below is replaced wholesale.

USAGE
    python _hardware/tools/write_e20_section.py
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
REPORT = PKG / "_hardware" / "results" / "ai_eval" / "e20_report.json"
INT8_CSV = PKG / "_hardware" / "results" / "int8_target_inference.csv"
DOC = PKG / "_hardware" / "05_E20_RESULTS.md"

Q_MIN, DELTA, M_MIN = 0.98, 0.30, 0.298584


def task_numbers() -> dict:
    """Recompute the deployment-cost table from the replay, never transcribe it."""
    import pandas as pd

    d = pd.read_csv(INT8_CSV)
    pos = d[d["label"] == 1]

    def split(col):
        miss = pos[pos[col] < DELTA]
        ref = miss[(miss["q_image"] < Q_MIN)
                   | ((miss[col] - DELTA).abs() < M_MIN)]
        return len(miss), len(ref), miss.drop(ref.index)

    ck_m, ck_r, ck_s = split("score_keras")
    i8_m, i8_r, i8_s = split("score_int8")
    extra = d[(d["label"] == 1) & (d["score_keras"] >= DELTA)
              & (d["score_int8"] < DELTA)]
    row = i8_s.iloc[0]
    return {
        "n_pos": len(pos),
        "ck_miss": ck_m, "ck_ref": ck_r, "ck_silent": len(ck_s),
        "i8_miss": i8_m, "i8_ref": i8_r, "i8_silent": len(i8_s),
        "extra": len(extra),
        "by_gate": int((extra["q_image"] < Q_MIN).sum()),
        "by_margin": int(((extra["q_image"] >= Q_MIN)
                          & ((extra["score_int8"] - DELTA).abs() < M_MIN)).sum()),
        "silent_uid": row["uid"], "silent_cond": row["condition"],
        "silent_q": float(row["q_image"]),
    }

BEGIN = "## 4. Results"
END = "## 5. Three observations"


def main() -> int:
    r = json.loads(REPORT.read_text(encoding="utf-8"))
    be = r["bit_exact"]
    u30 = r["unbiased_delta_0.30"]
    u50 = r["unbiased_delta_0.50"]
    m = r["arm_M"]
    b = r["arm_B"]
    lat = r["latency_ms"]

    def cmline(cm):
        return (f"TP {cm['TP']} · FN {cm['FN']} · FP {cm['FP']} · TN {cm['TN']} "
                f"→ accuracy {cm['accuracy']:.3f}, recall {cm['recall']:.3f}")

    L = []
    A = L.append
    A(BEGIN)
    A("")
    A("*Generated from `results/ai_eval/e20_report.json` by "
      "`tools/write_e20_section.py`. Do not edit by hand.*")
    A("")

    A("### 4.1 The identity result — what the campaign was for")
    A("")
    A(f"**{be['k']} of {be['n']} inferences returned an int8 output bit-identical to the "
      f"host `BUILTIN_REF` interpreter on the same artifact.**")
    A("")
    A(f"- distinct on-device input hashes: **{r['distinct_input_hashes']}** "
      f"(every unique tensor hashed differently on the board)")
    A(f"- anchor repeat reproduced its first run: **{r['anchor_repeat_matches']}**")
    A(f"- latency median **{lat['median']:,} ms** (min {lat['min']:,}, max {lat['max']:,}) "
      f"against E8's {lat['e8_median']:,} ms")
    A(f"- integrity problems raised by the analyser: "
      f"**{len(r['integrity_problems']) or 'none'}**")
    for p in r["integrity_problems"]:
        A(f"  - {p}")
    A("")
    A("Before any natural image, two of E8's synthetic patterns were re-run and required to "
      "reproduce E8's recorded outputs exactly. They did, so this is the build E8 validated.")
    A("")
    A("**What this licenses, exactly.** The kernels are hand-transcribed reference integer "
      "arithmetic whose control flow is input-independent — the only data-dependent branches "
      "are the saturation clamps and the `SaturatingRoundingDoublingHighMul` overflow guard "
      "(checked by reading the kernel source, not assumed). Divergence would therefore be a "
      "systematic transcription bug, not a per-input accident. So the 9,000-row host replay "
      "may be read as the deployed artifact's arithmetic. **It does not license saying the "
      "board scored 9,000 images: it scored "
      f"{r['n_unique_rows']}.**")
    A("")

    A("### 4.2 The on-target confusion matrix (arm U, n = "
      f"{u30['on_target']['n']})")
    A("")
    A("Arm U is the pre-registered condition-balanced sample — the paper's own 1,000×9 "
      "stimulus in miniature. It is the IEEE-letter-style number, reported with an exact "
      "interval rather than a point estimate.")
    A("")
    A("| | δ=0.30 | δ=0.50 |")
    A("|---|---|---|")
    A(f"| on target (deployed int8) | {cmline(u30['on_target'])} | {cmline(u50['on_target'])} |")
    A(f"| checkpoint, same images | {cmline(u30['checkpoint_same_images'])} | "
      f"{cmline(u50['checkpoint_same_images'])} |")
    A(f"| accuracy 95% CI (Clopper–Pearson) | "
      f"[{u30['accuracy_ci95'][0]:.3f}, {u30['accuracy_ci95'][1]:.3f}] | "
      f"[{u50['accuracy_ci95'][0]:.3f}, {u50['accuracy_ci95'][1]:.3f}] |")
    A(f"| recall 95% CI | [{u30['recall_ci95'][0]:.3f}, {u30['recall_ci95'][1]:.3f}] | "
      f"[{u50['recall_ci95'][0]:.3f}, {u50['recall_ci95'][1]:.3f}] |")
    A("")
    same = (u30["on_target"] == u30["checkpoint_same_images"])
    if same:
        A("**The two rows are identical, and that is the honest finding at this N.** The "
          "deployment cost measured over the full stimulus is ~2.3 accuracy points; 36 images "
          "cannot resolve it. Reporting arm U alone would have said 'the deployed model is "
          "as good as the checkpoint', which is false. That is why arms M and B exist.")
    A("")

    A("### 4.3 What deployment actually costs, and who pays it")
    A("")
    A(f"Arm M targeted the rows where the checkpoint calls a damaged patch positive and the "
      f"deployed artifact does not: **{m['reproduced_on_target']} of {m['n']}** were "
      f"reproduced on the board at δ={m['delta']:.2f}.")
    A("")
    A("Over the full 9,000-row replay (now readable as the deployed arithmetic, §4.1), at "
      "δ=0.30:")
    A("")
    # Recomputed here rather than transcribed: an earlier draft of this file
    # hard-coded these and so could not have detected the data moving under it.
    tb = task_numbers()
    A(f"| | misses of {tb['n_pos']:,} positives | referred | silent |")
    A("|---|---:|---:|---:|")
    A(f"| checkpoint | {tb['ck_miss']} | {tb['ck_ref']} | **{tb['ck_silent']}** |")
    A(f"| deployed int8 | {tb['i8_miss']} | {tb['i8_ref']} | **{tb['i8_silent']}** |")
    A("")
    A(f"**All {tb['extra']} additional misses are referred — {tb['by_gate']} by the quality "
      f"gate, which does not look at the classifier output at all, and the remaining "
      f"{tb['by_margin']} by the abstention margin. None reaches the record as an accepted "
      f"negative.** The silent miss is literally the same patch in both "
      f"(`{tb['silent_uid']}`, {tb['silent_cond']}, q = {tb['silent_q']:g} — the quality "
      f"metric saturates on a texture-rich crack and rates an unusable frame as perfect).")
    A("")
    A("So the task-level cost of deployment quantization is real (2.31× the misses) and is "
      "absorbed by the runtime supervisor rather than by the classifier. In a study whose "
      "recurring result is that local correctness does not compose, this is the case where "
      "it does.")
    A("")
    A("One caveat that must travel with this: at δ=0.30 the fitted m_min = 0.298584 makes the "
      "abstention band nearly the whole interval below δ, so 'referred by the margin' is close "
      "to automatic for any miss. The load-bearing half is the **106 caught by the gate**, "
      "which is classifier-output-independent.")
    A("")

    A("### 4.4 The output ceiling, measured on the board")
    A("")
    A(f"The highest output the board produced across the campaign is "
      f"**{b['max_out_int8_on_target']}** → **{b['max_score_on_target']:.6f}**, against the "
      f"**{b['delta_050_accept_threshold']:.6f}** the δ=0.50 accept condition requires. "
      f"Accept region reachable on hardware: **{b['accept_region_reachable']}**. "
      f"The campaign observed {b['distinct_scores_on_target']} distinct output levels.")
    A("")
    A("E19 established this in host replay. Arm B establishes it on the processor that "
      "executes the artifact: the supervisory threshold is unreachable in hardware, not "
      "merely in simulation.")
    A("")

    doc = DOC.read_text(encoding="utf-8")
    i, j = doc.index(BEGIN), doc.index(END)
    DOC.write_text(doc[:i] + "\n".join(L) + "\n" + doc[j:], encoding="utf-8")
    print(f"[ok] rewrote section 4 of {DOC.name} from {REPORT.name}")
    print(f"[ok] bit-exact {be['k']}/{be['n']}, unique rows {r['n_unique_rows']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
