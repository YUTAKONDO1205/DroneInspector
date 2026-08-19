#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""HW-2 の被写体を画面に出す.

任意の画像ではなく, **HW-1 のパリティ固定入力と同じデータセット画像**を出す.
そうすると被写体の素性 (uid / SHA-256 / ホスト側 q) が完全に確定するので,
「実機が撮ったのは何だったのか」を後から言い訳なしに書ける.

画面再撮像なので, 画面のガンマ・バックライト・モアレが乗る.
ホスト側 q と一致することは期待しないし, 主張もしない.
ここで欲しいのは「テクスチャのある実在の被写体」であって, 数値の一致ではない.
"""
from __future__ import annotations

import hashlib
import io
import json
import pathlib
import sys
import webbrowser

import cv2
import numpy as np

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

HW = pathlib.Path(__file__).resolve().parent.parent
ROOT = HW.parent
DATASET = pathlib.Path(
    r"C:\Users\PC_User\OneDrive - 近畿大学\ドキュメント\Concrete Crack Images for Classification"
)

# HW-1 の fx_p_00006_clean と同一の原画像 (Positive = ひび割れあり)
REL = "Positive/00006.jpg"


def main() -> int:
    src = DATASET / REL
    raw = src.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()

    gray = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
    h, w = gray.shape

    out = HW / "results" / "target_displayed.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    # 227x227 のまま出すと画面上で小さすぎる. 整数倍の最近傍拡大にして
    # 補間で新しいテクスチャを作らないようにする.
    scale = 4
    big = cv2.resize(gray, (w * scale, h * scale), interpolation=cv2.INTER_NEAREST)
    cv2.imwrite(str(out), big)

    html = HW / "results" / "target_displayed.html"
    html.write_text(
        "<style>html,body{margin:0;height:100%;background:#000;"
        "display:flex;align-items:center;justify-content:center}"
        "img{image-rendering:pixelated;height:96vh}</style>"
        f'<img src="{out.name}">',
        encoding="utf-8")

    meta = {
        "source_relpath": REL,
        "sha256": digest,
        "native_shape": [int(h), int(w)],
        "displayed_png": str(out),
        "upscale": scale,
        "interpolation": "INTER_NEAREST",
        "note": "screen re-photography: display gamma, backlight and moire are in the "
                "capture path; host-side q of this file is NOT expected to match the "
                "camera-side q and no such match is claimed",
    }
    (HW / "results" / "target_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"source   : {src}")
    print(f"sha256   : {digest}")
    print(f"native   : {w}x{h}  -> displayed {w*scale}x{h*scale}")
    print(f"opening  : {html}")
    webbrowser.open(html.as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
