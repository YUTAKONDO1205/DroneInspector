"""ea_analyze.py とは別に書いた検算. 乱数も別 (seed 7). δ = 0.50, 棄権の上限 6.2%. 余裕の下限は「選定側で31番目に小さい余裕の次」を並べ替えだけで求める.
使い方: python ea_verify.py ../../note_exp_20261224/results/float_scores <出力フォルダ>"""
import sys, json, numpy as np, pandas as pd; from pathlib import Path
EA, OUT = Path(sys.argv[1]), Path(sys.argv[2]); cl = pd.read_csv(Path(__file__).resolve().parent.parent / "results" / "photo_clusters.csv"); ph = cl.photo.to_numpy(); cl = cl.set_index("photo").cluster; out = []; OUT.mkdir(parents=True, exist_ok=True)
for f in sorted(EA.glob("*_f.npz")) + sorted(EA.glob("A1L*_h.npz")):
    d = np.load(f); y = d["yt"] == 1; F, I = d["keras"].astype(float), d["I8"].astype(float); rng = np.random.default_rng(7); data = f.stem.split("_")[0]; r = []
    g = cl[ph[d["gt"]]].to_numpy() if data == "A2" else None
    for _ in range(200):
        if g is None: c = np.r_[rng.permutation(np.flatnonzero(y))[:250], rng.permutation(np.flatnonzero(~y))[:250]]; sel = np.isin(np.arange(len(y)), c)
        else: u = np.unique(g); sel = np.isin(g, rng.choice(u, len(u) // 2, replace=False))
        k = int(.062 * sel.sum()); mF = np.sort(np.abs(F[sel] - .5))[k]        # 小さい方から k 個までを棄却できる最大の値
        a = np.abs(I[sel] - .5); v = np.sort(a); mI = v[k]; ev = ~sel & y; ok = lambda s, m: int(((s - .5) >= m)[ev].sum())
        r.append((ok(F, mF), ok(I, mF), ok(I, mI), int(ev.sum()), 255 / 256 - .5 >= mF))
    r = np.array(r, float); acc = lambda s: 100 * ((s >= .5) == y).mean(); out.append((f.stem, acc(F), acc(I), *np.median(r[:, :3], 0), np.median(r[:, 3]), r[:, 4].mean(), int(((r[:, 4] == 1) & (r[:, 1] == 0)).sum()), 100 * (F[y] > .9961).mean()))
D = pd.DataFrame(out, columns="model acc_float acc_int8 tp_float tp_carry tp_resel n_damaged reach_share reach_but_zero share_damaged_above_top".split()); print(D.round(2).to_string()); D.to_csv(OUT / "ea_verify.csv", index=False)
