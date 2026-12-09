param(
    [Parameter(Mandatory=$true)][string]$Target,
    [Parameter(Mandatory=$true)][string]$Package,
    [Parameter(Mandatory=$true)][string]$ExpectedHash,
    [Parameter(Mandatory=$true)][string]$ExpectedCurrentHash,
    [Parameter(Mandatory=$true)][int]$ParentPid,
    [Parameter(Mandatory=$true)][string]$Version,
    [Parameter(Mandatory=$true)][string]$DataDir,
    [Parameter(Mandatory=$true)][string]$PreparedPath,
    [Parameter(Mandatory=$true)][string]$HealthPath,
    [Parameter(Mandatory=$true)][string]$ResultPath,
    [int]$HealthTimeoutSeconds=60,
    [int]$ParentWaitMilliseconds=120000,
    [string]$InstallToken=''
)
$ErrorActionPreference='Stop'
$targetPath=[IO.Path]::GetFullPath($Target)
$packagePath=[IO.Path]::GetFullPath($Package)
$targetDirectory=[IO.Path]::GetDirectoryName($targetPath)
$nonce=[Guid]::NewGuid().ToString('N')
if ($InstallToken -match '^[a-f0-9]{32}$') { $nonce=$InstallToken }
$stagePath=Join-Path $targetDirectory ('.GateCar-update-'+$nonce+'.exe')
$backupPath=$targetPath+'.backup-'+$nonce
$lockPath=Join-Path $targetDirectory '.GateCar-update.lock'
$installerLock=$null
$movedOriginal=$false
$newProcess=$null
$parentExited=$false
function Write-Result([string]$status,[string]$message) {
    @{status=$status;message=$message;version=$Version;backup=$backupPath;token=$nonce;process_id=$(if($null -ne $newProcess){$newProcess.Id}else{$null})} | ConvertTo-Json | Set-Content -LiteralPath $ResultPath -Encoding UTF8
}
function Quote-Path([string]$value) { return '"'+($value -replace '(\\+)$','$1$1')+'"' }
function File-Hash([string]$path) {
    $stream=[IO.File]::OpenRead($path)
    $algorithm=[Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-','').ToLowerInvariant() }
    finally { $stream.Dispose();$algorithm.Dispose() }
}
try {
    if ($targetPath -eq $packagePath -or [IO.Path]::GetExtension($targetPath) -ne '.exe') { throw 'Invalid update target' }
    if ($ExpectedHash -notmatch '^[a-fA-F0-9]{64}$' -or $ExpectedCurrentHash -notmatch '^[a-fA-F0-9]{64}$' -or $Version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid update identity' }
    $installerLock=[IO.File]::Open($lockPath,[IO.FileMode]::CreateNew,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
    $owner=[Text.Encoding]::UTF8.GetBytes((@{pid=$PID;token=$nonce}|ConvertTo-Json -Compress))
    $installerLock.Write($owner,0,$owner.Length);$installerLock.Flush()
    Copy-Item -LiteralPath $packagePath -Destination $stagePath
    if ((File-Hash $stagePath) -ne $ExpectedHash) { throw 'Package checksum changed' }
    @{ready=$true} | ConvertTo-Json | Set-Content -LiteralPath $PreparedPath -Encoding UTF8
    $parentProcess=Get-Process -Id $ParentPid -ErrorAction SilentlyContinue
    if ($null -ne $parentProcess -and !$parentProcess.WaitForExit($ParentWaitMilliseconds)) { throw 'Application did not exit' }
    $parentExited=$true
    if ((File-Hash $targetPath) -ne $ExpectedCurrentHash) { throw 'Application changed during update' }
    # A frozen one-file app has a bootloader parent that can hold the EXE
    # briefly after its Python child has exited. Wait without killing it.
    $moveDeadline=[DateTime]::UtcNow.AddSeconds(15)
    while ($true) {
        try { Move-Item -LiteralPath $targetPath -Destination $backupPath;break }
        catch {
            if ([DateTime]::UtcNow -ge $moveDeadline) { throw }
            Start-Sleep -Milliseconds 200
        }
    }
    $movedOriginal=$true
    Move-Item -LiteralPath $stagePath -Destination $targetPath
    # Arguments are quoted as data for the Windows executable, never evaluated as code.
    if ($HealthPath.Contains('"') -or $DataDir.Contains('"')) { throw 'Invalid startup path' }
    $arguments='--data-dir '+(Quote-Path $DataDir)+' --update-health '+(Quote-Path $HealthPath)
    $newProcess=Start-Process -FilePath $targetPath -ArgumentList $arguments -PassThru -WindowStyle Normal
    $deadline=[DateTime]::UtcNow.AddSeconds($HealthTimeoutSeconds)
    $healthy=$false
    while ([DateTime]::UtcNow -lt $deadline) {
        if ($newProcess.HasExited) { break }
        if (Test-Path -LiteralPath $HealthPath) {
            try {
                $health=Get-Content -LiteralPath $HealthPath -Raw | ConvertFrom-Json
                if ($health.ok -eq $true -and $health.version -eq $Version) { $healthy=$true;break }
            } catch { }
        }
        Start-Sleep -Milliseconds 200
    }
    if (!$healthy) { throw 'New application failed its startup health check' }
    Write-Result 'installed' 'Update installed; old EXE retained as backup'
} catch {
    $failure=$_.Exception.Message
    if ($movedOriginal) {
        try {
            if ($null -ne $newProcess -and !$newProcess.HasExited) {
                # Terminate only the process tree launched by this installer,
                # including the frozen runtime child, before restoring its EXE.
                $kill=Start-Process -FilePath 'taskkill.exe' -ArgumentList ('/PID '+$newProcess.Id+' /T /F') -Wait -PassThru -WindowStyle Hidden
                $newProcess.WaitForExit()
            }
            if (Test-Path -LiteralPath $targetPath) {
                if ((File-Hash $targetPath) -ne $ExpectedHash) { throw 'Installed file changed; backup preserved for manual recovery' }
                Remove-Item -LiteralPath $targetPath
            }
            Move-Item -LiteralPath $backupPath -Destination $targetPath
            Write-Result 'rolled-back' $failure
            Start-Process -FilePath $targetPath -ArgumentList ('--data-dir '+(Quote-Path $DataDir)) -WindowStyle Normal
        } catch { Write-Result 'rollback-failed' ($failure+'; '+$_.Exception.Message) }
    } else {
        Write-Result 'error' $failure
        if ($parentExited -and (Test-Path -LiteralPath $targetPath) -and (File-Hash $targetPath) -eq $ExpectedCurrentHash) {
            Start-Process -FilePath $targetPath -ArgumentList ('--data-dir '+(Quote-Path $DataDir)) -WindowStyle Normal
        }
    }
    exit 1
} finally {
    if (Test-Path -LiteralPath $stagePath) { Remove-Item -LiteralPath $stagePath }
    if ($null -ne $installerLock) { $installerLock.Dispose();Remove-Item -LiteralPath $lockPath }
}
