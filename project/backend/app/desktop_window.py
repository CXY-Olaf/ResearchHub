"""Own one browser app window; never terminate the user's browser processes."""
import ctypes
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import subprocess
import time
import webbrowser
import uuid

from .settings import atomic_json

STATE = 'desktop-window.json'


def _identity(pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        creation, exit_time, kernel_time, user_time = (w.FILETIME() for _ in range(4))
        name = ctypes.create_unicode_buffer(32768)
        size = w.DWORD(len(name))
        if not kernel.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exit_time), ctypes.byref(kernel_time), ctypes.byref(user_time)):
            return None
        if not kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
            return None
        return {'created': (creation.dwHighDateTime << 32) | creation.dwLowDateTime, 'image': str(Path(name.value).resolve()).casefold()}
    finally:
        kernel.CloseHandle(handle)


def _window_pid(hwnd):
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.IsWindow.argtypes = [w.HWND]
    user.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
    if not user.IsWindow(hwnd):
        return None
    pid = w.DWORD()
    user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _windows(pid):
    user = ctypes.WinDLL('user32', use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user.EnumWindows.argtypes = [callback_type, w.LPARAM]
    user.IsWindowVisible.argtypes = [w.HWND]
    user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    result = []
    @callback_type
    def visit(hwnd, _):
        if user.IsWindowVisible(hwnd) and _window_pid(hwnd) == pid:
            name = ctypes.create_unicode_buffer(256)
            user.GetClassNameW(hwnd, name, len(name))
            if name.value.startswith('Chrome_WidgetWin_'):
                result.append(int(hwnd))
        return True
    user.EnumWindows(visit, 0)
    return result


def _tag(hwnd, token):
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.SetPropW.argtypes = [w.HWND, w.LPCWSTR, w.HANDLE]
    return bool(user.SetPropW(hwnd, token, w.HANDLE(1)))


def _has_tag(hwnd, token):
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.GetPropW.argtypes = [w.HWND, w.LPCWSTR]
    user.GetPropW.restype = w.HANDLE
    return user.GetPropW(hwnd, token) == 1


def _read(root):
    try:
        record = json.loads((Path(root) / STATE).read_text(encoding='utf-8'))
        return record if isinstance(record, dict) else None
    except (OSError, ValueError):
        return None


def _valid(record, root):
    if not isinstance(record, dict) or record.get('profile') != str((Path(root) / 'browser-profile').resolve()):
        return False
    if type(record.get('pid')) is not int or record['pid'] <= 0 or type(record.get('hwnd')) is not int or record['hwnd'] <= 0:
        return False
    if not isinstance(record.get('identity'), dict) or not record['identity'].get('created') or not record['identity'].get('image'):
        return False
    if not isinstance(record.get('tag'), str) or not record['tag'].startswith('ResearchHub_') or not _has_tag(record['hwnd'], record['tag']):
        return False
    return (_window_pid(record.get('hwnd', 0)) == record.get('pid') and
            _identity(record.get('pid', 0)) == record.get('identity'))


def _focus(hwnd):
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
    user.SetForegroundWindow.argtypes = [w.HWND]
    user.ShowWindow(hwnd, 9)
    user.SetForegroundWindow(hwnd)


def _browser():
    if os.name != 'nt':
        return None
    for variable, relative in (
        ('ProgramFiles(x86)', 'Microsoft/Edge/Application/msedge.exe'),
        ('ProgramFiles', 'Microsoft/Edge/Application/msedge.exe'),
        ('ProgramFiles', 'Google/Chrome/Application/chrome.exe'),
        ('LOCALAPPDATA', 'Google/Chrome/Application/chrome.exe'),
    ):
        base = os.environ.get(variable)
        if base and (Path(base) / relative).is_file():
            return Path(base) / relative
    return None


def _profile_pids(browser, profile):
    """Find an existing owner of our isolated profile after a delegate has exited."""
    if os.name != 'nt':
        return []
    quoted_profile = profile.replace("'", "''")
    quoted_name = browser.name.replace("'", "''")
    script = (f"$profilePath='{quoted_profile}'; Get-CimInstance Win32_Process -Filter \"Name='{quoted_name}'\" | "
              "Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($profilePath, [StringComparison]::OrdinalIgnoreCase) -ge 0 } | "
              "ForEach-Object { $_.ProcessId }")
    try:
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                                capture_output=True, text=True, timeout=5,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return [int(value) for value in result.stdout.split() if value.isdigit()] if result.returncode == 0 else []
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return []


def open_window(url, root):
    root = Path(root)
    previous = _read(root)
    try:
        previous_valid = os.name == 'nt' and _valid(previous, root)
        if previous_valid and previous.get('url') == url:
            _focus(previous['hwnd'])
            return 'app'
        if previous_valid:
            close_window(root)
        browser = _browser()
        if not browser:
            webbrowser.open(url)
            return 'browser'
        profile = str((root / 'browser-profile').resolve())
        profile_pids = _profile_pids(browser, profile)
        old_pid = None
        before = {hwnd for pid in profile_pids for hwnd in _windows(pid)}
        if previous and previous.get('profile') == profile and previous.get('identity') and _identity(previous.get('pid', 0)) == previous['identity']:
            old_pid = previous['pid']
            before.update(_windows(old_pid))
        process = subprocess.Popen([str(browser), '--app=' + url, '--user-data-dir=' + profile,
                                    '--no-first-run', '--no-default-browser-check', '--disable-background-mode'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        candidates = list(dict.fromkeys([process.pid, *profile_pids]))
        # A still-running isolated browser can accept a new app window. Do not
        # trust a recycled process id from an older launch.
        if old_pid:
            candidates.append(old_pid)
        deadline = time.monotonic() + 8
        refreshed_profile = False
        while time.monotonic() < deadline:
            for pid in candidates:
                windows = [hwnd for hwnd in _windows(pid) if hwnd not in before]
                identity = _identity(pid)
                if windows and identity and identity['image'] == str(browser.resolve()).casefold():
                    tag = 'ResearchHub_' + uuid.uuid4().hex
                    if _tag(windows[0], tag):
                        atomic_json(root / STATE, {'hwnd': windows[0], 'pid': pid, 'identity': identity, 'profile': profile, 'url': url, 'tag': tag})
                        return 'app'
            if not refreshed_profile:
                candidates = list(dict.fromkeys([*candidates, *_profile_pids(browser, profile)]))
                refreshed_profile = True
            time.sleep(.1)
        return 'app'
    except (OSError, ValueError, TypeError, AttributeError):
        webbrowser.open(url)
        return 'browser'


def close_window(root):
    if os.name != 'nt':
        return False
    record = _read(root)
    if not record:
        return False
    try:
        if not _valid(record, root):
            return False
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        # WM_CLOSE targets only the app window whose process identity we saved.
        return bool(user.PostMessageW(record['hwnd'], 0x0010, 0, 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return False
