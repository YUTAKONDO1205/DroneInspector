#!/usr/bin/env python
"""Create publication-ready aggregate figures and a derived-artifact manifest."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
FIGURES = ROOT / "figures"
CONDITIONS = [
    "clean", "gauss_blur_k5", "gauss_blur_k9", "gauss_blur_k15",
    "motion_blur_15", "motion_blur_25", "underexpose_0.35",
    "overexpose_2.2", "lowcontrast_0.30",
]
LABELS = ["Clean", "G5", "G9", "G15", "M15", "M25", "Under", "Over", "Low-C"]
COLORS = {"tack": "#0072B2", "sewer_pipe": "#D55E00"}


def style() -> None:
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 8,
        "axes.titlesize": 8.5,
        "axes.labelsize": 8,
        "legend.fontsize": 7,
        "xtick.labelsize": 7,
        "ytick.labelsize": 7,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "figure.dpi": 150,
        "savefig.dpi": 600,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
    })


def save(fig: plt.Figure, stem: str) -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIGURES / f"{stem}.png", dpi=600, bbox_inches="tight", pad_inches=0.03)
    fig.savefig(FIGURES / f"{stem}.pdf", bbox_inches="tight", pad_inches=0.03)
    plt.close(fig)


def quality_response(table: pd.DataFrame) -> None:
    grouped = table.groupby(["dataset", "condition"], sort=False).agg(
        quality_referral=("quality_fail", "mean"),
        score_median=("damage_score", "median"),
    ).reset_index()
    fig, axes = plt.subplots(1, 2, figsize=(7.15, 2.65), constrained_layout=True)
    for dataset, display in (("tack", "TACK tunnel"), ("sewer_pipe", "Sewer pipe")):
        subset = grouped[grouped.dataset == dataset].set_index("condition").reindex(CONDITIONS)
        x = np.arange(len(CONDITIONS))
        axes[0].plot(x, 100 * subset.quality_referral, marker="o", lw=1.4, ms=3.5,
                     color=COLORS[dataset], label=display)
        axes[1].plot(x, subset.score_median, marker="o", lw=1.4, ms=3.5,
                     color=COLORS[dataset], label=display)
    axes[0].set_ylabel("Quality-gate referral (%)")
    axes[0].set_ylim(-3, 103)
    axes[0].set_title("(a) Frozen $q_{min}=0.98$ response")
    axes[1].set_ylabel("Median crack score")
    axes[1].set_ylim(-0.03, 1.03)
    axes[1].set_title("(b) Frozen model score (OOD probe)")
    for axis in axes:
        axis.set_xticks(np.arange(len(LABELS)), LABELS, rotation=35, ha="right")
        axis.grid(axis="y", alpha=0.25, lw=0.5)
    axes[0].legend(frameon=False, ncol=2, loc="upper left")
    save(fig, "external_quality_response")


def tack_thresholds(metrics: pd.DataFrame) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(7.15, 2.75), constrained_layout=True)
    x = np.arange(len(CONDITIONS))
    for delta, color, marker in ((0.30, "#009E73", "o"), (0.50, "#CC79A7", "s")):
        subset = metrics[np.isclose(metrics.delta, delta)].set_index("condition").reindex(CONDITIONS)
        axes[0].plot(x, 100 * subset.recall, color=color, marker=marker, ms=3.5, lw=1.3,
                     label=f"Recall, $\\delta={delta:.2f}$")
        axes[0].plot(x, 100 * subset.specificity, color=color, marker=marker, ms=3.0,
                     lw=1.0, ls="--", alpha=0.9, label=f"Specificity, $\\delta={delta:.2f}$")
        misses = subset.misses.to_numpy(float)
        qcap = np.divide(subset.misses_caught_by_quality, misses,
                         out=np.full_like(misses, np.nan), where=misses > 0)
        ucap = np.divide(subset.misses_caught_by_union, misses,
                         out=np.full_like(misses, np.nan), where=misses > 0)
        axes[1].plot(x, 100 * qcap, color=color, marker=marker, ms=3.5, lw=1.0, ls=":",
                     label=f"Quality, $\\delta={delta:.2f}$")
        axes[1].plot(x, 100 * ucap, color=color, marker=marker, ms=3.5, lw=1.3,
                     label=f"Union, $\\delta={delta:.2f}$")
    axes[0].set_title("(a) TACK zero-shot operating points")
    axes[0].set_ylabel("Rate (%)")
    axes[1].set_title("(b) Fraction of positive misses referred")
    axes[1].set_ylabel("Miss capture (%)")
    for axis in axes:
        axis.set_xticks(x, LABELS, rotation=35, ha="right")
        axis.set_ylim(-3, 103)
        axis.grid(axis="y", alpha=0.25, lw=0.5)
        axis.legend(frameon=False, fontsize=6.2, ncol=2, loc="lower left")
    save(fig, "tack_zero_shot_thresholds")


def clean_domain_scores(table: pd.DataFrame) -> None:
    clean = table[table.condition == "clean"].copy()
    tack = clean[clean.dataset == "tack"]
    sewer = clean[clean.dataset == "sewer_pipe"]
    arrays: list[np.ndarray] = []
    names: list[str] = []
    colors: list[str] = []
    for target, name in ((0, "TACK\nno-crack"), (1, "TACK\ncrack")):
        arrays.append(tack[tack.target == target].damage_score.to_numpy())
        names.append(name)
        colors.append(COLORS["tack"])
    for class_id in range(6):
        arrays.append(sewer[sewer.primary_class_id == class_id].damage_score.to_numpy())
        names.append(f"Sewer\nID {class_id}")
        colors.append(COLORS["sewer_pipe"])
    fig, axis = plt.subplots(figsize=(7.15, 2.55), constrained_layout=True)
    bp = axis.boxplot(arrays, tick_labels=names, patch_artist=True, showfliers=False,
                      widths=0.62, medianprops={"color": "black", "linewidth": 1.0})
    for patch, color in zip(bp["boxes"], colors):
        patch.set_facecolor(color)
        patch.set_alpha(0.55)
    axis.axhline(0.30, color="#009E73", lw=1.0, ls="--", label="$\\delta=0.30$")
    axis.axhline(0.50, color="#CC79A7", lw=1.0, ls=":", label="$\\delta=0.50$")
    axis.set_ylim(-0.03, 1.03)
    axis.set_ylabel("Frozen-model crack score")
    axis.set_title("Clean external-image score distributions (Sewer IDs are not binary truth)")
    axis.grid(axis="y", alpha=0.25, lw=0.5)
    axis.legend(frameon=False, ncol=2, loc="upper right")
    save(fig, "external_clean_score_distributions")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def artifact_manifest() -> None:
    entries = []
    for folder in (RESULTS, FIGURES, ROOT / "logs"):
        for path in sorted(folder.glob("*")):
            if not path.is_file() or path.name == "artifact_manifest.json":
                continue
            entries.append({
                "path": path.relative_to(ROOT).as_posix(),
                "bytes": path.stat().st_size,
                "sha256": sha256(path),
            })
    (RESULTS / "artifact_manifest.json").write_text(
        json.dumps({"artifacts": entries}, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def main() -> int:
    style()
    table = pd.read_csv(RESULTS / "external_observations.csv")
    metrics = pd.read_csv(RESULTS / "tack_zero_shot_metrics.csv")
    quality_response(table)
    tack_thresholds(metrics)
    clean_domain_scores(table)
    artifact_manifest()
    print(f"wrote aggregate figures to {FIGURES}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

