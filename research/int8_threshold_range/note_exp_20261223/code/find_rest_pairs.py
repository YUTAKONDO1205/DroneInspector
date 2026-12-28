"""find_far_pairs.py で調べていない残りの対 (学習用どうし, 試験用どうしで, 番号が4以上離れたもの) を同じ規則で調べる. 分割を「同じ壁のまとまり」単位で作り直すため.
使い方: python find_rest_pairs.py <SegCODEBRIM> <results/superseded_split/manifest_A2.csv> <出力 csv> <何番目> <いくつに分けるか>"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).parent))
import numpy as np, pandas as pd; from reg import *; cv2.setNumThreads(1)
R, A2, out = Path(sys.argv[1]), sys.argv[2], sys.argv[3]; part, parts = int(sys.argv[4]), int(sys.argv[5])
old = pd.read_csv(A2); test = set(old[old.role == "test"].photo)      # 直す前の分け方 (results/superseded_split/manifest_A2.csv)
names = sorted(p.stem for p in (R / "images").glob("*.png")); num = {n: int(photo(n).split("_")[1]) for n in names}
def feat(n):
    g = cv2.cvtColor(rd(R / "images" / f"{n}.png", 1)[2:, 2:], cv2.COLOR_BGR2GRAY); g = cv2.resize(g, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    k, d = cv2.SIFT_create(800).detectAndCompute(g, None); return np.float32([p.pt for p in k]) * 2, d
F = {n: feat(n) for n in names}; rows = []
P = [(a, b) for i, a in enumerate(names) for b in names[i + 1:] if (photo(a) in test) == (photo(b) in test) and abs(num[a] - num[b]) > 3][part::parts]
for a, b in P:
    (ka, da), (kb, db) = F[a], F[b]
    if da is None or db is None or min(len(ka), len(kb)) < 20: continue
    m = [p for p, q in cv2.BFMatcher().knnMatch(da, db, k=2) if p.distance < .75 * q.distance]
    if len(m) < 12: continue
    H, s = cv2.findHomography(ka[[p.queryIdx for p in m]], kb[[p.trainIdx for p in m]], cv2.RANSAC, 4.0)
    if H is not None and s.sum() >= 10: rows.append((a, b, int(s.sum()), len(m), *(H / H[2, 2]).ravel().round(6)))
pd.DataFrame(rows, columns=["a", "b", "inliers", "matches"] + [f"h{i}" for i in range(9)]).to_csv(out, index=False); print("調べた対", len(P), "対応あり", len(rows), flush=True)
