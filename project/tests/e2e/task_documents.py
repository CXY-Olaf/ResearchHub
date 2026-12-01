"""Actual browser/API/files checks beside an isolated running task; no real model."""
import argparse
import hashlib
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
from backend.app.reports import archive
from backend.app.settings import dumps, now, today
from tests.test_task_history import job

ROOT = Path(__file__).resolve().parents[2]


def seed(directory):
    store = Store(directory)
    papers = []
    for i in range(3):
        p, _ = store.upsert_paper({'title': f'Synthetic browser paper {i + 1}', 'authors': ['Fixture'], 'arxiv_id': f'2611.{40000 + i}', 'version': 'v1', 'published': today(), 'abstract': 'Synthetic isolated browser fixture. Not an actual research result.', 'source': 'fixture', 'relevance': {'score': 80}})
        papers.append({**p, 'event_type': 'new_paper'})
    terminal = [job(store, day=today(), kind='daily' if i == 0 else 'historical') for i in range(24)]
    cp = {'papers': papers, 'preferences': {'report_limit': 23}, 'window_start': today()}
    with store.connect(True) as db:
        db.execute('UPDATE jobs SET checkpoint=? WHERE id=?', (dumps(cp), terminal[0]))
    report = archive(store, {'id': terminal[0], 'report_date': today(), 'checkpoint': cp}, papers, [], [])
    running = job(store, 'running', today(), 'daily')
    with store.connect(True) as db:
        db.execute('UPDATE jobs SET lease_until=?,owner=? WHERE id=?', (time.time() + 7200, 'isolated-fixture', running))
    folder = directory / 'documents' / terminal[0] / 'revisions' / 'doc_browser_fixture'
    folder.mkdir(parents=True)
    (folder / 'document.pdf').write_bytes(b'%PDF-1.4\nsynthetic browser download fixture')
    (folder / 'document.tex').write_text('Synthetic editable source marker', encoding='utf-8')
    document = {'id': 'doc_browser_fixture', 'job_id': terminal[0], 'paper_id': papers[0]['id'], 'kind': 'slides', 'status': 'completed', 'partial': False, 'created_at': now(), 'files': {fmt: str((folder / filename).relative_to(directory)) for fmt, filename in [('pdf', 'document.pdf'), ('tex', 'document.tex')]}}
    with store.connect(True) as db:
        db.execute('INSERT INTO document_artifacts VALUES(?,?,?,?,?,?)', (document['id'], terminal[0], papers[0]['id'], 'slides', dumps(document), document['created_at']))
    from tests.test_documents import seed_reading
    seed_reading(store, papers[0])
    original = store.job(running)
    store.engine.dispose()
    return running, original, report


