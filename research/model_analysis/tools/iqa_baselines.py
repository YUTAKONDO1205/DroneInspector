#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
T2-4: PIQE / CPBD の自前実装と, gate / monitor との **等 coverage 比較**.

前回査読の却下理由(3)「既存手法との比較」への回答。
PIQE / CPBD は最近接の先行研究 [16] Lee et al. がトンネル走査画像の
品質フィルタに使っている 2 指標 (PIQE<=20 / CPBD>=0.8) であり,
かつ学習済みモデルを必要としない純アルゴリズムなので追加依存ゼロで実装できる。

--------------------------------------------------------------------------
実装の出典と, 本実装が参照実装とどこまで一致しているか
--------------------------------------------------------------------------
PIQE : Venkatanath et al., "Blind Image Quality Evaluation Using Perception
       Based Features", NCC 2015.  MATLAB Image Processing Toolbox の
       piqe() と同じ手順を numpy/cv2 で書き直したもの:
         MSCN (7x7 gaussian, sigma=7/6, 安定化定数 C=1)
         -> 16x16 ブロック分割 -> ブロック分散 > 0.1 を「空間活性ブロック」
         -> 各活性ブロックについて
              (a) ブロック性判定: 4 辺の 6 画素セグメント 11 個の標準偏差が
                  1 つでも 0.1 未満なら impaired (WNDC=1)
              (b) ノイズ判定: sigma_block > 2*beta,
                  beta = |sigma_block - (中央2列の std)/(周辺14列の std)|
                         / max(...)                                 (WNC=1)
         -> distBlockScores += WNDC*(1-blockVar) + WNC*blockVar
         -> score = 100 * (distBlockScores + 1) / (1 + N_activeblocks)
       値域 0-100, **小さいほど高品質**。
       前処理の 255*(I/max(I)) 再スケール (参照 Python 実装 pypiqe にある)
       の有無で結果が変わるので **両方** 計算する (piqe / piqe_noscale)。

CPBD : Narvekar & Karam, "A No-Reference Image Blur Metric Based on the
       Cumulative Probability of Blur Detection (CPBD)", IEEE TIP 2011.
         Sobel エッジ (MATLAB edge(I,'sobel') 相当: b=bx^2+by^2 > 4*mean(b)
         + 勾配方向の非極大抑制) -> Marziliano 法でエッジ幅
         -> 64x64 ブロックごとに block contrast から JNB 幅 (<=50:5, >=51:3)
         -> P_blur = 1 - exp(-|w/w_JNB|^3.6)
         -> CPBD = P(P_blur <= 0.63) = 全エッジ中 P_blur が 0.63 以下の割合
       値域 0-1, **大きいほどシャープ**。
       参照 Python 実装 (0x64746b/python-cpbd) は total_num_edges を
       エッジ単位でなくブロック単位で加算しており値が [0,1] を外れる。
       本実装は原論文/MATLAB 版に従い **エッジ単位** で正規化する。

いずれも「参照実装と bit-exact である」という検証は本環境では行えていない
(MATLAB 版も python-cpbd も導入していない)。方向性・条件間分離・値域の
健全性のみを検証している (--validate)。

--------------------------------------------------------------------------
画像経路
--------------------------------------------------------------------------
extract_components.py の「経路A」と完全に同一:
    imdecode(IMREAD_COLOR) -> BGR2RGB -> degrade(rgb, spec) -> RGB2GRAY
この gray に対して PIQE / CPBD を測る。同時に lap_var を測り直して
components_1000.csv の値と突き合わせる (同じ画像を見ている証拠)。

出力:
    results/iqa_metrics.csv      9,000 行 (uid x condition) の PIQE / CPBD
    results/iqa_comparison.json  等 coverage 比較の結果
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from quality_calibration import (  # noqa: E402
    DEGRADATIONS, degrade, measure, DEFAULT_DATASET,
)
from joint_policy import RESULTS, QMIN_PAPER, TAU_PAPER, load  # noqa: E402


