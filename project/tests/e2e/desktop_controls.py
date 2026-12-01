"""Isolated control-bar geometry and real quit/restart regression check."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import uuid

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe', type=Path)
    parser.add_argument('--probe', action='store_true')
    args = parser.parse_args()
    folder = ROOT.parent / '.cache' / ('controls-' + uuid.uuid4().hex[:6])
    folder.mkdir(parents=True)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    env = {**os.environ, 'RESEARCH_DATA_DIR': str(folder), 'ANALYZER_MODE': 'disabled'}
    command = [str(args.exe.resolve())] if args.exe else [sys.executable, str(ROOT / 'scripts/desktop.py')]
    log = (folder / 'server.log').open('w', encoding='utf-8')
    process = subprocess.Popen(command + ['--no-browser', '--port', str(port)], cwd=folder, env=env,
                               stdout=log, stderr=log, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    client = httpx.Client(base_url=url, trust_env=False, timeout=3)
    findings = []
    window_host = None
    try:
        for _ in range(150):
            try:
                if client.get('/api/status').status_code == 200: break
            except httpx.HTTPError: pass
            time.sleep(.2)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            for width in (1440, 1024, 820, 390):
                page.set_viewport_size({'width': width, 'height': 900})
                page.goto(url + '/#help', wait_until='networkidle')
                expect(page.get_by_role('button', name='退出程序', exact=True)).to_be_visible()
                boxes = page.locator('.sidebar-utilities .utility-icon').evaluate_all('(buttons)=>buttons.map(button=>({x:button.getBoundingClientRect().x,y:button.getBoundingClientRect().y,width:button.getBoundingClientRect().width,height:button.getBoundingClientRect().height}))')
                parallel = len(boxes) == 3 and max(b['y'] for b in boxes) - min(b['y'] for b in boxes) < 1
                findings.append({'width': width, 'parallel': parallel, 'boxes': boxes})
                if not args.probe:
                    assert parallel, findings[-1]
                    assert max(b['width'] for b in boxes) - min(b['width'] for b in boxes) < 1
                    assert not page.evaluate('document.documentElement.scrollWidth > innerWidth + 1')
                page.screenshot(path=str(folder / f'controls-{width}.png'))
            # Ordinary tabs acquire multiple history entries through actual navigation.
            for route in ('papers', 'api', 'help'):
                page.goto(url + '/#' + route, wait_until='networkidle')
            # A page left open during an external restart initially has an old token.
            stale = {'served': False}
            def old_control(route):
                if not stale['served'] and route.request.method == 'GET':
                    stale['served'] = True
                    state = client.get('/api/desktop-control').json()
                    route.fulfill(json={**state, 'token': 'synthetic-expired-control-token'})
                else:
                    route.continue_()
            page.route('**/api/desktop-control', old_control)
            page.reload(wait_until='networkidle')
            expect(page.get_by_role('button', name='重启程序', exact=True)).to_be_enabled()
            original = client.get('/api/desktop-instance').json()['instance']
            page.get_by_role('button', name='重启程序', exact=True).click()
            page.get_by_role('button', name='确认重启', exact=True).click()
            expect(page.get_by_role('button', name='退出程序', exact=True)).to_be_enabled(timeout=60000)
            assert client.get('/api/desktop-instance').json()['instance'] != original
            if os.name == 'nt':
                window_host = subprocess.Popen([sys.executable, '-m', 'tests.e2e.owned_window', str(folder)],
                    cwd=ROOT, env=env, stdout=log, stderr=log, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                for _ in range(100):
                    if (folder/'desktop-window.json').exists(): break
                    page.wait_for_timeout(50)
                assert (folder/'desktop-window.json').exists(), 'Hidden native window fixture must start'
            page.get_by_role('button', name='退出程序', exact=True).click()
            page.get_by_role('button', name='确认退出', exact=True).click()
            for _ in range(80):
                if page.is_closed(): break
                if page.get_by_role('heading', name='程序已退出', exact=True).count(): break
                page.wait_for_timeout(200)
            stopped = False
            try: client.get('/api/desktop-instance')
            except httpx.HTTPError: stopped = True
            assert stopped, 'Quit must stop the actual backend'
            findings.append({'backend_stopped': stopped, 'ordinary_tab_closed': page.is_closed()})
            if window_host:
                for _ in range(100):
                    if (folder/'owned-window-closed.json').exists(): break
                    time.sleep(.05)
                closed = json.loads((folder/'owned-window-closed.json').read_text(encoding='utf-8'))
                assert closed == {'owned_closed': True, 'sibling_alive': True}
                assert window_host.poll() is None
                findings.append(closed)
            browser.close()
        print(json.dumps({'folder': str(folder), 'findings': findings, 'real_model_calls': 0}, ensure_ascii=True))
    finally:
        try:
            control = client.get('/api/desktop-control').json()
            client.post('/api/desktop-control', json={'action': 'quit', 'confirmed': True, 'token': control['token']})
            time.sleep(1)
        except (httpx.HTTPError, KeyError, ValueError): pass
        if process.poll() is None: process.terminate()
        process.wait(timeout=20)
        if window_host and window_host.poll() is None:
            window_host.terminate(); window_host.wait(timeout=10)
        client.close(); log.close()


if __name__ == '__main__':
    main()
