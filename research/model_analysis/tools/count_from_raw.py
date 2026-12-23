"""既存の JSON に直接書かれていない件数を数え直す.

1. 監視系の再生 (66,222 件) で「損傷あり」と受理された件数の, δ 別の内訳
   (基準モデルは記録から数える. 完全整数版は, その件数に集計済み CSV の差分を足す)
2. 計算モデルで, 隣の区画の画像が両検査に合格して受理された件数
入力: research/matlab/results/mil_yout_trace.csv, deployment_replay_by_configuration_int8.csv,
      research/flight_sil/results/flight_loop_stations.csv
出力: ../results/count_from_raw.json

使い方: python count_from_raw.py
"""
import json
from pathlib import Path
import pandas as pd

RESULTS = Path(__file__).resolve().parent.parent / "results"
RESEARCH = RESULTS.parent.parent
out = {}

t = pd.read_csv(RESEARCH / "matlab/results/mil_yout_trace.csv", usecols=["configuration", "is_reset", "damage_event"])
t = t[t.is_reset == 0]
r = pd.read_csv(RESEARCH / "matlab/results/deployment_replay_by_configuration_int8.csv").set_index("configuration")
out["replay"] = {}
for c, g in t.groupby("configuration"):
    base = int(g.damage_event.sum())
    out["replay"][c] = dict(decisions=len(g), changed=int(r.loc[c, "rows_with_difference"]), accepted_damage_base=base,
                            accepted_damage_int8=base + int(r.loc[c, "damage_event_difference"]))

s = pd.read_csv(RESEARCH / "flight_sil/results/flight_loop_stations.csv")
out["reobservation"] = {}
for arm in ("FIXED_0.60", "FIXED_0.30"):
    g = s[s.arm == arm].reset_index(drop=True)
    b = g[g.identity_broken == 1]
    nb = b[b.station < len(g) - 1]          # 最後の区画には「次の区画」が無い
    acc = g[g.escalated == 0]
    fp = (acc.s >= 0.30) & (acc.label == 0)
    out["reobservation"][arm] = dict(
        sections=len(g), damaged=int((g.label == 1).sum()), escalated=int(g.escalated.sum()), elapsed_s=round(float(g.elapsed_s.iloc[-1]), 1), reobserved_sections=int((g.reobs > 0).sum()),
        reobserved_with_zero_overlap=int((b.overlap == 0).sum()), judged_on_neighbour=len(nb),
        accepted_on_neighbour=int((nb.escalated == 0).sum()), accepted_as_damaged=int((acc.s >= 0.30).sum()),
        accepted_as_damaged_but_undamaged=int(fp.sum()), accepted_as_undamaged_but_damaged=int(((acc.s < 0.30) & (acc.label == 1)).sum()),
        overlap=float(g.overlap.dropna().iloc[0]) if g.overlap.notna().any() else None)
(RESULTS / "count_from_raw.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False, indent=1))
