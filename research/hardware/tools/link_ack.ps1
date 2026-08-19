# E9A -- 受信側 ACK つき store-and-forward を, 本物のリンク断込みで測る.
#
# 受け取った1件ごとに "A <id>" を返す. 実機は ACK を見るまで先頭を落とさない.
# 断はポートを閉じて作る (読むのをやめるだけでは実機まで届かないことを
# link_disconnect.ps1 で確かめてある).
param(
  [string]$Port = "COM3",
  [int]$Baud = 115200,
  [int]$Qmax = 2048,
  [int]$N = 3000,
  [int]$PeriodMs = 2,
  [int]$AckTimeoutMs = 300,
  [int]$OpenMs = 1500,
  [int]$ClosedMs = 2500,
  [int]$Cycles = 2,
  [string]$Out = ""
)

$ErrorActionPreference = "Stop"

function Open-Port {
  param([string]$P, [int]$B)
  for ($i = 1; $i -le 40; $i++) {
    try {
      $s = New-Object System.IO.Ports.SerialPort $P, $B, 'None', 8, 'One'
      $s.ReadTimeout = 400
      $s.WriteTimeout = 2000
      $s.DtrEnable = $false
      $s.RtsEnable = $false
      $s.Open()
      return $s
    } catch { Start-Sleep -Milliseconds 250 }
  }
  return $null
}

$sp = Open-Port $Port $Baud
if ($null -eq $sp) { Write-Host "[ack] cannot open $Port"; exit 2 }
Start-Sleep -Milliseconds 300
try { $sp.DiscardInBuffer() } catch { }

$sp.Write("E9A $Qmax $N $PeriodMs $AckTimeoutMs`n")
Write-Host "[ack] sent E9A $Qmax $N $PeriodMs $AckTimeoutMs"

$lines = New-Object System.Collections.Generic.List[string]
$ids = New-Object 'System.Collections.Generic.HashSet[int]'
$dupes = 0
$done = $false
$closed = 0
$deadline = (Get-Date).AddSeconds(180)

# 最初の OpenMs は素通し, その後 Cycles 回だけ断を入れる
$phase = 0
$phaseEnd = (Get-Date).AddMilliseconds($OpenMs)

while (-not $done -and (Get-Date) -lt $deadline) {
  if ($closed -lt $Cycles -and (Get-Date) -ge $phaseEnd) {
    try { $sp.Close() } catch { }
    $closed++
    Write-Host "[ack] link DOWN ($closed/$Cycles) for $ClosedMs ms"
    Start-Sleep -Milliseconds $ClosedMs
    $sp = Open-Port $Port $Baud
    if ($null -eq $sp) { Write-Host "[ack] reopen failed"; break }
    Write-Host "[ack] link UP"
    $phaseEnd = (Get-Date).AddMilliseconds($OpenMs)
  }
  try {
    $l = $sp.ReadLine().TrimEnd([char]13)
  } catch [System.TimeoutException] { continue } catch { continue }

  $lines.Add($l)
  if ($l.StartsWith("R ")) {
    $parts = $l.Split(' ')
    if ($parts.Length -ge 2) {
      $id = 0
      if ([int]::TryParse($parts[1], [ref]$id)) {
        if (-not $ids.Add($id)) { $dupes++ }
        try { $sp.Write("A $id`n") } catch { }
      }
    }
  }
  if ($l -like "*#E9A_END*") { $done = $true }
}

$lines.Add("host_unique_ids=$($ids.Count)")
$lines.Add("host_duplicate_deliveries=$dupes")
$lines.Add("host_link_down_cycles=$closed")
$lines.Add("host_closed_ms=$ClosedMs")
$lines.Add("host_open_ms=$OpenMs")
try { $sp.Close() } catch { }

if ($Out -ne "") { $lines | Out-File -FilePath $Out -Encoding utf8 }
Write-Host "[ack] unique=$($ids.Count) dupes=$dupes downs=$closed done=$done"
exit 0
