# Spresense (COM3) のシリアル出力を終端マーカまで読んでファイルに落とす.
#
# 実機を再起動させてから読む: 既に走り終えた後に開くと setup() の出力を取り逃がす.
# DTR トグルでリセットがかかるので, 開いた直後から捕まえられる.
#
# 書き込み直後は USB-CDC が再列挙中でポートが一瞬使えない. 開けるまでリトライする.
param(
  [string]$Port = "COM3",
  [int]$Baud = 115200,
  [string]$Out = "",
  [string]$EndMarker = "#QPARITY_END",
  [string]$BeginMarker = "#QPARITY_BEGIN",
  [int]$TimeoutSec = 120,
  [int]$OpenRetries = 20,
  [string]$Trigger = "",
  [string]$WaitFor = ""
)

$sp = $null
for ($i = 1; $i -le $OpenRetries; $i++) {
  try {
    $sp = New-Object System.IO.Ports.SerialPort $Port, $Baud, 'None', 8, 'One'
    $sp.ReadTimeout = 2000
    $sp.DtrEnable = $false
    $sp.RtsEnable = $false
    $sp.Open()
    break
  } catch {
    $sp = $null
    Write-Host "[read_serial] open attempt $i/$OpenRetries failed: $($_.Exception.Message.Trim())"
    Start-Sleep -Milliseconds 750
  }
}

if ($null -eq $sp -or -not $sp.IsOpen) {
  Write-Host "[read_serial] ERROR: could not open $Port"
  exit 2
}

# リセットをかけてから読み始める
$sp.DtrEnable = $true
Start-Sleep -Milliseconds 120
$sp.DtrEnable = $false
try { $sp.DiscardInBuffer() } catch { }

# トリガ方式のスケッチは "送るまで走らない". WaitFor で準備完了を確認してから送る.
if ($Trigger -ne "") {
  if ($WaitFor -ne "") {
    $tDeadline = (Get-Date).AddSeconds(30)
    $seen = $false
    while (-not $seen -and (Get-Date) -lt $tDeadline) {
      try {
        $l = $sp.ReadLine().TrimEnd([char]13)
        if ($l -like "*$WaitFor*") { $seen = $true }
      } catch [System.TimeoutException] { }
    }
    if (-not $seen) { Write-Host "[read_serial] WARNING: '$WaitFor' not seen; sending trigger anyway" }
  }
  $sp.Write($Trigger)
  Write-Host "[read_serial] sent trigger '$Trigger'"
}

$lines = New-Object System.Collections.Generic.List[string]
$deadline = (Get-Date).AddSeconds($TimeoutSec)
$done = $false
$fatal = $false

while (-not $done -and -not $fatal -and (Get-Date) -lt $deadline) {
  if (-not $sp.IsOpen) { $fatal = $true; break }
  try {
    $line = $sp.ReadLine().TrimEnd([char]13)
    # 途中から開くと不完全なブロックを掴む. BEGIN を見るまで捨てて同期する.
    if ($lines.Count -eq 0 -and $BeginMarker -ne "" -and $line -notlike "*$BeginMarker*") {
      continue
    }
    $lines.Add($line)
    Write-Host $line
    if ($line -like "*$EndMarker*") { $done = $true }
  } catch [System.TimeoutException] {
    # 何も来ない間は待つだけ. deadline で抜ける.
  } catch {
    Write-Host "[read_serial] fatal read error: $($_.Exception.Message.Trim())"
    $fatal = $true
  }
}

try { $sp.Close() } catch { }

if ($Out -ne "" -and $lines.Count -gt 0) {
  $lines | Out-File -FilePath $Out -Encoding utf8
  Write-Host "[read_serial] wrote $($lines.Count) lines -> $Out"
}

if (-not $done) {
  Write-Host "[read_serial] WARNING: end marker '$EndMarker' not seen (lines=$($lines.Count))"
  exit 1
}
exit 0
