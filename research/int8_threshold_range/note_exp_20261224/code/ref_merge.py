"""ref_analyze.py を PART ごとに流した結果を1つにまとめる. 使い方: python ref_merge.py <PART のフォルダが並ぶ所> <出力フォルダ>"""
import sys, json; from pathlib import Path; import pandas as pd
S, O = Path(sys.argv[1]), Path(sys.argv[2]); O.mkdir(parents=True, exist_ok=True); P = [p for p in ("DEV", "A1L_", "A1_", "A2_") if (S / p / "ref_summary.csv").exists()]
for n in ("ref_summary", "ref_risk", "ref_accuracy"): pd.concat([pd.read_csv(S / p / f"{n}.csv") for p in P], ignore_index=True).to_csv(O / f"{n}.csv", index=False)
c = [json.load(open(S / p / "ref_check.json", encoding="utf-8")) for p in P]; t = {k: sum(x[k] for x in c) for k in c[0]}; json.dump(dict(合計=t, 部分=dict(zip(P, c))), open(O / "ref_check.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1); print(P, t)
