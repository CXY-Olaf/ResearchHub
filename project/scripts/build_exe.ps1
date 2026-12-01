$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
npm.cmd --prefix frontend run build
if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
$buildPython = if (Test-Path -LiteralPath .venv\Scripts\python.exe) { (Resolve-Path -LiteralPath .venv\Scripts\python.exe).Path } else { 'python' }
& $buildPython -m PyInstaller --noconfirm --distpath build\release --workpath build\desktop ResearchHub.spec
if ($LASTEXITCODE -ne 0) { throw 'EXE build failed' }
$projectFolder = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$launcherName = 'ResearchHub.exe'
Copy-Item -LiteralPath build\release\ResearchHub.exe -Destination (Join-Path $projectFolder $launcherName) -Force
Write-Host 'Updated the launcher in the parent workspace. User data is unchanged.'
