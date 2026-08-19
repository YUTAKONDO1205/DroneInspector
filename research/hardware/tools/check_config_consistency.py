#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
条件宣言 (config.json) と成果物の整合を確認する.

なぜ要るか
----------
条件の記述を1か所 (config.json / LINK_AND_FLIGHT_CONFIG.md) に集約したので,
最終実験のあとはそこを書き換えるだけで全文書の条件記述が更新される. 便利な反面,
**条件だけ先に書き換えて results/ を古いまま残せてしまう**という失敗が新しく
可能になった. その状態は「無線で測った」と書いてあるのに中身は前のリンクの数値,
という一番事故になる形なので, ここで機械的に落とす.

チェック
  C1  status は MEASURED / PENDING_FINAL のいずれか
  C2  MEASURED と宣言したブロックは, 挙げた成果物がすべて実在すること
  C3  PENDING_FINAL と宣言したブロックは, 成果物を挙げていないこと
      (未実施なのに成果物があるのは, どちらかの記述が古い)
  C4  条件文と成果物の**対**が, 前回 --bless したときから変わっていないこと.
      条件だけ書き換えて results/ を流し直していない場合に落ちる. 逆に
      流し直しただけで条件を直し忘れた場合も落ちる. どちらも
      「文章と数値がずれている」状態なので, 同じ扱いにしてある.

      mtime は使わない. config.json を触っただけで落ちるのは誤検出だし,
      触らずに中身を書き換える経路もあるため.

使い方
    .venv-tf\Scripts\python.exe _hardware\tools\check_config_consistency.py
    .venv-tf\Scripts\python.exe _hardware\tools\check_config_consistency.py --bless

  最終実験後の手順:
    1. config.json の条件を書き換える
    2. その条件で実験を流し直し, results/ を差し替える
    3. --bless で対を封印する
  2 を飛ばして 3 をやると, 封印される数値が古いままになる. それは検出できない
  ので, --bless は「1 と 2 を両方やった」という本人の宣言として扱うこと.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
CONFIG = PKG / "config.json"

VALID = {"MEASURED", "PENDING_FINAL"}


def main() -> int:
    if not CONFIG.exists():
        print(f"[FATAL] {CONFIG} not found")
        return 2
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    cfg_mtime = CONFIG.stat().st_mtime

    checks = []

    def check(name, ok, detail):
        checks.append({"name": name, "pass": bool(ok), "detail": detail})
        print(f"  [{'ok  ' if ok else 'FAIL'}] {name}: {detail}")

    blocks = {k: v for k, v in cfg.items() if isinstance(v, dict) and "status" in v}
    print(f"[config] {len(blocks)} declared blocks")

    bad_status = [k for k, v in blocks.items() if v["status"] not in VALID]
    check("C1 status vocabulary", not bad_status,
          "all valid" if not bad_status else f"invalid: {bad_status}")

    missing = []
    for k, v in blocks.items():
        if v["status"] != "MEASURED":
            continue
        for a in v.get("produced_artifacts", []):
            if not (PKG / a).exists():
                missing.append((k, a))
    check("C2 MEASURED blocks' artifacts all exist", not missing,
          "all present" if not missing else f"missing: {missing}")

    stale = [(k, v.get("produced_artifacts"))
             for k, v in blocks.items()
             if v["status"] == "PENDING_FINAL" and v.get("produced_artifacts")]
    check("C3 PENDING_FINAL blocks name no artifacts", not stale,
          "none" if not stale else f"declared pending but carry artifacts: {stale}")

    # C4: the condition text and the artifacts are fingerprinted together, so a
    # change to either side without the other is detected.
    seal_path = PKG / ".config_seal.json"
    current = {}
    for k, v in blocks.items():
        if v["status"] != "MEASURED":
            continue
        cond = json.dumps({kk: v[kk] for kk in sorted(v)
                           if kk != "produced_artifacts"},
                          ensure_ascii=False, sort_keys=True)
        h = hashlib.sha256(cond.encode("utf-8"))
        arts = hashlib.sha256()
        for a in sorted(v.get("produced_artifacts", [])):
            p = PKG / a
            arts.update(a.encode("utf-8"))
            if p.exists():
                arts.update(p.read_bytes())
        current[k] = {"condition": h.hexdigest(), "artifacts": arts.hexdigest()}

    if "--bless" in sys.argv:
        seal_path.write_text(json.dumps(current, indent=2), encoding="utf-8")
        print(f"  [bless] sealed {len(current)} MEASURED blocks -> "
              f"{seal_path.name}")
        check("C4 condition/artifact pair sealed", True,
              f"{len(current)} blocks blessed")
    elif not seal_path.exists():
        check("C4 condition/artifact pair is sealed", False,
              "no .config_seal.json yet -- run with --bless once the "
              "declaration and the artifacts agree")
    else:
        sealed = json.loads(seal_path.read_text(encoding="utf-8"))
        drift = []
        for k, cur in current.items():
            old = sealed.get(k)
            if old is None:
                drift.append((k, "not sealed"))
            elif old["condition"] != cur["condition"] and \
                    old["artifacts"] == cur["artifacts"]:
                drift.append((k, "CONDITION CHANGED BUT ARTIFACTS DID NOT -- "
                                 "the prose would describe a setup the numbers "
                                 "did not come from"))
            elif old["condition"] == cur["condition"] and \
                    old["artifacts"] != cur["artifacts"]:
                drift.append((k, "artifacts changed but the condition text did not"))
            elif old != cur:
                drift.append((k, "both changed; re-bless to confirm"))
        check("C4 condition text and artifacts changed together", not drift,
              "sealed pair intact" if not drift else f"{drift}")

    ok = all(c["pass"] for c in checks)
    print(f"\n[done] config_consistent={ok}")
    return 0 if ok else 4


if __name__ == "__main__":
    raise SystemExit(main())
