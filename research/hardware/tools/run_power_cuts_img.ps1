# E13 電源断アームの 2 本目だけを回す (96 KB レコード x 10 回).
#
# 1 本目 (1 KB x 8) は 2026-08-10 20:32 に完了済み. 2 本目は途中で中断したので,
# ここだけを回し直す. 1 本目の成果物 (e13pwr_1k_raw.txt) には触れない.
#
# 96 KB は 1280x960 JPEG の実測平均 97,716 B に合わせてある. 書き込み窓が
# 1 KB の 8.6 倍になるので, 切断が「書き込みの最中」に当たる確率が上がる.
# 1 KB 側で半端なレコードが 8 回中 0 回だったことが, レコード長に依存しない
# 性質なのかどうかは, この長さで確かめないと言えない.

$ErrorActionPreference = "Continue"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$tools = Join-Path $root "_hardware\tools\power_cut.ps1"
$res = Join-Path $root "_hardware\results"

Write-Host ""
Write-Host "###########################################################" -ForegroundColor Cyan
Write-Host "#  E13 power-cut arm 2 / 2   --  96 KB レコード x 10 回" -ForegroundColor Cyan
Write-Host "#  (1 KB x 8 の 1 本目は完了済み)" -ForegroundColor Cyan
Write-Host "#" -ForegroundColor Cyan
Write-Host "#  PULL NOW     -> ケーブルを抜く (タイミングは任意でよい)" -ForegroundColor Cyan
Write-Host "#  PLUG BACK IN -> 挿し直す" -ForegroundColor Cyan
Write-Host "#" -ForegroundColor Cyan
Write-Host "#  最後まで回してください. 途中で閉じると集計できません." -ForegroundColor Yellow
Write-Host "###########################################################" -ForegroundColor Cyan
Write-Host ""

& $tools -Port COM4 -Bytes 98304 -Trials 10 -Tag "img" -Out (Join-Path $res "e13pwr_img_raw.txt")

Write-Host ""
Write-Host "=== E13 電源断アーム 完了. このウィンドウは閉じてかまいません ===" -ForegroundColor Green
Write-Host "（このまま置いておいても構いません）"
