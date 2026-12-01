"""Real UI/DB reporting of 25 -> 18; no collection or model calls."""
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
from playwright.sync_api import expect,sync_playwright
from backend.app.db import Store
from backend.app.reports import archive
from backend.app.settings import dumps,now,today

ROOT=Path(__file__).resolve().parents[2]


def seed(folder):
    store=Store(folder);papers=[]
    for i in range(74):
        value={'title':f'Synthetic selection fixture {i+1}','authors':['Fixture'],'source':'arxiv','arxiv_id':f'2611.{70000+i}',
               'version':'v1','published':today() if i<18 or i>=22 else '2020-01-01','abstract':'Synthetic count diagnostic fixture. Not a real research finding.',
               'relevance':{'score':80 if i<22 else 10},'url':'https://example.org/synthetic-selection'}
        p,_=store.upsert_paper(value);papers.append({**p,'event_type':'new_paper'})
    checkpoint={'papers':papers,'preferences':{'report_limit':25,'min_relevance':25},'window_start':today()}
    with store.connect(True) as db:
        db.execute('INSERT INTO jobs(id,report_date,kind,status,idempotency_key,request,checkpoint,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',('job_selection_fixture',today(),'daily','completed','selection_fixture','{}',dumps(checkpoint),now(),now()))
    report=archive(store,{'id':'job_selection_fixture','report_date':today(),'checkpoint':checkpoint},papers,[{'source':'ICLR','status':'blocked','count':0}],[])
    assert len(report['items'])==18
    report.pop('selection')
    with store.connect(True) as db:db.execute('UPDATE reports SET payload=? WHERE revision_id=?',(dumps(report),report['revision_id']))
    store.engine.dispose();return report


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--exe',type=Path);args=parser.parse_args()
    folder=ROOT/'tests/.artifacts'/('selection-reporting-'+uuid.uuid4().hex[:8]);folder.mkdir();report=seed(folder)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    url=f'http://127.0.0.1:{port}'
    env={**os.environ,'RESEARCH_DATA_DIR':str(folder),'PYTHONPATH':str(ROOT),'ANALYZER_MODE':'disabled'}
    command=[str(args.exe.resolve()),'--no-browser','--port',str(port)] if args.exe else [sys.executable,'-m','uvicorn','backend.app.main:app','--host','127.0.0.1','--port',str(port)]
    log=(folder/'server.log').open('w',encoding='utf-8');process=subprocess.Popen(command,cwd=folder,env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
    client=httpx.Client(base_url=url,trust_env=False,timeout=5)
    try:
        for _ in range(150):
            try:
                if client.get('/api/status').status_code==200:break
            except httpx.HTTPError:time.sleep(.2)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True);page=browser.new_page(viewport={'width':1440,'height':1000})
            errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.goto(url+'/#today')
            expect(page.locator('.briefing-selection-note')).to_contain_text('18 / 25')
            expect(page.locator('.selection-policy-warning')).to_contain_text('100%')
            for width in (1440,390):
                page.set_viewport_size({'width':width,'height':1000})
                info=page.get_by_role('button',name='推荐数量与来源比例说明',exact=True)
                info.click()
                expect(page.get_by_role('tooltip')).to_contain_text('52 篇未达到相关性门槛')
                expect(page.get_by_role('tooltip')).to_contain_text('4 篇为较早发表')
                expect(page.get_by_role('tooltip')).to_contain_text('不能据此判断')
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
                page.screenshot(path=str(folder/f'count-explanation-{width}.png'),full_page=False)
                info.press('Escape')
            assert client.get('/api/reports/'+today()).json()==report
            assert not errors,errors
            browser.close()
        print(json.dumps({'passed':True,'frozen':bool(args.exe),'legacy_25_to_18_explained':True,'no_archive_mutation':True,'real_model_calls':0,'artifacts':str(folder)}))
    finally:
        if args.exe:
            try:
                state=client.get('/api/desktop-control').json();client.post('/api/desktop-control',json={'action':'quit','confirmed':True,'token':state['token']}).raise_for_status();process.wait(timeout=15)
            except (httpx.HTTPError,subprocess.TimeoutExpired,KeyError):process.terminate()
        else:process.terminate()
        process.wait(timeout=15);client.close();log.close()


if __name__=='__main__':main()
