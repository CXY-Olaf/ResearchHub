"""Start API/static frontend and a separate durable worker; no scheduler."""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.settings import APP_HOME, NETWORK


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=NETWORK['web_port'])
    args = parser.parse_args()
    if not (ROOT / 'frontend' / 'dist' / 'index.html').exists():
        raise SystemExit('请先在 frontend 中运行 npm.cmd ci 和 npm.cmd run build')
    processes = []
    stop = False

    def stopping(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, stopping)
    signal.signal(signal.SIGTERM, stopping)
    try:
        for command in ([sys.executable, '-m', 'backend.app.worker'],
                        [sys.executable, '-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', str(args.port)]):
            environment = {**os.environ, 'PYTHONPATH': str(ROOT) + os.pathsep + os.environ.get('PYTHONPATH', '')}
            processes.append(subprocess.Popen(command, cwd=APP_HOME, env=environment))
        print(f'研究台：http://127.0.0.1:{args.port} （Ctrl+C 停止）', flush=True)
        while not stop:
            if any(p.poll() is not None for p in processes):
                raise RuntimeError('子进程退出，请检查上方日志')
            time.sleep(0.5)
    finally:
        for proc in processes:
            if proc.poll() is None:
                proc.terminate()
        for proc in processes:
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == '__main__':
    main()
