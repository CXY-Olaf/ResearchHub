"""Actual browser actions and actual process restart/exit on synthetic data only."""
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
from playwright.sync_api import sync_playwright, expect

from .management import seed

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe')
    args = parser.parse_args()
    folder = ROOT / 'tests' / '.artifacts' / ('lifecycle-' + uuid.uuid4().hex[:8])
    folder.mkdir(parents=True)
    seed(folder)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    command = [str(Path(args.exe).resolve())] if args.exe else [sys.executable, str(ROOT / 'scripts/desktop.py')]
    env = {**os.environ, 'RESEARCH_DATA_DIR': str(folder), 'PYTHONPATH': str(ROOT), 'ANALYZER_MODE': 'disabled'}
    client = httpx.Client(base_url=url, trust_env=False, timeout=3)
    with (folder / 'parent.log').open('w', encoding='utf-8') as log:
        process = subprocess.Popen(command + ['--no-browser', '--port', str(port)], cwd=ROOT, env=env, stdout=log, stderr=log,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            for _ in range(150):
                try:
                    control = client.get('/api/desktop-control').json()
                    if control.get('available'):
                        break
                except (httpx.HTTPError, ValueError):
                    pass
                time.sleep(.2)
            else:
                raise RuntimeError('Desktop did not become ready')
            original_instance = control['instance']
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                opener = browser.new_page(viewport={'width': 1440, 'height': 1000})
                opener.set_content('<button onclick="window.open(\'about:blank\')">Open workbench</button>')
                with opener.expect_popup() as opened:
                    opener.get_by_role('button').click()
                page = opened.value
                page.set_viewport_size({'width':1440,'height':1000})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(url + '/#settings', wait_until='networkidle')
                expect(page.get_by_role('button', name='退出程序', exact=True)).to_be_visible()
                # Editing the default output requires one explicit save action.
                page.get_by_role('button', name='编辑当前模板', exact=True).click()
                page.get_by_label('文档内容要求').fill('Synthetic usability fixture: explain methods and limitations.')
                page.get_by_role('button', name='保存并用于后续文档', exact=True).click()
                expect(page.get_by_text('模板已保存，后续文档使用此版本。')).to_be_visible()
                bound_id = client.get('/api/document-templates').json()['bindings']['explanation']['id']
                assert not bound_id.startswith('builtin_')
                page.goto(url + '/#settings?tab=plan', wait_until='networkidle')
                page.get_by_label('主题名称', exact=True).fill('Synthetic edited topic')
                page.get_by_role('tab', name='检索来源', exact=False).click()
                expect(page.get_by_role('button', name='添加来源', exact=True)).to_be_disabled()
                page.locator('.plan-source-buttons>button').filter(has_text='GitHub').click()
                page.get_by_role('button', name='删除此来源', exact=True).click()
                page.get_by_role('button', name='添加来源', exact=True).click()
                expect(page.get_by_label('来源显示名称', exact=True)).to_have_value('GitHub')
                page.get_by_role('button', name='保存研究方案', exact=True).click()
                expect(page.get_by_text('方案已保存，后续检索生效。', exact=True)).to_be_visible()
                assert client.get('/api/research-plan').json()['revision'] == 1
                assert client.get('/api/research-plan').json()['topics'][0]['name'] == 'Synthetic edited topic'
                analysis = client.get('/api/prompt-templates').json()
                disabled = analysis['bindings']['verify']
                assert client.put('/api/prompt-templates/bindings/verify', json={'template_id': disabled['template_id'], 'version': disabled['version'], 'enabled': False, 'confirmed': True}).status_code == 200
                assert client.patch('/api/settings', json={'preferences': {'max_model_calls': 2}}).status_code == 200
                page.goto(url + '/#settings?tab=analysis', wait_until='networkidle')
                expect(page.get_by_text('3 / 4 步骤已启用', exact=True)).to_be_visible()
                page.get_by_role('button', name='全部启用（推荐）', exact=True).click()
                expect(page.get_by_text('4 / 4 步骤已启用', exact=True)).to_be_visible()
                assert client.get('/api/prompt-templates').json()['call_budget'] == 12
                page.get_by_role('tab', name='撰写日报摘要', exact=False).click()
                expect(page.get_by_text('写入当天日报之前', exact=True)).to_be_visible()
                page.goto(url + '/#api', wait_until='networkidle')
                expect(page.get_by_role('link', name='使用手册', exact=True)).to_have_count(0)
                unavailable_config = {'mode': 'openai_compatible', 'model': 'Synthetic saved API', 'base_url': 'https://models.example/v1',
                                      'has_key': True, 'key_accessible': False, 'config_error': '无法解密已保存密钥；请在原 Windows 用户下运行或重新输入。', 'status': {'configured': False}}
                page.route('**/api/model-config', lambda route: route.fulfill(json=unavailable_config))
                page.reload(wait_until='networkidle')
                expect(page.locator('.current-interface h2')).to_have_text('Synthetic saved API')
                expect(page.get_by_text('原配置没有被删除。', exact=True)).to_be_visible()
                expect(page.locator('.saved-key-status')).to_have_text('密钥仍已保存 · 当前无法解密')
                page.screenshot(path=str(folder / 'unreadable-api.png'), full_page=True)
                page.unroute('**/api/model-config')
                page.goto(url + '/#settings?tab=general', wait_until='networkidle')
                expect(page.get_by_label('日报推荐条数', exact=True)).to_have_value('23')
                expect(page.get_by_label('其中正文精读篇数', exact=False)).to_have_count(0)
                page.get_by_label('日报推荐条数', exact=True).fill('1')
                invalid = page.locator('.quiet-settings form input:invalid').evaluate_all('(inputs) => inputs.map(input => ({value: input.value, min: input.min, max: input.max, label: input.closest("label")?.innerText}))')
                assert not invalid, invalid
                with page.expect_response(lambda response: '/api/settings' in response.url and response.request.method == 'PATCH') as saved_settings:
                    page.get_by_role('button', name='保存常规设置', exact=True).click()
                assert saved_settings.value.ok, saved_settings.value.text()
                expect(page.locator('.banner.success')).to_contain_text('常规设置已保存，下次生成日报使用。')
                assert client.get('/api/settings').json()['preferences']['report_limit'] == 1
                page.goto(url + '/#papers', wait_until='networkidle')
                page.get_by_label('每页展示数量').select_option('50')
                expect(page.locator('.selectable-paper')).to_have_count(24)
                page.get_by_role('button', name='批量选择', exact=True).click()
                page.get_by_role('checkbox', name='全选本页论文', exact=True).check()
                page.get_by_role('button', name='删除所选', exact=True).click()
                page.get_by_role('dialog').get_by_role('button', name='确认删除', exact=True).click()
                expect(page.locator('.selectable-paper')).to_have_count(0)
                page.get_by_role('button', name='回收站', exact=True).click()
                expect(page.locator('.selectable-paper')).to_have_count(24)
                page.get_by_role('button', name='清空回收站', exact=True).click()
                expect(page.get_by_role('dialog')).to_contain_text('24 篇')
                page.route('**/api/papers/batch', lambda route: route.fulfill(status=409, json={'detail': 'Synthetic blocked operation: retry after task stops.'}))
                page.get_by_role('button', name='确认永久删除', exact=True).click()
                expect(page.get_by_role('dialog').get_by_role('alert')).to_contain_text('Synthetic blocked operation')
                page.unroute('**/api/papers/batch')
                with page.expect_response(lambda response: '/api/papers/batch' in response.url and response.request.method == 'POST') as removal:
                    page.get_by_role('button', name='确认永久删除', exact=True).click()
                assert removal.value.ok, removal.value.text()
                expect(page.get_by_role('dialog')).to_have_count(0)
                page.screenshot(path=str(folder / 'after-purge.png'), full_page=True)
                (folder / 'after-purge.txt').write_text(page.locator('body').inner_text(), encoding='utf-8')
                expect(page.get_by_text('回收站是空的', exact=True)).to_be_visible()
                expect(page.get_by_role('button', name='清空回收站', exact=True)).to_be_disabled()
                # Desktop and narrow layouts must keep both controls visible.
                for width in (1440, 390):
                    page.set_viewport_size({'width': width, 'height': 900})
                    for route in ('papers?trash=true', 'settings', 'settings?tab=general', 'settings?tab=plan', 'settings?tab=analysis', 'api'):
                        page.goto(url + '/#' + route, wait_until='networkidle')
                        expect(page.get_by_role('button', name='退出程序', exact=True)).to_be_visible()
                        expect(page.get_by_role('button', name='重启程序', exact=True)).to_be_visible()
                        assert not page.evaluate('document.documentElement.scrollWidth > innerWidth'), (width, route)
                        if route == 'settings?tab=plan':
                            for panel in ('研究主题', '检索来源', 'AI 帮我设置'):
                                page.locator('.research-plan-page').get_by_role('tab', name=panel, exact=False).click()
                                assert not page.evaluate('document.documentElement.scrollWidth > innerWidth'), (width, panel)
                                page.screenshot(path=str(folder / f'plan-{panel}-{width}.png'), full_page=True)
                        if route == 'settings?tab=analysis':
                            expect(page.get_by_text('4 / 4 步骤已启用', exact=True)).to_be_visible()
                            page.screenshot(path=str(folder / f'analysis-{width}.png'), full_page=True)
                        if route == 'settings?tab=general':
                            expect(page.get_by_role('button', name='保存常规设置', exact=True)).to_be_visible()
                            page.screenshot(path=str(folder / f'general-{width}.png'), full_page=True)
                    page.screenshot(path=str(folder / f'controls-{width}.png'), full_page=True)
                page.goto(url + '/#papers?trash=true', wait_until='networkidle')
                page.get_by_role('button', name='重启程序', exact=True).click()
                page.get_by_role('button', name='确认重启', exact=True).click()
                expect(page.get_by_text('正在重启程序…', exact=True)).to_be_visible()
                expect(page.get_by_text('回收站是空的', exact=True)).to_be_visible(timeout=60000)
                assert client.get('/api/desktop-instance').json()['instance'] != original_instance
                assert client.get('/api/document-templates').json()['bindings']['explanation']['id'] == bound_id
                expect(page.get_by_label('每页展示数量')).to_have_value('50')
                assert not errors, errors
                page.get_by_role('button', name='退出程序', exact=True).click()
                with page.expect_event('close', timeout=30000):
                    page.get_by_role('button', name='确认退出', exact=True).click()
                assert not opener.is_closed(), 'Quitting must not close unrelated windows'
                browser.close()
            try:
                client.get('/api/status')
                raise AssertionError('API still serves after exit')
            except httpx.HTTPError:
                pass
            assert process.wait(timeout=10) == 0
            print(json.dumps({'ok': True, 'frozen': bool(args.exe), 'bulk_purge': 24,
                              'one_save_document_template': True, 'restart_reconnect': True, 'quit_stops_api': True,
                              'real_model_calls': 0, 'real_user_data_changed': False}))
        finally:
            try:
                current = client.get('/api/desktop-control').json()
                if current.get('available'):
                    client.post('/api/desktop-control', json={'action': 'quit', 'confirmed': True, 'token': current['token']})
                    time.sleep(1)
            except (httpx.HTTPError, ValueError):
                pass
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
            client.close()


if __name__ == '__main__':
    main()
