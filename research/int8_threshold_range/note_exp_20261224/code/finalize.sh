#!/bin/bash
# 公開したスコアだけから集計を作り直す (画像も重みも要らない). 使い方: bash finalize.sh <出力フォルダ> [Python]
set -e; cd "$(dirname "$0")"; O=$1; PY=${2:-python}; X=../results/float_scores; R=../results/scores; T="$O/parts"; export PYTHONUTF8=1; mkdir -p "$T"
for p in A1_ A1L_ A2_ DEV; do "$PY" ref_analyze.py $X $R "$T/$p" $p > "$T/$p.log" & j="$j $!"; done
for p in A1_ A1L_ A2_; do "$PY" ref_analyze.py $X xnn "$T/xnn_$p" $p > "$T/xnn_$p.log" & j="$j $!"; done
"$PY" ref_prevalence.py $X $R "$O/ref_prevalence.csv" > "$T/prevalence.log" & j="$j $!"
for i in $j; do wait $i; done
"$PY" ref_merge.py "$T" "$O"
for p in A1_ A1L_ A2_; do mkdir -p "$T/x/$p"; cp "$T/xnn_$p"/* "$T/x/$p/"; done; "$PY" ref_merge.py "$T/x" "$T/xnn"
"$PY" ref_vs_xnn.py $X $R "$O" "$T/xnn" > "$O/ref_vs_xnn.txt"
