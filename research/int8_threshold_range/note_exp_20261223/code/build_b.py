"""実験A・データA2: SegCODEBRIM から 227x227 の区画を切り出す. 同じ壁でつながる写真のまとまり (photo_clusters.csv) を丸ごと学習用か試験用に入れる. 規則は PROTOCOL.md の変更の記録 1, 3, 17 (上端と左端に1画素の緑枠があるので2画素を捨てる. x, y は捨てた後の座標).
使い方: python build_b.py <SegCODEBRIM のフォルダ (images/ と gts/ がある)> <作業フォルダ>/exp/A2.npz"""
import sys, os, re, zlib
from pathlib import Path
import numpy as np, cv2, pandas as pd
from concurrent.futures import ThreadPoolExecutor
R, OUT = Path(sys.argv[1]), Path(sys.argv[2]); W, T_POS = 227, 150
rd = lambda p, f: cv2.imdecode(np.fromfile(str(p), np.uint8), f)
names = sorted(p.stem for p in (R / "images").glob("*.png")); photo = lambda n: re.sub(r"_\d+_\d+$", "", n)
photos = np.array(sorted({photo(n) for n in names})); cl = pd.read_csv(Path(__file__).parent.parent / "results" / "photo_clusters.csv")
te = set()
big = cl.cluster.value_counts().idxmax()              # 最大のまとまり (37枚) は学習用に固定 (変更の記録 18)
for k in np.random.default_rng(20261223).permutation(np.array(sorted(set(cl.cluster) - {big}))):   # 残りのまとまりを無作為に並べ, 試験用が56枚以上になるまで入れる (変更の記録 17)
    if len(te) < 56: te |= set(cl[cl.cluster == k].photo)
tr = set(photos) - te; print("学習用", len(tr), "試験用", len(te), "試験用のまとまり", cl[cl.photo.isin(te)].cluster.nunique())
def windows(n):
    im = rd(R / "images" / f"{n}.png", 1)[2:, 2:]; g = rd(R / "gts" / f"{n}.png", 0)[2:, 2:] > 200; H, B = g.shape; rows, crops = [], []
    st = W if photo(n) in te else W // 2 + 1       # 試験用は重ならない格子, 学習用は半分ずらし
    I = cv2.integral(g.astype(np.uint8))
    for y in range(0, H - W + 1, st):
        for x in range(0, B - W + 1, st):
            c = int(I[y + W, x + W] - I[y, x + W] - I[y + W, x] + I[y, x]); p = im[y:y + W, x:x + W]
            if 0 < c < T_POS: continue
            if (p[..., 0].astype(int) > p[..., 2].astype(int) + 25).mean() > .2: continue   # 空が2割を超える窓は除く
            rows.append((n, photo(n), y, x, c)); crops.append(cv2.resize(cv2.cvtColor(p, cv2.COLOR_BGR2RGB), (160, 160), interpolation=cv2.INTER_LINEAR))
    return rows, crops
with ThreadPoolExecutor(6) as ex: res = list(ex.map(windows, names))
t = pd.DataFrame([r for a, _ in res for r in a], columns="tile photo y x crack_px".split()); X = np.stack([c for _, b in res for c in b]); t["label"] = (t.crack_px >= T_POS).astype(int); t["role"] = np.where(t.photo.isin(te), "test", "pool")
print(t.groupby(["role", "label"]).agg(n=("x", "size"), photos=("photo", "nunique")))
def take(role, n, seed):
    r = np.random.default_rng(seed); out = []
    for c in (1, 0):                                 # 写真ごとの枚数が偏らないように, 写真を巡回しながら1枚ずつ取る
        q = {p: list(r.permutation(g.index.to_numpy())) for p, g in t[(t.role == role) & (t.label == c)].groupby("photo")}; got = []
        while len(got) < n and any(q.values()):
            for p in r.permutation(sorted(q)):
                if q[p] and len(got) < n: got.append(q[p].pop())
        out += got
    return np.array(out)
ip, it = take("pool", 3000, 1), take("test", 500, 0); ph = {p: i for i, p in enumerate(photos)}
np.savez(OUT, Xp=X[ip], yp=t.label.to_numpy(np.int8)[ip], gp=t.photo.map(ph).to_numpy()[ip], Xt=X[it], yt=t.label.to_numpy(np.int8)[it], gt=t.photo.map(ph).to_numpy()[it], photos=photos, test_photos=np.array(sorted(te)))
OUT.with_suffix("").mkdir(exist_ok=True); z = np.load(OUT)                            # ea_run.py と ref_score.py は A2/ の下の npy を読む
for k in ("Xp", "yp", "Xt", "yt", "gt"): np.save(OUT.with_suffix("") / f"{k}.npy", z[k])
pd.concat([t.loc[ip].assign(use="pool"), t.loc[it].assign(use="test")]).to_csv(Path(__file__).parent.parent / "results" / "manifest_A2.csv", index=False)
print("pool", np.bincount(t.label.to_numpy()[ip]), "test", np.bincount(t.label.to_numpy()[it]), "試験用の写真", t.loc[it].photo.nunique(), "1写真あたり最大", t.loc[it].groupby("photo").size().max())
v = np.vstack([np.hstack([X[i] for i in it[k:k + 12]]) for k in (0, 12, 500, 512)]); cv2.imencode(".jpg", cv2.cvtColor(v, cv2.COLOR_RGB2BGR))[1].tofile(str(OUT.with_suffix(".jpg")))