# ==========================================================================
# PIQE
# ==========================================================================
_PIQE_BLOCK = 16
_PIQE_ACTIVITY_THRESHOLD = 0.1
_PIQE_IMPAIRED_THRESHOLD = 0.1
_PIQE_WINDOW = 6
_PIQE_NSEG = _PIQE_BLOCK - _PIQE_WINDOW + 1      # 11
_SEG_IDX = np.arange(_PIQE_WINDOW)[None, :] + np.arange(_PIQE_NSEG)[:, None]


def _seg_std(edge: np.ndarray) -> np.ndarray:
    """edge: (N, 16) -> (N, 11) 各 6 画素セグメントの標準偏差 (ddof=1)."""
    return edge[:, _SEG_IDX].std(axis=2, ddof=1)


def piqe(gray: np.ndarray, rescale: bool = True) -> float:
    """PIQE スコア (0-100, 小さいほど高品質)."""
    img = gray.astype(np.float64)

    # 16 の倍数へ symmetric padding (参照実装と同じ)
    r, c = img.shape
    pr = (-r) % _PIQE_BLOCK
    pc = (-c) % _PIQE_BLOCK
    if pr or pc:
        img = np.pad(img, ((0, pr), (0, pc)), mode="symmetric")

    if rescale:
        mx = float(img.max())
        img = np.round(255.0 * img / mx) if mx > 0 else img

    # MSCN (7x7 gaussian, sigma=7/6, C=1)
    mu = cv2.GaussianBlur(img, (7, 7), 7.0 / 6.0, borderType=cv2.BORDER_REPLICATE)
    mu2 = cv2.GaussianBlur(img * img, (7, 7), 7.0 / 6.0, borderType=cv2.BORDER_REPLICATE)
    sigma = np.sqrt(np.abs(mu2 - mu * mu))
    imnorm = (img - mu) / (sigma + 1.0)

    H, W = imnorm.shape
    nbr, nbc = H // _PIQE_BLOCK, W // _PIQE_BLOCK
    B = (imnorm[:nbr * _PIQE_BLOCK, :nbc * _PIQE_BLOCK]
         .reshape(nbr, _PIQE_BLOCK, nbc, _PIQE_BLOCK)
         .transpose(0, 2, 1, 3)
         .reshape(-1, _PIQE_BLOCK, _PIQE_BLOCK))

    block_var = B.reshape(B.shape[0], -1).var(axis=1, ddof=1)
    active = block_var > _PIQE_ACTIVITY_THRESHOLD
    n_hsa = int(active.sum())
    if n_hsa == 0:
        return 100.0                       # 活性ブロックが無い = 最悪

    Ba = B[active]
    va = block_var[active]

    # (a) ブロック性 (noticeDistCriterion)
    impaired = np.zeros(Ba.shape[0], dtype=bool)
    for e in (Ba[:, 0, :], Ba[:, -1, :], Ba[:, :, 0], Ba[:, :, -1]):
        impaired |= (_seg_std(np.ascontiguousarray(e)) < _PIQE_IMPAIRED_THRESHOLD).any(axis=1)

    # (b) ノイズ (noiseCriterion): 中央 2 列 vs 周辺 14 列
    center = np.concatenate([Ba[:, :, 7], Ba[:, :, 8]], axis=1)
    surround = np.concatenate([Ba[:, :, :7], Ba[:, :, 9:]], axis=2).reshape(Ba.shape[0], -1)
    c_std = center.std(axis=1, ddof=1)
    s_std = surround.std(axis=1, ddof=1)
    cen_sur = np.where(s_std > 0, c_std / np.where(s_std > 0, s_std, 1.0), 0.0)
    b_sigma = np.sqrt(va)
    denom = np.maximum(b_sigma, cen_sur)
    b_beta = np.where(denom > 0, np.abs(b_sigma - cen_sur) / np.where(denom > 0, denom, 1.0), 0.0)
    noisy = b_sigma > 2.0 * b_beta

    dist = float((impaired * (1.0 - va) + noisy * va).sum())
    return float((dist + 1.0) / (1.0 + n_hsa) * 100.0)


# ==========================================================================
# CPBD
# ==========================================================================
_CPBD_BLOCK = 64
_CPBD_EDGE_BLOCK_THRESHOLD = 0.002
_CPBD_BETA = 3.6
_WIDTH_JNB = np.concatenate([5.0 * np.ones(51), 3.0 * np.ones(205)])
_TAN225 = np.tan(np.deg2rad(22.5))


