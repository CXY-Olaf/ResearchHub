"""Actual browser -> local API -> SQLite/files acceptance, using isolated fixtures."""
from __future__ import annotations
import json
import os
from pathlib import Path
import socket
import shutil
import subprocess
import sys
import time
import uuid

import httpx
from playwright.sync_api import expect, sync_playwright

from backend.app.db import Store
from backend.app.reports import archive
from backend.app.settings import dumps, now, today

ROOT = Path(__file__).resolve().parents[2]


def seed(directory):
    from datetime import date, timedelta
    s = Store(directory)
    papers = []
    for number in range(24):
        paper, event = s.upsert_paper({
            'title': f'Synthetic management fixture {number + 1:02d}', 'authors': ['Synthetic Author'],
            'arxiv_id': f'2611.{number + 1:05d}', 'version': 'v1', 'source': 'arxiv',
            'published': today() + 'T00:00:00+00:00', 'abstract': 'Synthetic browser management data, not a real research finding.',
            'url': 'https://example.org/synthetic-management', 'reading_level': 'abstract_screened',
            'relevance': {'score': 80, 'reason': 'Synthetic management fixture only.'},
            'tags': {'domain': ['video_streaming'], 'task': [], 'method': []},
        })
        papers.append({**paper, 'event_type': event})
    days = [(date.fromisoformat(today()) - timedelta(days=1)).isoformat(), today(), today()]
    for index, day in enumerate(days):
        jid = 'job_e2e_management_' + str(index)
        checkpoint = {'papers': papers, 'window_start': '2026-01-01', 'preferences': {'report_limit': 23}}
        with s.connect(True) as db:
            db.execute('INSERT INTO jobs(id,report_date,kind,status,idempotency_key,request,checkpoint,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                       (jid, day, 'daily', 'completed', jid, '{}', dumps(checkpoint), now(), now()))
        archive(s, {'id': jid, 'report_date': day, 'checkpoint': checkpoint}, papers, [], [])
    s.engine.dispose()
    return days[0]


def exercise(page, url, directory, yesterday):
    client = httpx.Client(base_url=url, timeout=20, trust_env=False)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url + '/#papers')
    expect(page.locator('.selectable-paper')).to_have_count(20)
    expect(page.locator('.filters')).to_be_hidden()
    assert '无实质变化' not in page.locator('.library-results').inner_text()
    page.get_by_role('button', name='批量选择', exact=True).click()
    page.get_by_role('checkbox', name='全选本页论文', exact=True).check()
    expect(page.get_by_text('已选 20 篇', exact=True)).to_be_visible()
    page.get_by_role('button', name='选择全部结果', exact=True).click()
    expect(page.get_by_text('已选 24 篇', exact=True)).to_be_visible()
    page.locator('.bulk-actions').get_by_role('button', name='收藏', exact=True).click()
    expect(page.get_by_role('status')).to_contain_text('阅读状态已更新')
    assert client.get('/api/papers?reading_status=favorite').json()['total'] == 24
    page.reload()
    expect(page.locator('.selectable-paper')).to_have_count(20)
    page.get_by_role('button', name='批量选择', exact=True).click()
    page.get_by_role('button', name='选择全部结果', exact=True).click()
    page.get_by_role('button', name='删除所选', exact=True).click()
    expect(page.get_by_role('dialog')).to_contain_text('24 篇')
    page.get_by_role('dialog').get_by_role('button', name='取消', exact=True).click()
    assert client.get('/api/papers').json()['total'] == 24
    page.get_by_role('button', name='删除所选', exact=True).click()
    page.get_by_role('dialog').get_by_role('button', name='确认删除', exact=True).click()
    expect(page.locator('.selectable-paper')).to_have_count(0)
    assert client.get('/api/papers').json()['total'] == 0
    page.get_by_role('button', name='回收站', exact=True).click()
    expect(page.locator('.selectable-paper')).to_have_count(20)
    page.get_by_role('button', name='选择全部结果', exact=True).click()
    page.get_by_role('button', name='恢复所选', exact=True).click()
    expect(page.locator('.selectable-paper')).to_have_count(0)
    page.get_by_role('button', name='全部论文', exact=True).click()
    expect(page.locator('.selectable-paper')).to_have_count(20)
    page.get_by_role('button', name='筛选论文', exact=True).click()
    expect(page.locator('.filters')).to_be_visible()
    page.get_by_role('button', name='收起筛选', exact=True).click()
    # Two viewport screenshots use the real response and persisted fixture records.
    target = ROOT / 'tests' / '.artifacts' / 'management'
    target.mkdir(parents=True, exist_ok=True)
    for width in (1440, 390):
        page.set_viewport_size({'width': width, 'height': 1000})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        page.screenshot(path=str(target / f'papers-{width}.png'), full_page=False)
    page.set_viewport_size({'width': 1440, 'height': 1000})
    page.locator('.paper-row h3 a').first.click()
    expect(page.locator('.metadata-grid')).to_contain_text('第 1 版')
    page.goto(url + '/#archive')
    expect(page.locator('.briefing-archive-row')).to_have_count(2)
    page.get_by_role('button', name='管理归档', exact=True).click()
    page.get_by_role('checkbox', name='全选日期', exact=True).check()
    expect(page.get_by_text('已选 2 天', exact=True)).to_be_visible()
    page.get_by_role('checkbox', name='全选日期', exact=True).uncheck()
    page.get_by_role('checkbox', name='选择 ' + yesterday, exact=True).check()
    page.get_by_role('button', name='删除所选归档', exact=True).click()
    page.get_by_role('dialog').get_by_role('button', name='确认删除', exact=True).click()
    expect(page.locator('.briefing-archive-row')).to_have_count(1)
    assert not (directory / 'reports' / yesterday[:4] / yesterday[5:7] / yesterday).exists()
    page.goto(url + '/#today')
    expect(page.locator('.daily-briefing')).to_be_visible()
    expect(page.get_by_text('已归档', exact=True)).to_be_visible()
    expect(page.get_by_role('button', name='下载粗读 PDF', exact=True)).to_be_visible()
    assert 'Markdown' not in page.locator('main').inner_text()
    assert 'JSON' not in page.locator('main').inner_text()
    assert '修订' not in page.locator('main').inner_text()
    page.get_by_role('link', name='查看历史归档', exact=True).click()
    expect(page.locator('.daily-briefing')).to_be_visible()
    page.get_by_label('归档操作', exact=True).click()
    page.get_by_role('button', name='删除当天归档', exact=True).click()
    page.get_by_role('dialog').get_by_role('button', name='确认删除', exact=True).click()
    expect(page.get_by_text('还没有归档', exact=True)).to_be_visible()
    expect(page.locator('.briefing-archive-row')).to_have_count(0)
    assert client.get('/api/reports').json()['items'] == []
    assert client.get('/api/papers').json()['total'] == 24
    # Actual template editor, confirmation and stored draft version behavior.
    page.goto(url + '/#settings?tab=templates')
    page.get_by_role('tab', name='筛选相关论文', exact=False).click()
    page.get_by_role('button', name='自建模板', exact=True).click()
    page.locator('#prompt-template-name').fill('Browser fixture template')
    page.locator('#prompt-template-body').fill('Synthetic browser template, preserve evidence and uncertainty.')
    page.get_by_role('button', name='保存草稿', exact=True).click()
    expect(page.get_by_role('button', name='编辑草稿', exact=True)).to_be_visible()
    page.locator('#prompt-feature-enabled').check()
    page.get_by_role('button', name='确认接入', exact=True).click()
    page.get_by_role('button', name='确认接入并保存', exact=True).click()
    expect(page.get_by_text('绑定已更新。', exact=True)).to_be_visible()
    binding = client.get('/api/prompt-templates').json()['bindings']['screen']
    assert binding['name'] == 'Browser fixture template' and binding['enabled']
    page.get_by_role('button', name='编辑草稿', exact=True).click()
    page.locator('#prompt-template-body').fill('Synthetic browser second draft, preserve evidence and uncertainty.')
    page.get_by_role('button', name='保存草稿', exact=True).click()
    expect(page.get_by_role('button', name='编辑草稿', exact=True)).to_be_visible()
    catalog = client.get('/api/prompt-templates').json()
    assert catalog['bindings']['screen']['version'] == 1
    assert next(t for t in catalog['templates'] if t['id'] == binding['template_id'])['version'] == 2
    assert client.delete('/api/prompt-templates/' + binding['template_id']).status_code == 409
    # A changed server range must change the form without a frontend rebuild.
    settings_response = client.get('/api/settings').json()
    settings_response['ranges']['report_limit'] = [3, 5]
    settings_response['preferences']['report_limit'] = 4
    page.route('**/api/settings', lambda route: route.fulfill(json=settings_response))
    page.goto(url + '/#settings?tab=general')
    field = page.get_by_label('日报推荐条数', exact=True)
    expect(field).to_have_attribute('min', '3')
    expect(field).to_have_attribute('max', '5')
    expect(field).to_have_value('4')
    page.unroute('**/api/settings')
    assert not errors, errors
    client.close()
    return binding['template_id']


