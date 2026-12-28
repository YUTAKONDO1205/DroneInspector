"""R1-R3 の集計. 閾値の選び方 pick(), 分け方, 乱数は note_exp_20261223/code/ea_analyze.py と同じ.
使い方: python ref_analyze.py <results/float_scores> <results/scores または "xnn"> <出力フォルダ> [A1_ | A1L_ | A2_ | DEV]"""
import sys, json, glob; from pathlib import Path; import numpy as np, pandas as pd
EXP, REF, OUT = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]); EA = EXP / "ea" if (EXP / "ea").is_dir() else EXP; R0 = Path(__file__).resolve().parents[2] / "note_exp_20261223/results"; OUT.mkdir(parents=True, exist_ok=True)
NREP = 200; TOP = 255 / 256; ALPHAS = (.01, .02, .03, .04, .05, .062, .08, .10, .15, .20); DELTAS = (.30, .40, .45, .49, .50, .55, .60, .70); RHOS = (.01, .02, .05)
cl = pd.read_csv(R0 / "photo_clusters.csv"); photos = list(cl.photo); comp = cl.set_index("photo").cluster.to_dict()
sig = lambda x: 1 / (1 + np.exp(-x)); rows, acc = [], []
# pick: 「m 未満の枚数 <= b」を満たす最大の値 = 昇順で b 番目 (0始まり). 同じ値が並んでも元の pick() と同じ
PART = sys.argv[4] if len(sys.argv) > 4 else ""
def device():                                  # R8: 機上で動かしたモデル
    c = pd.read_csv(Path(__file__).resolve().parents[3] / "hardware/results/int8_target_inference.csv"); c = c[c.condition == "clean"].sort_values("uid")
    return dict(yt=c.label.to_numpy(), gt=np.arange(len(c)), F=c.score_keras.to_numpy(float), I8=c.score_int8.to_numpy(float))
