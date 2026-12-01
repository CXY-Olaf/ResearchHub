"""Exercise the built EXE with an isolated DB and a local transport test server.

The local endpoint is a test fixture, never a research source or model result.
No provider credentials or real model costs are required for this acceptance.
"""
from __future__ import annotations
import json
import argparse
import os
from pathlib import Path
import subprocess
import threading
import time
import uuid
import shutil
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
from playwright.sync_api import sync_playwright, expect
from backend.app.settings import APP_HOME
from tests.e2e.management import seed, exercise

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', default=str(APP_HOME / 'ResearchHub.exe'))
    args = parser.parse_args()
    executable = Path(args.exe).resolve()
    directory = ROOT / 'tests' / '.artifacts' / ('exe-test-' + uuid.uuid4().hex[:8])
    directory.mkdir(parents=True)
    os.chdir(directory.parent)
    key = 'transport-fixture-' + uuid.uuid4().hex
    calls = []
    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            calls.append((self.path, self.headers.get('Authorization') == 'Bearer ' + key, body['model']))
            raw = json.dumps({'choices': [{'message': {'content': 'OK'}}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Endpoint)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    env = {**os.environ, 'RESEARCH_DATA_DIR': str(directory),
           'PATH': os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32')}
    processes = []
    succeeded = False
    def start(seconds):
        with socket.socket() as available:
            available.bind(('127.0.0.1', 0))
            test_port = available.getsockname()[1]
        p = subprocess.Popen([str(executable), '--port', str(test_port), '--no-browser', '--smoke-seconds', str(seconds)], env=env)
        processes.append(p)
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            if p.poll() is not None:
                raise RuntimeError('EXE exited before ready: ' + str(p.returncode))
            try:
                info = json.loads((directory / 'desktop-runtime.json').read_text(encoding='utf-8'))
                health = httpx.get(info['url'] + '/api/desktop-instance', timeout=1, trust_env=False)
                if health.json()['instance'] == info['instance']:
                    return p, info['url']
            except Exception:
                pass
            time.sleep(.4)
        raise TimeoutError('Frozen service not ready')
    try:
        first, url = start(65)
        with httpx.Client(base_url=url, timeout=18, trust_env=False) as client:
            assert client.get('/').status_code == 200
            manual = client.get('/api/manual')
            assert manual.status_code == 200 and manual.json()['markdown'].strip()
            document_catalog = client.get('/api/document-templates')
            assert document_catalog.status_code == 200
            assert set(document_catalog.json()['bindings']) == {'explanation', 'translation', 'slides'}
            builtin = document_catalog.json()['bindings']['explanation']
            custom_document = client.post('/api/document-templates', json={
                'kind': 'explanation', 'name': 'Packaged document fixture', 'prompt': 'Synthetic document instructions', 'layout': builtin['layout'],
            }).json()
            assert client.put('/api/document-templates/bindings/explanation', json={
                'template_id': custom_document['id'], 'version': 1, 'confirmed': True,
            }).status_code == 200
            assert client.get('/api/research-plan').status_code == 200
            assert client.get('/api/status').json()['counts']['papers'] == 0
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                page = browser.new_page()
                page.goto(url + '/#settings?tab=general')
                expect(page.locator('html')).to_have_attribute('data-theme', 'light')
                page.locator('#theme-preference').select_option('dark')
                expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
                page.reload()
                expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
                page.locator('#theme-preference').select_option('system')
                page.emulate_media(color_scheme='light')
                expect(page.locator('html')).to_have_attribute('data-theme', 'light')
                page.emulate_media(color_scheme='dark')
                expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
                page.locator('#theme-preference').select_option('light')
                page.goto(url + '/#api')
                page.get_by_role('button', name='添加接口', exact=True).click()
                page.locator('#model-mode').select_option('openai_compatible')
                page.locator('#model-base-url').fill(f'http://127.0.0.1:{server.server_port}/v1')
                page.locator('#model-name').fill('transport-fixture')
                page.locator('#model-api-key').fill(key)
                page.get_by_role('button', name='保存并生效').click()
                expect(page.locator('.saved-key-status')).to_have_text('密钥已保存 · 不显示内容')
                expect(page.locator('#model-api-key')).to_have_value('')
                assert page.get_by_role('button', name='发送一次测试请求', exact=True).count() == 0
                page.goto(url + '/#help')
                page.locator('.help-diagnostics > summary').click()
                page.get_by_role('button', name='发送一次测试请求', exact=True).click()
                expect(page.get_by_text('接口测试成功', exact=True)).to_be_visible(timeout=15000)
                page.goto(url + '/#api')
                expect(page.locator('.saved-key-status')).to_have_text('密钥已保存 · 不显示内容')
                yesterday = seed(directory)
                template_id = exercise(page, url, directory, yesterday)
                browser.close()
            response = client.get('/api/model-config')
            assert response.json()['has_key'] and key not in response.text
            raw = (directory / 'model-config.json').read_text(encoding='utf-8')
            assert key not in raw and 'key_ciphertext' in raw
            assert calls == [('/v1/chat/completions', True, 'transport-fixture')]
            duplicate = subprocess.run([str(executable), '--no-browser', '--smoke-seconds', '1'], env=env, timeout=20)
            assert duplicate.returncode == 0
        assert first.wait(timeout=75) == 0
        second, url = start(12)
        with httpx.Client(base_url=url, timeout=18, trust_env=False) as client:
            saved = client.get('/api/model-config').json()
            assert saved['has_key'] and saved['model'] == 'transport-fixture' and saved['status']['configured']
            cleared = client.delete('/api/model-config').json()
            assert not cleared['has_key'] and not cleared['status']['configured']
            assert cleared['base_url'] == cleared['model'] == ''
            jobs = client.get('/api/jobs').json()['items']
            assert len(jobs) == 3 and all(j['status'] == 'completed' for j in jobs)
            assert client.get('/api/papers').json()['total'] == 24
            assert client.get('/api/papers?reading_status=favorite').json()['total'] == 24
            assert client.get('/api/reports').json()['items'] == []
            catalog = client.get('/api/prompt-templates').json()
            assert catalog['bindings']['screen']['template_id'] == template_id
            assert catalog['bindings']['screen']['version'] == 1
            assert next(t for t in catalog['templates'] if t['id'] == template_id)['version'] == 2
            assert client.get('/api/document-templates').json()['bindings']['explanation']['id'] == custom_document['id']
        assert second.wait(timeout=30) == 0
        result = {'scope': 'isolated EXE/DPAPI/API transport fixture, not real model research',
                  'passed': ['starts with no Python/Node/Poppler on PATH', 'embedded frontend and API', 'backend manual available',
                             'light default, saved dark and live system theme', 'real browser form saves to frozen backend',
                             'encrypted key on disk', 'key never returned', 'actual HTTP test request',
                             'restart retains configuration', 'duplicate launch reuses instance',
                             'explicit clear takes effect', 'startup creates no jobs', 'children stop with launcher',
                             'bulk selection, favorite, trash and restore persist through actual UI/API',
                             'report revision/date deletion cleans files and persists after restart',
                             'custom template binding remains pinned after editing and restart']}
        target = ROOT / 'tests' / '.artifacts' / 'desktop-result.json'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, indent=2), encoding='utf-8')
        print(json.dumps(result))
        succeeded = True
    finally:
        for p in processes:
            if p.poll() is None:
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(p.pid), '/T', '/F'], capture_output=True, timeout=10)
                if p.poll() is None:
                    p.terminate()
                p.wait(timeout=10)
        server.shutdown()
        server.server_close()
        if succeeded:
            artifact_root = (ROOT / 'tests' / '.artifacts').resolve()
            resolved = directory.resolve()
            if resolved.is_relative_to(artifact_root) and resolved != artifact_root:
                shutil.rmtree(resolved)


if __name__ == '__main__':
    main()
