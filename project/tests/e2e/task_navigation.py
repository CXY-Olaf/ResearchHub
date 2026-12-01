"""Standalone tasks and exact historical report links; no live service or AI."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.parse import urlsplit,parse_qs
from playwright.sync_api import expect,sync_playwright

ROOT=Path(__file__).resolve().parents[2]
class Quiet(SimpleHTTPRequestHandler):
    def log_message(self,*args):pass

def main():
    server=ThreadingHTTPServer(('127.0.0.1',0),partial(Quiet,directory=str(ROOT/'frontend/dist')))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    out=ROOT/'tests/.artifacts/task-navigation';out.mkdir(parents=True,exist_ok=True)
    day='2026-12-01';jid='job_history_fixture';revision='rev_history_fixture'
    report={'report_date':day,'revision_id':revision,'reading_mode':'coarse','status':'partial','items':[], 'report_kind':'historical', 'job_id':jid, 'history_days':90,
            'reviewed_items':[{'id':'fixture','title':'历史粗读入口验收论文','abstract':'Synthetic offline fixture','tags':{}}],
            'selection':{'selected':0,'target':25,'reviewed_count':1},'summary':{'new_papers':0},'coverage':[]}
    task={'id':jid,'record_type':'job','kind':'historical','status':'partial','stage':'历史索引完成',
          'record_date':day,'report_date':day,'title':'2026-12-01 · 历史检索','notes':'','history_days':90,
          'report_revision':revision,'reviewed_count':1,'checkpoint':{'preferences':{'history_days':90}},
          'events':[],'coarse_report':{'revision_id':revision,'reviewed_count':1}}
    observed=[]
    def handle(route):
        assert route.request.method=='GET','Read-only navigation must not start tasks.'
        path=urlsplit(route.request.url).path
        if path=='/api/status':value={'today':day,'active_job':None,'latest_report':report,'counts':{}}
        elif path=='/api/taxonomy':value={'domain':[],'task':[],'method':[]}
        elif path=='/api/task-history':value={'items':[task],'total':1,'today':day}
        elif path=='/api/jobs/'+jid:value=task
        elif path=='/api/sources':value={'items':[{'source':'CVPR','query':'official_registry','status':'truncated','count':25,'edition_years':[2026,2025,2024],'details_checked':25,'next_cursor':{'page_offset':3}}]}
        elif path=='/api/reports/'+day:
            observed.append(parse_qs(urlsplit(route.request.url).query));value=report
        elif path=='/api/history-reports/'+jid:
            observed.append({'job':jid});value=report
        else:value={}
        route.fulfill(json=value)
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True);page=browser.new_page(viewport={'width':1440,'height':1000})
            page.route('**/api/**',handle);errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            base=f'http://127.0.0.1:{server.server_port}'
            for width in (1440,390):
                page.set_viewport_size({'width':width,'height':1000})
                page.goto(base+'/#tasks?job='+jid)
                expect(page.get_by_role('navigation',name='主导航').get_by_role('link',name='任务与来源')).to_be_visible()
                expect(page.locator('.task-history').get_by_text('历史回查 · 90 天',exact=True)).to_be_visible()
                page.get_by_role('link',name='来源',exact=True).click()
                expect(page.get_by_text('回查 2026、2025、2024 届',exact=True)).to_be_visible()
                assert 'page_offset' not in page.locator('main').inner_text()
                assert not page.evaluate('document.documentElement.scrollWidth>innerWidth')
                page.screenshot(path=str(out/f'tasks-{width}.png'),full_page=True)
                page.goto(base+'/#tasks?job='+jid)
                page.locator('.task-record-menu>summary').click()
                page.get_by_role('link',name='论文列表',exact=True).click()
                page.locator('.report-paper-details>summary').click()
                expect(page.get_by_text('历史粗读入口验收论文',exact=True)).to_be_visible()
                assert observed[-1].get('job')==jid
            page.goto(base+'/#papers?tab=tasks&job='+jid)
            expect(page).to_have_url(base+'/#tasks?job='+jid)
            assert not errors,errors
            browser.close()
        print(json.dumps({'standalone_tasks':True,'history_90_day_link':True,'exact_revision':True,'mobile_overflow':False,'model_calls':0}))
    finally:
        server.shutdown();server.server_close();thread.join(timeout=2)

if __name__=='__main__':main()
