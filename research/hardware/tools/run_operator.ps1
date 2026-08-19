# E14 のオペレータアーム. 人間が被験者になる.
#
# 注入アーム (自動) は済んでいる. こちらで測るのは, 通知が出てから
# 人間が解除するまでの時間である. 意味があるのは絶対値そのものより,
# 監督制御自身の判定遅れ (実機で 227x227 を1枚 275 ms) との比で,
# 「人間を再観測ループの中に置けるか」を決めるのがこの比だから.
#
# やること: 画面が黄色い枠で ESCALATION を出したら, 何かキーを押す. x20.
# 早く押そうと構えなくてよい. 普通に気づいて普通に押してください.

$ErrorActionPreference = "Continue"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$tool = Join-Path $root "_hardware\tools\operator_run.ps1"
$res = Join-Path $root "_hardware\results"

Write-Host ""
Write-Host "###########################################################" -ForegroundColor Cyan
Write-Host "#  E14 operator arm  --  通知が出たら何かキーを押す x 20" -ForegroundColor Cyan
Write-Host "#" -ForegroundColor Cyan
Write-Host "#  黄色い枠で ESCALATION が出る -> 何かキーを押す" -ForegroundColor Cyan
Write-Host "#  1 試行あたり 8 秒くらい. 全部で 5 分ほどです." -ForegroundColor Cyan
Write-Host "#" -ForegroundColor Cyan
Write-Host "#  構えて待たなくてよい. 普通に気づいて普通に押してください." -ForegroundColor Yellow
Write-Host "###########################################################" -ForegroundColor Cyan
Write-Host ""

# 先に必ず書き込み直す.
#
# 理由: ホストがポートを離しても装置は runExperiment() を最後まで回し続ける.
# その状態で次のホストが繋ぐと, 実験の途中から拾ってしまい, 装置側の拒否
# カウンタには前回ぶんが混ざったまま残る (実際に一度そうなった). 再フラッシュ
# は装置を再起動させるので, これが唯一確実なリセットになる. 途中でウィンドウ
# を閉じても, もう一度これを起動すれば常にきれいな 1 回になる.
Write-Host "[reset] 装置を書き込み直しています (30 秒ほど)..." -ForegroundColor DarkGray
# 子プロセスとして完全に隔離して呼ぶ.
#
# arduino-cli は進捗バーを標準エラーへ出す. これを同一ランスペースで `&` 呼び
# 出し + ストリーム統合 (*>) で受けると, PowerShell 5.1 は 1 行ごとに
# ErrorRecord へ包み直す. flash.ps1 は自分で $ErrorActionPreference="Stop" を
# 立てているので, その ErrorRecord が終端エラーになってランチャごと落ちる
# (実際に落ちた). Start-Process ならストリームはファイルへ直接落ちて親の
# エラーストリームを通らないので, 進捗バーが原因で止まることはない.
$flashLog = Join-Path $env:TEMP "e14_flash.txt"
$flashErr = Join-Path $env:TEMP "e14_flash_err.txt"
$pr = Start-Process -FilePath "powershell.exe" -Wait -PassThru -NoNewWindow `
  -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                  (Join-Path $root "_hardware\tools\flash.ps1"),
                  "-Sketch", (Join-Path $root "_hardware\firmware\QOperator"),
                  "-Port", "COM4") `
  -RedirectStandardOutput $flashLog -RedirectStandardError $flashErr
if ($pr.ExitCode -ne 0) {
  Write-Host "[reset] 書き込みに失敗しました (exit $($pr.ExitCode)). ログ: $flashLog" -ForegroundColor Red
  Get-Content $flashLog -ErrorAction SilentlyContinue | Select-Object -Last 8
  Write-Host "何かキーを押すと閉じます"; [void][Console]::ReadKey($true); exit 1
}
Start-Sleep -Seconds 3
Write-Host "[reset] ok" -ForegroundColor DarkGray
Write-Host ""

& $tool -Port COM4 -Trials 20 -HoldMs 60000 -Mode operator -Out (Join-Path $res "e14_operator_raw.txt")

Write-Host ""
Write-Host "=== E14 完了. このウィンドウは閉じてかまいません ===" -ForegroundColor Green
