param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
Push-Location $projectRoot
try {
    & $Python -m pip install -r requirements-desktop.txt
    if ($LASTEXITCODE -ne 0) { throw 'Desktop dependencies failed to install' }
    if ($env:GITHUB_REF_TYPE -eq 'tag' -and $env:GITHUB_REF_NAME -like 'v*') {
        & $Python -c "import sys; sys.path.insert(0,'threewheel'); from workspace_controller import find_compiler; assert find_compiler(), 'Formal releases require a C/C++ compiler for executable and installer verification'"
        if ($LASTEXITCODE -ne 0) { throw 'Release compiler is required' }
    }
    $bundleArgs = @('-m','PyInstaller','--noconfirm','--clean','--onefile','--windowed','--name','GateCar','--paths','threewheel',
        '--collect-all','webview','--hidden-import','integrations.unified','--hidden-import','simulation',
        '--hidden-import','threewheel.server','--collect-submodules','gatecar_plugins',
        '--collect-submodules','gatecar_kernel')
    # Entries in V2 manifests are executed from files, so the static import scan
    # cannot discover every dependency. Collect the complete implementation
    # packages above and verify their configuration/data inputs before freezing.
    foreach ($asset in @('examples/desktop.json','examples/browser.json','examples/headless-differential.json',
                         'examples/headless-steering.json','examples/headless-minimal.json',
                         'examples/plugins/ui-default/entry.py','examples/plugins/ui-default/shell.html',
                         'threewheel/view3d.js','threewheel/vendor/three.module.js',
                         'threewheel/assets/vehicle_threewheel.glb','web/assets/vehicle.glb')) {
        if (-not (Test-Path -LiteralPath $asset -PathType Leaf)) { throw "Missing application composition asset: $asset" }
    }
    foreach ($asset in @('threewheel/assets','threewheel/vendor','threewheel/data','threewheel/sdk','threewheel/examples','gatecar_plugins/web','gatecar_updates','control_src','sdk','examples','web/assets')) {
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
