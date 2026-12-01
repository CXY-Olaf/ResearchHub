"""The default launcher must own a window that it can close on quit."""
import importlib.util
from pathlib import Path


def launcher():
    path = Path(__file__).resolve().parents[1] / 'scripts/desktop.py'
    spec = importlib.util.spec_from_file_location('desktop_launcher_fixture', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_default_ui_uses_owned_app_window(tmp_path, monkeypatch):
    from backend.app import desktop_window
    module = launcher()
    opened = []
    monkeypatch.setattr(desktop_window, 'open_window', lambda url, root: opened.append((url, root)) or 'app')
    monkeypatch.setattr(module.webbrowser, 'open', lambda *_a, **_k: (_ for _ in ()).throw(AssertionError('default UI must be closable')))
    assert module.open_ui('http://127.0.0.1:1234', tmp_path) == 'app'
    assert opened == [('http://127.0.0.1:1234', tmp_path)]


def test_browser_mode_is_explicit(tmp_path, monkeypatch):
    from backend.app import desktop_window
    module = launcher()
    opened = []
    monkeypatch.setattr(desktop_window, 'open_window', lambda *_: (_ for _ in ()).throw(AssertionError('browser mode must not open an app window')))
    monkeypatch.setattr(module.webbrowser, 'open_new_tab', lambda url: opened.append(url))
    assert module.open_ui('http://127.0.0.1:1234', tmp_path, browser=True) == 'browser'
    assert opened == ['http://127.0.0.1:1234']
