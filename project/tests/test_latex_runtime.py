"""Compiler ownership and local-profile recovery, without installed TeX or keys."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from backend.app.documents import latex_runtime as runtime, render
from backend.app.documents.templates import DocumentError
from backend.app.documents.templates import DEFAULT_LAYOUT


def test_runtime_roots_stay_beside_application_data(tmp_path):
    data = tmp_path / 'data'
    assert runtime.runtime_directory(data / 'documents' / 'job_abc' / 'work') == data / 'runtime' / 'latex'
    assert runtime.runtime_directory(data / 'report-tmp' / 'pdf-abc') == data / 'runtime' / 'latex'
    assert runtime.runtime_directory(tmp_path / 'arbitrary', tmp_path / 'chosen') == tmp_path / 'chosen'


def test_portable_profile_only_writes_its_own_directory(tmp_path):
    install = tmp_path / 'installed'
    binary = install / 'miktex' / 'bin' / 'x64' / 'xelatex.exe'
    binary.parent.mkdir(parents=True)
    (install / 'miktex' / 'config').mkdir()
    before = sorted(p.relative_to(install) for p in install.rglob('*'))
    original = {'SYNTHETIC': 'untouched'}
    profile = tmp_path / 'runtime'
    env = runtime.portable_environment(binary, profile, original)
    assert original == {'SYNTHETIC': 'untouched'}
    assert env['MIKTEX_USERINSTALL'] == str(install)
    assert env['MIKTEX_USERDATA'] == str(profile / 'data')
    assert env['MIKTEX_USERSTARTUPFILE'] == str(profile / 'miktexstartup.ini')
    assert 'Config=Portable' in (profile / 'miktexstartup.ini').read_text(encoding='utf-8')
    assert sorted(p.relative_to(install) for p in install.rglob('*')) == before


def test_portable_detection_is_not_triggered_by_document_syntax_errors():
    assert runtime.needs_portable('It seems that this is a fresh TeX installation.')
    assert runtime.needs_portable('RegCreateKeyExW access denied')
    assert not runtime.needs_portable('! Undefined control sequence. document.tex:17')


def test_profile_lock_has_bounded_wait_and_cancellation(tmp_path):
    failures = []
    with runtime.compiler_lock(tmp_path, lambda: False, time.monotonic() + 5):
        def contender():
            try:
                with runtime.compiler_lock(tmp_path, lambda: False, time.monotonic() + .15):
                    failures.append('unexpected acquisition')
            except DocumentError:
                failures.append('timeout')
        thread = threading.Thread(target=contender)
        thread.start()
        thread.join(timeout=2)
        assert not thread.is_alive()
    assert failures == ['timeout']
    with pytest.raises(InterruptedError):
        with runtime.compiler_lock(tmp_path, lambda: True, time.monotonic() + 5):
            pytest.fail('cancelled lock cannot be acquired')


def _alive(pid):
    if os.name == 'nt':
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
        finally:
            kernel.CloseHandle(handle)
    path = Path('/proc') / str(pid) / 'stat'
    if path.exists():
        return path.read_text().split(') ', 1)[1].split()[0] != 'Z'
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


@pytest.mark.parametrize('cancel', [False, True])
def test_timed_out_or_cancelled_tool_reaps_its_descendants(tmp_path, cancel):
    child_file = tmp_path / 'child.pid'
    script = ('import subprocess,sys,time;from pathlib import Path;'
              'p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"]);'
              f'Path({str(child_file)!r}).write_text(str(p.pid));time.sleep(30)')
    started = time.monotonic()
    try:
        with pytest.raises(InterruptedError if cancel else DocumentError):
            runtime.run_tool([sys.executable, '-c', script], tmp_path, os.environ.copy(), tmp_path / 'tool.log',
                             lambda: cancel and child_file.exists(), started + .8)
        assert child_file.is_file(), 'the owned child must have started for this regression'
        pid = int(child_file.read_text())
        for _ in range(30):
            if not _alive(pid):
                break
            time.sleep(.05)
        assert not _alive(pid)
    finally:
        # A failed assertion must not leave a synthetic sleeper behind.
        if child_file.exists() and _alive(int(child_file.read_text())):
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', child_file.read_text(), '/F'], capture_output=True)
            else:
                os.kill(int(child_file.read_text()), 9)


def test_normal_working_compiler_never_initializes_portable_profile(tmp_path, monkeypatch):
    folder = tmp_path / 'work'
    folder.mkdir()
    (folder / 'document.tex').write_text('Synthetic test only', encoding='utf-8')
    monkeypatch.setattr(render.shutil, 'which', lambda _: '/normal/texlive/xelatex')
    monkeypatch.setattr(render, 'LATEX_ROOT', tmp_path / 'absent')
    calls = []
    def fake(args, cwd, env, log, cancelled, deadline):
        calls.append(args)
        Path(log).write_text('', encoding='utf-8')
        (folder / 'document.pdf').write_bytes(b'%PDF-unit-fixture')
        return 0
    monkeypatch.setattr(runtime, 'run_tool', fake)
    monkeypatch.setattr(runtime, 'portable_environment', lambda *_: pytest.fail('normal profile must remain untouched'))
    assert render.compile_pdf(folder, lambda: False).name == 'document.pdf'
    assert len(calls) == 2
    assert all('-no-shell-escape' in call for call in calls)


def test_setup_failure_retries_with_explicit_owned_converter_and_removes_temp_format(tmp_path, monkeypatch):
    folder = tmp_path / 'work'
    folder.mkdir()
    (folder / 'document.tex').write_text('Synthetic test only', encoding='utf-8')
    command = str(tmp_path / 'miktex' / 'bin' / 'x64' / 'xelatex.exe')
    monkeypatch.setattr(render.shutil, 'which', lambda _: command)
    monkeypatch.setattr(render, 'LATEX_ROOT', tmp_path / 'absent')
    calls = []
    def fake(args, cwd, env, log, cancelled, deadline):
        calls.append(args)
        Path(log).write_text('fresh TeX installation' if len(calls) == 1 else '', encoding='utf-8')
        if len(calls) == 1:
            return 1
        if args[0].endswith('dvipdfmx.exe') or args[0].endswith('dvipdfmx'):
            (folder / 'document.pdf').write_bytes(b'%PDF-unit-fixture')
        return 0
    def prepare(command, profile, env, *_):
        fmt = Path(profile) / 'data' / 'miktex' / 'data' / 'le' / 'xetex' / 'xelatex.fmt'
        fmt.parent.mkdir(parents=True)
        fmt.write_bytes(b'Synthetic format fixture')
    monkeypatch.setattr(runtime, 'run_tool', fake)
    monkeypatch.setattr(runtime, 'prepare_portable', prepare)
    monkeypatch.setattr(runtime, 'portable_environment', lambda cmd, profile, env: {**env, 'SYNTHETIC_PORTABLE': '1'})
    assert render.compile_pdf(folder, lambda: False).name == 'document.pdf'
    assert len(calls) == 4
    assert '-no-pdf' in calls[1] and '--undump=runtime.fmt' in calls[1]
    assert '--miktex-disable-maintenance' in calls[-1]
    assert not (folder / 'runtime.fmt').exists()


@pytest.mark.parametrize('kind', ['explanation', 'slides'])
def test_output_sections_follow_generated_content_titles_and_keep_source_heading(kind):
    source = {'heading': 'Original methods section', 'locator': 'PDF page 3', 'text': 'Synthetic source text.'}
    result = {'title': '用户要求的机制与研究启发', 'paragraphs': [{'text': '合成内容仅用于文档布局测试。'}],
              'citations': [{'quote': 'Synthetic source text.'}], 'notes': []}
    value = render.render_tex({'title': 'Fixture'}, {'kind': kind, 'layout': DEFAULT_LAYOUT},
                              [{'source': source, 'result': result}], {'completed_chunks': 1, 'total_chunks': 1})
    assert '1. 用户要求的机制与研究启发' in value
    assert 'PDF page 3 / Original methods section' in value
    if kind == 'slides':
        assert r'\item 用户要求的机制与研究启发' in value