def exercise(page, url, directory, running, original, report):
    client = httpx.Client(base_url=url, trust_env=False, timeout=20)
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto(url + '/#papers?tab=tasks')
    expect(page.locator('.task-history-table tbody tr')).to_have_count(20)
    page.get_by_label('每页显示', exact=True).select_option('50')
    expect(page.locator('.task-history-table tbody tr')).to_have_count(25)
    row = page.locator(f'.task-history-table tbody tr[data-record-id="{running}"]')
    expect(row.get_by_role('checkbox')).to_be_disabled()
    row.get_by_role('button', name='编辑记录', exact=True).click()
    dialog = page.get_by_role('dialog')
    dialog.get_by_label('记录名称', exact=True).fill('正在执行的汇报备注')
    dialog.get_by_label('备注', exact=True).fill('只改名称和备注，任务继续运行')
    dialog.get_by_role('button', name='保存记录', exact=True).click()
    expect(dialog).to_have_count(0)
    row.get_by_role('button', name='查看进度', exact=True).click()
    expect(page.get_by_role('region', name='已选任务详情', exact=True)).to_be_in_viewport()
    page.get_by_role('button', name='收起详情', exact=True).click()
    page.get_by_role('button', name='添加手动记录', exact=True).click()
    dialog.get_by_label('记录名称', exact=True).fill('浏览器手动日志')
    dialog.get_by_label('备注', exact=True).fill('测试增删改查和跨页批量整理')
    dialog.get_by_role('button', name='保存记录', exact=True).click()
    expect(page.locator('.task-history-table tbody tr')).to_have_count(26)
    page.get_by_label('查找记录', exact=True).fill('浏览器手动日志')
    expect(page.locator('.task-history-table tbody tr')).to_have_count(1)
    page.locator('.task-history-table').get_by_role('button', name='编辑记录', exact=True).click()
    dialog.get_by_label('备注', exact=True).fill('备注已从浏览器修改')
    dialog.get_by_role('button', name='保存记录', exact=True).click()
    expect(page.locator('.task-note')).to_contain_text('备注已从浏览器修改')
    page.get_by_label('查找记录', exact=True).fill('')
    expect(page.locator('.task-history-table tbody tr')).to_have_count(26)
    page.get_by_role('button', name='选择全部可整理记录', exact=True).click()
    expect(page.get_by_text('已选 25 条', exact=True)).to_be_visible()
    expect(page.get_by_role('status')).to_contain_text('已跳过 1 条')
    page.get_by_role('button', name='删除所选记录', exact=True).click()
    expect(dialog).to_contain_text('25 条记录')
    dialog.get_by_role('button', name='移入任务回收站', exact=True).click()
    expect(page.locator('.task-history-table tbody tr')).to_have_count(1)
    page.get_by_role('button', name='任务回收站', exact=True).click()
    expect(page.locator('.task-history-table tbody tr')).to_have_count(25)
    page.get_by_role('button', name='选择全部可整理记录', exact=True).click()
    page.get_by_role('button', name='恢复所选记录', exact=True).click()
    dialog.get_by_role('button', name='确认恢复', exact=True).click()
    expect(page.get_by_text('任务回收站为空', exact=True)).to_be_visible()
    page.get_by_role('button', name='全部记录', exact=True).click()
    expect(page.locator('.task-history-table tbody tr')).to_have_count(26)
    page.get_by_role('button', name='选择全部可整理记录', exact=True).click()
    page.get_by_role('button', name='删除所选记录', exact=True).click()
    dialog.get_by_role('button', name='移入任务回收站', exact=True).click()
    page.get_by_role('button', name='任务回收站', exact=True).click()
    expect(page.locator('.task-history-table tbody tr')).to_have_count(25)
    page.get_by_role('button', name='选择全部可整理记录', exact=True).click()
    page.get_by_role('button', name='永久清理所选记录', exact=True).click()
    page.route('**/api/task-history/batch', lambda route: route.fulfill(status=409, json={'detail': '合成冲突：请检查选中记录'}))
    dialog.get_by_role('button', name='确认永久清理', exact=True).click()
    expect(dialog.get_by_role('alert')).to_contain_text('合成冲突')
    page.unroute('**/api/task-history/batch')
    dialog.get_by_role('button', name='确认永久清理', exact=True).click()
    expect(page.get_by_text('任务回收站为空', exact=True)).to_be_visible()
    assert client.get('/api/jobs/' + running).json() == original
    assert client.get('/api/papers').json()['total'] == 3
    assert client.get('/api/reports/' + today()).json() == report
    page.goto(url + '/#today')
    expect(page.get_by_role('button', name='检查新增', exact=True)).to_be_disabled()
    expect(page.locator('.briefing-body')).to_be_visible()
    expect(page.locator('.document-generate')).to_have_count(0)
    expect(page.get_by_text('选择论文和要生成的文档', exact=True)).to_have_count(0)
    page.goto(url + '/#papers')
    expect(page.locator('.selectable-paper')).to_have_count(3)
    page.get_by_role('button', name='批量选择', exact=True).click()
    for number in (2, 3):
        page.locator('.selectable-paper').filter(has_text=f'Synthetic browser paper {number}').get_by_role('checkbox').check()
    page.get_by_role('button', name='精读所选论文', exact=True).click()
    expect(dialog).to_contain_text('精读选中的 2 篇论文')
    dialog.get_by_role('checkbox', name='论文译文 PDF', exact=True).uncheck()
    dialog.get_by_role('button', name='加入精读队列', exact=True).click()
    expect(page.get_by_role('heading', name='文档与下载', exact=True)).to_be_visible()
    expect(page.locator('.reading-paper-card')).to_have_count(3)
    assert len(client.get('/api/reading-queue').json()['items']) == 3
    assert len(client.get('/api/documents').json()['items']) == 1
    assert client.get('/api/jobs/' + running).json() == original
    assert client.post('/api/reports/' + today() + '/documents', json={'paper_ids': [report['items'][1]['id']]}).status_code == 409
    page.get_by_role('button', name='处理中', exact=True).click()
    expect(page.locator('.reading-paper-card')).to_have_count(2)
    page.get_by_role('button', name='可下载', exact=True).click()
    expect(page.locator('.reading-paper-card')).to_have_count(1)
    with page.expect_download() as info:
        page.get_by_role('link', name='下载演示稿 PDF', exact=True).click()
    download = info.value
    saved = directory / 'downloaded.pdf'
    download.save_as(saved)
    assert saved.read_bytes().startswith(b'%PDF')
    assert 'Synthetic browser paper 1' in download.suggested_filename
    expect(page.get_by_role('link', name='下载可编辑 .tex', exact=True)).not_to_be_visible()
    page.get_by_text('源码与记录', exact=True).click()
    expect(page.get_by_role('link', name='下载可编辑 .tex', exact=True)).to_be_visible()
    assert client.get('/api/documents/doc_browser_fixture/location').status_code == 200
    folder_calls = []
    page.route('**/api/documents/doc_browser_fixture/open-folder', lambda route: (folder_calls.append(route.request.method), route.fulfill(json={'path': str(directory / 'documents')}))[-1])
    page.get_by_role('button', name='打开所在文件夹', exact=True).click()
    expect(page.get_by_role('status')).to_contain_text('文件夹：')
    assert folder_calls == ['POST']
    page.get_by_role('button', name='全部', exact=True).click()
    for route in ('papers?tab=tasks', 'documents', 'today'):
        page.goto(url + '/#' + route)
        if route.startswith('papers'):
            page.get_by_role('button', name='全部记录', exact=True).click()
            expect(page.locator('.task-history-table tbody tr')).to_have_count(1)
        elif route == 'documents':
            expect(page.locator('.reading-paper-card')).to_have_count(3)
        else:
            expect(page.locator('.briefing-body')).to_be_visible()
        for width in (1440, 390):
            page.set_viewport_size({'width': width, 'height': 1000})
            expect(page.get_by_role('link', name='使用帮助', exact=True)).to_be_visible()
            controls = page.locator('.sidebar-utilities').bounding_box()
            assert controls['x'] < 250 and controls['y'] > 750
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
            page.screenshot(path=str(directory / f'{route.split("?")[0]}-{width}.png'), full_page=True)
    assert client.get('/api/jobs/' + running).json() == original
    assert not errors, errors
    client.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe', type=Path)
    args = parser.parse_args()
    directory = ROOT / 'tests' / '.artifacts' / ('task-documents-' + uuid.uuid4().hex[:8])
    directory.mkdir(parents=True)
    running, original, report = seed(directory)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    env = {**os.environ, 'RESEARCH_DATA_DIR': str(directory), 'ANALYZER_MODE': 'disabled', 'PYTHONPATH': str(ROOT)}
    command = [str(args.exe.resolve()), '--no-browser', '--port', str(port)] if args.exe else [sys.executable, '-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', str(port)]
    log = (directory / 'server.log').open('w', encoding='utf-8')
    process = subprocess.Popen(command, env=env, cwd=directory, stdout=log, stderr=log, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        for _ in range(200):
            try:
                if httpx.get(url + '/api/status', trust_env=False, timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(.2)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            page.set_default_timeout(10000)
            try:
                exercise(page, url, directory, running, original, report)
            except Exception:
                page.screenshot(path=str(directory / 'failed.png'), full_page=True)
                (directory / 'failed.html').write_text(page.content(), encoding='utf-8')
                raise
            browser.close()
        print(json.dumps({'passed': True, 'frozen': bool(args.exe), 'active_job_unchanged': True, 'batch_records': 25, 'downloads': True, 'selected_reading_waits': 2, 'coarse_never_generates': True, 'paper_grouped_files': True, 'left_bottom_icons': True, 'real_model_calls': 0, 'real_pdf_compilation': False}))
    finally:
        if args.exe:
            store = Store(directory)
            with store.connect(True) as db:
                db.execute("UPDATE document_queue SET cancelled_at=? WHERE job_id IS NULL", (now(),))
                db.execute("UPDATE reading_queue SET cancelled_at=? WHERE job_id IS NULL", (now(),))
                db.execute("UPDATE jobs SET status='completed' WHERE id=?", (running,))
            store.engine.dispose()
            try:
                client = httpx.Client(base_url=url, trust_env=False, timeout=5)
                state = client.get('/api/desktop-control').json()
                client.post('/api/desktop-control', json={'action': 'quit', 'confirmed': True, 'token': state['token']})
                process.wait(timeout=15)
                client.close()
            except (httpx.HTTPError, subprocess.TimeoutExpired, KeyError):
                process.terminate()
        else:
            process.terminate()
        process.wait(timeout=15)
        log.close()


if __name__ == '__main__':
    main()