def _sobel_edge_map(img: np.ndarray) -> np.ndarray:
    """MATLAB edge(I,'sobel') 相当の 2 値エッジマップ (近似)."""
    op = np.array([[1.0, 2.0, 1.0], [0.0, 0.0, 0.0], [-1.0, -2.0, -1.0]]) / 8.0
    by = cv2.filter2D(img, -1, op, borderType=cv2.BORDER_REPLICATE)
    bx = cv2.filter2D(img, -1, op.T, borderType=cv2.BORDER_REPLICATE)
    b = bx * bx + by * by
    cutoff = 4.0 * float(b.mean())
    if cutoff <= 0:
        return np.zeros(img.shape, dtype=bool)
    e = b > cutoff
    # 勾配方向の非極大抑制 (MATLAB の thinning 相当の近似)
    bl = np.roll(b, 1, axis=1); br = np.roll(b, -1, axis=1)
    bu = np.roll(b, 1, axis=0); bd = np.roll(b, -1, axis=0)
    horiz = (bx * bx) >= (by * by)
    nms = np.where(horiz, (b > bl) & (b >= br), (b > bu) & (b >= bd))
    return e & nms


def _run_lengths(mask: np.ndarray):
    """行ごとの連続 True 長.

    right[j] = j から右へ連続する True の個数 (mask[j] が False なら 0)
    left[j]  = j から左へ連続する True の個数
    """
    n = mask.shape[1]
    idx = np.arange(n)
    stop_r = np.where(~mask, idx[None, :], n)
    next_false = np.minimum.accumulate(stop_r[:, ::-1], axis=1)[:, ::-1]
    right = next_false - idx[None, :]
    stop_l = np.where(~mask, idx[None, :], -1)
    prev_false = np.maximum.accumulate(stop_l, axis=1)
    left = idx[None, :] - prev_false
    return left, right


def _marziliano_widths(edges: np.ndarray, img: np.ndarray) -> np.ndarray:
    """Marziliano 法のエッジ幅 (水平勾配のエッジのみ, 参照実装と同じ)."""
    H, W = img.shape
    widths = np.zeros((H, W))
    if W < 4:
        return widths

    gy, gx = np.gradient(img)
    horizontal = np.abs(gy) <= _TAN225 * np.abs(gx)     # 量子化角が 0 / +-180
    sel = edges & horizontal
    sel[0, :] = False; sel[-1, :] = False
    sel[:, :1] = False; sel[:, -1:] = False
    if not sel.any():
        return widths

    d = np.diff(img, axis=1)                            # (H, W-1)
    pos_l, pos_r = _run_lengths(d > 0)
    neg_l, neg_r = _run_lengths(d < 0)

    rows, cols = np.nonzero(sel)
    sign_pos = gx[rows, cols] > 0

    # 右方向: index c+1 (<= W-2)
    ri = np.minimum(cols + 1, W - 2)
    ok_r = (cols + 1) <= (W - 2)
    R = np.where(sign_pos, pos_r[rows, ri], neg_r[rows, ri])
    R = np.where(ok_r, R, 0)

    # 左方向: index c-2 (>= 0)
    li = np.maximum(cols - 2, 0)
    ok_l = (cols - 2) >= 0
    L = np.where(sign_pos, pos_l[rows, li], neg_l[rows, li])
    L = np.where(ok_l, L, 0)

    R = np.clip(R, 1, 101)
    L = np.clip(L, 1, 101)
    widths[rows, cols] = L + R
    return widths


