# E9 -- 実リンク上の store-and-forward を測る (QLinkStore と対).
#
# 「不通」はホスト側が**実際に読むのをやめる**ことで作る. そうすると
# ドライバの受信バッファが埋まり, USB-CDC のフロー制御が効いて実機側の
# availableForWrite() が下がり, 送信が失敗し, 有界キューが伸びて, あふれた分が
# 落ちる. モデルでは「不通率」を外から与えるが, ここでは連鎖が実際に起きる.
#
# 受信バッファを小さくしておかないと OS 側が黙って数 KB 飲んでしまい,
# バックプレッシャが実機まで届かない.
param(
  [string]$Port = "COM3",
  [int]$Baud = 115200,
  [int]$Qmax = 16,
  [int]$N = 300,
  [int]$PeriodMs = 5,
  [int]$BlackoutMs = 400,
  [int]$BlackoutEvery = 50,
  [string]$Out = ""
)

$ErrorActionPreference = "Stop"
$sp = $null
for ($i = 1; $i -le 20; $i++) {
  try {
    $sp = New-Object System.IO.Ports.SerialPort $Port, $Baud, 'None', 8, 'One'
    $sp.ReadTimeout = 3000
    $sp.WriteTimeout = 3000
    $sp.DtrEnable = $false
    $sp.RtsEnable = $false
    $sp.ReadBufferSize = 256          # 小さくしてバックプレッシャを実機まで届かせる
    $sp.Open()
    break
  } catch { $sp = $null; Start-Sleep -Milliseconds 700 }
}
if ($null -eq $sp -or -not $sp.IsOpen) { Write-Host "[e9] cannot open $Port"; exit 2 }

Start-Sleep -Milliseconds 400
try { $sp.DiscardInBuffer() } catch { }

$cmd = "E9 $Qmax $N $PeriodMs $BlackoutMs $BlackoutEvery`n"
$sp.Write($cmd)
Write-Host "[e9] sent: $($cmd.Trim())"

$lines = New-Object System.Collections.Generic.List[string]
$received = 0
$sinceBlackout = 0
$blackouts = 0
$deadline = (Get-Date).AddSeconds(180)
$started = $false
$done = $false

while (-not $done -and (Get-Date) -lt $deadline) {
  try {
    $l = $sp.ReadLine().TrimEnd([char]13)
  } catch [System.TimeoutException] {
    continue
  } catch {
    break
  }
  if ($l -like "*#E9_BEGIN*") { $started = $true }
  if (-not $started) { continue }
  $lines.Add($l)
  if ($l.StartsWith("R ")) {
    $received++
    $sinceBlackout++
    if ($BlackoutEvery -gt 0 -and $sinceBlackout -ge $BlackoutEvery) {
      # 不通区間: 読むのをやめる. 実機側の送信が詰まるのを待つ.
      $sinceBlackout = 0
      $blackouts++
      Start-Sleep -Milliseconds $BlackoutMs
    }
  }
  if ($l -like "*#E9_END*") { $done = $true }
}

$lines.Add("host_received=$received")
$lines.Add("host_blackouts=$blackouts")
$lines.Add("host_blackout_ms=$BlackoutMs")
$lines.Add("host_blackout_every=$BlackoutEvery")
try { $sp.Close() } catch { }

if ($Out -ne "") {
  $lines | Out-File -FilePath $Out -Encoding utf8
  Write-Host "[e9] wrote $($lines.Count) lines -> $Out"
}
Write-Host "[e9] received=$received blackouts=$blackouts done=$done"
if (-not $done) { exit 1 }
exit 0
