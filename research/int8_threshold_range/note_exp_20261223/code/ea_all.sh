#!/bin/bash
# 実験Aのジョブを流す. 使い方: ea_all.sh <作業フォルダ> <並列数> <データ (A1 A2 A1L を空白区切り)>. 済んだジョブ (json がある) は飛ばす.
SD="$1"; N="$2"; DS="$3"; cd "$(dirname "$0")/.."
export KERAS_HOME="$SD/keras_home" TF_CPP_MIN_LOG_LEVEL=3 PYTHONWARNINGS=ignore PYTHONIOENCODING=utf-8 SD
export PY="${PY:-python}"; mkdir -p "$SD/exp/log"      # PY は TensorFlow の入った Python
one() { IFS=_ read d a s <<< "$1"; [ -f "$SD/exp/ea/$1.json" ] && return; i=0; [ "$1" = A1_MobileNetV2_s0 ] && i=1; [ "$1" = A2_MobileNetV2_s0 ] && i=1; n=1500; [ $d = A1L ] && n=7000
  "$PY" -X utf8 -I code/ea_run.py --data $d --arch $a --seed ${s#s} --npz "$SD/exp/$d" --out "$SD/exp/ea" --threads 2 --i16 $i --per_class $n > "$SD/exp/log/$1.txt" 2>&1 || echo "FAILED $1"; grep -a "^$1 " "$SD/exp/log/$1.txt" | cut -c1-420; }
export -f one
{ for s in 0 1 2; do for a in MobileNetV2 MobileNet MobileNetV3Small EfficientNetB0; do for d in $DS; do [ $d != A1L ] && echo ${d}_${a}_s$s; done; done; done; case " $DS " in *" A1L "*) for s in 0 1 2; do echo A1L_MobileNetV2_s$s; done;; esac; } | xargs -P "$N" -I{} bash -c 'one {}'
