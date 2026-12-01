"""Isolated browser acceptance for settings hints, daily count, and shared help."""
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
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[2]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--exe',type=Path);args=parser.parse_args()
    folder=ROOT/'tests/.artifacts'/('settings-usability-'+uuid.uuid4().hex[:8]);folder.mkdir()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    url=f'http://127.0.0.1:{port}'
    env={**os.environ,'RESEARCH_DATA_DIR':str(folder),'PYTHONPATH':str(ROOT),'ANALYZER_MODE':'disabled'}
    command=[str(args.exe.resolve()),'--no-browser','--port',str(port)] if args.exe else [sys.executable,'-m','uvicorn','backend.app.main:app','--host','127.0.0.1','--port',str(port)]
    log=(folder/'server.log').open('w',encoding='utf-8')
    process=subprocess.Popen(command,cwd=folder,env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
    client=httpx.Client(base_url=url,trust_env=False,timeout=5)
    try:
        for _ in range(150):
            try:
                if client.get('/api/status').status_code==200:break
            except httpx.HTTPError:time.sleep(.2)
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            page=browser.new_page(viewport={'width':1440,'height':1000})
            errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            for route in ('today','archive','papers','documents','api','settings','help'):
                page.goto(url+'/#'+route)
                expect(page.get_by_role('link',name='使用帮助',exact=True)).to_be_visible()
            page.goto(url+'/#settings?tab=general')
            count=page.get_by_role('spinbutton',name='日报推荐条数',exact=True)
            expect(count).to_have_value('23')
            assert count.get_attribute('max') is None
            expect(page.get_by_role('tooltip')).to_have_count(0)
            info=page.get_by_role('button',name='日报推荐条数说明',exact=True)
            info.hover()
            expect(page.get_by_role('tooltip')).to_contain_text('不设固定上限')
            page.mouse.move(5,5)
            expect(page.get_by_role('tooltip')).to_have_count(0)
            info.focus()
            expect(page.get_by_role('tooltip')).to_be_visible()
            info.press('Escape')
            expect(page.get_by_role('tooltip')).to_have_count(0)
            count.fill('0');assert not count.evaluate('(e)=>e.checkValidity()')
            count.fill('50')
            with page.expect_response(lambda r:'/api/settings' in r.url and r.request.method=='PATCH') as saved:
                page.get_by_role('button',name='保存常规设置',exact=True).click()
            assert saved.value.ok,saved.value.text()
            expect(page.locator('.banner.success')).to_be_visible()
            assert client.get('/api/settings').json()['preferences']['report_limit']==50
            page.reload();expect(count).to_have_value('50')
            for width in (1440,390):
                page.set_viewport_size({'width':width,'height':1000})
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
                page.screenshot(path=str(folder/f'general-{width}.png'),full_page=True)
                info.click()
                expect(page.get_by_role('tooltip')).to_be_visible()
                box=page.get_by_role('tooltip').bounding_box()
                assert box['x']>=0 and box['x']+box['width']<=width,box
                page.screenshot(path=str(folder/f'hint-{width}.png'),full_page=False)
                count.focus()
            page.goto(url+'/#settings?tab=plan')
            bar=page.locator('.plan-save-bar');expect(bar).to_be_visible()
            for width in (1440,390):
                page.set_viewport_size({'width':width,'height':1000});bar.scroll_into_view_if_needed()
                expected=28 if width>720 else 20
                assert bar.evaluate('(e)=>parseFloat(getComputedStyle(e).paddingLeft)')==expected
                assert bar.evaluate('(e)=>parseFloat(getComputedStyle(e).paddingRight)')==expected
                if width<=720:
                    b=bar.bounding_box();controls=page.locator('.sidebar-utilities').bounding_box()
                    assert b['y']+b['height']<=controls['y']
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
                page.screenshot(path=str(folder/f'plan-{width}.png'),full_page=False)
            assert not errors,errors
            assert client.get('/api/status').json()['active_job'] is None
            browser.close()
        print(json.dumps({'passed':True,'frozen':bool(args.exe),'saved_report_count':50,'help_all_pages':True,'mouse_keyboard_touch_hints':True,'artifacts':str(folder),'real_model_calls':0}))
    finally:
        if args.exe:
            try:
                control=client.get('/api/desktop-control').json()
                client.post('/api/desktop-control',json={'action':'quit','confirmed':True,'token':control['token']}).raise_for_status()
                process.wait(timeout=15)
            except (httpx.HTTPError,subprocess.TimeoutExpired,KeyError):process.terminate()
        else:process.terminate()
        process.wait(timeout=15);client.close();log.close()


if __name__=='__main__':main()
