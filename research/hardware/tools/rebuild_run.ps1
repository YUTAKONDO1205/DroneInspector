# E18 (索引再構築による復旧) の掃引進行役.
#
# E17 は「1 レコード 1 不変ファイルには観測された損失窓が無い」ところまでを
# 測り, そこから「索引は保存せず再構築せよ」という設計上の帰結を出した.
# 帰結は測定ではないので, ここで復元手続きそのものを走らせる.
#
# 1 試行の段取り:
#   1. E18INIT                     ev*.bin を消し, カナリアを作り直す
#   2. E18SEED 1 N bytes           N 件を不変ファイルとしてコミット (真値)
#   3. E18ARM  N+1 bytes delay     N+1 件目の書き込み中に delay ms でリセット
#   4. ボードの再起動を待つ
#   5. E18SCAN N N+1 bytes         ディレクトリ走査から索引を再構築し突き合わせ
#
# delay は E18SEED が返した実測の 1 レコード所要時間から作る. 推測した窓を
# 掃引すると「書き込み中に当たっていない試行」を中断として数えてしまう
# (atomic_run.ps1 と同じ理由).

param(
  [string]$Port = "",
  [int]$Baud = 115200,
  [int]$Trials = 40,
  [int]$Records = 100,
  [int]$Bytes = 1024,
  # 掃引範囲を明示する. 既定 (0,0) は「空のストアで測った 1 レコード所要から
  # 作る」で, これは**種まき済みのストアでは短すぎる**: 100 件が既に在る
  # ディレクトリへの 101 件目は空ストアより遅く, コミット点が既定の窓の外に
  # 落ちる. 実際, 既定の 1-79 ms では 40 試行すべてが commit 前に当たった.
  # 第2掃引でその先を当てるための逃げ道.
  [int]$DelayFrom = 0,
  [int]$DelayTo = 0,
  [string]$Out = ""
)

$ErrorActionPreference = "Continue"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$res = Join-Path $root "_hardware\results"
if ($Out -eq "") { $Out = Join-Path $res "e18rebuild_raw.txt" }

$log = New-Object System.Collections.Generic.List[string]
function Rec([string]$s) { $log.Add($s) | Out-Null; Write-Host $s }
function Say([string]$s) {
  $line = "# [{0}] {1}" -f (Get-Date).ToString("HH:mm:ss.fff"), $s
  $log.Add($line) | Out-Null
  Write-Host $line -ForegroundColor Cyan
}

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
  Write-Host "[rebuild] $Port is not present. Plug the Spresense in." -ForegroundColor Red
  Write-Host "[rebuild] visible ports: $($live -join ', ')"
  exit 2
}

$script:sp = $null
function Open-Port([int]$tries = 40) {
  for ($i = 1; $i -le $tries; $i++) {
    try {
      $s = New-Object System.IO.Ports.SerialPort $script:Port, $Baud, 'None', 8, 'One'
      $s.ReadTimeout = 1500
      $s.WriteTimeout = 3000
      $s.DtrEnable = $false          # 立てるとボードがリセットする
      $s.RtsEnable = $false
      $s.Open()
      return $s
    } catch { Start-Sleep -Milliseconds 400 }
  }
  return $null
}

$script:sp = Open-Port
if ($null -eq $script:sp) { Write-Host "[rebuild] cannot open $Port"; exit 2 }
Start-Sleep -Milliseconds 400

function Invoke-Cmd([string]$cmd, [string]$endMark, [int]$timeoutSec = 60, [switch]$Quiet) {
  try { $script:sp.DiscardInBuffer() } catch { }
  try { $script:sp.Write("$cmd`n") } catch { return $false }
  $deadline = (Get-Date).AddSeconds($timeoutSec)
  while ((Get-Date) -lt $deadline) {
    try { $l = $script:sp.ReadLine().TrimEnd([char]13) }
    catch [System.TimeoutException] { continue }
    catch { return $false }
    if ($l -eq "") { continue }
    if ($Quiet) { $log.Add($l) | Out-Null } else { Rec $l }
    if ($l -like "*$endMark*") { return $true }
  }
  return $false
}