def cpbd(gray: np.ndarray) -> float:
    """CPBD スコア (0-1, 大きいほどシャープ)."""
    img = gray.astype(np.float64)
    smooth = cv2.GaussianBlur(gray, (0, 0), 1.0, borderType=cv2.BORDER_REPLICATE)
    canny = cv2.Canny(smooth, 25.5, 51.0) > 0          # ブロック分類用
    sobel = _sobel_edge_map(img)                        # 幅測定用
    widths = _marziliano_widths(sobel, img)

    H, W = img.shape
    nbv, nbh = H // _CPBD_BLOCK, W // _CPBD_BLOCK
    hist = np.zeros(101)
    total = 0
    for i in range(nbv):
        for j in range(nbh):
            rs = slice(_CPBD_BLOCK * i, _CPBD_BLOCK * (i + 1))
            cs = slice(_CPBD_BLOCK * j, _CPBD_BLOCK * (j + 1))
            blk_edges = canny[rs, cs]
            if np.count_nonzero(blk_edges) <= blk_edges.size * _CPBD_EDGE_BLOCK_THRESHOLD:
                continue
            w = widths[rs, cs]
            w = w[w != 0]
            if w.size == 0:
                continue
            blk = img[rs, cs]
            contrast = int(blk.max() - blk.min())
            jnb = _WIDTH_JNB[min(contrast, len(_WIDTH_JNB) - 1)]
            p = 1.0 - np.exp(-np.abs(w / jnb) ** _CPBD_BETA)
            bins = np.rint(p * 100).astype(int)
            np.add.at(hist, bins, 1.0)
            total += int(w.size)
    if total == 0:
        return 0.0
    return float(hist[:64].sum() / total)


# ==========================================================================
# 等 coverage 比較
# ==========================================================================
def _frontier(clean_score: np.ndarray, miss_score: np.ndarray,
              n_clean: int, alpha: float) -> dict:
    """clean 予算 alpha の下で miss 捕捉を最大化する閾値を選ぶ.

    「score < thr を棄却」の向きに統一済みの score を受け取る。
    候補閾値は clean 実測値そのもの (budget_sweep.posthoc_frontier と同じ流儀)。
    """
    budget = alpha * n_clean
    grid = np.concatenate([[-np.inf], np.unique(clean_score)])
    cost = (clean_score[None, :] < grid[:, None]).sum(1)
    caught = (miss_score[None, :] < grid[:, None]).sum(1)
    feasible = cost <= budget + 1e-9
    score = np.where(feasible, caught, -1)
    i = int(score.argmax())
    return {
        "threshold": float(grid[i]),
        "caught": int(caught[i]),
        "caught_pct": float(caught[i] / len(miss_score) * 100),
        "clean_rejected": int(cost[i]),
        "clean_cost_pct": float(cost[i] / n_clean * 100),
    }


def equal_coverage(df: pd.DataFrame, alphas) -> dict:
    """gate / monitor / PIQE / CPBD を同じ clean 予算に揃えて比較する."""
    clean = df[df.condition == "clean"]
    deg = df[df.condition != "clean"]
    dpos = deg[deg.label == 1]
    miss = dpos[dpos.miss]
    n_clean = len(clean)

    # 「小さいほど棄却したい」向きへ統一する (PIQE だけ符号反転)
    metrics = {
        "gate_q_image": ("q_image", +1),
        "monitor_conf": ("conf", +1),
        "piqe": ("piqe", -1),
        "cpbd": ("cpbd", +1),
        "piqe_noscale": ("piqe_noscale", -1),
    }

    out = {"n_clean": n_clean, "n_deg_pos": int(len(dpos)), "n_miss": int(len(miss)),
           "budgets": {}}
    for a in alphas:
        rec = {}
        for name, (col, sgn) in metrics.items():
            rec[name] = _frontier(sgn * clean[col].values,
                                  sgn * miss[col].values, n_clean, a)
            if sgn < 0:
                rec[name]["threshold_native"] = (-rec[name]["threshold"]
                                                 if np.isfinite(rec[name]["threshold"])
                                                 else float("inf"))
                rec[name]["rule"] = "reject if PIQE > threshold_native"
            else:
                rec[name]["rule"] = f"reject if {col} < threshold"
        out["budgets"][f"{a:.3f}"] = rec

    # 原稿の運用点 (q_min = 0.98, tau = 0.998244) も併記する
    out["paper_operating_point"] = {
        "gate_q_image": {
            "threshold": QMIN_PAPER,
            "caught": int((miss.q_image < QMIN_PAPER).sum()),
            "clean_rejected": int((clean.q_image < QMIN_PAPER).sum()),
            "clean_cost_pct": float((clean.q_image < QMIN_PAPER).mean() * 100),
        },
        "monitor_conf": {
            "threshold": TAU_PAPER,
            "caught": int((miss.conf < TAU_PAPER).sum()),
            "clean_rejected": int((clean.conf < TAU_PAPER).sum()),
            "clean_cost_pct": float((clean.conf < TAU_PAPER).mean() * 100),
        },
    }

    # [16] Lee et al. の固定閾値 (PIQE<=20 / CPBD>=0.8) をそのまま当てた場合
    out["lee_fixed_thresholds"] = {
        "piqe_gt_20": {
            "caught": int((miss.piqe > 20).sum()),
            "clean_rejected": int((clean.piqe > 20).sum()),
            "clean_cost_pct": float((clean.piqe > 20).mean() * 100),
        },
        "cpbd_lt_0.8": {
            "caught": int((miss.cpbd < 0.8).sum()),
            "clean_rejected": int((clean.cpbd < 0.8).sum()),
            "clean_cost_pct": float((clean.cpbd < 0.8).mean() * 100),
        },
    }
    return out


