# E15 の ACK 断アームだけを, 現行ファームウェアで取り直す.
#
# 取り直す理由: 最初に取った ACK 断アームは, リンク処理を生成周期の中に1回だけ
# 置いていた旧ファームウェアで走っている. 会計の性質 (acked == 受信数,
# acked + dropped == produced, 重複 0) はポーリング構造に依存しないので旧アーム
# でも成立しているが, 同じ実験の 4 アームが2つのファームウェアに分かれている
# のは再現の説明が濁る. ドングルを 1 回抜くだけなので取り直す.

$ErrorActionPreference = "Continue"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$script = Join-Path $root "_hardware\tools\e15_run.py"
$res = Join-Path $root "_hardware\results"

Write-Host ""
Write-Host "###########################################################" -ForegroundColor Cyan
Write-Host "#  E15 ACK 断アーム 取り直し  --  ドングルの抜き差し 1 回" -ForegroundColor Cyan
Write-Host "#" -ForegroundColor Cyan
Write-Host "#  『抜いてください』 -> BLE ドングルを抜く" -ForegroundColor Yellow
Write-Host "#  『挿し直してください』 -> 挿し直す" -ForegroundColor Yellow
Write-Host "#" -ForegroundColor Cyan
Write-Host "#  抜くのは Spresense の USB ではなく **BLE ドングル** です" -ForegroundColor Red
Write-Host "#  所要 約 2 分" -ForegroundColor Cyan
Write-Host "###########################################################" -ForegroundColor Cyan
Write-Host ""
Write-Host "ドングルが挿さっていることを確認し, Enter を押してください"
[void][Console]::ReadLine()

# 生成周期はリンクが持続できる 400 ms 側にする. 100 ms だと断が無くても
# 容量で落ちるので, 断の効果と容量の効果が分離できない.
& python $script --arm ack --qmax 64 --n 200 --period 400 --ack-timeout 800 `
  --max-seconds 260 --prompt-pull 20 --prompt-plug 50 `
  --out (Join-Path $res "e15_ack_outage")

Write-Host ""
Write-Host "=== 完了. このウィンドウは閉じてかまいません ===" -ForegroundColor Green
