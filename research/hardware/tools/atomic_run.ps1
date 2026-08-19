# E17 (ファイルシステム原子性) の掃引進行役.
#
# E13 の電源断アームと違い, **人手は要らない**. 中断はウォッチドッグなので
# ホストから発火時刻を指定でき, 中断位置を書き込み窓の上で掃引できる.
# 代わりにレール電圧は落ちない. 故障は E13 より弱いが, 位置が統制でき n が
# 桁で増える. 2つは別の軸なので, どちらかがどちらかを置き換えることはない.
#
# 1 試行の段取り:
#   1. E17INIT                      前の残骸を消し, カナリアを作り直す
#   2. E17SEED (mode 2,3 のみ)      1世代前を作る. 「古い版が残った」を判定可能にする
#   3. E17ARM  mode bytes seq delay delay ms 後にリセット. 戻ってこないのが正常
#   4. ボードの再起動を待つ         CP210x はボード側のリセットで落ちないのでポートは開いたまま
#   5. E17CHK  mode bytes seq       何が残ったかを分類 + カナリア検査
#
# delay は E17SEED が返した実測の手続き全長から作る. 推測した窓を掃引すると,
# 「書き込み中に当たっていない試行」を「書き込み中に当てた」と数えてしまう.

param(
  [string]$Port = "",
  [int]$Baud = 115200,
  [int]$Trials = 24,                       # (mode, bytes) 1組あたりの試行数
  # powershell -File で起動されると, 配列引数は1個の文字列として渡り, [int[]]
  # への変換でカンマが落ちて連結される ("1024,98304" -> 102498304). 実際に
  # そうなって mode=123 / bytes=102498304 で1本走ってしまった. 文字列で受けて
  # 自分で分割する.
  [string]$Modes = "0,1,2,3",
  [string]$Sizes = "1024,98304",
  [string]$Out = ""
)

$ErrorActionPreference = "Continue"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$res = Join-Path $root "_hardware\results"
if ($Out -eq "") { $Out = Join-Path $res "e17atomic_raw.txt" }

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
  Write-Host "[atomic] $Port is not present. Plug the Spresense in." -ForegroundColor Red
  Write-Host "[atomic] visible ports: $($live -join ', ')"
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
if ($null -eq $script:sp) { Write-Host "[atomic] cannot open $Port"; exit 2 }
Start-Sleep -Milliseconds 400

