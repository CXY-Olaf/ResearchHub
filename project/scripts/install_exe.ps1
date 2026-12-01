# PyInstaller lazy imports reopen the EXE by path. Never replace an active archive.
$ErrorActionPreference = 'Stop'
$workspaceFolder = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$workspacePrefix = $workspaceFolder.TrimEnd('\') + '\'
$releaseFile = (Resolve-Path -LiteralPath (Join-Path $workspaceFolder 'project/build/release/ResearchHub.exe')).Path
$launcherFile = Join-Path $workspaceFolder 'ResearchHub.exe'
$runningCopies = @(Get-Process -Name ResearchHub -ErrorAction SilentlyContinue | Where-Object {
    $_.Path -and $_.Path.StartsWith($workspacePrefix, [StringComparison]::OrdinalIgnoreCase)
})
if ($runningCopies.Count -gt 0) {
    throw 'ResearchHub is running. Exit before installing. The new build is ready in project/build/release; no executable was replaced.'
}
if (Test-Path -LiteralPath $launcherFile) {
    $backupFolder = Join-Path $workspaceFolder ('.cache/launcher-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $backupFolder | Out-Null
    Copy-Item -LiteralPath $launcherFile -Destination (Join-Path $backupFolder 'ResearchHub.exe')
}
# Copy retains Windows' in-use protection if a program starts after the check.
Copy-Item -LiteralPath $releaseFile -Destination $launcherFile -Force
if ((Get-FileHash -LiteralPath $launcherFile).Hash -ne (Get-FileHash -LiteralPath $releaseFile).Hash) {
    throw 'Installed executable checksum does not match the verified build.'
}
Write-Output 'Verified launcher installed. User data is unchanged.'
