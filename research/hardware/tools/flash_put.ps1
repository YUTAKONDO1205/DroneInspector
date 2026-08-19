# ホストのファイルを Spresense の SPI-Flash に書き込む (QFlashLoad と対).
#
# チャンクごとに実機の "OK <n>" を待つ. 待たずに送ると USB-CDC のほうが
# フラッシュ書き込みより速いので, 静かに壊れたファイルができる.
# 最後に実機側が読み返した CRC32 とホスト側の CRC32 を突き合わせる.
param(
  [Parameter(Mandatory = $true)][string]$Path,
  [string]$Name = "",
  [string]$Port = "COM3",
  [int]$Baud = 115200,
  [int]$Chunk = 4096,
  [string]$ExpectedCrc = ""    # zlib.crc32 hex, uppercase, no 0x. Computed by the caller.
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path $Path)) { Write-Host "[put] no such file: $Path"; exit 2 }
if ($Name -eq "") { $Name = Split-Path $Path -Leaf }

$bytes = [System.IO.File]::ReadAllBytes($Path)
$size = $bytes.Length

# CRC32 はホスト側では計算しない: PowerShell 5.1 の uint32 演算は -bxor で
# int64 に昇格して静かに壊れる. 呼び出し側 (python: zlib.crc32) の値を受け取り,
# 実機が読み返した CRC と突き合わせるだけにする.
Write-Host ("[put] {0} -> {1}  {2:N0} bytes  expected crc32={3}" -f $Path, $Name, $size, $ExpectedCrc)

$sp = $null
for ($i = 1; $i -le 20; $i++) {
  try {
    $sp = New-Object System.IO.Ports.SerialPort $Port, $Baud, 'None', 8, 'One'
    $sp.ReadTimeout = 30000
    $sp.WriteTimeout = 30000
    $sp.DtrEnable = $false
    $sp.RtsEnable = $false
    $sp.WriteBufferSize = 65536
    $sp.Open()
    break
  } catch { $sp = $null; Start-Sleep -Milliseconds 750 }
}
if ($null -eq $sp -or -not $sp.IsOpen) { Write-Host "[put] cannot open $Port"; exit 2 }

Start-Sleep -Milliseconds 300
try { $sp.DiscardInBuffer() } catch { }

$sp.Write("PUT $Name $size`n")

# ACK を待つ
$deadline = (Get-Date).AddSeconds(30)
$acked = $false
while (-not $acked -and (Get-Date) -lt $deadline) {
  try {
    $l = $sp.ReadLine().TrimEnd([char]13)
    if ($l -like "ACK*") { $acked = $true; Write-Host "[put] $l" }
    elseif ($l -like "ERR*") { Write-Host "[put] device: $l"; $sp.Close(); exit 3 }
  } catch [System.TimeoutException] { }
}
if (-not $acked) { Write-Host "[put] no ACK"; $sp.Close(); exit 3 }

$off = 0
$n = 0
$t0 = Get-Date
while ($off -lt $size) {
  $len = [Math]::Min($Chunk, $size - $off)
  $sp.Write($bytes, $off, $len)
  $off += $len
  $n++
  # フロー制御: このチャンクの OK を待ってから次を送る
  $got = $false
  $cd = (Get-Date).AddSeconds(30)
  while (-not $got -and (Get-Date) -lt $cd) {
    try {
      $l = $sp.ReadLine().TrimEnd([char]13)
      if ($l -like "OK *") { $got = $true }
      elseif ($l -like "ERR*") { Write-Host "[put] device: $l"; $sp.Close(); exit 4 }
    } catch [System.TimeoutException] { }
  }
  if (-not $got) { Write-Host "[put] no OK after chunk $n"; $sp.Close(); exit 4 }
  if ($n % 64 -eq 0) {
    $pct = [int](100 * $off / $size)
    $el = ((Get-Date) - $t0).TotalSeconds
    Write-Host ("[put] {0,3}%  {1:N0}/{2:N0} B  {3:N1} KB/s" -f $pct, $off, $size, ($off / 1024 / [Math]::Max($el, 0.001)))
  }
}

# DONE と読み返し CRC
$devCrc = ""
$readbackCrc = ""
$deadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $deadline) {
  try {
    $l = $sp.ReadLine().TrimEnd([char]13)
    Write-Host "[dev] $l"
    if ($l -like "DONE *") { $devCrc = ($l -split ' ')[3] }
    if ($l -like "CRCOF *") { $readbackCrc = ($l -split ' ')[3]; break }
    if ($l -like "ERR*") { $sp.Close(); exit 5 }
  } catch [System.TimeoutException] { break }
}
$sp.Close()

if ($ExpectedCrc -eq "") {
  Write-Host "[put] no ExpectedCrc given; device readback crc=$readbackCrc (write=$devCrc)"
  exit 0
}
$want = $ExpectedCrc.TrimStart('0').ToUpper()
$got = $readbackCrc.TrimStart('0').ToUpper()
if ($got -ne $want) {
  Write-Host "[put] CRC MISMATCH: expected=$want device_readback=$got (write=$devCrc)"
  exit 6
}
Write-Host "[put] OK, device readback CRC matches host ($ExpectedCrc)"
exit 0
