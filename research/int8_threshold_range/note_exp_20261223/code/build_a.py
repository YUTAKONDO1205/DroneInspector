"""実験A・データA1: コンクリートひび割れ40kから学習候補と試験用1,000枚を取り出す.
分割は原稿と同じ generate_scores.build_split (列挙順・seed 42). 試験用1,000枚も同じ (seed 0, 各500).
学習候補は train 側から各クラス 3,000 枚を固定 (seed 1) で取り, 乱数ごとの 3,000 枚はここから選ぶ.
使い方: python build_a.py <Concrete Crack Images for Classification のフォルダ> <作業フォルダ>/exp/A1
        python build_a.py <同上> <作業フォルダ>/exp/A1L all"""
import sys
from pathlib import Path
import numpy as np, pandas as pd, cv2
from concurrent.futures import ThreadPoolExecutor
SRC, OUT = Path(sys.argv[1]), Path(sys.argv[2]); RESEARCH = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RESEARCH / "model_analysis" / "tools"))
import generate_scores as g
assert (SRC / "Positive").is_dir() and (SRC / "Negative").is_dir(), SRC
g.DATASET = SRC
tr, va, te = g.build_split()
sub = pd.concat([te[te.label == c].sample(500, random_state=0) for c in (1, 0)]).reset_index(drop=True)
# 記録済みの表と同じ1,000枚かを確かめる
ref = pd.read_csv(RESEARCH / "hardware/results/int8_target_inference.csv"); ref = ref[ref.condition == "clean"]
uid = [("P_" if l else "N_") + Path(f).name for f, l in zip(sub.filepath, sub.label)]
assert set(uid) == set(ref.uid), "試験用の1,000枚が一致しない"
pool = pd.concat([tr[tr.label == c].sample(3000, random_state=1) for c in (1, 0)]).reset_index(drop=True)
assert not set(pool.filepath) & set(sub.filepath)
if len(sys.argv) > 3: pool = tr.reset_index(drop=True)       # A1L: 原稿の学習と同じ14,000枚
def rd(p):
    b = cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR)
    if b.shape[:2] != (227, 227): b = cv2.resize(b, (227, 227), interpolation=cv2.INTER_LINEAR)
    return cv2.resize(cv2.cvtColor(b, cv2.COLOR_BGR2RGB), (160, 160), interpolation=cv2.INTER_LINEAR)
with ThreadPoolExecutor(8) as ex:
    Xp = np.stack(list(ex.map(rd, pool.filepath))); Xt = np.stack(list(ex.map(rd, sub.filepath)))
OUT.mkdir(parents=True, exist_ok=True)
for k, v in dict(Xp=Xp, yp=pool.label.to_numpy(np.int8), Xt=Xt, yt=sub.label.to_numpy(np.int8), gt=np.arange(len(sub))).items(): np.save(OUT / f"{k}.npy", v)
pd.DataFrame({"role": ["pool"] * len(pool) + ["test"] * len(sub), "class": np.r_[pool.label, sub.label], "file": [Path(f).name for f in list(pool.filepath) + list(sub.filepath)]}).to_csv(Path(__file__).parent.parent / "results" / ("manifest_A1L.csv" if len(sys.argv) > 3 else "manifest_A1.csv"), index=False)
print(Xp.shape, Xt.shape, Xt.mean())
