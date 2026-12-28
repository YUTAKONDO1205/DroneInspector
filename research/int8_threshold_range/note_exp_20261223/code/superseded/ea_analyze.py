"""実験Aの集計. 閾値の選び方 pick() は research/model_analysis/tools/recalibrate_threshold.py と同じ.
選定用と評価用は gt (A1は画像, A2は写真) の単位で半分に分け, 200回くり返す."""
import sys, json, glob, re
from pathlib import Path
import numpy as np, pandas as pd
IN, OUT = Path(sys.argv[1]), Path(sys.argv[2]); NREP, ALPHAS, DELTAS = 200, (0.03, 0.062, 0.10), (0.30, 0.50)
def pick(dist, budget):
    u = np.unique(dist); c = np.searchsorted(np.sort(dist), u, side="left"); return float(u[c <= budget].max())
def smax(m):  # 変換後のファイルの出力の尺度とゼロ点だけから決まる, 損傷スコアの上限 (画像は使わない)
    if m["dtype"] == "float32": return 1.0
    return (np.iinfo(m["dtype"]).max - m["zero"]) * m["scale"]
rows = []
pr = pd.read_csv(OUT / "shared_wall_pairs.csv"); ph = lambda n: re.sub(r"_\d+_\d+$", "", n); photos = list(np.load(sys.argv[3])["photos"]); comp = {p: p for p in photos}   # 同じ壁を写した写真を1つのまとまりにする
for _ in range(20):
    for a, b in zip(pr.a, pr.b): m = min(comp[ph(a)], comp[ph(b)]); comp[ph(a)] = comp[ph(b)] = m
for f in sorted(glob.glob(str(IN / "*_[hf].npz"))):
    tag = Path(f).stem; data, arch, seed, mode = tag.split("_")
    if not (IN / f"{data}_{arch}_{seed}.json").exists(): print("未完了のため飛ばす", tag); continue
    d = np.load(f); meta = json.loads((IN / f"{data}_{arch}_{seed}.json").read_text())[mode]["meta"]
    y = d["yt"].astype(bool); g = d["gt"]; rng = np.random.default_rng(20261223); S = {}
    for k in ("F", "I8", "I8L", "I16"):
        if k not in d: continue
        S[k] = d[k].astype(float); top = smax(meta[k])
        if k == "I8L": S[k] = 1 / (1 + np.exp(-S[k])); top = float(1 / (1 + np.exp(-top)))
        meta[k]["smax"] = float(top)
    if data == "A2": g = np.array([comp[photos[i]] for i in g])
    ug = np.unique(g)
    for i in range(NREP):
        if data in ("A1", "A1L"):  # 各クラス半分 (原稿と同じ)
            cal = np.zeros(len(y), bool)
            for c in (True, False): ix = rng.permutation(np.flatnonzero(y == c)); cal[ix[:len(ix) // 2]] = True
        else: cal = np.isin(g, rng.permutation(ug)[:len(ug) // 2])
        ev = ~cal
        for al in ALPHAS:
            b = int(np.floor(al * cal.sum()))
            for dl in DELTAS:
                mF = pick(np.abs(S["F"][cal] - dl), b)
                for k, s in S.items():
                    for arm, m in (("carry", mF), ("resel", pick(np.abs(s[cal] - dl), b))):
                        if k == "F" and arm == "carry": continue
                        rej = np.abs(s - dl) < m; ok = ev & ~rej
                        rows.append((data, arch, seed, mode, k, arm, al, dl, i, m, meta[k]["smax"] - dl >= m, int((ok & y & (s >= dl)).sum()), int((ev & y).sum()), 100 * (rej & ev).sum() / ev.sum(), int((ok & y & (s < dl)).sum()), int((ok & ~y & (s >= dl)).sum())))
r = pd.DataFrame(rows, columns="data arch seed mode fmt arm alpha delta rep m reach tp n_dmg abstain miss fa".split()); r.to_csv(OUT / "ea_splits.csv.gz", index=False)
key = "data arch seed mode fmt arm alpha delta".split()
s = r.groupby(key).agg(m=("m", "median"), reach=("reach", "mean"), tp=("tp", "median"), tp_min=("tp", "min"), tp_max=("tp", "max"), n_dmg=("n_dmg", "median"), zero=("tp", lambda v: (v == 0).mean()), abstain=("abstain", "median"), miss=("miss", "median"), fa=("fa", "median")).reset_index()
acc = []
for f in sorted(glob.glob(str(IN / "*_s?.json"))):
    j = json.loads(Path(f).read_text()); data, arch, seed = Path(f).stem.split("_")
    for mode in "hf": acc.append(dict(data=data, arch=arch, seed=seed, mode=mode, **{"acc_" + k: v for k, v in j[mode]["acc"].items()}, **{"smax_" + k: (np.iinfo(v["dtype"]).max - v["zero"]) * v["scale"] for k, v in j[mode]["meta"].items() if v.get("dtype", "float32") != "float32"}))
a = pd.DataFrame(acc); s.to_csv(OUT / "ea_summary.csv", index=False); a.to_csv(OUT / "ea_accuracy.csv", index=False)
bad = r[(~r.reach) & (r.tp > 0)]; print("式(2)不成立なのに受理があった分割:", len(bad)); c = r[(r.fmt != "F")]
print("式(2)成立なのに正しい受理が0件の分割の割合:", c[c.reach].groupby(["fmt", "arm"]).tp.apply(lambda v: round(float((v == 0).mean()), 4)).to_dict())
for al in ALPHAS:
    t = s[(s.fmt != "F") & (s.alpha == al)].assign(z=lambda x: x.tp == 0); print(f"\nα={al}: 正しい受理の中央値が0件のモデル数 / モデル数"); print(t.groupby(["delta", "mode", "arm", "fmt"]).z.agg(["sum", "count"]).unstack("fmt").to_string())
t = s[(s.alpha == 0.062) & (s.delta == 0.5)].copy(); t["rate"] = (100 * t.tp / t.n_dmg).round(1); t["col"] = t.fmt + "_" + t.arm
print("\nα=6.2%, δ=0.50: 正しい受理率[%]"); print(t.pivot_table(index=["data", "mode", "arch", "seed"], columns="col", values="rate").to_string())
print("\n棄権率[%]"); print(t.pivot_table(index=["data", "mode", "arch", "seed"], columns="col", values="abstain").round(1).to_string()); print("\n正解率"); print(a.round(4).to_string())