# コマンドを送って終端マーカまで読む. 読めた行は全部ログに残す.
# 戻り値: 終端まで読めたか.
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
function Invoke-Arm([int]$mode, [int]$bytes, [long]$seq, [int]$delayMs) {
  try { $script:sp.DiscardInBuffer() } catch { }
  try { $script:sp.Write("E17ARM $mode $bytes $seq $delayMs`n") } catch { return "lost" }

  # ウォッチドッグの発火は, この基板では NuttX のアサーション panic として出る.
  # レジスタとスタックのダンプが毎回 28 行前後流れるので, 本文には残さず件数
  # だけ数える. 中断機構が何であったかは件数と最初の 1 件で足りる.
  $dumpRe = '^(_assert|up_dump_register|dump_stack|stack_dump|dump_tasks|dump_task|sched_dumpstack|up_assert):'
  $panicLines = 0
  $armed = $false; $survived = $false; $quiet = 0
  $deadline = (Get-Date).AddSeconds(90)
  while ((Get-Date) -lt $deadline) {
    try { $l = $script:sp.ReadLine().TrimEnd([char]13) }
    catch [System.TimeoutException] {
      # リセット直後は無音になる. armed を見ていれば落ちたと判断してよい.
      # armed を取り逃していても, 無音が続けば同じ結論にする (delay が短い試行
      # では armed=1 の送信中にリセットが落ちることがある).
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
    # 再起動メッセージを先に拾ってしまう場合がある. それ自体がリセットの証拠.
    if ($l -like "*#ATOMIC_READY*") {
      Rec "#HOST_panic_lines=$panicLines"
      Rec "#HOST_reboot_seen"
      return "reset"
    }
    if ($l -like "*#E17ARM_END*") { break }
  }
  Rec "#HOST_panic_lines=$panicLines"
  if ($survived) { return "survived" }

  # 再起動を待つ. CP210x はボードのリセットでは落ちないので, ポートは開いたまま
  # 起動メッセージが来る. 来なければポートを開き直して確認する.
  $deadline = (Get-Date).AddSeconds(45)
  while ((Get-Date) -lt $deadline) {
    try { $l = $script:sp.ReadLine().TrimEnd([char]13) }
    catch [System.TimeoutException] { continue }
    catch { break }
    if ($l -like "*#ATOMIC_READY*") { Rec "#HOST_reboot_seen"; return "reset" }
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

$modeList = @($Modes -split ',' | ForEach-Object { [int]$_.Trim() })
$sizeList = @($Sizes -split ',' | ForEach-Object { [int]$_.Trim() })
Say "=== E17 atomicity sweep: trials/block=$Trials modes=$($modeList -join ',') sizes=$($sizeList -join ',') port=$Port ==="

$seq = 100
foreach ($bytes in $sizeList) {
  foreach ($mode in $modeList) {

    # --- 位相計測. 掃引範囲はここから作る (推測しない) ---
    Say "--- calibrating mode=$mode bytes=$bytes ---"
    [void](Invoke-Cmd "E17INIT" "#E17INIT_END" 60)
    $seq++
    $calOk = Invoke-Cmd "E17SEED $mode $bytes $seq" "#E17SEED_END" 60
    if (-not $calOk) { Say "SKIP mode=$mode bytes=$bytes (calibration failed)"; continue }

    # 直近の us_total を拾う
    $totalUs = 0
    for ($i = $log.Count - 1; $i -ge 0 -and $i -gt $log.Count - 40; $i--) {
      if ($log[$i] -match '^us_total=(\d+)$') { $totalUs = [int]$Matches[1]; break }
    }
    if ($totalUs -le 0) { Say "SKIP mode=$mode bytes=$bytes (no us_total)"; continue }
    $spanMs = [int][math]::Ceiling($totalUs / 1000.0) + 2
    if ($spanMs -lt 3) { $spanMs = 3 }
    Rec "#CALIB mode=$mode bytes=$bytes us_total=$totalUs span_ms=$spanMs"

    # 前世代を何本置くか. 96 KB を 3 本積むとログが 300 KB 級になるので減らす.
    $seedCount = 0
    if ($mode -eq 2) { $seedCount = 1 }
    if ($mode -eq 3) { if ($bytes -gt 8192) { $seedCount = 2 } else { $seedCount = 3 } }

    for ($t = 1; $t -le $Trials; $t++) {
      # 掃引: 手続き全長を Trials 等分し, 1 ms から span_ms まで動かす.
      $delay = [int][math]::Round(1 + ($spanMs - 1) * ($t - 1) / [math]::Max(1, ($Trials - 1)))
      if ($delay -lt 1) { $delay = 1 }

      Rec "#TRIAL mode=$mode bytes=$bytes t=$t/$Trials delay_ms=$delay"
      if (-not (Invoke-Cmd "E17INIT" "#E17INIT_END" 60)) { Say "ABORT init failed"; break }

      $seq++
      for ($k = $seedCount; $k -ge 1; $k--) {
        [void](Invoke-Cmd "E17SEED $mode $bytes $($seq - $k)" "#E17SEED_END" 60 -Quiet)
      }

      $outcome = Invoke-Arm $mode $bytes $seq $delay
      Rec "#ARMOUT mode=$mode bytes=$bytes t=$t delay_ms=$delay outcome=$outcome"
      if ($outcome -eq "lost") { Say "ABORT port lost at mode=$mode t=$t"; break }

      Start-Sleep -Milliseconds 500
      if (-not (Invoke-Cmd "E17CHK $mode $bytes $seq" "#E17CHK_END" 60)) {
        Rec "#HOST_chk_timeout"
        try { $script:sp.Close() } catch { }
        Start-Sleep -Seconds 2
        $script:sp = Open-Port
        if ($null -eq $script:sp) { Say "ABORT cannot reopen"; break }
      }
    }
  }
}

Say "=== done ==="
try { $script:sp.Close() } catch { }
$log | Out-File -FilePath $Out -Encoding utf8
Write-Host "[atomic] wrote $($log.Count) lines -> $Out" -ForegroundColor Green