# ARM を撃ってから, ボードが落ちて起き直るまで見張る.
# 返り値: "reset" | "survived" | "lost"
function Invoke-Arm([long]$seq, [int]$bytes, [int]$delayMs) {
  try { $script:sp.DiscardInBuffer() } catch { }
  try { $script:sp.Write("E18ARM $seq $bytes $delayMs`n") } catch { return "lost" }

  # ウォッチドッグ発火は NuttX のアサーション panic として出る. レジスタと
  # スタックのダンプが毎回 28 行前後流れるので件数だけ数える (E17 と同じ).
  $dumpRe = '^(_assert|up_dump_register|dump_stack|stack_dump|dump_tasks|dump_task|sched_dumpstack|up_assert):'
  $panicLines = 0
  $armed = $false; $survived = $false; $quiet = 0
  $deadline = (Get-Date).AddSeconds(90)
  while ((Get-Date) -lt $deadline) {
    try { $l = $script:sp.ReadLine().TrimEnd([char]13) }
    catch [System.TimeoutException] {
      $quiet++
      if ($armed -or $quiet -ge 8) { break }
      continue
    }
    catch { break }
    if ($l -eq "") { continue }
    if ($l -match $dumpRe) { $panicLines++; continue }
    Rec $l
    if ($l -like "*armed=1*") { $armed = $true }
    if ($l -like "*survived=1*") { $survived = $true }
    if ($l -like "*#REBUILD_READY*") {
      Rec "#HOST_panic_lines=$panicLines"
      Rec "#HOST_reboot_seen"
      return "reset"
    }
    if ($l -like "*#E18ARM_END*") { break }
  }
  Rec "#HOST_panic_lines=$panicLines"
  if ($survived) { return "survived" }

  $deadline = (Get-Date).AddSeconds(45)
  while ((Get-Date) -lt $deadline) {
    try { $l = $script:sp.ReadLine().TrimEnd([char]13) }
    catch [System.TimeoutException] { continue }
    catch { break }
    if ($l -like "*#REBUILD_READY*") { Rec "#HOST_reboot_seen"; return "reset" }
  }

  Rec "#HOST_reopen"
  try { $script:sp.Close() } catch { }
  Start-Sleep -Seconds 2
  $script:Port = Find-Port $script:Port
  $script:sp = Open-Port
  if ($null -eq $script:sp) { return "lost" }
  Start-Sleep -Milliseconds 600
  if (Invoke-Cmd "LIST" "spif_free=" 20 -Quiet) { return "reset" }
  return "lost"
}

Say "=== E18 index-rebuild sweep: trials=$Trials records=$Records bytes=$Bytes port=$Port ==="

# --- 位相計測. 1 レコードの実測所要から掃引範囲を作る (推測しない) ---
Say "--- calibrating one immutable-file commit ---"
[void](Invoke-Cmd "E18INIT" "#E18INIT_END" 120)
$calOk = Invoke-Cmd "E18SEED 900 900 $Bytes" "#E18SEED_END" 60
if (-not $calOk) { Say "ABORT calibration failed"; exit 3 }
$perUs = 0
for ($i = $log.Count - 1; $i -ge 0 -and $i -gt $log.Count - 40; $i--) {
  if ($log[$i] -match '^us_per_record=(\d+)$') { $perUs = [int]$Matches[1]; break }
}
if ($perUs -le 0) { Say "ABORT no us_per_record"; exit 3 }
$spanMs = [int][math]::Ceiling($perUs / 1000.0) + 2
if ($spanMs -lt 3) { $spanMs = 3 }
$lo = 1; $hi = $spanMs
if ($DelayTo -gt 0) { $lo = [math]::Max(1, $DelayFrom); $hi = $DelayTo }
Rec "#CALIB us_per_record=$perUs span_ms=$spanMs sweep_ms=$lo-$hi"

$target = $Records + 1
for ($t = 1; $t -le $Trials; $t++) {
  $delay = [int][math]::Round($lo + ($hi - $lo) * ($t - 1) / [math]::Max(1, ($Trials - 1)))
  if ($delay -lt 1) { $delay = 1 }

  Rec "#TRIAL t=$t/$Trials records=$Records bytes=$Bytes delay_ms=$delay"
  if (-not (Invoke-Cmd "E18INIT" "#E18INIT_END" 180)) { Say "ABORT init failed"; break }
  if (-not (Invoke-Cmd "E18SEED 1 $Records $Bytes" "#E18SEED_END" 300 -Quiet)) {
    Say "ABORT seed failed at t=$t"; break
  }

  $outcome = Invoke-Arm $target $Bytes $delay
  Rec "#ARMOUT t=$t delay_ms=$delay outcome=$outcome"
  if ($outcome -eq "lost") { Say "ABORT port lost at t=$t"; break }

  Start-Sleep -Milliseconds 500
  if (-not (Invoke-Cmd "E18SCAN $Records $target $Bytes" "#E18SCAN_END" 180)) {
    Rec "#HOST_scan_timeout"
    try { $script:sp.Close() } catch { }
    Start-Sleep -Seconds 2
    $script:sp = Open-Port
    if ($null -eq $script:sp) { Say "ABORT cannot reopen"; break }
  }
}

Say "=== done ==="
try { $script:sp.Close() } catch { }
$log | Out-File -FilePath $Out -Encoding utf8
Write-Host "[rebuild] wrote $($log.Count) lines -> $Out" -ForegroundColor Green
