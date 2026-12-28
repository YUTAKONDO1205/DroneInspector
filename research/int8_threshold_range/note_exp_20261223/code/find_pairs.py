"""別々に撮られた2枚の写真に同じ壁面が写っている対を, SIFT と射影変換で探す (画像の対応づけだけ. 分類器も検査も使わない).
使い方: python find_pairs.py <SegCODEBRIM> <出力 csv> <何番目> <いくつに分けるか>"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).parent))
import numpy as np, pandas as pd; from reg import *; from concurrent.futures import ThreadPoolExecutor; cv2.setNumThreads(1)
R, out, part, parts = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), int(sys.argv[4]); names = sorted(p.stem for p in (R / "images").glob("*.png")); num = {n: int(photo(n).split("_")[1]) for n in names}
def feat(n):
    g = cv2.cvtColor(rd(R / "images" / f"{n}.png", 1)[2:, 2:], cv2.COLOR_BGR2GRAY); g = cv2.resize(g, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA); k, d = cv2.SIFT_create(1200).detectAndCompute(g, None); return np.float32([p.pt for p in k]) * 2, d
with ThreadPoolExecutor(4) as ex: F = dict(zip(names, ex.map(feat, names)))
P = [(a, b) for i, a in enumerate(names) for b in names[i + 1:] if 0 < num[b] - num[a] <= 3][part::parts]
def match(ab):
    (ka, da), (kb, db) = F[ab[0]], F[ab[1]]
    if da is None or db is None or min(len(ka), len(kb)) < 20: return None
    m = [p for p, q in cv2.BFMatcher().knnMatch(da, db, k=2) if p.distance < .75 * q.distance]
    if len(m) < 15: return None
    H, s = cv2.findHomography(ka[[p.queryIdx for p in m]], kb[[p.trainIdx for p in m]], cv2.RANSAC, 4.0)
    return None if H is None or s.sum() < 15 else (ab[0], ab[1], int(s.sum()), len(m), *(H / H[2, 2]).ravel().round(8))
with ThreadPoolExecutor(4) as ex: rows = [r for r in ex.map(match, P) if r]
pd.DataFrame(rows, columns=["a", "b", "inliers", "matches"] + [f"h{i}" for i in range(9)]).to_csv(out, index=False); print("調べた対", len(P), "対応あり", len(rows))
