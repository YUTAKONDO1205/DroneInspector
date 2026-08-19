# Spresense スケッチをビルドして COM3 に書き込む.
#
# Arduino IDE の GUI を開かずに CLI だけで完結させる. IDE 同梱の arduino-cli を使う
# ので, ボード定義 (SPRESENSE core 3.4.5) とツールチェーンは IDE と同一.
#
# Memory は既定 768 KB ではなく **1536 KB** を明示する. 機上推論の作業領域は
# MainCore の SRAM 割当そのものなので, ここを既定のままにすると測っているものが
# 変わる.
param(
  [Parameter(Mandatory = $true)][string]$Sketch,
  [string]$Port = "COM3",
  [int]$Memory = 1536,
  [switch]$CompileOnly
)

$ErrorActionPreference = "Stop"
$cli = "$env:LOCALAPPDATA\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe"
if (-not (Test-Path $cli)) { Write-Host "[flash] arduino-cli not found: $cli"; exit 2 }
if (-not (Test-Path $Sketch)) { Write-Host "[flash] sketch not found: $Sketch"; exit 2 }

$fqbn = "SPRESENSE:spresense:spresense:Core=Main,Memory=$Memory,Debug=Disabled,UploadSpeed=115200"
$buildDir = Join-Path $env:TEMP ("spr_build_" + (Split-Path $Sketch -Leaf))

Write-Host "[flash] compiling $Sketch (Memory=$Memory KB)"
& $cli compile --fqbn $fqbn --build-path $buildDir --warnings none $Sketch
if ($LASTEXITCODE -ne 0) { Write-Host "[flash] COMPILE FAILED"; exit 3 }

# サイズを出す. 「入った」を暗黙にせず毎回記録する.
$elf = Get-ChildItem $buildDir -Filter "*.elf" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($elf) {
  $sizeExe = "$env:LOCALAPPDATA\Arduino15\packages\SPRESENSE\tools\gcc-arm-none-eabi\9.2.1\windows\bin\arm-none-eabi-size.exe"
  if (Test-Path $sizeExe) { & $sizeExe $elf.FullName }
}

if ($CompileOnly) { Write-Host "[flash] compile-only, done"; exit 0 }

Write-Host "[flash] uploading to $Port"
& $cli upload -p $Port --fqbn $fqbn --input-dir $buildDir $Sketch
if ($LASTEXITCODE -ne 0) { Write-Host "[flash] UPLOAD FAILED"; exit 4 }

Write-Host "[flash] ok"
exit 0
