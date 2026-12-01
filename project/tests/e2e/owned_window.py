"""Hidden Windows fixtures: closing the app must leave a sibling window alive."""
import ctypes
from ctypes import wintypes as w
from pathlib import Path
import os
import sys
import time

from backend.app import desktop_window
from backend.app.settings import atomic_json


def main():
    root = Path(sys.argv[1])
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
    user.CreateWindowExW.restype = w.HWND
    user.IsWindow.argtypes = [w.HWND]
    user.PeekMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT]
    user.TranslateMessage.argtypes = [ctypes.POINTER(w.MSG)]
    user.DispatchMessageW.argtypes = [ctypes.POINTER(w.MSG)]
    # No WS_VISIBLE: the fixture never displays a user-facing window.
    owned = user.CreateWindowExW(0, 'STATIC', 'ResearchHub owned test', 0, 0, 0, 20, 20, None, None, None, None)
    sibling = user.CreateWindowExW(0, 'STATIC', 'Unrelated test window', 0, 0, 0, 20, 20, None, None, None, None)
    assert owned and sibling
    tag = 'ResearchHub_hidden_window_fixture'
    assert desktop_window._tag(owned, tag)
    atomic_json(root / desktop_window.STATE, {'hwnd': int(owned), 'pid': os.getpid(),
        'identity': desktop_window._identity(os.getpid()), 'profile': str((root/'browser-profile').resolve()),
        'url': 'http://127.0.0.1', 'tag': tag})
    message = w.MSG()
    while user.IsWindow(sibling):
        while user.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
            user.TranslateMessage(ctypes.byref(message)); user.DispatchMessageW(ctypes.byref(message))
        if not user.IsWindow(owned):
            atomic_json(root/'owned-window-closed.json', {'owned_closed': True, 'sibling_alive': bool(user.IsWindow(sibling))})
            break
        time.sleep(.02)
    # Keep the unrelated window alive until the parent has checked the result.
    time.sleep(30)


if __name__ == '__main__':
    main()
