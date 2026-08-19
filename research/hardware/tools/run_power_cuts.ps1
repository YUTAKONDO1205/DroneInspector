# E13 電源断アームを 2 本続けて回す進行役.
#
#   arm 1k   1 KB レコード x 8 回   -- E10 の 1 KB と同じ大きさ. 比較用.
#   arm img  96 KB レコード x 10 回 -- 1280x960 JPEG の実測平均 (97,716 B) 相当.
#            書き込み窓が 8.6 倍なので, 切断が書き込み中に当たる確率も上がる.
#
# 2 本に分けるのは, 「半端なレコードが残るか」がペイロード長に依存するかどうかを
# 見るため. 1 本だけ回して「残らなかった」と書くと, それが小さいレコード固有の
# 性質なのか一般の性質なのかが区別できない.

$ErrorActionPreference = "Continue"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$tools = Join-Path $root "_hardware\tools\power_cut.ps1"
$res = Join-Path $root "_hardware\results"

Write-Host ""
Write-Host "###########################################################" -ForegroundColor Cyan
Write-Host "#  E13 power-cut arm  --  合計 18 回の抜き差しをお願いします" -ForegroundColor Cyan
Write-Host "#  1本目: 1 KB レコード x 8" -ForegroundColor Cyan
Write-Host "#  2本目: 96 KB レコード x 10" -ForegroundColor Cyan
Write-Host "#" -ForegroundColor Cyan
Write-Host "#  PULL NOW  が出たらケーブルを抜く (タイミングは任意)" -ForegroundColor Cyan
Write-Host "#  PLUG BACK IN が出たら挿し直す" -ForegroundColor Cyan
Write-Host "###########################################################" -ForegroundColor Cyan
Write-Host ""

& $tools -Port COM4 -Bytes 1024  -Trials 8  -Tag "1k"  -Out (Join-Path $res "e13pwr_1k_raw.txt")
Write-Host ""
Write-Host "=== 1本目おわり. 2本目 (96 KB) に入ります ===" -ForegroundColor Yellow
Write-Host ""
& $tools -Port COM4 -Bytes 98304 -Trials 10 -Tag "img" -Out (Join-Path $res "e13pwr_img_raw.txt")

Write-Host ""
Write-Host "=== E13 電源断アーム 完了. このウィンドウは閉じてかまいません ===" -ForegroundColor Green
