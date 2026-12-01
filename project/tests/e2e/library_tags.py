"""Synthetic browser/API check of actual coarse tags, multi-select and narrow layouts."""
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

from backend.app.db import Store
from backend.app.settings import config, now

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe', type=Path)
    args = parser.parse_args()
    folder = ROOT.parent / '.cache' / ('tags-ui-' + uuid.uuid4().hex[:6])
    folder.mkdir(parents=True)
    store = Store(folder)
    methods = [tag['id'] for tag in config()['taxonomy']['method'] if tag.get('parent')][:12]
    for index in range(12):
        store.upsert_paper({'title': f'Synthetic tag fixture {index:02d}', 'authors': ['Synthetic Author'],
            'arxiv_id': f'2612.{index:05d}', 'version': 1, 'source': 'arxiv',
            'abstract': 'Synthetic streaming video and memory example for interface verification.',
            'published': now(), 'url': 'https://example.org/synthetic-tags',
            'tags': {'domain': ['video_streaming' if index % 2 else 'speech_streaming'],
                     'task': ['continuous_perception'], 'method': [methods[index]]},
            'relevance': {'score': 80}})
    store.upsert_paper({'title': 'Synthetic unlabelled fixture', 'authors': ['Synthetic Author'],
                       'url': 'https://example.org/unlabelled', 'source': 'arxiv', 'tags': {'domain': [], 'task': [], 'method': []}})
    store.engine.dispose()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    env = {**os.environ, 'RESEARCH_DATA_DIR': str(folder), 'ANALYZER_MODE': 'disabled'}
    log = (folder / 'server.log').open('w', encoding='utf-8')
    command = [str(args.exe.resolve()), '--no-browser', '--port', str(port)] if args.exe else [sys.executable, '-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', str(port)]
    process = subprocess.Popen(command, cwd=folder if args.exe else ROOT, env=env, stdout=log, stderr=log,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        with httpx.Client(base_url=url, trust_env=False) as client:
            for _ in range(100):
                try:
                    if client.get('/api/status').status_code == 200: break
                except httpx.HTTPError: pass
                time.sleep(.15)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            errors = []; page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(url + '/#papers', wait_until='networkidle')
            panel = page.get_by_role('region', name='粗读标签')
            expect(panel).to_be_visible()
            expect(page.locator('.selectable-paper')).to_have_count(13)
            panel.get_by_role('button', name='视频流式理解').click()
            expect(page.locator('.selectable-paper')).to_have_count(6)
            panel.get_by_role('button', name='语音流式交互').click()
            expect(page.locator('.selectable-paper')).to_have_count(12)
            panel.get_by_role('button', name='视频流式理解').click()
            expect(page.locator('.selectable-paper')).to_have_count(6)
            panel.get_by_role('button', name='研究方法').click()
            expect(panel.locator('.library-category-chip')).to_have_count(8)
            expect(panel.get_by_role('button', name='信息表征')).to_have_count(0)
            panel.get_by_role('button', name='展开其余').click()
            expect(panel.locator('.library-category-chip')).to_have_count(12)
            panel.get_by_role('button', name='未标注').click()
            expect(page.locator('.selectable-paper')).to_have_count(1)
            panel.get_by_role('button', name='返回全部标签').click()
            expect(page.locator('.selectable-paper')).to_have_count(13)
            panel.get_by_role('button', name='研究领域').click()
            for width in (1440, 820, 390):
                page.set_viewport_size({'width': width, 'height': 1000})
                assert not page.evaluate('document.documentElement.scrollWidth > innerWidth + 1')
                page.screenshot(path=str(folder / f'library-{width}.png'))
            page.goto(url + '/#settings?tab=general', wait_until='networkidle')
            page.get_by_label('页面主题', exact=True).select_option('dark')
            page.goto(url + '/#papers', wait_until='networkidle')
            expect(page.get_by_role('region', name='粗读标签')).to_be_visible()
            expect(page.locator('.selectable-paper')).to_have_count(13)
            page.screenshot(path=str(folder / 'library-dark-390.png'))
            assert not page.evaluate('document.documentElement.scrollWidth > innerWidth + 1')
            assert not errors, errors
            browser.close()
        print(json.dumps({'folder': str(folder), 'result': 'passed', 'real_model_calls': 0}, ensure_ascii=True))
    finally:
        if args.exe:
            with httpx.Client(base_url=url, trust_env=False) as control:
                state = control.get('/api/desktop-control').json()
                response = control.post('/api/desktop-control', json={'action': 'quit', 'confirmed': True, 'token': state['token']})
                response.raise_for_status()
            process.wait(timeout=20)
        else:
            process.terminate(); process.wait(timeout=20)
        log.close()


if __name__ == '__main__':
    main()