def main():
    directory = ROOT / 'tests' / '.artifacts' / ('management-' + uuid.uuid4().hex[:8])
    directory.mkdir(parents=True)
    yesterday = seed(directory)
    os.chdir(directory.parent)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    env = {**os.environ, 'RESEARCH_DATA_DIR': str(directory), 'ANALYZER_MODE': 'disabled', 'PYTHONPATH': str(ROOT)}
    url = f'http://127.0.0.1:{port}'
    log = (directory / 'server.log').open('w', encoding='utf-8')
    process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', str(port)], env=env, cwd=directory, stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
    succeeded = False
    try:
        for _ in range(80):
            try:
                if httpx.get(url + '/api/status', timeout=1, trust_env=False).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(.2)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            exercise(page, url, directory, yesterday)
            browser.close()
        result = {'passed': True, 'scope': 'isolated actual browser/API/SQLite/files, no paid model', 'papers': 24}
        (ROOT / 'tests' / '.artifacts' / 'management-result.json').write_text(json.dumps(result), encoding='utf-8')
        print(json.dumps(result))
        succeeded = True
    finally:
        process.terminate()
        process.wait(timeout=10)
        log.close()
        if succeeded:
            artifact_root = (ROOT / 'tests' / '.artifacts').resolve()
            resolved = directory.resolve()
            if resolved.is_relative_to(artifact_root) and resolved != artifact_root:
                shutil.rmtree(resolved)


if __name__ == '__main__':
    main()
