"""品質指標 q のホスト参照実装。

研究側の校正スクリプト
(research/model_analysis/tools/quality_calibration.py) と同じ式・同じ順序・
同じ eps を float64 で計算し、実機側 (src/modules/quality) と突き合わせるための
参照値を書き出す。

画素は決定論的な LCG で作る。C++ 側は同じ LCG で同じ画素を再現するので、
ファイルに入れるのは seed と参照値だけでよい。

使い方:
    python tools/test/q_reference.py > q_reference.txt

NumPy があれば使う。無ければ純 Python で同じ計算をする (遅いが結果は同じ)。
"""

from __future__ import annotations

import sys

# src/core/config.h と一致させること。
V_REF = 10.142954279589901
C_REF = 0.019227809594786666
T_CLIP = 0.1
EPS = 1e-9
CLIP_LOW = 5
CLIP_HIGH = 250
SIDE = 227

SEEDS = [1, 42, 12345, 20260819, 7, 999983]


def lcg_image(seed: int, n: int) -> list[int]:
    """C++ 側 test_supervisor.cpp と同一の LCG。"""
    s = seed & 0xFFFFFFFF
    out = []
    for _ in range(n):
        s = (s * 1664525 + 1013904223) & 0xFFFFFFFF
        out.append((s >> 16) & 0xFF)
    return out


def reflect101(i: int, n: int) -> int:
    if i < 0:
        return -i
    if i >= n:
        return 2 * n - i - 2
    return i


def metrics(px: list[int], w: int, h: int) -> tuple[float, float, float, float]:
    n = w * h

    def lap_at(y: int, x: int) -> int:
        c = px[y * w + x]
        u = px[reflect101(y - 1, h) * w + x]
        d = px[reflect101(y + 1, h) * w + x]
        left = px[y * w + reflect101(x - 1, w)]
        right = px[y * w + reflect101(x + 1, w)]
        return u + d + left + right - 4 * c

    lap = [0] * n
    sum_g = 0
    sum_l = 0
    clipped = 0
    for y in range(h):
        for x in range(w):
            v = px[y * w + x]
            sum_g += v
            if v <= CLIP_LOW or v >= CLIP_HIGH:
                clipped += 1
            lv = lap_at(y, x)
            lap[y * w + x] = lv
            sum_l += lv

    mean_g = sum_g / n
    mean_l = sum_l / n

    acc_g = 0.0
    acc_l = 0.0
    for i in range(n):
        dg = px[i] - mean_g
        acc_g += dg * dg
        dl = lap[i] - mean_l
        acc_l += dl * dl

    lap_var = acc_l / n
    rms_c = (acc_g / n) ** 0.5 / 255.0
    clip_f = clipped / n

    sharp = min(1.0, lap_var / V_REF)
    contr = min(1.0, rms_c / C_REF)
    expo = max(0.0, 1.0 - clip_f / T_CLIP)
    sharp = max(sharp, EPS)
    contr = max(contr, EPS)
    expo = max(expo, EPS)
    q = (sharp * contr * expo) ** (1.0 / 3.0)

    return lap_var, rms_c, clip_f, q


def main() -> int:
    lines = [str(len(SEEDS))]
    for seed in SEEDS:
        px = lcg_image(seed, SIDE * SIDE)
        v, c, k, q = metrics(px, SIDE, SIDE)
        lines.append(f"{seed} {v!r} {c!r} {k!r} {q!r}")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
