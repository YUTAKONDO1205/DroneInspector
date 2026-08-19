# E16 (WCET) の4アームを順に回す進行役.
#
# 人手は要らない. カメラを使うアーム (B, C) はカメラボードが刺さっていないと
# camera_begin!=0 で VOID を出して抜けるので, その場合でも A と D は残る.
#
#   A  E16DEP   入力依存性       double / float を統制した入力で R 回ずつ
#   B  E16CAP   撮像段            冷えた1回目と定常を分けて n 回
#   C  E16INT   干渉              カメラ停止 / ストリーム中で同一入力を採点
#   D  E16WDG   締切監視          post / ckpt の2方式 + 検査そのものの費用
#   D' E16WDGHW ハードウェア WDT  超過で戻ってこないことの確認 (リセットする)
#
# D' だけはボードがリセットするので最後に回す. リセット後に READY が出るまで
# 待ってからログを閉じる.

param(
  [string]$Port = "",
  [int]$Baud = 115200,
  [int]$Reps = 20,
  [int]$CapN = 120,
  [int]$WdgTrials = 20,
  [long]$BudgetUs = 350000,
  [int]$Overrun = 3,
  [int]$WdgHwMs = 200,
  [switch]$SkipCamera
)

$ErrorActionPreference = "Continue"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$res = Join-Path $root "_hardware\results"

function Find-Port([string]$fallback) {
  try {
    $d = Get-CimInstance Win32_PnPEntity -ErrorAction Stop |
         Where-Object { $_.Name -match 'CP210x.*\((COM\d+)\)' } | Select-Object -First 1
    if ($d -and $d.Name -match '\((COM\d+)\)') { return $Matches[1] }
  } catch { }
  return $fallback
}

if ($Port -eq "") { $Port = Find-Port "COM4" }
$live = [System.IO.Ports.SerialPort]::getportnames()
if ($live -notcontains $Port) {
  Write-Host "[wcet] $Port is not present. Plug the Spresense in." -ForegroundColor Red
  Write-Host "[wcet] visible ports: $($live -join ', ')"
  exit 2
}

function Open-Port([string]$p, [int]$tries = 30) {
  for ($i = 1; $i -le $tries; $i++) {
    try {
      # DTR/RTS を立てるとボードがリセットする. 立てない.
      $s = New-Object System.IO.Ports.SerialPort $p, $Baud, 'None', 8, 'One'
      $s.ReadTimeout = 2000
      $s.WriteTimeout = 3000
      $s.DtrEnable = $false
      $s.RtsEnable = $false
      $s.Open()
      return $s
    } catch { Start-Sleep -Milliseconds 400 }
  }
  return $null
}

$sp = Open-Port $Port
if ($null -eq $sp) { Write-Host "[wcet] cannot open $Port"; exit 2 }
Start-Sleep -Milliseconds 400

function Run-Arm([string]$cmd, [string]$begin, [string]$end, [string]$outFile, [int]$timeoutSec) {
  Write-Host ""
  Write-Host "[wcet] === $cmd ===" -ForegroundColor Cyan
  try { $sp.DiscardInBuffer() } catch { }
  $sp.Write("$cmd`n")
  $lines = New-Object System.Collections.Generic.List[string]
  $started = $false; $done = $false
  $deadline = (Get-Date).AddSeconds($timeoutSec)
  $seen = 0
  while (-not $done -and (Get-Date) -lt $deadline) {
    try { $l = $sp.ReadLine().TrimEnd([char]13) }
    catch [System.TimeoutException] { continue }
    catch { break }
    if ($l -like "*$begin*") { $started = $true }
    if (-not $started) { continue }
    $lines.Add($l) | Out-Null
    $seen++
    if (($seen % 25) -eq 0) { Write-Host "  ... $seen lines" }
    if ($l -like "*$end*") { $done = $true }
  }
  if ($lines.Count -gt 0) {
    $lines | Out-File -FilePath $outFile -Encoding utf8
    Write-Host "[wcet] wrote $($lines.Count) lines -> $outFile"
  }
  if (-not $done) { Write-Host "[wcet] WARNING: '$end' not seen for $cmd" -ForegroundColor Yellow }
  return $done
}

# A: 入力依存性. 12 合成パターン + 6 実画像 fixtures, 1 rep あたり double+float
#    で約 0.41 s. reps=20 なら 18*20*0.41 = 約 2.5 分.
[void](Run-Arm "E16DEP $Reps" "#E16DEP_BEGIN" "#E16DEP_END" (Join-Path $res "e16dep_raw.txt") 3600)

if (-not $SkipCamera) {
  [void](Run-Arm "E16CAP $CapN 320 240" "#E16CAP_BEGIN" "#E16CAP_END" (Join-Path $res "e16cap_raw.txt") 1800)
  [void](Run-Arm "E16INT $Reps 320 240" "#E16INT_BEGIN" "#E16INT_END" (Join-Path $res "e16int_raw.txt") 1800)
}

# D: 締切監視. WDGOVH は 2 回採点 (~0.6 s), WDGPOST/WDGCKPT は overrun+1 回.
[void](Run-Arm "E16WDG $WdgTrials $BudgetUs $Overrun" "#E16WDG_BEGIN" "#E16WDG_END" (Join-Path $res "e16wdg_raw.txt") 3600)

# D': ハードウェアウォッチドッグ. リセットするので戻り値は期待しない.
Write-Host ""
Write-Host "[wcet] === E16WDGHW $WdgHwMs $Overrun (board will reset) ===" -ForegroundColor Cyan
try { $sp.DiscardInBuffer() } catch { }
$sp.Write("E16WDGHW $WdgHwMs $Overrun`n")
$hw = New-Object System.Collections.Generic.List[string]
$deadline = (Get-Date).AddSeconds(120)
$rebooted = $false
while ((Get-Date) -lt $deadline) {
  try { $l = $sp.ReadLine().TrimEnd([char]13) }
  catch [System.TimeoutException] { continue }
  catch { break }
  if ($l -eq "") { continue }
  $hw.Add($l) | Out-Null
  Write-Host "  $l"
  if ($l -like "*#WCET_READY*" -and $hw.Count -gt 1) { $rebooted = $true; break }
  if ($l -like "*#E16WDGHW_END*") { break }
}
$hw.Add("#HOST_rebooted=" + $(if ($rebooted) { "1" } else { "0" })) | Out-Null
$hw | Out-File -FilePath (Join-Path $res "e16wdghw_raw.txt") -Encoding utf8
Write-Host "[wcet] wrote $($hw.Count) lines -> e16wdghw_raw.txt"

try { $sp.Close() } catch { }
Write-Host ""
Write-Host "[wcet] done." -ForegroundColor Green
