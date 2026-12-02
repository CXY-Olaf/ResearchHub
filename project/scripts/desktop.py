"""Windows one-file launcher. The embedded Python also runs API/worker children."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import uuid
import webbrowser

if not getattr(sys, 'frozen', False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def child(role, port):
    from backend.app.settings import DATA
    DATA.mkdir(parents=True, exist_ok=True)
    log = (DATA / ('desktop-' + role + '.log')).open('a', encoding='utf-8', buffering=1)
    sys.stdout = sys.stderr = log
    if role == 'api':
        import uvicorn
        uvicorn.run('backend.app.main:app', host='127.0.0.1', port=port, log_config=None)
    else:
        from backend.app.worker import main
        main()


def free_port(preferred=None):
    from backend.app.settings import NETWORK
    preferred = NETWORK['web_port'] if preferred is None else preferred
    try:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', preferred))
            return preferred
    except OSError:
        pass
    # If another project owns the preferred port, leave it alone and use an OS
    # assigned port rather than probing neighboring frontend/backend ports.
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def ready(info):
    import httpx
    try:
        result = httpx.get(info['url'] + '/api/desktop-instance', timeout=1, trust_env=False)
        return result.status_code == 200 and result.json()['instance'] == info['instance']
    except Exception:
        return False


def open_ui(url, root, browser=False):
    """Own the default UI window so quitting can close it reliably."""
    if not browser:
        from backend.app.desktop_window import open_window
        return open_window(url, root)
    webbrowser.open_new_tab(url)
    return 'browser'


def lock_file(path):
    import msvcrt
    handle = path.open('a+b')
    handle.seek(0, 2)
    if handle.tell() == 0:
        handle.write(b'0')
        handle.flush()
    handle.seek(0)
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def run(args):
    from backend.app.settings import DATA, atomic_json
    from backend.app.desktop_control import read_command
    from backend.app.desktop_window import close_window
    from backend.app.documents.latex_runtime import _WindowsJob
    DATA.mkdir(parents=True, exist_ok=True)
    runtime = DATA / 'desktop-runtime.json'
    handle = lock_file(DATA / 'desktop.lock')
    if handle is None:
        for _ in range(120):
            try:
                info = json.loads(runtime.read_text(encoding='utf-8'))
                if ready(info):
                    if not args.no_browser:
                        open_ui(info['url'], DATA, args.browser)
                    return
            except (OSError, ValueError):
                pass
            time.sleep(.5)
        raise RuntimeError('已有启动器正在运行但服务未就绪，请关闭原启动器后重试。')
    processes = []
    logs = []
    service_group = _WindowsJob()
    requested_action = None
    try:
        port = free_port(args.port)
        info = {'url': f'http://127.0.0.1:{port}', 'instance': uuid.uuid4().hex, 'pid': os.getpid()}
        control_token = uuid.uuid4().hex
        env = {**os.environ, 'RESEARCH_DATA_DIR': str(DATA), 'RESEARCH_DESKTOP_INSTANCE': info['instance'],
               'RESEARCH_DESKTOP_CONTROL_TOKEN': control_token, 'PYTHONIOENCODING': 'utf-8'}
        command = [sys.executable] if getattr(sys, 'frozen', False) else [sys.executable, str(Path(__file__).resolve())]
        for role in ('api', 'worker'):
            log = (DATA / f'desktop-{role}.log').open('a', encoding='utf-8')
            logs.append(log)
            processes.append(subprocess.Popen(command + ['--child', role, '--port', str(port)], env=env,
                                             stdout=log, stderr=log,
                                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)))
            service_group.assign(processes[-1])
        deadline = time.monotonic() + 90
        while not ready(info):
            if any(p.poll() is not None for p in processes):
                raise RuntimeError(f'服务未能启动，请查看 {DATA} 中的 desktop 日志。')
            if time.monotonic() > deadline:
                raise RuntimeError('启动超时，请查看 data/desktop-api.log。')
            time.sleep(.3)
        atomic_json(runtime, info)
        if not args.no_browser:
            open_ui(info['url'], DATA, args.browser)
        until = time.monotonic() + args.smoke_seconds if args.smoke_seconds else None
        while until is None or time.monotonic() < until:
            requested_action = read_command(DATA, info['instance'], control_token)
            if requested_action:
                # Allow the webpage's accepted response to flush before shutdown.
                time.sleep(.5)
                break
            if any(p.poll() is not None for p in processes):
                raise RuntimeError('服务意外退出')
            time.sleep(.2)
    finally:
        for proc in processes:
            if proc.poll() is None:
                proc.terminate()
        # A killed launcher also closes this non-inherited Windows job handle,
        # stopping API/worker trees rather than leaving invisible orphan tasks.
        service_group.close()
        for proc in processes:
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        for log in logs:
            log.close()
        handle.close()
    if requested_action == 'quit':
        close_window(DATA)
    if requested_action == 'restart':
        relaunch = command + ['--port', str(port), '--no-browser'] + (['--browser'] if args.browser else [])
        subprocess.Popen(relaunch, env={**env, 'PYINSTALLER_RESET_ENVIRONMENT': '1'},
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def main():
    from backend.app.settings import APP_HOME, NETWORK
    os.chdir(APP_HOME)
    parser = argparse.ArgumentParser()
    parser.add_argument('--child', choices=['api', 'worker'])
    parser.add_argument('--port', type=int, default=NETWORK['web_port'])
    parser.add_argument('--no-browser', action='store_true')
    ui_mode = parser.add_mutually_exclusive_group()
    ui_mode.add_argument('--browser', action='store_true', help='在系统浏览器打开；退出后浏览器可能要求手动关闭标签页')
    ui_mode.add_argument('--app-window', action='store_true', help='使用独立应用窗口（默认），退出时自动关闭')
    parser.add_argument('--smoke-seconds', type=int, default=0)
    args = parser.parse_args()
    if args.child:
        child(args.child, args.port)
        return
    try:
        run(args)
    except Exception:
        import traceback
        from backend.app.settings import DATA
        DATA.mkdir(parents=True, exist_ok=True)
        (DATA / 'desktop-error.log').write_text(traceback.format_exc(), encoding='utf-8')
        if args.no_browser:
            raise
        from tkinter import messagebox
        messagebox.showerror('研究台启动失败', f'请查看 {DATA / "desktop-error.log"}')
        raise SystemExit(1)


if __name__ == '__main__':
    main()
