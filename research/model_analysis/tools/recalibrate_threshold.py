"""配備形式の出力表現の上で余裕の下限 m_min を選び直す追加分析.

入力 (既存の成果物だけを読む. 新しい推論はしない):
  research/hardware/results/int8_target_inference.csv
    1,000 パッチ x 9 条件. score_keras = 基準モデル, score_int8 = 完全整数版 (ホストの参照実装)
出力: ../results/recalibrate_threshold.json
使い方: python recalibrate_threshold.py

手順: パッチ単位で選定 500 / 評価 500 に 200 回分割 (各クラス 250). 同じパッチの 9 条件は必ず同じ側に置く.
m_min は選定側の劣化のない 500 枚だけで選ぶ: |s-delta| < m となる枚数が予算 floor(alpha x 500) 以下になる最大の m.
q_min = 0.98 は固定. 分割の件数は評価側だけで数える (full_table だけは 9,000 行すべて).
棄権 (clean_abstain) は余裕の条件だけで数える. 受理は画質と余裕の両方に合格したもの.
"""
import json
from pathlib import Path
import numpy as np
import pandas as pd

RESULTS = Path(__file__).resolve().parent.parent / "results"
CSV = RESULTS.parent.parent / "hardware/results/int8_target_inference.csv"
QMIN, ALPHA, NREP, SEED = 0.98, 0.062, 200, 20261222
ALPHAS = (0.03, 0.062, 0.10)
M_PUBLISHED = {0.30: 0.298584, 0.50: 0.498244}

d = pd.read_csv(CSV)
clean = (d.condition == "clean").to_numpy()
pos = (d.label == 1).to_numpy()
gate = (d.q_image < QMIN).to_numpy()
S = {"base": d.score_keras.to_numpy(), "int8": d.score_int8.to_numpy()}
uid = d.uid.to_numpy()
_, code = np.unique(uid, return_inverse=True)
P = np.unique(uid[pos]); N = np.unique(uid[~pos])
assert len(P) == len(N) == 500 and len(d) == 9000


def pick(dist, budget):
    """#(dist < m) <= budget を満たす最大の m (候補は実際に現れた距離)."""
    u = np.unique(dist)
    c = np.searchsorted(np.sort(dist), u, side="left")
    return float(u[c <= budget].max())


def count(s, m, delta, mask):
    rej = np.abs(s - delta) < m
    ok = ~(gate | rej)
    miss = pos & (s < delta)
    return dict(
        clean_abstain_pct=100 * (rej & clean & mask).sum() / (clean & mask).sum(),
        accepted_true_damage=int((ok & pos & (s >= delta) & mask).sum()),
        accepted_false_damage=int((ok & ~pos & (s >= delta) & mask).sum()),
        misses=int((miss & mask).sum()),
        accepted_misses=int((miss & ok & mask).sum()),
    )


out = {"input": CSV.name, "q_min": QMIN, "alpha": ALPHA, "alphas": ALPHAS, "repeats": NREP, "seed": SEED,
       "full_table": {}, "reachability": {}, "split": {}, "split_by_alpha": {}}

# (1) 受理域の到達可能性: 出力量子化の最大値と閾値だけで決まる. 推論は要らない.
top = 255 / 256
assert S["int8"].max() == top
for dl, m in M_PUBLISHED.items():
    out["reachability"][f"{dl:.2f}"] = {"max_score": top, "max_distance": top - dl, "m_min": m, "reachable": bool(top - dl >= m)}

# (2) 9,000 行すべてで, 公表済みの閾値をそのまま使った場合
full = np.ones(len(d), bool)
for dl, m in M_PUBLISHED.items():
    out["full_table"][f"{dl:.2f}"] = {k: count(s, m, dl, full) for k, s in S.items()}

# (3) パッチ排反の再選定
rng = np.random.default_rng(SEED)
rows = []
levels = np.unique(S["int8"])          # levels_pos / levels_neg は 3 群とも整数版の出力水準で数える. A_base では意味を持たない
name = np.unique(uid)
for i in range(NREP):
    cal = np.isin(name, np.r_[rng.permutation(P)[:250], rng.permutation(N)[:250]])[code]
    ev = ~cal
    for al in ALPHAS:
        b = int(np.floor(al * (cal & clean).sum()))
        for dl in M_PUBLISHED:
            m_base = pick(np.abs(S["base"][cal & clean] - dl), b)
            m_int8 = pick(np.abs(S["int8"][cal & clean] - dl), b)
            for arm, s, m in (("A_base", S["base"], m_base), ("B_carry_over", S["int8"], m_base), ("C_reselected", S["int8"], m_int8)):
                c = count(s, m, dl, ev)
                lv = levels[np.abs(levels - dl) >= m]
                rows.append(dict(alpha=al, delta=f"{dl:.2f}", arm=arm, m=m, **c, over_budget=float(c["clean_abstain_pct"] > 100 * b / 500 + 1e-9),
                                 reachable=float(s.max() - dl >= m), any_accepted=float(c["accepted_true_damage"] > 0),
                                 levels_pos=int((lv >= dl).sum()), levels_neg=int((lv < dl).sum())))
r = pd.DataFrame(rows)
SK = [c for c in r.columns if c not in ("alpha", "delta", "arm", "over_budget", "reachable", "any_accepted")]
for (al, dl, arm), g in r.groupby(["alpha", "delta", "arm"]):
    v = {c: {"median": float(g[c].median()), "min": float(g[c].min()), "max": float(g[c].max())} for c in SK}
    v["share_over_budget"] = float(g.over_budget.mean())
    # 最大スコア - delta >= m が成立した分割の数, 損傷の受理が 1 件以上残った分割の数, 両者が一致した分割の数
    v["splits_reachable"], v["splits_accepting"] = int(g.reachable.sum()), int(g.any_accepted.sum())
    v["splits_agree"] = int((g.reachable == g.any_accepted).sum())
    out["split_by_alpha"].setdefault(f"{al}", {}).setdefault(dl, {})[arm] = v
out["split"] = out["split_by_alpha"][f"{ALPHA}"]

(RESULTS / "recalibrate_threshold.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
print(json.dumps(out["reachability"])); print(json.dumps(out["full_table"]))
for al, o in out["split_by_alpha"].items():
    for dl in o:
        for arm, v in o[dl].items():
            print(al, dl, arm, "over", round(v["share_over_budget"], 3), "reach/accept/agree", v["splits_reachable"], v["splits_accepting"], v["splits_agree"], {k: (round(x["median"], 4), round(x["min"], 4), round(x["max"], 4)) for k, x in v.items() if isinstance(x, dict) and k not in ("misses", "accepted_false_damage")})