FS = ["DEV_MobileNetV2_s0_f"] if PART == "DEV" else sorted(glob.glob(str(EA / f"{PART}*_[hf].npz"))); risk = []
for f in FS:
    tag = Path(f).stem; data, arch, seed, mode = tag.split("_"); d = device() if data == "DEV" else np.load(f); y = d["yt"].astype(bool); s8x = d["I8"].astype(float)
    if REF == "xnn" or data == "DEV": s8 = d["I8"].astype(float); sl = sig(d["I8L"].astype(float)) if "I8L" in d else None; top = TOP
    else:
        p = Path(REF) / f"{tag}.npz"
        if not p.exists(): continue
        r = np.load(p); s8 = (r["q"] - r["out"][1]) * r["out"][0]; sl = sig((r["lq"] - r["logit"][1]) * r["logit"][0]); top = float((127 - r["out"][1]) * r["out"][0])
    assert abs(top - TOP) < 1e-9; sF = d["F"].astype(float)
    acc.append(dict(data=data, arch=arch, seed=seed, mode=mode, acc_F=((sF >= .5) == y).mean(), acc_I8=((s8 >= .5) == y).mean(), sat_F=(sF > TOP).mean(), sat_lo_F=(sF < 1 / 256).mean(), n_top=int((s8 >= TOP).sum()), n_zero=int((s8 == 0).sum())))
    g = np.array([comp[photos[i]] for i in d["gt"]]) if data == "A2" else d["gt"]; ug = np.unique(g); rng = np.random.default_rng(20261223)
    C = np.zeros((NREP, len(y)), bool)
    for i in range(NREP):
        if data != "A2":
            for c in (True, False): ix = rng.permutation(np.flatnonzero(y == c)); C[i, ix[:len(ix) // 2]] = True
        else: C[i] = np.isin(g, rng.permutation(ug)[:len(ug) // 2])
    nc = C.sum(1); nd, no = (~C & y).sum(1), (~C & ~y).sum(1); ES = dict(F=sF, I8=s8, **({"I8L": sl} if sl is not None else {}));
    for dl in DELTAS:
        srt = {k: np.sort(np.where(C, np.abs(s - dl), np.inf), axis=1) for k, s in dict(ES, X=s8x).items()}; lo = 2 * dl - top; nu = (C & (np.abs(sF - dl) <= top - dl)).sum(1)
        for rho in RHOS if dl in (.30, .50, .70) else ():      # R7: 誤り率の上限から選ぶ
            def pick_risk(s):                      # 受理した画像の誤り率が rho 以下になる最小の m. 無ければ feasible = False
                ds = np.abs(s - dl); od = np.argsort(-ds, kind="stable"); wr = ((s >= dl) != y)[od]; last = np.r_[ds[od][1:] != ds[od][:-1], True]; cc, ce = np.cumsum(C[:, od], 1), np.cumsum(C[:, od] & wr, 1)
                good = last & (cc > 0) & (ce <= rho * cc); k = good.shape[1] - 1 - np.argmax(good[:, ::-1], 1)
                lc = np.maximum.accumulate(np.where(C[:, od], np.arange(len(s)), 0), 1)[np.arange(NREP), k]; return ds[od][lc], good.any(1)      # 候補の m は選定用の画像の余裕に限る (評価用の余裕を使わない)
            (mF, fF), (mI, fI) = pick_risk(sF), pick_risk(s8)
            for fm, arm, s, m, fe in (("F", "own", sF, mF, fF), ("I8", "carry", s8, mF, fF), ("I8", "clip", s8, np.minimum(mF, top - dl), fF), ("I8", "resel", s8, mI, fI), ("I8", "resel_clip", s8, np.minimum(mI, top - dl), fI)):
                ok = ~C & (np.abs(s - dl)[None] >= m[:, None]) & fe[:, None]; up = s >= dl
                risk.append(pd.DataFrame(dict(data=data, arch=arch, seed=seed, mode=mode, delta=dl, rho=rho, fmt=fm, arm=arm, rep=range(NREP), feasible=fe, m=m, reach=top - dl >= m, tp=(ok & y & up).sum(1), tn=(ok & ~y & ~up).sum(1), err=(ok & (up != y)).sum(1), n_acc=ok.sum(1), n_dmg=nd, abstain=100 * (~C & ~ok).sum(1) / (nd + no))))
        for al in ALPHAS:
            bb = np.floor(al * nc).astype(int); M = {k: v[np.arange(NREP), bb] for k, v in srt.items()}
            arms = [("F", "own", M["F"]), ("I8", "carry", M["F"]), ("I8", "clip", np.minimum(M["F"], top - dl)), ("I8", "resel", M["I8"]), ("I8", "reselx", M["X"])] + ([("I8L", "carry", M["F"]), ("I8L", "resel", M["I8L"])] if sl is not None else [])
            for fm, arm, m in arms:
                s = ES[fm]; ok = ~C & (np.abs(s - dl)[None] >= m[:, None]); up = s >= dl
                rows.append(pd.DataFrame(dict(data=data, arch=arch, seed=seed, mode=mode, fmt=fm, arm=arm, alpha=al, delta=dl, rep=range(NREP), m=m, reach=top - dl >= m, tp=(ok & y & up).sum(1), tn=(ok & ~y & ~up).sum(1), miss=(ok & y & ~up).sum(1), fa=(ok & ~y & up).sum(1), n_dmg=nd, n_ok=no, abstain=100 * (~C & ~ok).sum(1) / (nd + no), acc_d=(ok & y).sum(1) / nd, acc_o=(ok & ~y).sum(1) / no, u=nu / nc, pred=nu <= bb)))
r = pd.concat(rows, ignore_index=True)
key = "data arch seed mode fmt arm alpha delta".split(); G = r.groupby(key)
s = G[["m", "tp", "tn", "miss", "fa", "n_dmg", "n_ok", "abstain", "u"]].median().join(G.agg(m_min=("m", "min"), m_max=("m", "max"), reach=("reach", "mean"), zero=("tp", lambda v: (v == 0).mean()), dmg_acc_zero=("tp", "max"))).reset_index()
r['ab05'] = 100 * (1 - .05 * r.acc_d - .95 * r.acc_o); r['ab10'] = 100 * (1 - .10 * r.acc_d - .90 * r.acc_o); s = s.merge(r.groupby(key)[['ab05', 'ab10']].median().reset_index(), on=key)
r["dmg_any"] = r.tp + r.fa; i8 = r[(r.fmt == "I8")]; rep = dict(分割数=int(len(i8)), 式2不成立で受理あり=int(((~i8.reach) & (i8.dmg_any > 0)).sum()), 式2成立で正しい受理0件=int((i8.reach & (i8.tp == 0)).sum()), 式2不成立の数=int((~i8.reach).sum()), モデル数=int(len(acc)), 条件uと結果の不一致=int((r[(r.fmt == "I8") & (r.arm == "carry")].pred != ~r[(r.fmt == "I8") & (r.arm == "carry")].reach).sum()), uを調べた分割=int(((r.fmt == "I8") & (r.arm == "carry")).sum()))
q = pd.concat(risk, ignore_index=True); q["err_pct"] = np.where(q.n_acc > 0, 100 * q.err / q.n_acc.clip(lower=1), np.nan); fq = q[q.feasible]; kq = "data arch seed mode delta rho fmt arm".split()
q.groupby(kq).feasible.sum().rename("feasible").to_frame().join(fq.groupby(kq)[["m", "tp", "tn", "n_acc", "n_dmg", "abstain", "err_pct"]].median()).join(fq.groupby(kq)[["err", "n_acc"]].sum().rename(columns=dict(err="err_sum", n_acc="acc_sum"))).join(fq.groupby(kq).reach.mean()).join(q.groupby(kq).tp.median().rename("tp_all")).reset_index().to_csv(OUT / "ref_risk.csv", index=False)
s.to_csv(OUT / "ref_summary.csv", index=False); pd.DataFrame(acc).to_csv(OUT / "ref_accuracy.csv", index=False); json.dump(rep, open(OUT / "ref_check.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1); print(rep)
if REF == "xnn" and PART != "DEV":            # 12/23 の集計と同じ値になることの確認
    o = pd.read_csv(R0 / "ea_summary.csv"); o = o[o.fmt.isin(["I8", "I8L"])]; j = o.merge(s, on=key, suffixes=("_o", "")); print("12/23 と比べた行", len(j), "tp の差", float((j.tp_o - j.tp).abs().max()), "m の差", float((j.m_o - j.m).abs().max()), "棄権率の差", float((j.abstain_o - j.abstain).abs().max()))
