"""Prompt registry acceptance with isolated DB/files and no model/credential access."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from backend.app.db import Store
from backend.app import prompt_templates as templates
from backend.app.prompt_api import router


@pytest.fixture
def registry(tmp_path, monkeypatch):
    builtin_root = tmp_path / 'builtins'
    (builtin_root / 'prompts').mkdir(parents=True)
    for feature in templates.FEATURE_IDS:
        (builtin_root / 'prompts' / f'{feature}.md').write_text('隔离测试内置模板：' + feature, encoding='utf-8')
    monkeypatch.setattr(templates, 'ROOT', builtin_root)
    store = Store(tmp_path / 'data')
    app = FastAPI()
    app.state.store = store
    app.include_router(router)
    with TestClient(app) as client:
        yield store, client, builtin_root
    store.engine.dispose()


def create(client, **changes):
    payload = {'name': '测试精读草稿', 'feature': 'deep_read', 'body': '先解释方法，再列出正文证据与阅读缺口。', 'description': '仅测试'}
    payload.update(changes)
    response = client.post('/api/prompt-templates', json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def bind(client, item, **changes):
    payload = {'template_id': item['id'], 'version': item['version'], 'enabled': True, 'confirmed': True}
    payload.update(changes)
    return client.put('/api/prompt-templates/bindings/deep_read', json=payload)


def test_builtin_registry_lazy_initialization_and_idempotent_migration(registry):
    store, client, _ = registry
    first = client.get('/api/prompt-templates')
    assert first.status_code == 200 and first.headers['cache-control'] == 'no-store'
    catalog = first.json()
    assert len(catalog['templates']) == len(catalog['features']) == 5
    assert {f for f, item in catalog['bindings'].items() if item['enabled']} == templates.FEATURE_IDS
    for item in catalog['templates']:
        assert item['builtin'] and item['version'] == 1
        assert item['content_hash'] == hashlib.sha256(item['body'].encode()).hexdigest()
    reopened = Store(store.root)
    try:
        assert templates.catalog(reopened)['bindings'] == catalog['bindings']
    finally:
        reopened.engine.dispose()


def test_builtins_readonly_but_copyable_to_custom_template(registry):
    _, client, _ = registry
    builtin = client.get('/api/prompt-templates/builtin_deep_read').json()
    update = {'name': 'attempt', 'body': '不能修改内置', 'expected_version': 1}
    assert client.put('/api/prompt-templates/builtin_deep_read', json=update).status_code == 409
    assert client.delete('/api/prompt-templates/builtin_deep_read').status_code == 409
    copied = create(client, body=builtin['body'], name='内置副本')
    assert not copied['builtin'] and copied['content_hash'] == builtin['content_hash']


def test_enable_all_preserves_templates_and_sets_budget(registry):
    store, client, _ = registry
    item = create(client)
    assert bind(client, item, enabled=False).status_code == 200
    with store.connect(True) as db:
        db.execute('INSERT INTO settings VALUES(?,?)', ('preferences', json.dumps({'max_model_calls': 2, 'deep_read_limit': 2})))
    assert client.put('/api/prompt-templates/enable-all', json={'confirmed': False}).status_code == 422
    result = client.put('/api/prompt-templates/enable-all', json={'confirmed': True})
    assert result.status_code == 200
    assert all(value['enabled'] for value in result.json()['bindings'].values())
    assert result.json()['bindings']['deep_read']['template_id'] == item['id']
    assert result.json()['bindings']['deep_read']['version'] == 1
    assert result.json()['call_budget'] == 12
    assert store.preferences()['preferences']['deep_read_limit'] == 2
    store.create_job({'report_date': '2026-11-30', 'kind': 'daily', 'idempotency_key': 'enable-all-active-job'})
    assert client.put('/api/prompt-templates/enable-all', json={'confirmed': True}).status_code == 409


def test_edit_creates_immutable_revision_without_changing_pinned_binding_or_job_snapshot(registry):
    store, client, _ = registry
    item = create(client)
    assert bind(client, item).status_code == 200
    frozen = templates.snapshot_bindings(store)
    encoded = json.dumps(frozen, sort_keys=True)
    job = store.create_job({'report_date': '2026-11-30', 'idempotency_key': 'prompt-frozen-job', 'kind': 'daily'})[0]
    store.stage(job['id'], '模板冻结', {'prompt_bindings': frozen})
    revised = client.put('/api/prompt-templates/' + item['id'], json={
        'name': '修改后的草稿', 'body': '使用不同的精读角度。', 'description': '新说明', 'expected_version': 1})
    assert revised.status_code == 200 and revised.json()['version'] == 2
    catalog = client.get('/api/prompt-templates').json()
    assert catalog['bindings']['deep_read']['version'] == 1
    assert catalog['bindings']['deep_read']['body'] == item['body']
    assert json.dumps(templates.snapshot_bindings(store), sort_keys=True) == encoded
    assert store.job(job['id'])['checkpoint']['prompt_bindings'] == frozen
    versions = client.get(f'/api/prompt-templates/{item["id"]}/versions').json()['versions']
    assert [v['version'] for v in versions] == [2, 1]
    assert client.get(f'/api/prompt-templates/{item["id"]}?version=1').json()['name'] == item['name']
    with pytest.raises(sqlite3.IntegrityError, match='immutable'):
        with store.connect(True) as db:
            db.execute('UPDATE prompt_template_versions SET body=? WHERE template_id=? AND version=1', ('overwrite', item['id']))


def test_binding_requires_confirmation_matching_feature_and_known_revision(registry):
    _, client, _ = registry
    item = create(client)
    assert bind(client, item, confirmed=False).status_code == 422
    assert client.put('/api/prompt-templates/bindings/deep_read', json={
        'template_id': item['id'], 'version': 1, 'enabled': True}).status_code == 422
    assert bind(client, item, version=999).status_code == 404
    mismatch = client.put('/api/prompt-templates/bindings/screen', json={
        'template_id': item['id'], 'version': 1, 'enabled': True, 'confirmed': True})
    assert mismatch.status_code == 422
    assert bind(client, item).json()['bindings']['deep_read']['template_id'] == item['id']


@pytest.mark.parametrize('status', ['queued', 'running'])
def test_binding_and_enable_changes_blocked_by_active_jobs_but_drafts_remain_editable(registry, status):
    store, client, _ = registry
    item = create(client)
    job = store.create_job({'report_date': '2026-11-30', 'idempotency_key': 'prompt-active-' + status, 'kind': 'daily'})[0]
    if status == 'running':
        store.claim('test-worker')
    assert bind(client, item).status_code == 409
    assert bind(client, {'id': 'builtin_deep_read', 'version': 1}, enabled=False).status_code == 409
    revised = client.put('/api/prompt-templates/' + item['id'], json={'name': item['name'], 'body': '活动任务期间只改草稿', 'expected_version': 1})
    assert revised.status_code == 200
    store.finish(job['id'], 'cancelled')
    assert bind(client, revised.json()).status_code == 200


def test_two_editors_cannot_overwrite_each_others_revision(registry):
    store, client, _ = registry
    item = create(client)
    def edit(number):
        try:
            result = templates.update_template(store, item['id'], name=f'编辑者{number}', body=f'编辑内容{number}', expected_version=1)
            return result['version']
        except templates.TemplateError as exc:
            return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(edit, [1, 2]))
    assert sorted(results) == [2, 409]
    assert len(templates.list_versions(store, item['id'])['versions']) == 2


def test_bound_even_disabled_template_cannot_delete_and_unbound_soft_delete_retains_versions(registry):
    store, client, _ = registry
    item = create(client)
    assert bind(client, item, enabled=False).status_code == 200
    assert client.delete('/api/prompt-templates/' + item['id']).status_code == 409
    assert bind(client, {'id': 'builtin_deep_read', 'version': 1}).status_code == 200
    assert client.delete('/api/prompt-templates/' + item['id']).json()['deleted']
    assert client.get('/api/prompt-templates/' + item['id']).status_code == 404
    assert item['id'] not in {t['id'] for t in client.get('/api/prompt-templates').json()['templates']}
    with store.connect() as db:
        row = db.execute('SELECT body FROM prompt_template_versions WHERE template_id=?', (item['id'],)).fetchone()
    assert row['body'] == item['body']


def test_builtin_file_upgrade_creates_revision_without_moving_binding(registry):
    store, client, root = registry
    before = client.get('/api/prompt-templates').json()['bindings']['deep_read']
    (root / 'prompts' / 'deep_read.md').write_text('升级后的内置正文，旧绑定不自动切换。', encoding='utf-8')
    catalog = client.get('/api/prompt-templates').json()
    latest = next(t for t in catalog['templates'] if t['id'] == 'builtin_deep_read')
    assert latest['version'] == 2 and catalog['bindings']['deep_read'] == before
    assert templates.snapshot_bindings(store)['deep_read']['body'] == before['body']
    assert bind(client, latest).json()['bindings']['deep_read']['version'] == 2


def test_invalid_or_missing_builtin_is_diagnostic_and_not_silently_seeded(registry):
    store, client, root = registry
    (root / 'prompts' / 'screen.md').write_text('   ', encoding='utf-8')
    response = client.get('/api/prompt-templates')
    assert response.status_code == 503 and '相关性筛选' in response.json()['detail']
    with store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM prompt_templates').fetchone()[0] == 0


@pytest.mark.parametrize('invalid', [
    {'body': '  '}, {'body': 'x' * (templates.MAX_BODY + 1)}, {'body': ['wrong type']},
    {'feature': 'invented'}, {'name': '\n'}, {'body': 'API Key: sk-' + 'a' * 28},
])
def test_validation_rejects_invalid_text_features_and_credentials(registry, invalid):
    _, client, _ = registry
    payload = {'name': '测试', 'feature': 'screen', 'body': '合法的任务指令'}
    payload.update(invalid)
    response = client.post('/api/prompt-templates', json=payload)
    assert response.status_code == 422
