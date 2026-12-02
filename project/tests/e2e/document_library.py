"""Document-library CRUD in the browser against an isolated real SQLite API."""
from functools import partial
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
import json,threading,uuid
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright,expect
from backend.app import main as backend
from backend.app.db import Store

ROOT=Path(__file__).resolve().parents[2]
class Quiet(SimpleHTTPRequestHandler):
    def log_message(self,*args):pass

def main():
    out=ROOT/'tests/.artifacts'/('document-library-'+uuid.uuid4().hex[:6]);out.mkdir(parents=True)
    store=Store(out/'data')
    server=ThreadingHTTPServer(('127.0.0.1',0),partial(Quiet,directory=str(ROOT/'frontend/dist')))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        with patch.object(backend,'Store',lambda:store),TestClient(backend.app) as client,sync_playwright() as pw:
            def handle(route):
                request=route.request;url=urlsplit(request.url)
                if url.path=='/api/status':route.fulfill(json={'today':'2026-12-02','active_job':None,'latest_report':None,'counts':{}});return
                if url.path=='/api/taxonomy':route.fulfill(json={'domain':[],'task':[],'method':[]});return
                if url.path=='/api/desktop-control':route.fulfill(json={'available':False});return
                assert url.path.startswith(('/api/document-library','/api/documents')),url.path
                response=client.request(request.method,url.path+('?' + url.query if url.query else ''),content=request.post_data_buffer,
                    headers={'Content-Type':request.headers.get('content-type','application/json')})
                route.fulfill(status=response.status_code,body=response.content,headers={'Content-Type':response.headers.get('content-type','application/json')})
            browser=pw.chromium.launch(headless=True);page=browser.new_page(viewport={'width':1440,'height':1000})
            errors=[];page.on('pageerror',lambda error:errors.append(str(error)));page.route('**/api/**',handle)
            page.goto(f'http://127.0.0.1:{server.server_port}/#documents')
            expect(page.get_by_role('heading',name='文档库',exact=True)).to_be_visible()
            page.locator('input[type=file]').set_input_files({'name':'测试文档.pdf','mimeType':'application/pdf','buffer':b'%PDF-1.4\nSynthetic browser fixture.\n'})
            expect(page.locator('.document-library .today-task-row')).to_have_count(1)
            page.locator('.task-record-menu>summary').click();page.get_by_role('button',name='编辑',exact=True).click()
            page.get_by_role('textbox',name='文档名称').fill('我的研究资料')
            page.get_by_role('button',name='保存',exact=True).click()
            expect(page.get_by_text('我的研究资料',exact=True)).to_be_visible()
            page.get_by_label('搜索文档',exact=True).fill('我的研究资料')
            expect(page.locator('.document-library .today-task-row')).to_have_count(1)
            page.get_by_label('搜索文档',exact=True).fill('没有这份文件')
            expect(page.locator('.document-library .today-task-row')).to_have_count(0)
            page.get_by_label('搜索文档',exact=True).fill('')
            expect(page.locator('.document-library .today-task-row')).to_have_count(1)
            with page.expect_download() as download:page.get_by_role('button',name='下载',exact=True).click()
            assert download.value.suggested_filename=='我的研究资料.pdf'
            for width in (1440,390):
                page.set_viewport_size({'width':width,'height':1000})
                assert not page.evaluate('document.documentElement.scrollWidth>innerWidth')
                page.screenshot(path=str(out/f'library-{width}.png'),full_page=True)
            def remove():
                if page.locator('.task-record-menu').get_attribute('open') is None:page.locator('.task-record-menu>summary').click()
                page.get_by_role('button',name='删除',exact=True).click();page.locator('dialog').get_by_role('button').last.click()
                expect(page.locator('.document-library .today-task-row')).to_have_count(0)
            remove();page.get_by_role('button',name='回收站',exact=True).click()
            expect(page.get_by_text('我的研究资料',exact=True)).to_be_visible()
            page.get_by_role('button',name='恢复',exact=True).click()
            expect(page.locator('.document-library .today-task-row')).to_have_count(0)
            page.get_by_role('button',name='返回文档',exact=True).click()
            expect(page.get_by_text('我的研究资料',exact=True)).to_be_visible()
            remove();page.get_by_role('button',name='回收站',exact=True).click()
            page.get_by_role('button',name='永久删除',exact=True).click();page.locator('dialog').get_by_role('button').last.click()
            expect(page.get_by_text('回收站为空',exact=True)).to_be_visible()
            for i in range(25):
                response=client.post('/api/document-library/upload',params={'filename':f'批量文档-{i:02d}.pdf'},content=b'%PDF-1.4\nBatch fixture.\n')
                assert response.status_code==201
            page.get_by_role('button',name='返回文档',exact=True).click()
            page.get_by_label('搜索文档',exact=True).fill('批量文档')
            expect(page.locator('.document-library .today-task-row')).to_have_count(20)
            page.get_by_role('button',name='批量选择',exact=True).click()
            expect(page.get_by_role('button',name='完成选择',exact=True)).to_be_visible()
            expect(page.locator('.batch-selection')).to_be_visible()
            page.get_by_role('button',name='全选筛选结果',exact=True).click()
            expect(page.locator('.batch-selection')).to_contain_text('已选 25 项')
            page.get_by_role('button',name='下一页',exact=True).click()
            expect(page.locator('.document-choice:checked')).to_have_count(5)
            page.get_by_role('button',name='删除所选',exact=True).click()
            page.locator('dialog').get_by_role('button').last.click()
            expect(page.locator('.document-library .today-task-row')).to_have_count(0)
            page.get_by_role('button',name='回收站',exact=True).click()
            expect(page.locator('.document-library .today-task-row')).to_have_count(20)
            page.get_by_role('button',name='全选筛选结果',exact=True).click()
            page.get_by_role('button',name='恢复所选',exact=True).click()
            expect(page.locator('.document-library .today-task-row')).to_have_count(0)
            page.get_by_role('button',name='返回文档',exact=True).click()
            expect(page.locator('.document-library .today-task-row')).to_have_count(20)
            for width in (1440,390):
                page.set_viewport_size({'width':width,'height':1000})
                assert not page.evaluate('document.documentElement.scrollWidth>innerWidth')
                page.screenshot(path=str(out/f'batch-{width}.png'),full_page=True)
            paper,_=store.upsert_paper({'title':'精读输出超限测试论文','authors':['Synthetic'], 'url':'https://example.org/synthetic-reading-failure', 'source':'synthetic'})
            store.save_reading(paper['id'],{'status':'failed','reading_level':'abstract_screened','paper_version':paper.get('version'),'paper_version_id':paper['version_id'],'origin':'manual','error':'模型输出达到长度上限，未得到完整结果。'})
            page.get_by_label('搜索文档',exact=True).fill('')
            page.get_by_label('文档类型',exact=True).select_option('deep')
            work=page.get_by_role('region',name='精读与文档进度')
            expect(work.get_by_role('link',name='精读输出超限测试论文',exact=True)).to_be_visible()
            expect(work.get_by_text('精读未完成',exact=True)).to_be_visible()
            expect(work.get_by_role('button',name='重试精读',exact=True)).to_be_visible()
            expect(page.get_by_text('暂无文档',exact=True)).not_to_be_visible()
            work.get_by_role('button',name='未完成原因说明').hover()
            expect(page.get_by_role('tooltip')).to_contain_text('长度上限')
            assert not errors,errors
            browser.close()
        print(json.dumps({'upload':True,'edit':True,'search':True,'download':True,'trash_restore_purge':True,'real_sqlite':True,'model_calls':0}))
    finally:
        server.shutdown();server.server_close();thread.join(timeout=2);store.engine.dispose()

if __name__=='__main__':main()
