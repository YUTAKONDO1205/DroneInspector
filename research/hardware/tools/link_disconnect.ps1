# E9 補助 -- ホストが**ポートを閉じる**ことで本物のリンク断を作れるか調べる.
#
# 読むのをやめるだけでは実機まで背圧が届かなかった (4 秒の停止でも
# deferred=0). USB-CDC の送信側が実際に詰まるのは, ホストが接続を落とした
# ときだけかもしれない. それを確かめる. 確かめずに「不通を作った」とは書かない.
param(
  [string]$Port = "COM3",
  [int]$Baud = 115200,
  [int]$Qmax = 16,
  [int]$N = 4000,
  [int]$PeriodMs = 2,
  [int]$OpenMs = 1000,
  [int]$ClosedMs = 3000,
  [string]$Out = ""
)

$ErrorActionPreference = "Stop"

function Open-Port {
  param([string]$P, [int]$B)
  for ($i = 1; $i -le 30; $i++) {
    try {
      $s = New-Object System.IO.Ports.SerialPort $P, $B, 'None', 8, 'One'
      $s.ReadTimeout = 1500
      $s.WriteTimeout = 2000
      $s.DtrEnable = $false
      $s.RtsEnable = $false
      $s.Open()
      return $s
    } catch { Start-Sleep -Milliseconds 300 }
  }
  return $null
}

$sp = Open-Port $Port $Baud
if ($null -eq $sp) { Write-Host "[dis] cannot open $Port"; exit 2 }
Start-Sleep -Milliseconds 300
try { $sp.DiscardInBuffer() } catch { }

$sp.Write("E9 $Qmax $N $PeriodMs 0 0`n")
Write-Host "[dis] sent E9 $Qmax $N $PeriodMs"

$lines = New-Object System.Collections.Generic.List[string]
$received = 0
$cycles = 0
$done = $false
$deadline = (Get-Date).AddSeconds(120)

while (-not $done -and (Get-Date) -lt $deadline) {
  # --- link up ---
  $t0 = Get-Date
  while (((Get-Date) - $t0).TotalMilliseconds -lt $OpenMs -and -not $done) {
    try {
      $l = $sp.ReadLine().TrimEnd([char]13)
    } catch [System.TimeoutException] { continue } catch { break }
    $lines.Add($l)
    if ($l.StartsWith("R ")) { $received++ }
    if ($l -like "*#E9_END*") { $done = $true }
  }
  if ($done) { break }

  # --- link down: close the port outright ---
  try { $sp.Close() } catch { }
  $cycles++
  Start-Sleep -Milliseconds $ClosedMs
  $sp = Open-Port $Port $Baud
  if ($null -eq $sp) { Write-Host "[dis] reopen failed"; break }
}

$lines.Add("host_received=$received")
$lines.Add("host_disconnect_cycles=$cycles")
$lines.Add("host_open_ms=$OpenMs")
$lines.Add("host_closed_ms=$ClosedMs")
try { $sp.Close() } catch { }

if ($Out -ne "") { $lines | Out-File -FilePath $Out -Encoding utf8 }
Write-Host "[dis] received=$received disconnect_cycles=$cycles done=$done"
exit 0
