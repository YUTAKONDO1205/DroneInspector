"""E15 のホスト側 -- BLE セントラル + 有線制御チャネルを1本のログに束ねる.

なぜ1プロセスにまとめるか: 測りたいのは「機体が送ったと言った件数」と
「受信側が実際に受け取った件数」の差なので, 両方に**同一の時計**で刻印が
要る. 別プロセスで別々にログを取ると, 断の窓の位置がずれて突き合わせられない.

BLE 側は「つながるまで/切れたら再接続する」ループにしてある. 断のアームでは
人間がドングルを物理的に抜くので, 切断は例外として飛んでくる. 例外を握り潰さず
切断・再接続の時刻をログに残すのが目的.

使い方:
  python e15_run.py --arm unack --n 300 --period 100 --out results/e15_unack
  python e15_run.py --arm ack   --n 300 --period 50 --qmax 64 --out results/e15_ack
"""

from __future__ import annotations

import argparse
import asyncio
import json
import struct
import sys
import threading
import time
import zlib
from pathlib import Path

import serial  # type: ignore
from bleak import BleakClient, BleakScanner  # type: ignore

DEV_NAME = "SPR-EVIDENCE"
CHAR_UUID = "00004a02-0000-1000-8000-00805f9b34fb"

T0 = time.perf_counter()


def ts() -> float:
    return time.perf_counter() - T0


class Collector:
    def __init__(self, ack: bool) -> None:
        self.ack = ack
        self.serial_lines: list[tuple[float, str]] = []
        self.ble_rows: list[dict] = []
        self.events: list[tuple[float, str]] = []
        self.lock = threading.Lock()
        self.done = threading.Event()

    def ev(self, s: str) -> None:
        with self.lock:
            self.events.append((ts(), s))
        print(f"[{ts():8.3f}] {s}", flush=True)


def parse_record(data: bytes) -> dict:
    """機体の packRec と同じ 20 バイト形式を解く.

    CRC を見るのは「届いた」と「正しく届いた」を分けるため. 無線では
    途中で化けたフレームが到達しうるので, 件数だけ数えると壊れた証拠を
    配信済みに数えてしまう."""
    if len(data) < 18:
        return {"ok": False, "reason": "short", "len": len(data)}
    if data[0:1] != b"R":
        return {"ok": False, "reason": "magic", "len": len(data)}
    rid, q, s = struct.unpack_from("<Iii", data, 1)
    dec = data[13]
    crc = struct.unpack_from("<I", data, 14)[0]
    want = zlib.crc32(data[0:14]) & 0xFFFFFFFF
    return {
        "ok": crc == want,
        "reason": "" if crc == want else "crc",
        "id": rid,
        "q_micro": q,
        "s_micro": s,
        "decision": dec,
        "len": len(data),
    }


def open_serial(port: str, baud: int) -> "serial.Serial | None":
    """DTR/RTS を上げずに開く.

    ここを既定のまま開くと **基板が再起動する**. 実際に一度そうなった:
    ホストがポートを開いた瞬間に setup() が走り直し, 張ってあった BLE 接続が
    切れ, 送ったコマンドはブート中に捨てられていた. リポジトリ内の PowerShell
    ツールが揃って DtrEnable=$false を明示しているのは同じ理由で,
    pyserial は既定で DTR を上げるので明示的に落とす必要がある."""
    for _ in range(30):
        try:
            sp = serial.Serial()
            sp.port = port
            sp.baudrate = baud
            sp.timeout = 1.0
            sp.dsrdtr = False
            sp.rtscts = False
            sp.dtr = False
            sp.rts = False
            sp.open()
            return sp
        except Exception:
            time.sleep(0.4)
    return None


def serial_worker(sp, cmd: str, end_mark: str, col: Collector,
                  start: threading.Event, max_seconds: float = 300.0) -> None:
    # 接続と購読が張れるまで送信を待つ. ポートを開く方は先に済ませてある
    # ので, 開いたことによる擾乱があるとしても BLE を張る前に終わっている.
    start.wait()
    try:
        sp.reset_input_buffer()
    except Exception:
        pass
    sp.write((cmd + "\n").encode())
    col.ev(f"SERIAL sent: {cmd}")
    # 終端マーカが来なくても必ず抜ける. 抜けたあと成果物は必ず書き出すので,
    # 「途中で切れた run のログが 1 バイトも残らない」を作らない.
    deadline = time.perf_counter() + max_seconds
    while time.perf_counter() < deadline:
        try:
            raw = sp.readline()
        except Exception as exc:  # noqa: BLE001
            col.ev(f"SERIAL read error: {exc}")
            break
        if not raw:
            continue
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line:
            continue
        with col.lock:
            col.serial_lines.append((ts(), line))
        if end_mark in line:
            col.ev(f"SERIAL saw {end_mark}")
            break
    try:
        sp.close()
    except Exception:
        pass
    col.done.set()


