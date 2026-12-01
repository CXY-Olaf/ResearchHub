"""Browser-only fixtures: no real plan, templates, papers or models are changed."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from playwright.sync_api import sync_playwright, expect

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--url', default='http://127.0.0.1:8771'); args=parser.parse_args()
    plan={'revision':1,'sources':[{'id':'arxiv','provider':'arxiv','name':'arXiv','enabled':True}], 'topics':[{'id':'memory','name':'Memory','description':'Fixture','keywords':['memory']}], 'catalog':{'venues':[{'id':'CVPR','name':'CVPR'}]}}
    templates=[{'id':'builtin_'+kind,'name':'Fixture '+kind,'kind':kind,'builtin':True,'version':1,'prompt':'Fixture content for '+kind,'layout':{'font_size':11,'accent':'blue','aspect_ratio':'169','show_outline':True}} for kind in ['explanation','translation','slides']]
    catalog={'templates':templates,'bindings':{row['kind']:dict(row) for row in templates}}
    writes=[]; requests=[]; documents=[]
    def handler(route):
        nonlocal plan
        req=route.request; path=urlsplit(req.url).path; query=parse_qs(urlsplit(req.url).query); body=req.post_data_json if req.method in ['POST','PUT'] else None
        requests.append((req.method,path,query))
        if path.endswith('/status'): value={'today':'2026-11-30','model':{'configured':False},'active_job':None,'latest_report':None}
        elif path.endswith('/taxonomy'): value={'domain':[],'task':[],'method':[]}
        elif path=='/api/research-plan' and req.method=='GET': value=plan
        elif path=='/api/research-plan' and req.method=='PUT':
            assert body['expected_revision']==plan['revision']; writes.append((path,body)); plan={**plan,**body,'revision':plan['revision']+1}; value=plan
        elif path.endswith('/research-plan/suggest'):
            writes.append((path,body)); value={'job_id':'planning_fixture','job':{'id':'planning_fixture','status':'queued'}}
        elif path.endswith('/jobs/planning_fixture'):
            value={'id':'planning_fixture','status':'completed','checkpoint':{'planning_base_revision':plan['revision'],'planning_result':{'sources':plan['sources'],'topics':[{'id':'new','name':'Draft topic','description':'Draft only','keywords':['video']}],'explanation':'Fixture AI proposal'}}}
        elif path=='/api/document-templates' and req.method=='GET': value=catalog
        elif path=='/api/document-templates' and req.method=='POST':
            writes.append((path,body)); value={**body,'id':'custom_doc','version':1,'builtin':False}; catalog['templates'].append(value)
        elif '/document-templates/bindings/' in path:
            writes.append((path,body)); assert body['confirmed']; kind=path.rsplit('/',1)[1]; catalog['bindings'][kind]=dict(next(row for row in templates if row['id']==body['template_id'])); value=catalog
        elif path.endswith('/papers/paper_fixture/documents'):
            if req.method=='POST':
                writes.append((path,body)); documents.append({'id':'document_fixture','kind':body['kind'],'status':'completed','downloads':{'pdf':'/api/documents/document_fixture/download?format=pdf','tex':'/api/documents/document_fixture/download?format=tex'}}); value={'job':{'id':'document_job','status':'completed'},'job_id':'document_job'}
            else: value={'items':documents}
        elif path=='/api/papers/paper_fixture': value={'id':'paper_fixture','title':'Fixture paper','abstract':'Fixture abstract','tags':{}}
        elif path=='/api/papers/batch': writes.append((path,body)); value={'updated':len(body['ids'])}
        elif path=='/api/papers':
            if query.get('selection')==['ids']: value={'ids':['fixture_a','fixture_b','fixture_c'],'total':3}
            else: value={'items':[{'id':'fixture_a','title':'Fixture paper','tags':{}}],'total':1,'page':1,'page_size':int(query.get('page_size',['20'])[0])}
        elif path=='/api/settings': value={'preferences':{},'ranges':{},'saved_views':[]}
        else: route.fulfill(status=404,json={'detail':'Fixture endpoint not found'}); return
        route.fulfill(json=value)
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True); page=browser.new_page(viewport={'width':1440,'height':1000}); page.route('**/api/**',handler)
        page.goto(args.url+'/#settings',wait_until='networkidle'); expect(page.get_by_role('tab',name='文档模板',exact=True)).to_have_attribute('aria-selected','true')
        page.get_by_role('button',name='复制模板',exact=True).click(); page.get_by_label('文档模板名称').fill('Custom fixture'); page.get_by_label('文档内容要求').fill('Fixture explanation structure'); page.get_by_role('button',name='保存模板草稿').click()
        expect(page.get_by_text('模板已保存，确认接入后使用。')).to_be_visible(); assert catalog['bindings']['explanation']['id']=='builtin_explanation'
        page.get_by_role('button',name='确认接入',exact=True).click(); assert not any('/bindings/' in path for path,body in writes)
        page.get_by_role('button',name='确认保存',exact=True).click(); expect(page.get_by_text('已保存。',exact=True)).to_be_visible()
        page.goto(args.url+'/#settings?tab=plan',wait_until='networkidle'); page.get_by_role('tab',name='AI 帮我设置',exact=False).click(); page.get_by_label('研究需求').fill('Fixture research request'); page.get_by_role('button',name='AI 生成草稿').click()
        expect(page.get_by_text('待确认草稿',exact=True)).to_be_visible(timeout=10000); assert plan['revision']==1
        page.get_by_role('button',name='合并到方案').click(); assert plan['revision']==1
        page.get_by_role('button',name='保存研究方案').click(); expect(page.get_by_text('方案已保存，后续检索生效。')).to_be_visible(); assert plan['revision']==2 and len(plan['topics'])==2
        page.goto(args.url+'/#paper/paper_fixture',wait_until='networkidle'); page.get_by_role('button',name='生成论文汇报演示PDF',exact=True).click(); expect(page.get_by_role('link',name='下载演示PDF')).to_be_visible(); expect(page.get_by_role('link',name='下载可编辑 .tex')).to_be_visible()
        page.goto(args.url+'/#papers?trash=true&q=filtered',wait_until='networkidle'); page.get_by_label('每页展示数量').select_option('50'); expect(page.get_by_label('每页展示数量')).to_have_value('50')
        page.get_by_role('button',name='清空回收站',exact=True).click(); expect(page.get_by_role('dialog')).to_contain_text('3 篇'); assert any(path=='/api/papers' and query=={'trash':['true'],'selection':['ids']} for method,path,query in requests)
        assert not any(body.get('action')=='purge' for path,body in writes if body)
        page.get_by_role('button',name='确认永久删除',exact=True).click(); expect(page.get_by_role('dialog')).to_have_count(0); assert any(body.get('action')=='purge' and len(body['ids'])==3 for path,body in writes if body)
        for width in [1440,390]:
            page.set_viewport_size({'width':width,'height':900})
            for route in ['settings','settings?tab=plan','paper/paper_fixture']:
                page.goto(args.url+'/#'+route,wait_until='networkidle'); assert not page.evaluate('document.documentElement.scrollWidth>innerWidth'),route
                folder = Path(__file__).resolve().parents[1] / '.artifacts' / 'workspace-ui'
                folder.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(folder / f"{route.replace('?', '-').replace('=', '-').replace('/', '-')}-{width}.png"), full_page=True)
        browser.close()
    print(json.dumps({'ok':True,'plan_draft_not_auto_saved':True,'document_template_not_auto_bound':True,'slides_pdf_and_tex':True,'unfiltered_trash_count':3,'real_model_calls':0,'real_writes':0}))

if __name__=='__main__': main()
