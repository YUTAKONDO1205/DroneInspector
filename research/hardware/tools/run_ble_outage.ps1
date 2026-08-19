# E15 の断アーム 2 本. BLE ドングルを物理的に抜いてもらう.
#
# なぜ「きれいな切断」ではだめか:
# BleakClient.disconnect() を呼ぶと相手 (機体) には切断が即座に伝わる. それでは
# 機体は自分が届けられないことを知っているので, E9 が見つけた
# 「届いていないのに送信成功を返し続ける」窓が再現しない. 圏外・電源喪失に
# 相当するのは**予告なく相手が消える**ことで, 機体はリンク監視が切れるまで
# 接続中だと思い続ける. ドングルを抜くのがいちばん確実にそれを作れる.
#
# 有線 (E9) ではこの窓が原理的に無制限だった (CDC の availableForWrite() は
# リンク状態を反映しないので, ホストがポートを閉じたままでも送信は成功し続けた).
# 接続指向の無線ではリンク監視タイムアウトで窓が閉じるはずである. 何件ぶんで
# 閉じるのかを測るのがこのアームの目的.

$ErrorActionPreference = "Continue"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$py = "python"
$script = Join-Path $root "_hardware\tools\e15_run.py"
$res = Join-Path $root "_hardware\results"

Write-Host ""
Write-Host "###########################################################" -ForegroundColor Cyan
Write-Host "#  E15 断アーム 2 本  --  BLE ドングルの抜き差しを 2 回" -ForegroundColor Cyan
Write-Host "#" -ForegroundColor Cyan
Write-Host "#  1本目: 素の送信 (ACK なし)   約 90 秒" -ForegroundColor Cyan
Write-Host "#  2本目: 受信側 ACK あり       約 120 秒" -ForegroundColor Cyan
Write-Host "#" -ForegroundColor Cyan
Write-Host "#  画面に『抜いてください』が出たら BLE ドングルを抜く" -ForegroundColor Yellow
Write-Host "#  『挿し直してください』が出たら挿し直す" -ForegroundColor Yellow
Write-Host "#" -ForegroundColor Cyan
Write-Host "#  抜くのは Spresense の USB ではなく **BLE ドングル** です" -ForegroundColor Red
Write-Host "###########################################################" -ForegroundColor Cyan
Write-Host ""
Write-Host "準備ができたら Enter を押してください"
[void][Console]::ReadLine()

Write-Host ""
Write-Host "=== 1/2  素の送信 (ACK なし) ===" -ForegroundColor Yellow
& $py $script --arm unack --n 600 --period 100 --max-seconds 200 `
  --prompt-pull 15 --prompt-plug 40 `
  --out (Join-Path $res "e15_unack_outage")

Write-Host ""
Write-Host "=== 2/2  受信側 ACK あり ===" -ForegroundColor Yellow
Write-Host "リンクが落ち着くまで 15 秒待ちます..."
Start-Sleep -Seconds 15
& $py $script --arm ack --qmax 64 --n 400 --period 100 --ack-timeout 800 `
  --max-seconds 240 --prompt-pull 15 --prompt-plug 40 `
  --out (Join-Path $res "e15_ack_outage")

Write-Host ""
Write-Host "=== E15 断アーム 完了. このウィンドウは閉じてかまいません ===" -ForegroundColor Green
