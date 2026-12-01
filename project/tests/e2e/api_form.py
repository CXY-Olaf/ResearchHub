"""Isolated browser contract test. All model config writes/tests are intercepted.

The fixture stays in this browser; it never enters the real database and never
sends a model request. Use check_browser.py for read-only real-backend QA.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:5201')
    args = parser.parse_args()
    output = Path(__file__).resolve().parents[2] / 'tests' / '.artifacts'
    output.mkdir(parents=True, exist_ok=True)
    os.chdir(output)
    config = {'mode': 'openai_compatible', 'base_url': 'https://fixture.example/v1',
              'model': 'fixture-only-model', 'has_key': True,
              'status': {'mode': 'openai_compatible', 'configured': True}}
    writes = []
    tests = []
    deletes = []

    def handle(route):
        if route.request.url.endswith('/test'):
            assert route.request.method == 'POST'
            tests.append(True)
            route.fulfill(json={'ok': True, 'message': 'Intercepted contract fixture; no model request sent.'})
        elif route.request.method == 'PUT':
            payload = route.request.post_data_json
            writes.append(payload)
            for key in ('mode', 'base_url', 'model'):
                config[key] = payload[key]
            if payload.get('clear_key'):
                config['has_key'] = False
            elif payload.get('api_key'):
                config['has_key'] = True
            route.fulfill(json=config)
        elif route.request.method == 'DELETE':
            deletes.append(True)
            config.update(mode='disabled', base_url='', model='', has_key=False, status={'mode': 'disabled', 'configured': False})
            route.fulfill(json=config)
        else:
            assert route.request.method == 'GET'
            route.fulfill(json=config)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.route('**/api/model-config**', handle)
        page.goto(args.url.rstrip('/') + '/#api', wait_until='networkidle')
        assert page.locator('.model-diagnostics').count() == 0
        assert page.locator('.interface-editor').get_attribute('open') is None
        page.get_by_role('button', name='编辑接口', exact=True).click()
        key = page.locator('#model-api-key')
        expect(key).to_have_value('')
        expect(key).to_have_attribute('type', 'password')
        expect(key).to_have_attribute('placeholder', '已保存密钥 · 留空保留原密钥')
        page.get_by_role('button', name='保存并生效').click()
        expect(page.get_by_text('接口配置已保存。')).to_be_visible()
        assert 'api_key' not in writes[-1] and 'clear_key' not in writes[-1]
        page.goto(args.url.rstrip('/') + '/#help', wait_until='networkidle')
        page.locator('.help-diagnostics>summary').click()
        expect(page.get_by_text('点击下方按钮会使用已保存的配置发送一次小型模型请求，可能产生少量费用。')).to_be_visible()
        page.get_by_role('button', name='发送一次测试请求', exact=True).click()
        expect(page.get_by_text('接口测试成功', exact=True)).to_be_visible()
        assert len(tests) == 1
        page.goto(args.url.rstrip('/') + '/#api', wait_until='networkidle')
        page.get_by_role('button', name='编辑接口', exact=True).click()
        key.fill('fixture-only-not-a-real-key')
        assert page.get_by_role('button', name='发送一次测试请求', exact=True).count() == 0
        page.get_by_role('button', name='保存并生效').click()
        expect(key).to_have_value('')
        assert writes[-1].get('api_key') == 'fixture-only-not-a-real-key'
        page.get_by_role('button', name='编辑接口', exact=True).click()
        page.get_by_label('保存时删除已保存的密钥').check()
        expect(key).to_be_disabled()
        page.get_by_role('button', name='保存并生效').click()
        expect(page.locator('.saved-key-status')).to_have_text('未保存密钥')
        assert writes[-1].get('clear_key') is True and 'api_key' not in writes[-1]
        page.get_by_role('button', name='删除当前接口', exact=True).click()
        expect(page.get_by_role('dialog')).to_be_visible()
        assert len(deletes) == 0
        page.get_by_role('button', name='取消', exact=True).click()
        expect(page.get_by_role('dialog')).to_have_count(0)
        assert len(deletes) == 0
        page.get_by_role('button', name='删除当前接口', exact=True).click()
        page.get_by_role('button', name='确认删除接口', exact=True).click()
        expect(page.get_by_role('button', name='添加接口', exact=True)).to_be_visible()
        assert len(deletes) == 1
        page.get_by_role('button', name='添加接口', exact=True).click()
        expect(page.locator('#model-mode')).to_have_value('openai_compatible')
        assert page.evaluate('localStorage.getItem("api_key")') is None
        browser.close()
    print(json.dumps({'ok': True, 'intercepted_saves': len(writes), 'intercepted_deletes': len(deletes),
                      'intercepted_model_tests': len(tests), 'real_writes': 0,
                      'real_model_calls': 0}))


if __name__ == '__main__':
    main()
