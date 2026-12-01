"""Cross-page visual audit on synthetic local data, no user model requests."""
import argparse,json,os,socket,subprocess,sys,time,uuid
from pathlib import Path
import httpx
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from tests.e2e.management import seed as seed_library
from tests.e2e.task_documents import seed as seed_documents
from backend.app.db import Store
from backend.app.settings import dumps

parser=argparse.ArgumentParser();parser.add_argument('--exe',type=Path);parser.add_argument('--tag',default='audit');args=parser.parse_args()
folder=ROOT/'tests/.artifacts'/('ui-'+args.tag+'-'+uuid.uuid4().hex[:8]);folder.mkdir()
seed_library(folder);running,_,_=seed_documents(folder)
store=Store(folder)
with store.connect(True) as db:
    for row in db.execute('SELECT id,payload FROM papers').fetchall():
        p=json.loads(row['payload']);p['title_zh']='面向连续视频理解的分层记忆与主动交互研究'
        p['ai_suggestions']={'screen':{'overview':'这是一条用于界面验收的合成论文记录。示例关注持续视频理解中的记忆组织、事件检索和主动交互，用于检查简介、标签、阅读记录与文档入口的布局。'}}
        db.execute('UPDATE papers SET payload=? WHERE id=?',(dumps(p),row['id']))
