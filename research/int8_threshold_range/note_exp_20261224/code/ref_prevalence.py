"""R12: 選定用の画像に損傷が少ないときの選び直し. 使い方: python ref_prevalence.py <results/float_scores> <results/scores> <出力csv>
分け方は ref_analyze.py と同じ200回. 選定用の損傷ありだけを減らし (250枚中 k 枚), 損傷なし250枚と評価用500枚は変えない. δ = 0.50."""
import sys; from pathlib import Path; import numpy as np, pandas as pd
X, R, O = map(Path, sys.argv[1:4]); X = X / "ea" if (X / "ea").is_dir() else X; TOP = 255 / 256; D = .5; rows = []
def models():
    c = pd.read_csv(Path(__file__).resolve().parents[3] / "hardware/results/int8_target_inference.csv"); c = c[c.condition == "clean"].sort_values("uid"); yield "DEV_MobileNetV2_s0_f", c.label.to_numpy(bool), c.score_keras.to_numpy(float), c.score_int8.to_numpy(float)
    for p in sorted(R.glob("A1*_f.npz")): e, r = np.load(X / p.name), np.load(p); yield p.stem, e["yt"].astype(bool), e["F"].astype(float), (r["q"] - r["out"][1]) * r["out"][0]
for tag, y, F, Q in models():
    rng = np.random.default_rng(20261223); mF, mQ = np.abs(F - D), np.abs(Q - D)
    for i in range(200):
        s = {}
        for c in (True, False): ix = rng.permutation(np.flatnonzero(y == c)); s[c] = (ix[:len(ix) // 2], ix[len(ix) // 2:])
        for k in (13, 28, 62, 250):               # 損傷の割合 4.9, 10.1, 19.9, 50%
            cal = np.r_[s[True][0][:k], s[False][0]]
            for al in (.062, .10):
                b = int(np.floor(al * len(cal))); f, q = np.sort(mF[cal])[b], np.sort(mQ[cal])[b]
                for arm, m in (("carry", f), ("clip", min(f, TOP - D)), ("resel", q), ("resel_clip", min(q, TOP - D))):
                    rows.append((tag, i, k, len(cal), al, arm, m, TOP - D >= m, int((Q[s[True][1]] - D >= m).sum()), int((D - Q[s[False][1]] >= m).sum()), 100 * (mQ[np.r_[s[True][1], s[False][1]]] < m).mean()))
d = pd.DataFrame(rows, columns="model rep n_dmg_cal n_cal alpha arm m reach tp tn abstain".split()); g = d.groupby(["model", "n_dmg_cal", "alpha", "arm"]).agg(m=("m", "median"), reach=("reach", "mean"), tp=("tp", "median"), tn=("tn", "median"), abstain=("abstain", "median")).reset_index(); g.to_csv(O, index=False)
nine = g.model.str.startswith("A1_") & ~g.model.str.contains("V3Small")
for nm, h in (("近接3,000枚・後段も, V3Small を除く9モデル", g[nine]), ("実機と14,000枚・後段も の4モデル", g[g.model.str.startswith(("DEV", "A1L"))])): print(nm); print(h.assign(zero=h.tp == 0).pivot_table(index=["alpha", "arm"], columns="n_dmg_cal", values="zero", aggfunc="sum").to_string())
