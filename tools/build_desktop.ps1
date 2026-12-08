param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
Push-Location $projectRoot
try {
    & $Python -m pip install -r requirements-desktop.txt
    if ($LASTEXITCODE -ne 0) { throw 'Desktop dependencies failed to install' }
    $bundleArgs = @('-m','PyInstaller','--noconfirm','--clean','--onefile','--windowed','--name','GateCar','--paths','threewheel',
        '--collect-all','webview','--hidden-import','integrations.unified','--hidden-import','simulation',
        '--hidden-import','threewheel.server')
    foreach ($asset in @('threewheel/assets','threewheel/vendor','threewheel/data','threewheel/sdk','threewheel/examples','gatecar_plugins/web','control_src','sdk','examples','web/assets')) {
        $bundleArgs += @('--add-data',($asset+';'+$asset))
    }
    foreach ($asset in @('core_bridge.c','room_track.json')) { $bundleArgs += @('--add-data',($asset+';.')) }
    Get-ChildItem -LiteralPath 'threewheel' -File | Where-Object { $_.Extension -in '.js','.css','.html','.md' -or $_.Name -eq 'example_controller.py' } | ForEach-Object {
        $bundleArgs += @('--add-data',($_.FullName+';threewheel'))
    }
    $bundleArgs += 'desktop.py'
    & $Python @bundleArgs
    if ($LASTEXITCODE -ne 0) { throw 'EXE build failed' }
    Write-Host "Built $projectRoot\dist\GateCar.exe"
} finally { Pop-Location }