store.engine.dispose()
with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
url=f'http://127.0.0.1:{port}'
env={**os.environ,'RESEARCH_DATA_DIR':str(folder),'ANALYZER_MODE':'disabled','PYTHONPATH':str(ROOT)}
command=[str(args.exe.resolve()),'--no-browser','--port',str(port)] if args.exe else [sys.executable,'-m','uvicorn','backend.app.main:app','--host','127.0.0.1','--port',str(port)]
log=(folder/'server.log').open('w',encoding='utf-8');proc=subprocess.Popen(command,cwd=folder,env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
client=httpx.Client(base_url=url,trust_env=False,timeout=5)
contrast_js='''() => {
const rgb=s=>{const m=s.match(/[\\d.]+/g);if(!m)return [255,255,255,1];const a=m.map(Number);return [...a.slice(0,3).map(v=>s.startsWith('color(')?v*255:v),a[3]??1]};
const blend=(a,b)=>a.slice(0,3).map((v,i)=>v*a[3]+b[i]*(1-a[3]));
const lum=a=>a.map(v=>{v/=255;return v<=.04045?v/12.92:Math.pow((v+.055)/1.055,2.4)}).reduce((v,x,i)=>v+x*[.2126,.7152,.0722][i],0);
const result=[];
for(const e of document.querySelectorAll('body *')){
const box=e.getBoundingClientRect();
if(!box.width||!box.height||box.bottom<0||box.top>innerHeight||e.closest('.sr-only,[aria-hidden="true"],[disabled]')||!Array.from(e.childNodes).some(n=>n.nodeType===3&&n.textContent.trim()))continue;
const s=getComputedStyle(e);let p=e,layers=[];while(p){layers.unshift(getComputedStyle(p).backgroundColor);p=p.parentElement}
const background=layers.reduce((v,c)=>blend(rgb(c),v),[255,255,255]);const b='rgb('+background.join(',')+')';
if(s.visibility==='hidden'||s.opacity==='0')continue;
const l=lum(blend(rgb(s.color),background)),r=lum(background);const ratio=(Math.max(l,r)+.05)/(Math.min(l,r)+.05);
const large=parseFloat(s.fontSize)>=24||(parseFloat(s.fontSize)>=18.66&&Number(s.fontWeight)>=700);
if(ratio<(large?2.95:4.45)) result.push({selector:e.className,text:e.textContent.trim().slice(0,35),color:s.color,background:b,ratio:Math.round(ratio*100)/100});
}return result.slice(0,25)}'''
findings=[];errors=[]
try:
    for _ in range(150):
        try:
            if client.get('/api/status').status_code==200:break
        except httpx.HTTPError:time.sleep(.2)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True);page=browser.new_page(viewport={'width':1440,'height':1000})
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.route('**/api/model-config',lambda route:route.fulfill(json={'mode':'openai_compatible','base_url':'https://models.example/v1','model':'研究模型（演示配置）','has_key':True,'key_accessible':True,'status':{'configured':True}}))
        routes=['today','archive','papers','papers?tab=tasks','documents','api','settings?tab=general','settings?tab=plan','settings?tab=documents','settings?tab=analysis','settings?tab=reading','help']
        for width in (1440,820,390):
            page.set_viewport_size({'width':width,'height':1000})
            for route in routes:
                page.goto(url+'/#'+route,wait_until='networkidle')
                expect(page.locator('.content')).to_be_visible()
                page.wait_for_timeout(150)
                expect(page.locator('.content .loading')).to_have_count(0)
                tag=route.replace('?','-').replace('=','-')
                findings.append({'route':route,'width':width,'overflow':page.evaluate('document.documentElement.scrollWidth>innerWidth+1'),'low_contrast':page.evaluate(contrast_js)})
                page.screenshot(path=str(folder/f'{tag}-{width}.png'),full_page=False)
        page.set_viewport_size({'width':1440,'height':1000})
        page.goto(url+'/#settings?tab=general',wait_until='networkidle')
        page.get_by_label('页面主题',exact=True).select_option('dark')
        for route in ('today','papers','documents','api','settings?tab=general','settings?tab=documents'):
            page.goto(url+'/#'+route,wait_until='networkidle')
            expect(page.locator('.sidebar nav a[aria-current="page"]')).to_have_attribute('href','#'+route.split('?')[0])
            page.wait_for_timeout(150)
            expect(page.locator('.content .loading')).to_have_count(0)
            page.screenshot(path=str(folder/f'dark-{route.replace("?","-").replace("=","-")}.png'))
            findings.append({'route':route,'theme':'dark','overflow':page.evaluate('document.documentElement.scrollWidth>innerWidth+1'),'low_contrast':page.evaluate(contrast_js)})
        (folder/'audit.json').write_text(json.dumps({'findings':findings,'page_errors':errors},ensure_ascii=False,indent=2),encoding='utf-8')
        # Focus-managed destructive confirmation, failure, and keyboard cancellation.
        page.goto(url+'/#api',wait_until='networkidle')
        trigger=page.get_by_role('button',name='删除当前接口',exact=True)
        trigger.click();dialog=page.get_by_role('dialog')
        expect(dialog).to_be_visible();expect(dialog.get_by_role('button',name='取消',exact=True)).to_be_focused()
        page.keyboard.press('Tab');expect(dialog.get_by_role('button',name='确认删除接口',exact=True)).to_be_focused()
        page.route('**/api/model-config',lambda route:route.fulfill(status=503,json={'detail':'合成接口错误：配置保持原样'}) if route.request.method=='DELETE' else route.fulfill(json={'mode':'openai_compatible','base_url':'https://models.example/v1','model':'研究模型（演示配置）','has_key':True,'key_accessible':True}))
        dialog.get_by_role('button',name='确认删除接口',exact=True).click()
        expect(dialog.get_by_role('alert')).to_contain_text('配置保持原样')
        page.screenshot(path=str(folder/'dialog-failure.png'))
        page.keyboard.press('Escape');expect(dialog).to_have_count(0);expect(trigger).to_be_focused()
        # Paper detail and mobile task actions belong in the same visual pass.
        paper_id=client.get('/api/papers').json()['items'][0]['id']
        for width in (1440,390):
            page.set_viewport_size({'width':width,'height':1000})
            for route in ('paper/'+paper_id,'papers?tab=tasks'):
                page.goto(url+'/#'+route,wait_until='networkidle');page.wait_for_timeout(180)
                expect(page.locator('.content .loading')).to_have_count(0)
                findings.append({'route':route,'width':width,'theme':'dark','overflow':page.evaluate('document.documentElement.scrollWidth>innerWidth+1'),'low_contrast':page.evaluate(contrast_js)})
                page.screenshot(path=str(folder/f'extra-{route.split("/")[0].replace("?","-").replace("=","-")}-{width}.png'))
        subprocess.run([sys.executable,'-m','tests.e2e.api_form','--url',url],cwd=ROOT,env=env,check=True,timeout=45,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        subprocess.run([sys.executable,'-m','tests.e2e.prompt_templates','--url',url],cwd=ROOT,env=env,check=True,timeout=60,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        browser.close()
    result={'folder':str(folder),'findings':findings,'page_errors':errors,'real_model_calls':0}
    (folder/'audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'folder':str(folder),'screens':len(findings),'overflows':[x for x in findings if x['overflow']],'low_contrast_count':sum(len(x['low_contrast']) for x in findings),'page_errors':errors},ensure_ascii=True))
    assert not errors,errors
    assert not any(x['overflow'] for x in findings),'Unexpected horizontal page overflow'
    assert not any(x['low_contrast'] for x in findings),'Visible text contrast below threshold; inspect audit.json'
finally:
    if args.exe:
        with Store(folder).connect(True) as db:db.execute("UPDATE jobs SET status='completed' WHERE id=?",(running,))
        try:
            state=client.get('/api/desktop-control').json();client.post('/api/desktop-control',json={'action':'quit','confirmed':True,'token':state['token']});proc.wait(timeout=15)
        except (httpx.HTTPError,subprocess.TimeoutExpired,KeyError):proc.terminate()
    else:proc.terminate()
    proc.wait(timeout=15);client.close();log.close()