# ==========================================================================
# 検証
# ==========================================================================
def validate(dataset: Path) -> dict:
    """自前実装の健全性検証 (合成画像 + 実画像でのぼけ単調性)."""
    rng = np.random.default_rng(20260808)
    base = rng.integers(0, 256, size=(227, 227)).astype(np.uint8)
    base = cv2.GaussianBlur(base, (3, 3), 0)                 # 白色すぎるノイズを少し均す
    # 構造 (エッジ) を足す
    base = base.astype(np.float32) * 0.5
    base[:, 60:100] += 90
    base[80:140, :] += 40
    yy, xx = np.mgrid[0:227, 0:227]
    base += 40 * ((xx // 20 + yy // 20) % 2)
    synth = np.clip(base, 0, 255).astype(np.uint8)

    rows = []
    for k in (0, 3, 5, 7, 9, 11, 15, 21, 31):
        g = synth if k == 0 else cv2.GaussianBlur(synth, (k, k), 0)
        rows.append({"blur_k": k, "piqe": piqe(g), "piqe_noscale": piqe(g, rescale=False),
                     "cpbd": cpbd(g)})
    piqe_v = [r["piqe"] for r in rows]
    cpbd_v = [r["cpbd"] for r in rows]
    return {
        "synthetic_blur_ladder": rows,
        "piqe_monotone_increasing": bool(all(b >= a - 1e-9 for a, b in zip(piqe_v, piqe_v[1:]))),
        "cpbd_monotone_decreasing": bool(all(b <= a + 1e-9 for a, b in zip(cpbd_v, cpbd_v[1:]))),
    }


# ==========================================================================
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--results", type=Path, default=RESULTS)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--validate-only", action="store_true")
    ap.add_argument("--reuse", action="store_true",
                    help="iqa_metrics.csv が既にあれば画像処理を飛ばす")
    args = ap.parse_args()

    print("=== 0. 実装の健全性検証 (合成画像のぼけ階段) ===")
    val = validate(args.dataset)
    print(f"  {'blur_k':>7} {'PIQE':>9} {'PIQE_ns':>9} {'CPBD':>8}")
    for r in val["synthetic_blur_ladder"]:
        print(f"  {r['blur_k']:7d} {r['piqe']:9.3f} {r['piqe_noscale']:9.3f} {r['cpbd']:8.4f}")
    print(f"  PIQE 単調増加 = {val['piqe_monotone_increasing']}  "
          f"CPBD 単調減少 = {val['cpbd_monotone_decreasing']}")
    if args.validate_only:
        return 0

    metrics_path = args.results / "iqa_metrics.csv"
    if args.reuse and metrics_path.exists():
        iqa = pd.read_csv(metrics_path)
        print(f"\n(reuse) {metrics_path}: {len(iqa)} rows")
        path_check = {"reused": True}
    else:
        # ---------- 1,000 パッチ x 9 条件 ----------
        jt = pd.read_csv(args.results / "joint_table.csv")
        patches = (jt[["uid", "image", "label"]].drop_duplicates()
                   .sort_values("uid").reset_index(drop=True))
        if args.limit:
            patches = patches.head(args.limit)
        print(f"\n=== 1. 画像処理 ({len(patches)} パッチ x {len(DEGRADATIONS)} 条件) ===")

        pos_dir, neg_dir = args.dataset / "Positive", args.dataset / "Negative"
        for d in (pos_dir, neg_dir):
            if not d.is_dir():
                print(f"ERROR: not found: {d}", file=sys.stderr)
                return 1

        rows, missing = [], []
        t0 = time.time()
        for i, p in enumerate(patches.itertuples(index=False), start=1):
            fp = (pos_dir if int(p.label) == 1 else neg_dir) / str(p.image)
            bgr = cv2.imdecode(np.fromfile(str(fp), dtype=np.uint8), cv2.IMREAD_COLOR)
            if bgr is None:
                missing.append(p.uid)
                continue
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            for cond, spec in DEGRADATIONS:
                g = cv2.cvtColor(degrade(rgb, spec), cv2.COLOR_RGB2GRAY)
                rows.append({
                    "uid": p.uid, "image": p.image, "label": int(p.label),
                    "condition": cond,
                    "piqe": piqe(g), "piqe_noscale": piqe(g, rescale=False),
                    "cpbd": cpbd(g),
                    "lap_var_check": measure(g).lap_var,
                })
            if i % 100 == 0 or i == len(patches):
                el = time.time() - t0
                print(f"  [{i}/{len(patches)}] {el:6.1f}s ({el/i*1000:.1f} ms/patch)", flush=True)
        if missing:
            print(f"[WARN] 読めない画像 {len(missing)} 件: {missing[:10]}")
        iqa = pd.DataFrame(rows)
        iqa.to_csv(metrics_path, index=False)
        print(f"wrote: {metrics_path}  ({len(iqa)} rows)")

        # ---------- 画像経路の一致確認 ----------
        comp = pd.read_csv(args.results / "components_1000.csv")
        m = iqa.merge(comp[["uid", "condition", "lap_var"]], on=["uid", "condition"],
                      how="inner")
        err = (m.lap_var_check - m.lap_var).abs()
        path_check = {"n_compared": int(len(m)),
                      "max_abs_lap_var_err": float(err.max()),
                      "same_image_path": bool(err.max() <= 1e-9)}
        print(f"\n=== 2. 画像経路の一致 (components_1000.csv の lap_var と突合) ===")
        print(f"  n={path_check['n_compared']}  max|err|={path_check['max_abs_lap_var_err']:.3e}  "
              f"-> same_image_path={path_check['same_image_path']}")

    # ---------- 健全性: 値域と条件別分布 ----------
    print("\n=== 3. 条件別の分布 (中央値) ===")
    san = {
        "piqe": {"nan": int(iqa.piqe.isna().sum()), "min": float(iqa.piqe.min()),
                 "max": float(iqa.piqe.max()), "nunique": int(iqa.piqe.nunique())},
        "piqe_noscale": {"nan": int(iqa.piqe_noscale.isna().sum()),
                         "min": float(iqa.piqe_noscale.min()),
                         "max": float(iqa.piqe_noscale.max()),
                         "nunique": int(iqa.piqe_noscale.nunique())},
        "cpbd": {"nan": int(iqa.cpbd.isna().sum()), "min": float(iqa.cpbd.min()),
                 "max": float(iqa.cpbd.max()), "nunique": int(iqa.cpbd.nunique())},
    }
    for k, v in san.items():
        print(f"  {k:14s} NaN={v['nan']}  range=[{v['min']:.4f}, {v['max']:.4f}]  "
              f"unique={v['nunique']}")

    per_cond = {}
    print(f"  {'condition':20s} {'PIQE med':>9} {'PIQE_ns':>9} {'CPBD med':>9} "
          f"{'q_img med':>10}")
    df = load()
    df = df.merge(iqa[["uid", "condition", "piqe", "piqe_noscale", "cpbd"]],
                  on=["uid", "condition"], how="inner")
    for name, _ in DEGRADATIONS:
        s = df[df.condition == name]
        per_cond[name] = {
            "piqe_median": float(s.piqe.median()),
            "piqe_noscale_median": float(s.piqe_noscale.median()),
            "cpbd_median": float(s.cpbd.median()),
            "q_image_median": float(s.q_image.median()),
        }
        print(f"  {name:20s} {per_cond[name]['piqe_median']:9.3f} "
              f"{per_cond[name]['piqe_noscale_median']:9.3f} "
              f"{per_cond[name]['cpbd_median']:9.4f} "
              f"{per_cond[name]['q_image_median']:10.4f}")

    # clean vs gauss_blur_k15 の分離 (AUC)
    def auc(a, b):
        """P(a < b) + 0.5 P(a == b) を rank で求める (a: clean, b: blurred)."""
        x = np.concatenate([a, b])
        r = pd.Series(x).rank().values
        n1 = len(a)
        return float((r[n1:].sum() - len(b) * (len(b) + 1) / 2) / (n1 * len(b)))

    cl = df[df.condition == "clean"]
    bl = df[df.condition == "gauss_blur_k15"]
    sep = {
        "piqe_auc_blur_higher": auc(cl.piqe.values, bl.piqe.values),
        "cpbd_auc_blur_higher": auc(cl.cpbd.values, bl.cpbd.values),
        "q_image_auc_blur_higher": auc(cl.q_image.values, bl.q_image.values),
    }
    print(f"\n=== 4. clean vs gauss_blur_k15 の分離 (AUC: 劣化側が大きい確率) ===")
    print(f"  PIQE    {sep['piqe_auc_blur_higher']:.4f}  (1.0 に近いほど「劣化で PIQE が上がる」)")
    print(f"  CPBD    {sep['cpbd_auc_blur_higher']:.4f}  (0.0 に近いほど「劣化で CPBD が下がる」)")
    print(f"  q_image {sep['q_image_auc_blur_higher']:.4f}  (0.0 に近いほど「劣化で q が下がる」)")

    # ---------- 等 coverage 比較 ----------
    alphas = [0.005, 0.010, 0.020, 0.062]
    cmp_ = equal_coverage(df, alphas)
    print(f"\n=== 5. 等 coverage 比較 (miss {cmp_['n_miss']} / 劣化 positive "
          f"{cmp_['n_deg_pos']} 観測, clean {cmp_['n_clean']} 観測) ===")
    order = ["gate_q_image", "monitor_conf", "piqe", "cpbd", "piqe_noscale"]
    for a in alphas:
        rec = cmp_["budgets"][f"{a:.3f}"]
        print(f"\n  clean 予算 {a*100:.1f}% ({int(round(a*cmp_['n_clean']))}/{cmp_['n_clean']})")
        for k in order:
            r = rec[k]
            print(f"    {k:14s} caught {r['caught']:3d}/{cmp_['n_miss']} "
                  f"({r['caught_pct']:5.1f}%)  clean棄却 {r['clean_rejected']:3d} "
                  f"({r['clean_cost_pct']:5.2f}%)")

    pop = cmp_["paper_operating_point"]
    print(f"\n  [参考] 原稿の運用点")
    for k, r in pop.items():
        print(f"    {k:14s} thr={r['threshold']:.6f}  caught {r['caught']}/{cmp_['n_miss']}  "
              f"clean棄却 {r['clean_rejected']} ({r['clean_cost_pct']:.2f}%)")
    print(f"  [参考] [16] Lee et al. の固定閾値")
    for k, r in cmp_["lee_fixed_thresholds"].items():
        print(f"    {k:14s} caught {r['caught']}/{cmp_['n_miss']}  "
              f"clean棄却 {r['clean_rejected']} ({r['clean_cost_pct']:.2f}%)")

    out = {
        "_note": "PIQE/CPBD は本スクリプトの自前実装。参照実装との bit-exact 検証はしていない。",
        "implementation": {
            "piqe": "Venkatanath et al. 2015 / MATLAB piqe() 手順の再実装。"
                    "piqe は 255*(I/max I) 再スケールあり (参照 Python 実装 pypiqe と同じ)、"
                    "piqe_noscale は再スケールなし。",
            "cpbd": "Narvekar & Karam 2011 の再実装。エッジ単位で正規化 (値域 0-1)。",
        },
        "validation": val,
        "image_path_check": path_check,
        "sanity": san,
        "per_condition_median": per_cond,
        "clean_vs_gauss_k15_auc": sep,
        "equal_coverage": cmp_,
    }
    dest = args.results / "iqa_comparison.json"
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwrote: {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
