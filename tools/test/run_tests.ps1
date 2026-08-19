# DroneInspector ホスト側テスト
#
# 監督制御と品質ゲートは実機ライブラリに依存しない純粋なロジックなので、
# ホストでビルドして走らせられる。カメラ・SD・BLE はここでは扱わない。
#
# 使い方 (リポジトリのルートから):
#   pwsh tools/test/run_tests.ps1
#
# 必要なもの:
#   - MSVC (cl.exe) または g++
#   - Python 3 (q の参照値を作るため)

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$testDir = Join-Path $root 'tools\test'
$buildDir = Join-Path $testDir '_build'

if (-not (Test-Path $buildDir)) {
    New-Item -ItemType Directory -Path $buildDir | Out-Null
}

# --- 1. ホスト参照値 -------------------------------------------------------
$refPath = Join-Path $buildDir 'q_reference.txt'
Write-Host '[1/3] generating host reference values for q ...'
& python (Join-Path $testDir 'q_reference.py') | Set-Content -Path $refPath -Encoding ascii

# --- 2. ビルド -------------------------------------------------------------
$sources = @(
    (Join-Path $testDir 'test_supervisor.cpp'),
    (Join-Path $root 'src\modules\quality\quality_module.cpp'),
    (Join-Path $root 'src\modules\supervisor\supervisor_module.cpp'),
    (Join-Path $testDir 'stub\stub.cpp')
)
$stubInclude = Join-Path $testDir 'stub'
$exe = Join-Path $buildDir 'test_supervisor.exe'

Write-Host '[2/3] building ...'

$gpp = Get-Command g++ -ErrorAction SilentlyContinue
if ($null -ne $gpp) {
    & g++ -std=c++14 -Wall -Wextra -I $stubInclude -o $exe @sources
    if ($LASTEXITCODE -ne 0) { throw 'g++ build failed' }
}
else {
    # MSVC。vcvars を通してから cl を呼ぶ必要があるので .bat 経由で叩く。
    # Visual Studio は複数世代が同居しうる。cl.exe を実際に持っている
    # インストールだけを候補にする。ランチャだけ残った古い世代を掴むと
    # vcvars は通るのに cl が見つからない、という分かりにくい失敗になる。
    $vcvarsGlob = 'C:\Program Files*\Microsoft Visual Studio\*\*\VC\Auxiliary\Build\vcvars64.bat'
    $vcvars = Get-ChildItem $vcvarsGlob -ErrorAction SilentlyContinue |
        Where-Object { Test-Path ($_.FullName -replace 'Auxiliary\\Build\\vcvars64\.bat$', 'Tools\MSVC') } |
        Sort-Object FullName -Descending | Select-Object -First 1
    if ($null -eq $vcvars) { throw 'neither g++ nor a usable MSVC toolchain was found' }

    $bat = Join-Path $buildDir 'build.bat'
    $srcArgs = ($sources | ForEach-Object { '"' + $_ + '"' }) -join ' '
    @(
        '@echo off',
        ('call "' + $vcvars.FullName + '" >nul 2>&1'),
        ('cl /nologo /EHsc /W3 /utf-8 /I "' + $stubInclude + '" /Fe:"' + $exe + '" /Fo:"' + $buildDir + '\\" ' + $srcArgs)
    ) | Set-Content -Path $bat -Encoding ascii

    & cmd /c $bat
    if ($LASTEXITCODE -ne 0) { throw 'MSVC build failed' }
}

# --- 3. 実行 ---------------------------------------------------------------
Write-Host '[3/3] running ...'
Write-Host ''
& $exe $refPath
$code = $LASTEXITCODE

if ($code -ne 0) {
    Write-Host ''
    Write-Host 'TESTS FAILED' -ForegroundColor Red
}
else {
    Write-Host ''
    Write-Host 'ALL TESTS PASSED' -ForegroundColor Green
}
exit $code
