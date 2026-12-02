"""Today's task dashboard is file-first and preserves explicit archive navigation."""
from functools import partial
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
import json,threading
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from playwright.sync_api import sync_playwright,expect

ROOT=Path(__file__).resolve().parents[2]
class Quiet(SimpleHTTPRequestHandler):
    def log_message(self,*args):pass

def main():
    server=ThreadingHTTPServer(('127.0.0.1',0),partial(Quiet,directory=str(ROOT/'frontend/dist')))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    out=ROOT/'tests/.artifacts/today-tasks';out.mkdir(parents=True,exist_ok=True)
    day='2026-12-01';seen=[];writes=[]
    report={'report_date':day,'revision_id':'rev_daily','job_id':'job_daily','status':'completed','items':[],
            'reviewed_count':2,'summary':{},'reviewed_items':[{'id':'paper','title':'不应直接展示的论文正文','abstract':'Synthetic test content','tags':{}}]}
    tasks=[{'id':jid,'record_type':'job','record_date':day,'report_date':day,'kind':kind,'status':'completed','stage':'归档完成',
            'created_at':day+'T15:00:00Z','title':day+' · '+title,'report_revision':rev,'reviewed_count':count,'history_days':days,'notes':''}
           for jid,kind,title,rev,count,days in [('job_daily','daily','每日报告','rev_daily',2,None),('job_history1','historical','历史检索','rev_history1',3,90),('job_history2','historical','历史检索','rev_history2',4,30)]]
    def route(handle):
        request=handle.request;url=urlsplit(request.url);path=url.path
        seen.append((path,parse_qs(url.query)))
        assert request.method=='GET','This navigation/download test must not start or modify tasks.'
        if path.endswith('/export'):
            handle.fulfill(status=200,content_type='application/pdf',body=b'%PDF-1.4\nSynthetic download fixture.\n');return
        if path=='/api/status':value={'today':day,'active_job':None,'latest_report':report,'counts':{}}
        elif path=='/api/taxonomy':value={'domain':[],'task':[],'method':[]}
        elif path=='/api/task-history':value={'items':tasks,'total':len(tasks),'today':day}
        elif path=='/api/briefing-files':value={'items':tasks,'total':len(tasks)}
        elif path=='/api/document-library':value={'items':[{'id':'coarse_'+task['report_revision'],'kind':'coarse','title':task['title'],'notes':'','revision':0,'extension':'.pdf','created_at':task['created_at']} for task in tasks],'total':len(tasks)}
        elif path=='/api/documents':value={'items':[],'readings':[]}
        elif path=='/api/papers':value={'items':[],'total':0,'page':1,'page_size':20}
        elif path=='/api/paper-filters':value={'tags':{'domain':[],'task':[],'method':[]},'groups':{'domain':[],'task':[],'method':[]},'total':0}
        elif path=='/api/reports':value={'items':[report]}
        elif path=='/api/reports/'+day:value=report
        elif path.startswith('/api/history-reports/'):
            jid=path.rsplit('/',1)[-1];value={**report,'job_id':jid,'report_kind':'historical','history_days':90,'revision_id':'rev_'+jid.removeprefix('job_')}
        elif path.startswith('/api/jobs/'):
            task=next(t for t in tasks if t['id']==path.rsplit('/',1)[-1]);value={**task,'events':[],'coarse_report':{'revision_id':task['report_revision'],'reviewed_count':task['reviewed_count']}}
        elif path=='/api/sources':value={'items':[{'source':'CVPR','query':'official_registry','status':'truncated','count':25,'edition_years':[2026,2025,2024]}]}
        else:value={}
        handle.fulfill(json=value)
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True);page=browser.new_page(viewport={'width':1440,'height':1000});errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)));page.route('**/api/**',route)
            base=f'http://127.0.0.1:{server.server_port}'
            for width in (1440,390):
                page.set_viewport_size({'width':width,'height':1000});page.goto(base+'/#today')
                expect(page.get_by_role('heading',name='新增任务',exact=True)).to_be_visible()
                assert page.get_by_role('navigation',name='主导航').get_by_role('link').all_text_contents()==['新增任务','任务进度','历史任务','论文库','文档库','API 接口','设置']
                assert not page.locator('.workspace-actions').get_by_role('link',name='历史',exact=True).count()
                expect(page.locator('.today-task-row')).to_have_count(3)
                expect(page.get_by_text('历史回查 · 90 天',exact=True)).to_be_visible()
                expect(page.get_by_text('历史回查 · 30 天',exact=True)).to_be_visible()
                assert not page.get_by_text('不应直接展示的论文正文',exact=True).count()
                assert not page.get_by_text('检查新增',exact=False).count()
                assert '已归档' not in page.locator('main').inner_text()
                assert not page.evaluate('document.documentElement.scrollWidth>innerWidth')
                page.screenshot(path=str(out/f'today-{width}.png'),full_page=True)
            with page.expect_download() as download:
                page.locator('.today-task-row').nth(0).get_by_role('button',name='下载 PDF').click()
            assert download.value.suggested_filename.endswith('粗读汇报.pdf')
            assert any(path=='/api/reports/'+day+'/export' and query.get('revision')==['rev_daily'] for path,query in seen)
            with page.expect_download():
                page.locator('.today-task-row').nth(1).get_by_role('button',name='下载 PDF').click()
            assert any(path=='/api/history-reports/job_history1/export' for path,_ in seen)
            page.get_by_role('navigation',name='主导航').get_by_role('link',name='历史任务',exact=True).click()
            expect(page).to_have_url(base+'/#archive');expect(page.locator('.task-history-table')).to_be_visible()
            assert not page.locator('.daily-briefing').count()
            page.locator('.task-record-menu>summary').first.click()
            page.get_by_role('link',name='论文列表',exact=True).first.click()
            expect(page).to_have_url(base+'/#archive?date='+day+'&revision=rev_daily')
            expect(page.get_by_text('不应直接展示的论文正文',exact=True)).not_to_be_visible()
            page.get_by_role('navigation',name='主导航').get_by_role('link',name='历史任务',exact=True).click()
            expect(page).to_have_url(base+'/#archive');expect(page.locator('.task-history-table')).to_be_visible()
            expect(page.get_by_role('button',name='已结束',exact=True)).to_have_attribute('aria-pressed','true')
            page.goto(base+'/#tasks')
            expect(page.locator('.task-history-table tbody tr')).to_have_count(3)
            assert not page.get_by_role('checkbox',name='全选本页').count()
            assert not page.get_by_role('heading',name='来源',exact=True).count()
            page.screenshot(path=str(out/'tasks-390.png'),full_page=True)
            page.get_by_role('button',name='批量选择',exact=True).click()
            expect(page.get_by_role('checkbox',name='全选本页')).to_be_visible()
            assert not page.get_by_role('link',name='来源',exact=True).count()
            page.goto(base+'/#papers')
            expect(page.get_by_role('heading',name='论文库',exact=True)).to_be_visible()
            assert not page.locator('main').get_by_role('tab',name='任务与来源',exact=True).count()
            page.goto(base+'/#documents')
            expect(page.get_by_role('heading',name='文档库',exact=True)).to_be_visible()
            expect(page.locator('.document-library').get_by_role('button',name='下载',exact=True)).to_have_count(3)
            assert not page.get_by_text('还没有选择精读论文',exact=True).count()
            assert not page.get_by_role('link',name='全部文档',exact=True).count()
            assert not page.get_by_role('link',name='精读生成',exact=True).count()
            page.get_by_role('combobox',name='文档类型').select_option('deep')
            page.goto(base+'/#documents?kind=deep')
            expect(page.get_by_role('combobox',name='文档类型')).to_have_value('deep')
            assert not errors,errors
            browser.close()
        print(json.dumps({'today_tasks':3,'daily_and_backfill_pdfs':True,'archive_opens_list':True,'details_collapsed':True,'management_preserved':True,'horizontal_overflow':False,'model_calls':0}))
    finally:
        server.shutdown();server.server_close();thread.join(timeout=2)

if __name__=='__main__':main()
