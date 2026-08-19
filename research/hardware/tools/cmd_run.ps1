# QLinkStore に1コマンド送って, 終端マーカまで読み取ってファイルに落とす汎用ランナ.
param(
  [Parameter(Mandatory = $true)][string]$Cmd,
  [Parameter(Mandatory = $true)][string]$Begin,
  [Parameter(Mandatory = $true)][string]$End,
  [string]$Port = "COM3",
  [int]$Baud = 115200,
  [int]$TimeoutSec = 600,
  [string]$Out = ""
)

$ErrorActionPreference = "Stop"
$sp = $null
for ($i = 1; $i -le 30; $i++) {
  try {
    $sp = New-Object System.IO.Ports.SerialPort $Port, $Baud, 'None', 8, 'One'
    $sp.ReadTimeout = 3000
    $sp.WriteTimeout = 3000
    $sp.DtrEnable = $false
    $sp.RtsEnable = $false
    $sp.Open()
    break
  } catch { $sp = $null; Start-Sleep -Milliseconds 400 }
}
if ($null -eq $sp -or -not $sp.IsOpen) { Write-Host "[cmd] cannot open $Port"; exit 2 }

Start-Sleep -Milliseconds 400
try { $sp.DiscardInBuffer() } catch { }
$sp.Write("$Cmd`n")
Write-Host "[cmd] sent: $Cmd"

$lines = New-Object System.Collections.Generic.List[string]
$started = $false
$done = $false
$deadline = (Get-Date).AddSeconds($TimeoutSec)
while (-not $done -and (Get-Date) -lt $deadline) {
  try { $l = $sp.ReadLine().TrimEnd([char]13) }
  catch [System.TimeoutException] { continue }
  catch { break }
  if ($l -like "*$Begin*") { $started = $true }
  if (-not $started) { continue }
  $lines.Add($l)
  Write-Host $l
  if ($l -like "*$End*") { $done = $true }
}
try { $sp.Close() } catch { }

if ($Out -ne "" -and $lines.Count -gt 0) {
  $lines | Out-File -FilePath $Out -Encoding utf8
  Write-Host "[cmd] wrote $($lines.Count) lines -> $Out"
}
if (-not $done) { Write-Host "[cmd] WARNING: end marker '$End' not seen"; exit 1 }
exit 0
