# E13 電源断アームの進行役.
#
# ホストからレール電圧は落とせない. 人間が USB ケーブルを抜く. このスクリプトは
# 1試行ぶんの段取りを固定して, 抜いた瞬間に機体がどこまで進んでいたかと,
# 再起動後にフラッシュに何が残ったかを, 毎回同じ手順で記録する.
#
#   1. E13CHK    直前の試行で何が残ったかを判定する (試行1では初期状態)
#   2. E13PWRINIT 前回の残骸を消す
#   3. E13PWR    コミットループ開始. W(書き始め) C(閉じた) J(ジャーナル更新) を出し続ける
#   4. 人間がケーブルを抜く -> ポートが消えるので, 直前に見えていた行を記録
#   5. 人間が挿し直す -> ポートが戻るのを待って次の試行へ
#
# 「抜く」を人間がやる以上, 抜くタイミングは書き込み窓に対して無作為になる.
# 意図的に書き込み中を狙わせない (狙うと選択バイアスが入る). 画面には
# W/C/J が流れているが, 表示を見ずに抜いてよい旨を出す.

param(
  [string]$Port = "COM4",
  [int]$Baud = 115200,
  [int]$Bytes = 1024,
  [int]$Trials = 10,
  [string]$Tag = "1k",
  [string]$Out = ""
)

$ErrorActionPreference = "Continue"

$log = New-Object System.Collections.Generic.List[string]
function Say([string]$s) {
  $line = "[{0}] {1}" -f (Get-Date).ToString("HH:mm:ss.fff"), $s
  $log.Add($line) | Out-Null
  Write-Host $line
}
function Rec([string]$s) { $log.Add($s) | Out-Null; Write-Host $s }

# 抜き差しで COM 番号が変わることがあるので, CP210x を名前で見つけ直す.
function Find-Port([string]$fallback) {
  try {
    $d = Get-CimInstance Win32_PnPEntity -ErrorAction Stop |
         Where-Object { $_.Name -match 'CP210x.*\((COM\d+)\)' } | Select-Object -First 1
    if ($d -and $d.Name -match '\((COM\d+)\)') { return $Matches[1] }
  } catch { }
  return $fallback
}

function Open-Port([string]$p, [int]$tries = 40) {
  for ($i = 1; $i -le $tries; $i++) {
    try {
      $s = New-Object System.IO.Ports.SerialPort $p, $Baud, 'None', 8, 'One'
      $s.ReadTimeout = 800
      $s.WriteTimeout = 2000
      $s.DtrEnable = $false
      $s.RtsEnable = $false
      $s.Open()
      return $s
    } catch { Start-Sleep -Milliseconds 500 }
  }
  return $null
}

# コマンドを送って End マーカまで読む. 読めた行は全部ログに残す.
function Invoke-Cmd($sp, [string]$cmd, [string]$endMark, [int]$timeoutSec = 30) {
  try { $sp.DiscardInBuffer() } catch { }
  $sp.Write("$cmd`n")
  $deadline = (Get-Date).AddSeconds($timeoutSec)
  while ((Get-Date) -lt $deadline) {
    try { $l = $sp.ReadLine().TrimEnd([char]13) }
    catch [System.TimeoutException] { continue }
    catch { return $false }
    if ($l -eq "") { continue }
    Rec $l
    if ($l -like "*$endMark*") { return $true }
  }
  return $false
}

Say "=== E13 power-cut arm: tag=$Tag bytes=$Bytes trials=$Trials ==="
Write-Host ""
Write-Host "  手順: 画面が「PULL NOW」になったら Spresense の USB ケーブルを抜く." -ForegroundColor Cyan
Write-Host "        表示は見ずに, 好きなタイミングで抜いてよい." -ForegroundColor Cyan
Write-Host "        「PLUG BACK IN」が出たら挿し直す." -ForegroundColor Cyan
Write-Host ""

for ($t = 1; $t -le $Trials; $t++) {
  $Port = Find-Port $Port
  Say "---- TRIAL $t/$Trials (port=$Port) ----"

  $sp = Open-Port $Port
  if ($null -eq $sp) { Say "ABORT cannot open $Port"; break }

  # 1. 直前の試行の残骸を判定
  Rec "#TRIALCHK $t"
  [void](Invoke-Cmd $sp "E13CHK" "#E13CHK_END" 30)

  # 2. 初期化
  [void](Invoke-Cmd $sp "E13PWRINIT" "#E13PWRINIT_END" 30)

  # 3. コミットループ開始
  try { $sp.DiscardInBuffer() } catch { }
  $sp.Write("E13PWR $Bytes`n")
  Say "PWR loop started (bytes=$Bytes)"

  Write-Host ""
  Write-Host "  >>>>>>>>>>  PULL NOW  (ケーブルを抜いてください)  <<<<<<<<<<" -ForegroundColor Red
  Write-Host ""
  [Console]::Beep(1200, 250)

  # 4. 抜かれるまで読む. 抜かれると読みが例外になる.
  $lastLines = New-Object System.Collections.Generic.Queue[string]
  $died = $false
  $deadline = (Get-Date).AddSeconds(180)
  while ((Get-Date) -lt $deadline) {
    try { $l = $sp.ReadLine().TrimEnd([char]13) }
    catch [System.TimeoutException] { if (-not $sp.IsOpen) { $died = $true; break }; continue }
    catch { $died = $true; break }
    if ($l -eq "") { continue }
    $lastLines.Enqueue($l) | Out-Null
    while ($lastLines.Count -gt 6) { [void]$lastLines.Dequeue() }
  }
  try { $sp.Close() } catch { }
  if (-not $died) { Say "WARNING trial $t timed out without a cut" }

  $tail = @($lastLines.ToArray())
  Rec ("#LASTSEEN " + ($tail -join " | "))
  # 最後に見えたのが W なら書き込み中, C なら閉じた直後, J ならジャーナル済み.
  $phase = "unknown"
  if ($tail.Count -gt 0) {
    $lastTok = $tail[$tail.Count - 1]
    if ($lastTok -match '^W (\d+)') { $phase = "in_write" }
    elseif ($lastTok -match '^C (\d+)') { $phase = "after_close" }
    elseif ($lastTok -match '^J (\d+)') { $phase = "after_journal" }
  }
  Rec "#LASTPHASE $phase"

  # 5. 挿し直しを待つ
  Write-Host ""
  Write-Host "  >>>>>>>>>>  PLUG BACK IN  (挿し直してください)  <<<<<<<<<<" -ForegroundColor Green
  Write-Host ""
  [Console]::Beep(660, 250)
  $back = $false
  $deadline = (Get-Date).AddSeconds(300)
  while ((Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 700
    $p = Find-Port $Port
    if ([System.IO.Ports.SerialPort]::getportnames() -contains $p) { $Port = $p; $back = $true; break }
  }
  if (-not $back) { Say "ABORT port never came back"; break }
  Start-Sleep -Seconds 3
  Say "port back on $Port"
}

# 最後の試行の残骸も判定する
$Port = Find-Port $Port
$sp = Open-Port $Port
if ($null -ne $sp) {
  Rec "#TRIALCHK final"
  [void](Invoke-Cmd $sp "E13CHK" "#E13CHK_END" 30)
  try { $sp.Close() } catch { }
}

Say "=== done ==="
if ($Out -ne "") {
  $log | Out-File -FilePath $Out -Encoding utf8
  Write-Host "[pwr] wrote $($log.Count) lines -> $Out"
}
Write-Host ""
Write-Host "このウィンドウは閉じてかまいません。" -ForegroundColor Cyan
Start-Sleep -Seconds 5
