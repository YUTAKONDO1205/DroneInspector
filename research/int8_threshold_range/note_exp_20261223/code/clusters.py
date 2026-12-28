"""同じ壁でつながる写真のまとまりを作る (変更の記録 17). 引数: 対応づけの csv (find_far_pairs.py が far_*.csv, find_rest_pairs.py が rest_*.csv の名前で書いたもの) のフォルダ, SegCODEBRIM の images フォルダ. 出力: results/wall_pairs_all.csv (本物と見なした対), results/photo_clusters.csv."""
import sys, re, glob; from pathlib import Path; import numpy as np, pandas as pd
F = Path(sys.argv[1]); RES = Path(__file__).parent.parent / "results"; ph = lambda n: re.sub(r"_\d+_\d+$", "", n)
d = pd.concat([pd.read_csv(f) for f in sorted(glob.glob(str(F / "far_*.csv")) + glob.glob(str(F / "rest_*.csv")))]); d["near"] = False
o = pd.read_csv(RES / "superseded_split" / "shared_wall_pairs.csv"); o["near"] = True; d = pd.concat([o, d], ignore_index=True); H = d[[f"h{i}" for i in range(9)]].to_numpy(float).reshape(-1, 3, 3)
c = np.array([[0, 0], [1498, 0], [1498, 842], [0, 842.]])
def sane(h):
    q = np.c_[c, np.ones(4)] @ h.T
    if (q[:, 2] <= .2).any(): return 0.0, False
    q = q[:, :2] / q[:, 2:]; a = .5 * (np.dot(q[:, 0], np.roll(q[:, 1], -1)) - np.dot(q[:, 1], np.roll(q[:, 0], -1))); s = np.sqrt(max(a, 0) / (1498 * 842)); return s, .4 <= s <= 2.5 and np.abs(h[2, :2]).max() < 5e-4
r = [sane(h) for h in H]; d["scale"] = [x[0] for x in r]; d["ok"] = [x[1] for x in r]; k = d[(d.ok & (d.inliers >= 12)) | d.near]
names = sorted({ph(p.stem) for p in Path(sys.argv[2]).glob("*.png")}); comp = {p: p for p in names}
def root(p):
    while comp[p] != p: p = comp[p]
    return p
for a, b in zip(k.a, k.b): x, y = sorted((root(ph(a)), root(ph(b)))); comp[y] = x
C = pd.DataFrame(dict(photo=names, cluster=[root(p) for p in names])); C.to_csv(RES / "photo_clusters.csv", index=False); k.assign(phpair=[">".join(sorted((ph(a), ph(b)))) for a, b in zip(k.a, k.b)]).to_csv(RES / "wall_pairs_all.csv", index=False)
print("切り出しの対", len(k), "写真の対", k.assign(p=[tuple(sorted((ph(a), ph(b)))) for a, b in zip(k.a, k.b)]).p.nunique(), "まとまりの数", C.cluster.nunique(), "大きさ", sorted(C.groupby("cluster").size(), reverse=True)[:30])
