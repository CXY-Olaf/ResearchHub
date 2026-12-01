"""Browser regression for the complete coarse snapshot; no production API/model."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import threading
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def main():
    out = ROOT / 'tests' / '.artifacts' / 'coarse-review'
    out.mkdir(parents=True, exist_ok=True)
    os.chdir(out)
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(QuietHandler, directory=str(ROOT / 'frontend' / 'dist')))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    papers = [{'id': f'fixture-{i}', 'title': f'粗读范围验收论文 {i + 1}', 'authors': ['合成验收作者'],
               'abstract': '合成测试资料，用于检查完整粗读不会因为未列入优先推荐而丢失。', 'source': 'arxiv',
               'published': '2025-10-01', 'event_type': event, 'tags': {}}
              for i, event in enumerate(('old_discovered', 'unchanged'))]
    report = {'report_date': '2026-12-01', 'revision_id': 'fixture-review', 'status': 'completed',
              'items': [], 'reviewed_items': papers, 'reviewed_count': 2,
              'summary': {'new_papers': 0}, 'coverage': [],
              'selection': {'selected': 0, 'target': 23, 'deduplicated': 2, 'eligible': 0,
                            'source_policy_applied': True, 'limited_source_selected': 0, 'limited_source_percent': 0}}
    writes = []

    def handle(route):
        path = urlsplit(route.request.url).path
        if route.request.method != 'GET':
            writes.append(path)
            assert path == '/api/reports/2026-12-01/reconcile-library'
            report['reviewed_items'] = papers
            report['reviewed_count'] = 2
            report['revision_id'] = 'fixture-reconciled'
            value = {'updated': True}
        elif path == '/api/status':
            value = {'today': report['report_date'], 'latest_report': report, 'active_job': None, 'counts': {'papers': 2}, 'model': {'configured': True}}
        elif path == '/api/taxonomy':
            value = {'domain': [], 'task': [], 'method': []}
        elif path == '/api/reports/2026-12-01':
            value = report
        elif path == '/api/desktop-control':
            value = {'available': False}
        else:
            value = {}
        route.fulfill(json=value)

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/api/**', handle)
            base = f'http://127.0.0.1:{server.server_port}'
            for width, theme in ((1440, 'light'), (390, 'light'), (390, 'dark')):
                page.set_viewport_size({'width': width, 'height': 1000})
                page.add_init_script(f"localStorage.setItem('research.theme', '{theme}')")
                page.goto(base + '/#today')
                if theme == 'dark':
                    page.locator('html').evaluate("element => element.setAttribute('data-theme','dark')")
                expect(page.locator('.briefing-paper')).to_have_count(2)
                expect(page.locator('.coarse-review-heading')).to_contain_text('本轮粗读')
                expect(page.locator('.briefing-subtitle')).to_contain_text('2 篇粗读')
                expect(page.locator('.briefing-subtitle')).to_contain_text('0 篇优先推荐')
                expect(page.get_by_text('补录旧文', exact=True)).to_be_visible()
                expect(page.get_by_text('已收录复查', exact=True)).to_be_visible()
                assert not page.get_by_text('本次没有完成粗读的论文', exact=True).count()
                assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
                page.screenshot(path=str(out / f'reviewed-{width}-{theme}.png'), full_page=True)
            # Empty saved revisions can explicitly create a new coarse snapshot.
            report['reviewed_items'] = []
            report['reviewed_count'] = 0
            page.reload()
            page.get_by_role('button', name='补齐论文库粗读', exact=True).click()
            expect(page.locator('.briefing-paper')).to_have_count(2)
            assert writes == ['/api/reports/2026-12-01/reconcile-library']
            assert not errors, errors
            browser.close()
        print(json.dumps({'complete_coarse_snapshot': 2, 'recommendations': 0, 'repair_api_called': True, 'horizontal_overflow': False, 'production_writes': 0}))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


if __name__ == '__main__':
    main()
