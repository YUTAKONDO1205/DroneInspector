#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""HW-1: 実機 q パリティ用の固定入力 (fixture) と正解値を作る.

なぜこれが要るか:
  原稿の parity は Python <-> MATLAB の2実装しかない (§IV: q を 1.11e-16 / 4.95e-9 で再現).
  Spresense (ARM Cortex-M4F, gcc-arm-none-eabi 9.2.1) は配備先そのものなので,
  同じ q 算術が同じ答えを出すかは「配備側で初めて確認できる」量になる.

  ただし画像デコーダのパリティを主張してはいけない (原稿の必須 caveat
  "component-level parity, not image-decoder parity"). そこで
  **デコード済みの 8bit グレースケール配列そのもの**を C 配列として焼き込み,
  両者が「同一バイト列」から計算するようにする. これで比較対象は算術だけになる.

出力:
  _hardware/firmware/QParity/q_fixtures.h   -- 焼き込む uint8 配列 + 定数
  _hardware/results/parity_expected.json    -- ホスト側 (cv2/numpy) の正解値

再現性: uid はソート順で決定的に選ぶ. 乱数は使わない.
"""
from __future__ import annotations

import csv
import io
import json
import pathlib
import sys

import cv2
import numpy as np

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

HERE = pathlib.Path(__file__).resolve().parent
HW = HERE.parent
ROOT = HW.parent
AND = ROOT / "_analysis_and_design"
DATASET = pathlib.Path(
    r"C:\Users\PC_User\OneDrive - 近畿大学\ドキュメント\Concrete Crack Images for Classification"
)

# quality_calibration.json の normalization_reference をそのまま使う.
# 原稿 §II の V_ref=10.142954 / C_ref=0.019228 / T_clip=0.1 はこれの丸め表示.
CALIB = json.loads((AND / "results" / "quality_calibration.json").read_text(encoding="utf-8-sig"))
REF = CALIB["normalization_reference"]
Q_MIN = float(CALIB["q_min"])

# quality_calibration.py:105-122 の degrade() と逐語で同じ実装.
# ここを勝手に「きれいに」書き直すと固定入力が原稿の刺激と別物になる.
DEGRADE = {
    "clean": None,
    "gauss_blur_k15": ("gauss", 15),
    "motion_blur_25": ("motion", 25),
    "underexpose_0.35": ("gain", 0.35),
    "lowcontrast_0.30": ("contrast", 0.30),
}


def degrade(gray: np.ndarray, spec) -> np.ndarray:
    if spec is None:
        return gray
    kind, param = spec
    if kind == "gauss":
        k = int(param)
        return cv2.GaussianBlur(gray, (k, k), 0)
    if kind == "motion":
        k = int(param)
        kernel = np.zeros((k, k), np.float32)
        kernel[k // 2, :] = 1.0 / k
        return cv2.filter2D(gray, -1, kernel)
    if kind == "gain":
        return np.clip(gray.astype(np.float32) * float(param), 0, 255).astype(np.uint8)
    if kind == "contrast":
        m = gray.mean()
        return np.clip((gray.astype(np.float32) - m) * float(param) + m, 0, 255).astype(np.uint8)
    raise ValueError(kind)


def measure(gray: np.ndarray) -> dict:
    """quality_calibration.py:90-102 の measure() と同一 (tenengrad は q に効かないので省く)."""
    g = gray.astype(np.float64)
    lap = cv2.Laplacian(gray, cv2.CV_64F)          # ksize=1 -> [[0,1,0],[1,-4,1],[0,1,0]]
    clipped = np.count_nonzero((gray <= 5) | (gray >= 250))
    return {
        "lap_var": float(lap.var()),               # 母分散 (ddof=0), 境界込みの全画素
        "rms_contrast": float(g.std() / 255.0),    # 母標準偏差
        "clip_frac": float(clipped / gray.size),
    }


def q_image(m: dict) -> float:
    """quality_calibration.py:125-139 の q_image() と同一."""
    sharp = min(1.0, m["lap_var"] / REF["L_ref"])
    contr = min(1.0, m["rms_contrast"] / REF["C_ref"])
    expo = max(0.0, 1.0 - m["clip_frac"] / REF["T_clip"])
    eps = 1e-9
    return float((max(sharp, eps) * max(expo, eps) * max(contr, eps)) ** (1.0 / 3.0))


def pick_uids() -> list[tuple[str, str, int]]:
    """joint_table.csv の clean 行から Positive/Negative を1枚ずつ決定的に選ぶ."""
    rows = [
        r for r in csv.DictReader((AND / "results" / "joint_table.csv").open(encoding="utf-8-sig"))
        if r["condition"] == "clean"
    ]
    out = []
    for label in ("1", "0"):
        cand = sorted((r for r in rows if r["label"] == label), key=lambda r: r["uid"])
        r = cand[0]
        out.append((r["uid"], r["image"], int(r["label"])))
    return out


def golden_images() -> list[tuple[str, np.ndarray]]:
    """手計算できる小さな合成画像. 実機の算術が根本から壊れていないかの自己診断用.

    ここが落ちたら固定入力の parity を見る意味がない (境界処理より前の問題).
    """
    g = []

    # 1. 一様 128: Laplacian は全画素 0 -> lap_var=0, std=0, clip=0
    #    -> sharp=eps, contr=eps, expo=1 -> q=(1e-9*1e-9*1)^(1/3)=1e-6
    g.append(("golden_flat128", np.full((16, 16), 128, np.uint8)))

    # 2. 縦縞 0/255: clip_frac=1.0 (0<=5 と >=250 の両方) -> expo=0 -> q=0
    a = np.zeros((16, 16), np.uint8)
    a[:, 1::2] = 255
    g.append(("golden_stripes", a))

    # 3. 左右2値 60/200: clip なし, std は解析的に 70.0
    b = np.full((16, 16), 60, np.uint8)
    b[:, 8:] = 200
    g.append(("golden_halves", b))

    return g


def to_c_array(name: str, a: np.ndarray) -> str:
    flat = a.reshape(-1)
    body = []
    for i in range(0, flat.size, 24):
        body.append("  " + ",".join(f"{v:3d}" for v in flat[i:i + 24]) + ",")
    return (
        f"static const uint8_t {name}[{flat.size}] = {{\n"
        + "\n".join(body)
        + "\n};\n"
    )


def main() -> int:
    fixtures = []
    arrays = []

    # --- golden (小さい, 手計算可能) ---
    for name, img in golden_images():
        m = measure(img)
        fixtures.append({
            "name": name, "kind": "golden", "uid": None, "condition": None,
            "w": int(img.shape[1]), "h": int(img.shape[0]),
            **m, "q_image": q_image(m),
        })
        arrays.append((name, img))

    # --- 実データ (原稿の評価サンプルそのもの) ---
    picks = pick_uids()
    plan = [
        (picks[1], "clean"),             # Negative (平滑面): 正規化基準の由来クラス
        (picks[1], "gauss_blur_k15"),    # sharp 項を殺す
        (picks[1], "lowcontrast_0.30"),  # contr 項を殺す
        (picks[0], "clean"),             # Positive (ひび): 両項が飽和して q~1
        (picks[0], "motion_blur_25"),    # 原稿で最大 |Δs| が出た条件
        (picks[0], "underexpose_0.35"),  # expo 項 (clip) を動かす
    ]

    for (uid, image, label), cond in plan:
        sub = "Positive" if label == 1 else "Negative"
        path = DATASET / sub / image
        gray = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if gray is None:
            raise SystemExit(f"failed to read {path}")
        img = degrade(gray, DEGRADE[cond])
        name = f"fx_{uid.split('.')[0].lower()}_{cond.replace('.', '')}"
        m = measure(img)
        fixtures.append({
            "name": name, "kind": "dataset", "uid": uid, "condition": cond,
            "source_relpath": f"{sub}/{image}",
            "w": int(img.shape[1]), "h": int(img.shape[0]),
            **m, "q_image": q_image(m),
        })
        arrays.append((name, img))

    # --- ヘッダ出力 ---
    out_h = HW / "firmware" / "QParity" / "q_fixtures.h"
    out_h.parent.mkdir(parents=True, exist_ok=True)
    total = sum(a.size for _, a in arrays)

    lines = [
        "// GENERATED by _hardware/tools/make_parity_fixtures.py -- DO NOT EDIT BY HAND.",
        "//",
        "// デコード済みの 8bit グレースケール配列をそのまま焼き込む. ホスト (cv2/numpy) と",
        "// 実機 (Cortex-M4F) が同一バイト列から q を計算するので, 比較対象は算術だけになり,",
        "// 画像デコーダのパリティを主張せずに済む.",
        "#pragma once",
        "#include <stdint.h>",
        "",
        f"#define Q_L_REF   {REF['L_ref']!r}",
        f"#define Q_C_REF   {REF['C_ref']!r}",
        f"#define Q_T_CLIP  {REF['T_clip']!r}",
        f"#define Q_MIN     {Q_MIN!r}",
        "",
    ]
    for name, a in arrays:
        lines.append(to_c_array(name, a))
    lines.append("typedef struct { const char* name; const uint8_t* px; int w; int h; } QFixture;")
    lines.append("static const QFixture kFixtures[] = {")
    for f, (name, a) in zip(fixtures, arrays):
        lines.append(f'  {{ "{f["name"]}", {name}, {f["w"]}, {f["h"]} }},')
    lines.append("};")
    lines.append(f"static const int kFixtureCount = {len(fixtures)};")
    out_h.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_j = HW / "results" / "parity_expected.json"
    out_j.parent.mkdir(parents=True, exist_ok=True)
    out_j.write_text(json.dumps({
        "generator": "make_parity_fixtures.py",
        "reference": REF,
        "q_min": Q_MIN,
        "opencv": cv2.__version__,
        "numpy": np.__version__,
        "note": "lap = cv2.Laplacian(gray, CV_64F) ksize=1, border=BORDER_REFLECT_101; "
                "lap_var/std are population (ddof=0) over all pixels including the border.",
        "fixtures": fixtures,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"fixtures     : {len(fixtures)}  ({total:,} bytes of pixel data)")
    for f in fixtures:
        print(f"  {f['name']:34s} {f['w']}x{f['h']:<4d} "
              f"V={f['lap_var']:.6f} C={f['rms_contrast']:.6f} "
              f"clip={f['clip_frac']:.6f} q={f['q_image']:.9f}")
    print(f"header       : {out_h}")
    print(f"expected     : {out_j}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
