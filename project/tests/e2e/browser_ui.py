"""Read-only browser QA against the running real backend; never creates a job."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


def check_themes(browser, base, out):
    context = browser.new_context(viewport={'width': 1440, 'height': 1000}, color_scheme='dark')
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(base + '/#settings', wait_until='networkidle')
    selector = page.locator('#theme-preference')
    expect(selector).to_have_value('light')
    expect(page.locator('html')).to_have_attribute('data-theme', 'light')
    assert page.evaluate('getComputedStyle(document.body).backgroundColor') == 'rgb(255, 255, 255)'
    selector.select_option('dark')
    expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
    page.reload(wait_until='networkidle')
    expect(selector).to_have_value('dark')
    selector.select_option('system')
    page.emulate_media(color_scheme='light')
    expect(page.locator('html')).to_have_attribute('data-theme', 'light')
    page.emulate_media(color_scheme='dark')
    expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
    selector.select_option('light')
    expect(page.locator('html')).to_have_attribute('data-theme', 'light')
    selector.select_option('dark')
    with urlopen(base + '/api/papers?page_size=1', timeout=10) as response:
        papers = json.load(response)
    with urlopen(base + '/api/reports', timeout=10) as response:
        reports = json.load(response)
    routes = ['today', 'archive', 'papers', 'papers?tab=tasks', 'api', 'settings', 'settings?tab=templates', 'help']
    if reports.get('items'):
        routes.append('archive?date=' + reports['items'][0]['report_date'])
    if papers.get('items'):
        routes.append('paper/' + papers['items'][0]['id'])
    checked = []
    for route in routes:
        page.goto(base + '/#' + route, wait_until='networkidle')
        expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
        if route == 'help':
            page.locator('.help-guide h2').first.wait_for()
        if route == 'settings':
            page.locator('.common-budgets').wait_for()
        if route == 'settings?tab=templates':
            page.locator('#prompt-template-body').wait_for()
        if route.startswith('archive?date='):
            page.locator('.brief-report').wait_for()
            page.locator('.report-reading>summary').click()
            page.locator('.report-reading .markdown h1').wait_for()
        if route == 'api':
            page.locator('.current-interface').wait_for()
            page.locator('.interface-editor>summary').click()
        if route.startswith('paper/'):
            page.locator('textarea').wait_for()
        assert page.evaluate('getComputedStyle(document.body).backgroundColor') == 'rgb(31, 31, 31)'
        controls = page.locator('input:not([type=checkbox]):visible,select:visible,textarea:visible').evaluate_all('''elements => elements.map(element => {
          const style = getComputedStyle(element);
          return {color: style.color, background: style.backgroundColor};
        })''')
        for control in controls:
            if control['background'] not in ('rgba(0, 0, 0, 0)', 'transparent'):
                channels = [int(v) for v in control['background'].strip('rgb()').split(',')[:3]]
                assert max(channels) < 100, (route, control)
        assert not page.evaluate('document.documentElement.scrollWidth > innerWidth'), route
        checked.append(route)
        if route in ('today', 'settings', 'settings?tab=templates', 'api', 'help'):
            route_name = route.replace('?tab=', '-')
            page.screenshot(path=str(out / ('dark-' + route_name + '.png')), full_page=True)
        if route.startswith('archive?date='):
            page.screenshot(path=str(out / 'dark-report.png'), full_page=True)
    page.goto(base + '/#help', wait_until='networkidle')
    link = page.locator('.help-guide a[href="#api"]').first
    link.wait_for()
    link.click()
    page.wait_for_url('**/#api')
    other = context.new_page()
    other.goto(base + '/#settings', wait_until='networkidle')
    other.locator('#theme-preference').select_option('light')
    expect(page.locator('html')).to_have_attribute('data-theme', 'light')
    assert not errors, errors
    context.close()
    # A saved dark choice must apply even when the React bundle has not run.
    boot = browser.new_context(color_scheme='light')
    boot.add_init_script("localStorage.setItem('research-hub.theme','dark')")
    boot_page = boot.new_page()
    boot_page.route('**/assets/*.js', lambda route: route.abort())
    boot_page.goto(base, wait_until='networkidle')
    assert boot_page.evaluate('document.documentElement.dataset.theme') == 'dark'
    assert boot_page.evaluate('getComputedStyle(document.body).backgroundColor') == 'rgb(31, 31, 31)'
    boot.close()
    # Browser-only manual fixture; no application data or model call is changed.
    safe = browser.new_context()
    safe_page = safe.new_page()
    safe_page.route('**/api/manual', lambda route: route.fulfill(json={'title': '使用手册', 'markdown': '# 使用手册\n\n[接口](#api)\n\n[外部](https://example.com)\n\n<script>window.manualScriptRan=true</script>\n\n<img src=x onerror="window.manualScriptRan=true">'}))
    safe_page.goto(base + '/#help', wait_until='networkidle')
    expect(safe_page.locator('.help-guide a[href="#api"]')).to_have_count(1)
    assert safe_page.locator('.help-guide script,.help-guide img').count() == 0
    assert safe_page.evaluate('window.manualScriptRan || false') is False
    safe.close()
    return {'default': 'light', 'dark_routes': checked, 'system_live_updates': True, 'cross_window_sync': True,
            'saved_theme_before_react': True, 'manual_hash_navigation': True, 'manual_raw_html_blocked': True}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:5201')
    parser.add_argument('--output', default=str(Path(__file__).resolve().parents[2] / 'tests' / '.artifacts' / 'frontend'))
    args = parser.parse_args()
    if urlsplit(args.url).hostname not in ('localhost', '127.0.0.1', '::1'):
        raise SystemExit('Browser QA is restricted to a local server.')
    out = Path(args.output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    os.chdir(out)
    base = args.url.rstrip('/')
    with urlopen(base + '/api/status', timeout=10) as response:
        status = json.load(response)
    result = {'today': status['today'], 'routes': [], 'console_errors': [], 'created_jobs': 0}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.on('pageerror', lambda error: result['console_errors'].append(str(error)))
        headings = {'today': '今日汇报', 'archive': '历史归档', 'papers': '论文库', 'papers?tab=tasks': '论文库', 'api': 'API 接口', 'settings': '设置', 'settings?tab=templates': '设置', 'help': '使用手册'}
        for width in [1440, 390]:
            page.set_viewport_size({'width': width, 'height': 1000 if width > 400 else 844})
            for route in ['today', 'archive', 'papers', 'papers?tab=tasks', 'api', 'settings', 'settings?tab=templates', 'help']:
                page.goto(base + '/#' + route, wait_until='networkidle')
                expect(page.locator('h1').first).to_have_text(headings[route])
                expect(page.locator('.sidebar nav a')).to_have_count(5)
                assert page.locator('.sidebar nav a').all_text_contents() == ['今日汇报', '历史归档', '论文库', 'API 接口', '设置']
                expect(page.locator('.sidebar-bottom a')).to_have_text('使用手册')
                if route == 'api':
                    page.locator('.current-interface').wait_for()
                    assert page.locator('.interface-editor').get_attribute('open') is None
                    expect(page.locator('#model-api-key')).to_have_value('')
                    expect(page.locator('#model-api-key')).to_have_attribute('type', 'password')
                    assert page.locator('.model-diagnostics').count() == 0
                if route == 'today':
                    assert page.locator('.recommendation').count() <= 3
                    assert page.locator('.job-log').count() == 0
                    assert page.locator('a[download]:visible').count() == 0
                if route == 'papers?tab=tasks':
                    expect(page.get_by_role('tab', name='任务与来源')).to_have_attribute('aria-selected', 'true')
                    assert page.locator('h1').count() == 1
                if route == 'help':
                    assert page.locator('.help-diagnostics').count() == 1
                    assert page.locator('.model-diagnostics button').count() == 1
                if route == 'settings':
                    page.locator('.common-budgets').wait_for()
                    assert page.locator('input[type=number]:visible').count() == 2
                if route == 'settings?tab=templates':
                    page.locator('#prompt-template-body').wait_for()
                    expect(page.get_by_role('tab', name='提示词模板', exact=True)).to_have_attribute('aria-selected', 'true')
                    expect(page.locator('.prompt-feature-list>button')).to_have_count(5)
                    expect(page.locator('#prompt-template-body')).to_have_attribute('readonly', '')
                overflow = page.evaluate('document.documentElement.scrollWidth > innerWidth')
                alerts = page.locator('[role=alert]').all_text_contents()
                result['routes'].append({'route': route, 'width': width, 'overflow': overflow, 'alerts': alerts})
                assert not overflow, (route, width, 'horizontal overflow')
                assert not alerts, (route, alerts)
                if route in ('today', 'api', 'archive', 'papers?tab=tasks', 'settings?tab=templates', 'help'):
                    route_name = route.replace('?tab=', '-')
                    page.screenshot(path=str(out / f'{route_name}-{width}.png'), full_page=True)
        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.goto(base + '/#papers', wait_until='networkidle')
        page.get_by_role('button', name='筛选', exact=True).click()
        domains = page.locator('.filters details').nth(0).locator('input[type=checkbox]')
        task_section = page.locator('.filters details').nth(1)
        if domains.count() >= 2:
            domains.nth(0).check()
            domains.nth(1).check()
            task_section.locator('summary').click()
            task_section.locator('input[type=checkbox]').first.check()
            page.wait_for_timeout(250)
            filters = parse_qs(urlsplit(page.url.replace('/#', '/')).query)
            assert len(filters['domain'][0].split(',')) == 2
            assert len(filters['task'][0].split(',')) == 1
            result['multi_axis_filter'] = filters
        with urlopen(base + '/api/papers?page_size=1', timeout=10) as response:
            papers = json.load(response)
        if papers.get('items'):
            pid = papers['items'][0]['id']
            page.goto(base + '/#paper/' + pid, wait_until='networkidle')
            page.locator('textarea').wait_for()
            assert page.locator('textarea').count() == 1
            assert page.locator('.evidence-list').count() or page.locator('.detail-section').count() > 0
            result['paper_detail_checked'] = pid
        page.goto(base + '/#settings', wait_until='networkidle')
        number = page.locator('input[type=number]').first
        number.focus()
        number.press('Control+A')
        number.press_sequentially('4')
        assert number.evaluate('(e) => e === document.activeElement')
        result['settings_focus_preserved'] = True
        page.goto(base + '/#tasks', wait_until='networkidle')
        page.wait_for_url('**/#papers?tab=tasks')
        result['legacy_task_route_redirects'] = True
        result['themes'] = check_themes(browser, base, out)
        assert not result['console_errors'], result['console_errors']
        browser.close()
    (out / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=True))


if __name__ == '__main__':
    main()
