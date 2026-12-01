"""Real browser acceptance. --generate explicitly performs live source retrieval."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

from backend.app.settings import DATA, ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--generate', action='store_true')
    parser.add_argument('--refresh', action='store_true')
    parser.add_argument('--url', default='http://127.0.0.1:5201')
    parser.add_argument('--timeout', type=int, default=1200)
    args = parser.parse_args()
    out = ROOT / 'tests' / '.artifacts' / 'browser'
    out.mkdir(parents=True, exist_ok=True)
    errors = []
    with httpx.Client(base_url=args.url, timeout=20) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 1050})
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(args.url)
        page.get_by_text('本地服务已连接', exact=True).wait_for(timeout=20000)
        page.screenshot(path=str(out / 'today-before.png'), full_page=True)
        before = client.get('/api/jobs').json()['items']
        page.reload()
        page.get_by_text('本地服务已连接', exact=True).wait_for()
        assert len(client.get('/api/jobs').json()['items']) == len(before), 'Opening the page must not create jobs'
        if args.generate or args.refresh:
            button = page.get_by_role('button', name='检查今日新增', exact=True) if args.refresh else page.get_by_role('button', name='生成今日汇报', exact=True)
            button.wait_for(timeout=15000)
            button.click()
            page.get_by_role('region', name='任务进度').wait_for(timeout=20000)
            snapshot = client.get('/api/status').json()
            jid = snapshot['active_job']['id']
            print('Browser clicked ' + ('Refresh' if args.refresh else 'Generate') + '; persisted job:', jid, flush=True)
            page.screenshot(path=str(out / 'progress.png'), full_page=True)
            page.reload()
            page.get_by_role('region', name='任务进度').wait_for(timeout=20000)
            assert client.get('/api/status').json()['active_job']['id'] == jid
            end = time.monotonic() + args.timeout
            last = None
            while time.monotonic() < end:
                job = client.get('/api/jobs/' + jid).json()
                current = (job['status'], job['stage'], len(job['events']))
                if current != last:
                    print(json.dumps({'job': jid, 'status': current[0], 'stage': current[1], 'events': current[2]}, ensure_ascii=True), flush=True)
                    last = current
                if job['status'] not in ('queued', 'running'):
                    assert job['status'] in ('completed', 'partial'), job.get('error')
                    break
                time.sleep(2)
            else:
                raise TimeoutError('Live report has not completed')
            print('Live report job finished:', job['status'], flush=True)
        status = client.get('/api/status').json()
        report = client.get('/api/reports/' + status['today']).json()
        assert report.get('revision_id'), report
        date = report['report_date']
        folder = DATA / 'reports' / date[:4] / date[5:7] / date
        assert json.loads((folder / 'report.json').read_text(encoding='utf-8')) == report
        assert json.loads((folder / 'manifest.json').read_text(encoding='utf-8')) == report['manifest']
        assert (folder / 'report.md').read_text(encoding='utf-8') == report['markdown']
        assert client.get(f'/api/reports/{date}/export?format=json').json() == report
        assert report['coverage']
        assert any(c['status'] in ('success', 'empty', 'truncated') and c['source'] == 'arxiv' for c in report['coverage'])
        page.reload()
        page.get_by_role('heading', name='今日推荐阅读', exact=True).wait_for(timeout=20000)
        page.screenshot(path=str(out / 'today-result.png'), full_page=True)
        page.get_by_role('link', name='历史归档', exact=True).click()
        page.get_by_role('heading', name='历史归档', exact=True).wait_for()
        page.screenshot(path=str(out / 'archive.png'), full_page=True)
        page.get_by_role('link', name='论文库', exact=True).click()
        page.get_by_role('heading', name='论文库', exact=True).wait_for()
        data = client.get('/api/papers').json()
        assert data['total'] > 0, 'Real source run should have indexed some papers'
        page.screenshot(path=str(out / 'library.png'), full_page=True)
        pid = data['items'][0]['id']
        page.goto(args.url + '/#paper/' + pid)
        page.get_by_role('heading', name=data['items'][0]['title'], exact=True).wait_for()
        page.screenshot(path=str(out / 'paper.png'), full_page=True)
        page.set_viewport_size({'width': 390, 'height': 844})
        page.goto(args.url)
        page.get_by_role('heading', name='今日推荐阅读', exact=True).wait_for(timeout=20000)
        page.screenshot(path=str(out / 'mobile.png'), full_page=True)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), 'Mobile horizontal overflow'
        assert not errors, errors
        result = {'tested_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'url': args.url, 'job_id': report['job_id'],
                  'report_date': date, 'revision_id': report['revision_id'], 'papers_in_library': data['total'],
                  'summary': report['summary'], 'source_checks': len(report['coverage']), 'page_errors': errors,
                  'mode': 'refresh' if args.refresh else ('generate' if args.generate else 'read_only'),
                  'checks': (['button creates persisted job', 'reload retains active job', 'live job finishes'] if args.generate or args.refresh else []) +
                            ['page reload creates no job', 'saved report has successful arxiv coverage', 'frontend result',
                             'db/json/md/manifest match', 'export', 'archive', 'library', 'detail', 'responsive layout']}
        (out / 'browser-result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(result, ensure_ascii=True), flush=True)
        browser.close()


if __name__ == '__main__':
    main()
