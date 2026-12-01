"""An update must never change the archive used by a running process."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(os.name != 'nt', reason='Windows installer')
@pytest.mark.parametrize('running', [True, False])
def test_install_guard_preserves_active_archive(tmp_path, running):
    scripts = tmp_path/'project/scripts'; scripts.mkdir(parents=True)
    release = tmp_path/'project/build/release'; release.mkdir(parents=True)
    source = release/'ResearchHub.exe'; source.write_bytes(b'synthetic new archive')
    current = tmp_path/'ResearchHub.exe'; current.write_bytes(b'synthetic active archive')
    shutil.copy2(Path(__file__).resolve().parents[1]/'scripts/install_exe.ps1', scripts/'install_exe.ps1')
    harness = tmp_path/'fixture.ps1'
    harness.write_text('''param([string]$FixtureRoot, [switch]$Running)
function Get-Process { param($Name, $ErrorAction)
    if ($Running) { [pscustomobject]@{Path=(Join-Path $FixtureRoot 'ResearchHub.exe')} }
}
& (Join-Path $FixtureRoot 'project/scripts/install_exe.ps1')
''',encoding='utf-8')
    command = ['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(harness),'-FixtureRoot',str(tmp_path)]
    if running: command.append('-Running')
    result = subprocess.run(command,capture_output=True)
    if running:
        assert result.returncode != 0
        assert b'ResearchHub is running' in result.stdout+result.stderr
        assert current.read_bytes() == b'synthetic active archive'
        assert not (tmp_path/'.cache').exists()
    else:
        assert result.returncode == 0, result.stderr
        assert current.read_bytes() == source.read_bytes()
        assert [file.read_bytes() for file in (tmp_path/'.cache').glob('launcher-*/ResearchHub.exe')] == [b'synthetic active archive']
