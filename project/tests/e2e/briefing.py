"""Read, archive, filter, and download a briefing in a real isolated browser."""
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
from backend.app.reports import archive
from backend.app.settings import dumps, now, today

ROOT = Path(__file__).resolve().parents[2]
INTRO = '这项研究面向持续的视频理解任务，关注模型如何在有限记忆空间中保留早期事件并回答后续问题。方法将历史视频分为短期片段和长期摘要，并根据当前问题检索相关信息。论文摘要提出了记忆组织思路，具体性能与适用范围仍需阅读正文核验。' * 2


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe', type=Path)
    args = parser.parse_args()
    directory = ROOT / 'tests/.artifacts' / ('briefing-' + uuid.uuid4().hex[:8])
    directory.mkdir(parents=True)
    store = Store(directory)
    papers = []
    for i in range(3):
        paper, event = store.upsert_paper({'title':f'Synthetic Streaming Memory Study {i+1}', 'title_zh':f'流式视频理解中的分层记忆研究（示例 {i+1}）', 'authors':['示例作者甲','示例作者乙'], 'arxiv_id':f'2611.{45000+i}', 'version':'v1', 'source':'arxiv', 'published':today(), 'url':'https://example.org/fixture', 'abstract':'Synthetic source abstract. This is browser fixture data.', 'ai_suggestions':{'screen':{'overview':INTRO}}, 'tags':{'domain':['video_streaming'],'task':['continuous_perception'],'method':['hierarchical_summary']}, 'relevance':{'score':90-i}})
        papers.append({**paper,'event_type':event})
    cp = {'papers':papers,'window_start':today(),'preferences':{'report_limit':3}}
    with store.connect(True) as db:
        db.execute('INSERT INTO jobs(id,report_date,kind,status,idempotency_key,request,checkpoint,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)', ('briefing_fixture',today(),'daily','completed','briefing_fixture','{}',dumps(cp),now(),now()))
    report = archive(store, {'id':'briefing_fixture','report_date':today(),'checkpoint':cp}, papers, [{'source':'arXiv','query':'持续视频理解','status':'success','count':3}, {'source':'示例来源','query':'长期记忆','status':'error','count':0,'error':'合成测试：连接失败'}], [])
    store.engine.dispose()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    url=f'http://127.0.0.1:{port}'
    env={**os.environ,'RESEARCH_DATA_DIR':str(directory),'PYTHONPATH':str(ROOT),'ANALYZER_MODE':'disabled'}
    log=(directory/'server.log').open('w',encoding='utf-8')
    command = [str(args.exe.resolve()), '--no-browser', '--port', str(port)] if args.exe else [sys.executable,'-m','uvicorn','backend.app.main:app','--host','127.0.0.1','--port',str(port)]
    process=subprocess.Popen(command,env=env,cwd=directory,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        client=httpx.Client(base_url=url,trust_env=False,timeout=10)
        for _ in range(80):
            try:
                if client.get('/api/status').status_code == 200: break
            except httpx.HTTPError: time.sleep(.2)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True)
            page=browser.new_page(viewport={'width':1440,'height':1000})
            errors=[]; page.on('pageerror',lambda e:errors.append(str(e)))
            page.goto(url+'/#today')
            expect(page.locator('.briefing-paper')).to_have_count(3)
            expect(page.get_by_text('已归档',exact=True)).to_be_visible()
            expect(page.locator('.coarse-introduction p').first).to_have_text(INTRO)
            assert page.locator('.coarse-introduction p').first.evaluate('(e) => e.scrollHeight <= e.clientHeight + 1')
            assert not any(word in page.locator('main').inner_text() for word in ('JSON','Markdown','编译器','修订编号','提示词','模板执行'))
            expect(page.locator('.briefing-sources')).not_to_have_attribute('open','')
            page.get_by_text('检索范围与来源',exact=False).click()
            expect(page.get_by_text('这项来源检查未完成，可在任务记录查看详情。',exact=True)).to_be_visible()
            page.get_by_text('检索范围与来源',exact=False).click()
            # Test real browser blob download without invoking a model or compiler.
            page.route('**/api/reports/*/export?*',lambda route:route.fulfill(content_type='application/pdf',body=b'%PDF-1.4\nSynthetic browser fixture\n%%EOF'))
            with page.expect_download() as info:
                page.get_by_role('button',name='下载粗读 PDF',exact=True).click()
            info.value.save_as(directory/'downloaded-fixture.pdf')
            assert info.value.suggested_filename == today()+'-粗读汇报.pdf'
            expect(page.get_by_role('button',name='下载粗读 PDF',exact=True)).to_be_enabled()
            page.unroute('**/api/reports/*/export?*')
            page.route('**/api/reports/*/export?*',lambda route:route.fulfill(status=503,json={'detail':'合成测试：本机排版环境尚未配置，汇报已归档。'}))
            page.get_by_role('button',name='下载粗读 PDF',exact=True).click()
            expect(page.get_by_role('alert')).to_contain_text('汇报已归档')
            page.get_by_role('button',name='关闭错误',exact=True).click()
            page.get_by_role('link',name='查看历史归档',exact=True).click()
            expect(page.locator('.briefing-paper')).to_have_count(3)
            expect(page.locator('.coarse-introduction p').first).to_have_text(INTRO)
            for route in ('today','archive?date='+today(),'archive','papers'):
                page.goto(url+'/#'+route)
                if route=='archive': expect(page.locator('.briefing-archive-row')).to_have_count(1)
                elif route=='papers': expect(page.locator('.selectable-paper')).to_have_count(3)
                else: expect(page.locator('.briefing-paper')).to_have_count(3)
                for width in (1440,390):
                    page.set_viewport_size({'width':width,'height':1000})
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), route
                    page.screenshot(path=str(directory/f'{route.split("?")[0]}-{width}.png'),full_page=True)
                page.set_viewport_size({'width':1440,'height':1000})
            page.get_by_role('button',name='筛选论文',exact=True).click()
            expect(page.locator('.filters')).to_be_visible()
            for width in (1440,390):
                page.set_viewport_size({'width':width,'height':1000})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
                page.screenshot(path=str(directory/f'filters-{width}.png'),full_page=True)
            assert not errors, errors
            assert client.get('/api/reports/'+today()).json()==report
            browser.close()
        client.close()
        print(json.dumps({'passed':True,'frozen':bool(args.exe),'screenshots':str(directory),'real_model_calls':0,'compiler_mocked':True,'saved_snapshot_unchanged':True}))
    finally:
        if args.exe:
            try:
                with httpx.Client(base_url=url,trust_env=False,timeout=5) as shutdown:
                    state=shutdown.get('/api/desktop-control').json()
                    shutdown.post('/api/desktop-control',json={'action':'quit','confirmed':True,'token':state['token']}).raise_for_status()
                    process.wait(timeout=15)
            except (httpx.HTTPError, subprocess.TimeoutExpired, KeyError):
                process.terminate()
        else:
            process.terminate()
        process.wait(timeout=10);log.close()


if __name__=='__main__': main()