async def ble_loop(col: Collector) -> None:
    """つながるまで探し, 切れたらまた探す. 断の時刻を残すのが主目的."""
    while not col.done.is_set():
        try:
            col.ev("BLE scanning")
            dev = await BleakScanner.find_device_by_name(DEV_NAME, timeout=10.0)
            if dev is None:
                col.ev("BLE device not found")
                await asyncio.sleep(1.0)
                continue
            col.ev(f"BLE found {dev.address}")

            disconnected = asyncio.Event()

            def on_disc(_c) -> None:
                col.ev("BLE DISCONNECTED")
                disconnected.set()

            async with BleakClient(dev, disconnected_callback=on_disc) as client:
                col.ev("BLE connected")

                async def handler(_ch, data: bytearray) -> None:
                    rec = parse_record(bytes(data))
                    rec["t"] = ts()
                    with col.lock:
                        col.ble_rows.append(rec)
                    if col.ack and rec.get("ok"):
                        payload = b"A" + struct.pack("<I", rec["id"])
                        try:
                            await client.write_gatt_char(CHAR_UUID, payload, response=False)
                        except Exception as exc:  # noqa: BLE001
                            col.ev(f"BLE ack write failed: {exc}")

                await client.start_notify(CHAR_UUID, handler)
                col.ev("BLE subscribed")
                while not col.done.is_set() and not disconnected.is_set():
                    await asyncio.sleep(0.2)
                try:
                    await client.stop_notify(CHAR_UUID)
                except Exception:
                    pass
        except Exception as exc:  # noqa: BLE001
            col.ev(f"BLE error: {type(exc).__name__}: {exc}")
            await asyncio.sleep(1.0)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM4")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--arm", choices=["unack", "ack", "stat"], required=True)
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--period", type=int, default=100)
    ap.add_argument("--qmax", type=int, default=64)
    ap.add_argument("--ack-timeout", type=int, default=800)
    ap.add_argument("--out", required=True)
    ap.add_argument("--settle", type=float, default=8.0,
                    help="BLE 接続が張れるのを待ってからコマンドを送る秒数")
    ap.add_argument("--max-seconds", type=float, default=300.0,
                    help="終端マーカが来なくてもこの秒数で打ち切って成果物を書く")
    ap.add_argument("--prompt-pull", type=float, default=None,
                    help="送信開始から何秒後に『ドングルを抜け』と出すか")
    ap.add_argument("--prompt-plug", type=float, default=None,
                    help="送信開始から何秒後に『挿し直せ』と出すか")
    args = ap.parse_args()

    if args.arm == "unack":
        cmd, end_mark = f"E15UNACK {args.n} {args.period}", "#E15UNACK_END"
    elif args.arm == "ack":
        cmd = f"E15ACK {args.qmax} {args.n} {args.period} {args.ack_timeout}"
        end_mark = "#E15ACK_END"
    else:
        cmd, end_mark = "E15STAT", "ble_name="

    col = Collector(ack=(args.arm == "ack"))

    # 1. まずシリアルを開く. 開くこと自体が基板を揺らしうるので, BLE より先.
    sp = open_serial(args.port, args.baud)
    if sp is None:
        print(f"cannot open {args.port}")
        return 2
    await asyncio.sleep(2.0)

    start = threading.Event()
    th = threading.Thread(target=serial_worker,
                          args=(sp, cmd, end_mark, col, start, args.max_seconds),
                          daemon=True)
    th.start()

    # 2. そのうえで BLE を張る.
    ble_task = asyncio.create_task(ble_loop(col))

    # 3. 接続と購読が張れるのを待ってから送信させる. ここを待たないと
    #    「まだ購読していない」だけの失敗を断と混同する.
    await asyncio.sleep(args.settle)
    start.set()

    # 断アームの合図. 抜くのは人間なので, タイミングだけこちらで刻む.
    # 合図もイベントとして残すので, 事後に「抜けと言った時刻」と
    # 「機体が送信成功を返し続けた区間」を突き合わせられる.
    async def prompt_at(delay: float, banner: str) -> None:
        await asyncio.sleep(delay)
        col.ev(f"PROMPT {banner}")
        print("\n" + "=" * 62)
        print(f"   >>>>>>   {banner}   <<<<<<")
        print("=" * 62 + "\n", flush=True)
        print("\a", end="", flush=True)

    prompts = []
    if args.prompt_pull is not None:
        prompts.append(asyncio.create_task(
            prompt_at(args.prompt_pull, "BLE ドングルを抜いてください")))
    if args.prompt_plug is not None:
        prompts.append(asyncio.create_task(
            prompt_at(args.prompt_plug, "BLE ドングルを挿し直してください")))

    while not col.done.is_set():
        await asyncio.sleep(0.2)
    for p in prompts:
        p.cancel()
    await asyncio.sleep(2.0)          # 遅れて届く通知を拾う
    ble_task.cancel()
    try:
        await ble_task
    except asyncio.CancelledError:
        pass

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    with open(f"{out}_serial.txt", "w", encoding="utf-8") as f:
        for t, line in col.serial_lines:
            f.write(f"{t:.6f}\t{line}\n")
    with open(f"{out}_ble.csv", "w", encoding="utf-8") as f:
        f.write("t,ok,reason,id,q_micro,s_micro,decision,len\n")
        for r in col.ble_rows:
            f.write("{t:.6f},{ok},{reason},{id},{q},{s},{d},{l}\n".format(
                t=r["t"], ok=int(bool(r.get("ok"))), reason=r.get("reason", ""),
                id=r.get("id", -1), q=r.get("q_micro", 0), s=r.get("s_micro", 0),
                d=r.get("decision", -1), l=r.get("len", 0)))
    with open(f"{out}_events.txt", "w", encoding="utf-8") as f:
        for t, e in col.events:
            f.write(f"{t:.6f}\t{e}\n")

    got = [r for r in col.ble_rows if r.get("ok")]
    uniq = {r["id"] for r in got}
    print("\n--- host side ---")
    print(f"notifications received : {len(col.ble_rows)}")
    print(f"  crc-valid            : {len(got)}")
    print(f"  unique ids           : {len(uniq)}")
    print(f"  duplicates           : {len(got) - len(uniq)}")
    print(f"artifacts              : {out}_serial.txt / _ble.csv / _events.txt")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
