# E14 のホスト側. QOperator が出す ALERT に対して遠隔解除コマンドを送る.
#
# 2 モード:
#   -Mode inject   ラッチを解除**してはならない**入力を先に注入してから正規コマンドを送る.
#                  機械側の往復遅れと拒否の内訳を測る. 人手不要.
#   -Mode operator 人間に通知して, キー入力を待ってから正規コマンドを送る.
#                  通知 -> 人間の反応 -> コマンド -> 解除, の各区間を測る.
#
# operator モードは実コンソール (stdin) が要る. 別ウィンドウで起動すること.

param(
  [string]$Port = "COM4",
  [int]$Baud = 115200,
  [int]$Trials = 20,
  [int]$HoldMs = 60000,
  [ValidateSet("inject", "operator")][string]$Mode = "inject",
  [string]$Out = ""
)

$ErrorActionPreference = "Stop"

# PowerShell 5.1 は uint32 の算術で符号に落ちるので int64 で回して最後に畳む.
# 値は zlib.crc32 と一致することを確認済み (poly 0xEDB88320, init/final FFFFFFFF).
function Get-Crc32([string]$s) {
  [int64]$crc = 0xFFFFFFFFL
  foreach ($b in [System.Text.Encoding]::ASCII.GetBytes($s)) {
    $crc = $crc -bxor [int64]$b
    for ($k = 0; $k -lt 8; $k++) {
      if ($crc -band 1L) { $crc = (($crc -shr 1) -band 0x7FFFFFFFL) -bxor 0xEDB88320L }
      else { $crc = ($crc -shr 1) -band 0x7FFFFFFFL }
    }
  }
  return [int64](($crc -bxor 0xFFFFFFFFL) -band 0xFFFFFFFFL)
}

# 機体が受理する正規形と1文字も違わない文字列で CRC を作る.
function New-OpClr([int64]$id, [int64]$nonce) {
  $canon = "OPCLR {0} {1:x8}" -f $id, $nonce
  $crc = Get-Crc32 $canon
  return ("{0} {1:x8}" -f $canon, $crc)
}

$log = New-Object System.Collections.Generic.List[string]
function Say([string]$s) {
  $t = (Get-Date).ToString("HH:mm:ss.fff")
  $line = "[$t] $s"
  $log.Add($line) | Out-Null
  Write-Host $line
}

$sp = $null
for ($i = 1; $i -le 30; $i++) {
  try {
    $sp = New-Object System.IO.Ports.SerialPort $Port, $Baud, 'None', 8, 'One'
    $sp.ReadTimeout = 500
    $sp.WriteTimeout = 3000
    $sp.DtrEnable = $false
    $sp.RtsEnable = $false
    $sp.Open()
    break
  } catch { $sp = $null; Start-Sleep -Milliseconds 400 }
}
if ($null -eq $sp -or -not $sp.IsOpen) { Write-Host "[op] cannot open $Port"; exit 2 }

Start-Sleep -Milliseconds 500
try { $sp.DiscardInBuffer() } catch { }
$sp.Write("E14 $Trials $HoldMs`n")
Say "SENT E14 $Trials $HoldMs (mode=$Mode)"

$prevValid = $null          # 直前の試行で受理された正規コマンド (リプレイ注入に使う)
$done = $false
$deadline = (Get-Date).AddSeconds([Math]::Max(1800, $Trials * ($HoldMs / 1000 + 20)))

while (-not $done -and (Get-Date) -lt $deadline) {
  $l = $null
  try { $l = $sp.ReadLine().TrimEnd([char]13) }
  catch [System.TimeoutException] { continue }
  catch { break }
  if ($null -eq $l -or $l -eq "") { continue }
  $log.Add($l) | Out-Null
  Write-Host $l
  if ($l -like "*#E14_END*") { $done = $true; break }

  if ($l -match '^ALERT id=(\d+) nonce=([0-9a-fA-F]+) ms=(\d+)') {
    $id = [int64]$Matches[1]
    $nonce = [Convert]::ToInt64($Matches[2], 16)
    $tAlertHost = Get-Date
    $valid = New-OpClr $id $nonce

    if ($Mode -eq "inject") {
      # --- 解除してはならない入力 ---
      # 1) 行として壊れている
      $sp.Write("XXQZ not-a-command`n"); Start-Sleep -Milliseconds 120
      # 2) 整合値が違う (回線の化けに相当)
      $sp.Write(("OPCLR {0} {1:x8} deadbeef`n" -f $id, $nonce)); Start-Sleep -Milliseconds 120
      # 3) 宛先が違う (別の機体・別の試行あて)
      $sp.Write((New-OpClr ($id + 999) $nonce) + "`n"); Start-Sleep -Milliseconds 120
      # 4) nonce が違う (発行されていない解除権)
      $sp.Write((New-OpClr $id ($nonce -bxor 1L)) + "`n"); Start-Sleep -Milliseconds 120
      # 5) 直前の試行で実際に受理された正規コマンドの再送 (リプレイ)
      if ($null -ne $prevValid) { $sp.Write($prevValid + "`n"); Start-Sleep -Milliseconds 120 }

      $tSend = Get-Date
      $sp.Write($valid + "`n")
      Say ("INJECTED 4-5 bad commands, then valid for id=$id")
      Say ("HOST t_send_offset_ms=" + [int]((New-TimeSpan $tAlertHost $tSend).TotalMilliseconds))
    } else {
      [Console]::Beep(880, 200)
      Write-Host ""
      Write-Host "==============================================================" -ForegroundColor Yellow
      Write-Host ("  ESCALATION  id=$id  --- 機体は安全ラッチで停止しています") -ForegroundColor Yellow
      Write-Host ("  解除するなら何かキーを押してください") -ForegroundColor Yellow
      Write-Host "==============================================================" -ForegroundColor Yellow
      $tPrompt = Get-Date
      [void][Console]::ReadKey($true)
      $tKey = Get-Date
      $sp.Write($valid + "`n")
      $tSend = Get-Date
      $rtMs = [int]((New-TimeSpan $tPrompt $tKey).TotalMilliseconds)
      Say ("OPERATOR id=$id human_response_ms=$rtMs")
      Say ("HOST t_send_offset_ms=" + [int]((New-TimeSpan $tAlertHost $tSend).TotalMilliseconds))
    }
    $prevValid = $valid
  }
}

try { $sp.Close() } catch { }
if ($Out -ne "") {
  $log | Out-File -FilePath $Out -Encoding utf8
  Write-Host "[op] wrote $($log.Count) lines -> $Out"
}
if (-not $done) { Write-Host "[op] WARNING: #E14_END not seen"; exit 1 }
exit 0
