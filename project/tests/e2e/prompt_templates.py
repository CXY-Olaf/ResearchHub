"""Isolated UI contract tests. Template writes and report fixtures stay in the browser."""
from __future__ import annotations

import argparse
import copy
import json
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:5201')
    args = parser.parse_args()
    base = args.url.rstrip('/')
    if urlsplit(base).hostname not in ('localhost', '127.0.0.1', '::1'):
        raise SystemExit('Only local browser QA is supported.')
    features = ['screen', 'classify', 'deep_read', 'verify', 'synthesize']
    catalog = {'templates': [], 'bindings': {}, 'features': []}
    for feature in features:
        template = {'id': 'builtin_' + feature, 'name': 'Fixture ' + feature, 'feature': feature,
                    'builtin': True, 'version': 1, 'body': 'Fixture instructions for ' + feature, 'content_hash': 'fixture-' + feature}
        catalog['templates'].append(template)
        catalog['bindings'][feature] = {**copy.deepcopy(template), 'template_id': template['id'], 'enabled': feature == 'deep_read'}
    requests = []
    block_binding = False

    def handle(route):
        nonlocal block_binding
        request = route.request
        path = urlsplit(request.url).path
        payload = request.post_data_json if request.method in ('POST', 'PUT') else None
        requests.append((request.method, path, payload))
        if request.method == 'GET':
            route.fulfill(json=catalog)
        elif '/bindings/' in path:
            if block_binding:
                route.fulfill(status=409, json={'detail': 'Fixture active job: binding unchanged'})
                return
            feature = path.rsplit('/', 1)[1]
            template = next(item for item in catalog['templates'] if item['id'] == payload['template_id'])
            assert template['feature'] == feature and payload['confirmed'] is True
            assert payload['version'] == template['version']
            catalog['bindings'][feature] = {**copy.deepcopy(template), 'template_id': template['id'], 'enabled': payload['enabled']}
            route.fulfill(json=catalog)
        elif request.method == 'POST':
            template = {**payload, 'id': 'tpl_fixture_custom', 'version': 1, 'builtin': False, 'content_hash': 'fixture-v1'}
            catalog['templates'].append(template)
            route.fulfill(status=201, json=template)
        elif request.method == 'PUT':
            template = next(item for item in catalog['templates'] if item['id'] == path.rsplit('/', 1)[1])
            assert payload['expected_version'] == template['version']
            template.update(name=payload['name'], body=payload['body'], version=template['version'] + 1, content_hash='fixture-v2')
            route.fulfill(json=template)
        elif request.method == 'DELETE':
            template_id = path.rsplit('/', 1)[1]
            assert not any(binding['template_id'] == template_id for binding in catalog['bindings'].values())
            catalog['templates'] = [item for item in catalog['templates'] if item['id'] != template_id]
            route.fulfill(status=204)

    def bindings_sent():
        return sum('/bindings/' in path for method, path, body in requests if method == 'PUT')

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={'width': 1440, 'height': 1000})
        context.route('**/api/status', lambda route: route.fulfill(json={'today': '2026-11-30', 'active_job': None, 'latest_report': None, 'model': {'configured': False}}))
        context.route('**/api/taxonomy', lambda route: route.fulfill(json={'domain': [], 'task': [], 'method': []}))
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/api/prompt-templates**', handle)
        page.goto(base + '/#settings?tab=reading', wait_until='networkidle')
        expect(page.get_by_role('tab', name='精读提示词', exact=True)).to_have_attribute('aria-selected', 'true')
        expect(page.locator('.prompt-feature-list>button')).to_have_count(1)
        expect(page.locator('.sidebar nav a')).to_have_count(6)
        body = page.locator('#prompt-template-body')
        expect(body).to_have_attribute('readonly', '')
        assert page.get_by_role('button', name='编辑草稿').count() == 0
        assert sum(binding['enabled'] for binding in catalog['bindings'].values()) == 1
        page.get_by_role('button', name='复制模板', exact=True).click()
        page.locator('#prompt-template-name').fill('Fixture custom')
        body.fill('Fixture version one')
        page.get_by_role('button', name='保存草稿', exact=True).click()
        expect(page.get_by_text('草稿已保存，接入需另行确认。')).to_be_visible()
        assert bindings_sent() == 0
        assert catalog['bindings']['deep_read']['template_id'] == 'builtin_deep_read'
        page.get_by_role('button', name='确认接入', exact=True).click()
        expect(page.get_by_role('dialog')).to_be_visible()
        assert bindings_sent() == 0
        page.get_by_role('dialog').get_by_role('button', name='取消', exact=True).click()
        page.get_by_role('button', name='确认接入', exact=True).click()
        page.get_by_role('button', name='确认接入并保存', exact=True).click()
        expect(page.get_by_text('绑定已更新。')).to_be_visible()
        assert bindings_sent() == 1
        expect(page.get_by_role('button', name='删除模板', exact=True)).to_be_disabled()
        page.get_by_role('button', name='编辑草稿', exact=True).click()
        body.fill('Fixture version two')
        page.get_by_role('button', name='保存草稿', exact=True).click()
        expect(page.get_by_text('草稿已保存，接入需另行确认。')).to_be_visible()
        assert bindings_sent() == 1
        assert catalog['bindings']['deep_read']['version'] == 1
        assert catalog['bindings']['deep_read']['body'] == 'Fixture version one'
        page.locator('#prompt-template-select').select_option('tpl_fixture_custom@1')
        expect(body).to_have_value('Fixture version one')
        expect(body).to_have_attribute('readonly', '')
        assert page.get_by_role('button', name='编辑草稿', exact=True).count() == 0
        page.locator('#prompt-template-select').select_option('builtin_deep_read@1')
        page.get_by_role('button', name='确认接入', exact=True).click()
        page.get_by_role('button', name='确认接入并保存', exact=True).click()
        expect(page.get_by_text('绑定已更新。')).to_be_visible()
        page.locator('#prompt-template-select').select_option('tpl_fixture_custom@2')
        page.get_by_role('button', name='删除模板', exact=True).click()
        page.get_by_role('button', name='确认删除', exact=True).click()
        expect(page.get_by_text('模板已删除。')).to_be_visible()
        assert not any(item['id'] == 'tpl_fixture_custom' for item in catalog['templates'])
        page.goto(base + '/#settings?tab=analysis',wait_until='networkidle')
        page.get_by_role('tab', name='筛选相关论文', exact=False).click()
        page.locator('#prompt-feature-enabled').check()
        assert catalog['bindings']['screen']['enabled'] is False
        page.get_by_role('button', name='确认接入', exact=True).click()
        page.get_by_role('button', name='确认接入并保存', exact=True).click()
        expect(page.get_by_text('绑定已更新。')).to_be_visible()
        assert catalog['bindings']['screen']['enabled'] is True
        block_binding = True
        page.get_by_role('tab', name='整理论文分类', exact=False).click()
        page.locator('#prompt-feature-enabled').check()
        page.get_by_role('button', name='确认接入', exact=True).click()
        page.get_by_role('button', name='确认接入并保存', exact=True).click()
        expect(page.get_by_role('dialog').get_by_role('alert')).to_contain_text('Fixture active job')
        assert catalog['bindings']['classify']['enabled'] is False
        assert not errors, errors
        context.close()

        # Report summary fixtures preserve paper order and disclose evidence on demand.
        context = browser.new_context()
        context.route('**/api/taxonomy', lambda route: route.fulfill(json={'domain': [], 'task': [], 'method': []}))
        page = context.new_page()
        report = {'report_date': '2026-11-30', 'revision_id': 'fixture_revision', 'summary': {'new_papers': 5},
                  'items': [{'id': f'fixture_{i}', 'title': f'Fixture paper {i}', 'relevance': {'reason': 'Rule-only fixture'}, 'tags': {'domain': []}} for i in range(5)],
                  'ai_summary': {'items': [{'paper_id': 'fixture_0', 'text': 'Fixture AI summary zero', 'quote': 'Fixture evidence zero'}, {'paper_id': 'fixture_4', 'text': 'Fixture AI summary four', 'quote': 'Fixture evidence four'}]},
                  'prompt_runs': [{'feature': 'synthesize', 'status': 'completed', 'template': {'name': 'Fixture summary', 'version': 2}, 'model_calls_actual': 1}]}
        page.route('**/api/status', lambda route: route.fulfill(json={'today': '2026-11-30', 'active_job': None, 'latest_report': report, 'model': {'configured': False}}))
        page.route('**/api/reports/2026-11-30', lambda route: route.fulfill(json=report))
        page.goto(base + '/#today', wait_until='networkidle')
        expect(page.locator('.briefing-papers')).to_contain_text('Fixture AI summary zero')
        expect(page.locator('.briefing-papers')).to_contain_text('Fixture AI summary four')
        expect(page.locator('.briefing-paper')).to_have_count(5)
        assert page.locator('.briefing-paper h3').all_text_contents()==[f'Fixture paper {i}' for i in range(5)]
        expect(page.locator('.prompt-run-history')).to_have_count(0)
        context.close()
        browser.close()
    print(json.dumps({'ok': True, 'intercepted_template_requests': len(requests), 'two_step_binding': True,
                      'draft_did_not_rebind': True, 'pinned_preview': True, 'disabled_bound_delete_protected': True,
                      'real_writes': 0, 'real_model_calls': 0, 'summary_order_and_clean_reading_view': True}))


if __name__ == '__main__':
    main()
