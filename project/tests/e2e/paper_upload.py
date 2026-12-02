"""Offline browser check: real PDF upload, coarse admission and reading choice."""
import os
from pathlib import Path
import socket
import threading
import time
import uuid

os.environ['ANALYZER_MODE'] = 'disabled'

import uvicorn
from playwright.sync_api import expect, sync_playwright

from backend.app import analysis, main, pipeline, prompt_analysis, paper_imports
from backend.app.db import Store
from tests.test_paper_imports import pdf


def run():
    root = Path(__file__).resolve().parents[3]
    folder = root / '.cache' / ('upload-browser-' + uuid.uuid4().hex[:8])
    folder.mkdir(parents=True)
    store = Store(folder)
    main.Store = lambda: Store(folder)
    def no_model(*_args, **_kw):
        raise AssertionError('Browser verification must not call a model')
    analysis._call_api = analysis._call_cli = no_model
    def coarse(feature, binding, papers, *_args):
        p = papers[0]
        item = {'paper_id': p['id'], 'quote': 'streaming video perception'}
        if feature == 'screen':
            item.update(overview='使用记忆检索研究流式视频感知。', keywords=['流式视频', '记忆检索'], score=75, reason='Synthetic fixture only.')
        else:
            item['tags'] = {'domain': ['video_streaming'], 'task': ['continuous_perception'], 'method': ['memory_retrieval']}
        return {'feature': feature, 'status': 'completed', 'items': [item], 'model_calls_actual': 0}
    prompt_analysis.run_stage = coarse
    paper_imports.enrich = lambda *_: {'metadata_lookup': {'version': 1, 'status': 'not_found'}}
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(main.app, host='127.0.0.1', port=port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True); thread.start()
    for _ in range(100):
        if server.started: break
        time.sleep(.05)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            errors=[]; page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(f'http://127.0.0.1:{port}/#papers', wait_until='networkidle')
            page.get_by_role('button', name='上传 PDF', exact=True).click()
            dialog = page.get_by_role('dialog')
            expect(dialog).to_be_visible()
            dialog.get_by_role('button', name='上传论文说明').hover()
            expect(dialog.get_by_role('tooltip')).to_be_visible()
            dialog.get_by_label('选择论文 PDF').set_input_files({'name': 'my-paper.pdf', 'mimeType': 'application/pdf', 'buffer': pdf()})
            dialog.get_by_role('button', name='上传并粗读').click()
            expect(dialog.get_by_role('link', name='查看论文', exact=True)).to_be_visible()
            dialog.get_by_role('button', name='完成', exact=True).click()
            expect(page.locator('.library-paper-card')).to_have_count(1)
            with store.connect() as db:
                assert db.execute("SELECT count(*) FROM papers WHERE json_extract(payload,'$.library_state')='uploaded'").fetchone()[0] == 1
            job = store.claim('browser-test'); assert job['kind'] == 'import'
            pipeline.run(store, job, 'browser-test')
            assert store.job(job['id'])['status'] == 'completed'
            page.reload(wait_until='networkidle')
            expect(page.get_by_role('button', name='我上传的', exact=True)).to_have_class('active')
            expect(page.locator('.library-paper-card')).to_have_count(1)
            expect(page.get_by_text('使用记忆检索研究流式视频感知。', exact=True)).to_be_visible()
            page.screenshot(path=str(folder/'library-desktop.png'), full_page=True)
            page.get_by_role('button', name='选择精读', exact=True).click()
            expect(page.get_by_role('dialog')).to_be_visible()
            page.get_by_role('dialog').get_by_role('button', name='取消', exact=True).click()
            page.get_by_role('link', name='Synthetic uploaded research', exact=True).click()
            expect(page.get_by_role('link', name='查看上传 PDF', exact=True)).to_be_visible()
            page.goto(f'http://127.0.0.1:{port}/#history/{job["id"]}', wait_until='networkidle')
            expect(page.get_by_role('heading', name='上传论文粗读', exact=True)).to_be_visible()
            page.goto(f'http://127.0.0.1:{port}/#papers?source=uploaded', wait_until='networkidle')
            page.set_viewport_size({'width': 390, 'height': 844})
            page.screenshot(path=str(folder/'library-mobile.png'), full_page=True)
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'Mobile overflow'
            page.get_by_role('button', name='上传 PDF', exact=True).click()
            page.get_by_label('选择论文 PDF').set_input_files({'name': 'duplicate.pdf', 'mimeType': 'application/pdf', 'buffer': pdf()})
            page.get_by_role('button', name='上传并粗读', exact=True).click()
            expect(page.get_by_role('link', name='查看论文', exact=True)).to_be_visible()
            page.screenshot(path=str(folder/'upload-mobile.png'), full_page=True)
            assert not errors, errors
            browser.close()
        print('PASS: upload, review tags, original PDF, reading selection, duplicate detection, mobile layout; no model calls.')
        print(folder)
    finally:
        server.should_exit = True; thread.join(timeout=5); store.engine.dispose()


if __name__ == '__main__':
    run()
