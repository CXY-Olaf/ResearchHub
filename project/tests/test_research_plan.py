"""Research plan acceptance using synthetic data and one local HTTP provider."""
import base64
import copy
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from backend.app import analysis, model_config, research_plan as plans, settings
from backend.app.db import Store
from backend.app.research_plan_api import router

FAKE_KEY = 'synthetic-planning-test-key-never-real'


@pytest.fixture
def env(tmp_path, monkeypatch):
    store = Store(tmp_path)
    cfg = copy.deepcopy(settings.config())
    cfg['preferences']['max_model_calls'] = 1
    monkeypatch.setattr(settings, 'config', lambda: copy.deepcopy(cfg))
    app = FastAPI()
    app.state.store = store
    app.include_router(router)
    with TestClient(app) as client:
        yield store, client, cfg
    store.engine.dispose()


def proposal():
    return {'sources': [{'id': 'arxiv', 'provider': 'arxiv', 'name': 'arXiv', 'enabled': True},
                        {'id': 'github', 'provider': 'github', 'name': 'GitHub', 'enabled': True, 'watch': ['synthetic/project']},
                        {'id': 'conference:ACL', 'provider': 'conference', 'name': 'ACL', 'venue_id': 'ACL', 'enabled': False}],
            'topics': [{'id': 'new-topic', 'name': '流式记忆', 'description': 'Synthetic planning fixture', 'keywords': ['streaming memory', 'video']}],
            'explanation': '拟议检索主题，需用户确认后才生效。'}


@pytest.fixture
def provider(env, monkeypatch):
    store, _, _ = env
    state = {'calls': [], 'answer': proposal(), 'http_status': 200}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            state['calls'].append({'path': self.path, 'request': request, 'authorization': self.headers.get('Authorization')})
            if state.get('on_call'):
                state['on_call']()
            response = {'choices': [{'message': {'content': json.dumps(state['answer'])}}]} if state['http_status'] == 200 else {'error': FAKE_KEY + ' secret provider diagnostic'}
            body = json.dumps(response).encode()
            self.send_response(state['http_status'])
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=.05), daemon=True)
    thread.start()
    state['snapshot'] = model_config.Snapshot(mode='openai_compatible', base_url=f'http://127.0.0.1:{server.server_address[1]}/v1', model='synthetic-planning-model', api_key=FAKE_KEY)
    monkeypatch.setattr(model_config, 'snapshot', lambda data_dir=None: state['snapshot'])
    monkeypatch.setenv('NO_PROXY', '127.0.0.1,localhost')
    if model_config.os.name != 'nt':
        monkeypatch.setattr(model_config, 'protect', lambda value: 'test-only:' + base64.b64encode(value.encode()).decode())
        monkeypatch.setattr(model_config, 'unprotect', lambda value: base64.b64decode(value.removeprefix('test-only:')).decode())
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def create_and_claim(store, client, text='研究流式视频记忆', key='synthetic-planning-key'):
    response = client.post('/api/research-plan/suggest', json={'text': text, 'idempotency_key': key})
    assert response.status_code == 202
    job = store.claim('planning-test-worker')
    assert job['id'] == response.json()['job_id']
    return job


def test_save_revision_and_effective_config_next_job(env):
    store, client, cfg = env
    assert plans.effective_config(store, cfg) is cfg
    initial = client.get('/api/research-plan').json()
    assert initial['revision'] == 0 and len(initial['sources']) == 10
    p = proposal()
    saved = client.put('/api/research-plan', json={'expected_revision': 0, 'sources': p['sources'], 'topics': p['topics']})
    assert saved.status_code == 200 and saved.json()['revision'] == 1
    effective = plans.effective_config(store, cfg)
    assert effective['queries']['clusters'][0]['id'] == 'new-topic'
    assert 'all:"streaming memory"' in effective['queries']['clusters'][0]['arxiv']
    assert effective['sources']['github']['watch'] == ['synthetic/project']
    assert not effective['sources']['conferences']['enabled']
    assert effective['sources']['arxiv']['url'] == cfg['sources']['arxiv']['url']
    assert cfg['queries']['clusters'][0]['id'] != 'new-topic'  # no caller mutation
    stale = client.put('/api/research-plan', json={'expected_revision': 0, 'sources': p['sources'], 'topics': p['topics']})
    assert stale.status_code == 409
    assert plans.get_plan(store)['revision'] == 1


def test_global_active_job_and_optimistic_concurrent_saves(env):
    store, client, _ = env
    job = store.create_job({'report_date': '2026-01-01', 'kind': 'daily', 'idempotency_key': 'synthetic-active-plan-guard'})[0]
    p = proposal()
    payload = {'expected_revision': 0, 'sources': p['sources'], 'topics': p['topics']}
    assert client.put('/api/research-plan', json=payload).status_code == 409
    store.finish(job['id'], 'completed')
    def save():
        try:
            return plans.save_plan(store, payload)['revision']
        except plans.PlanError as error:
            return error.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: save(), range(2))) == [1, 409]


@pytest.mark.parametrize('change', ['url', 'provider', 'venue', 'watch', 'query', 'logic', 'duplicate'])
def test_unsupported_sources_ssrf_and_invalid_query_structures_rejected(env, change):
    store, client, _ = env
    p = proposal()
    if change == 'url': p['sources'][0]['url'] = 'http://127.0.0.1/credentials'
    if change == 'provider': p['sources'][0]['provider'] = 'custom_http'
    if change == 'venue': p['sources'][2]['venue_id'] = 'INVENTED_VENUE'
    if change == 'watch': p['sources'][1]['watch'] = ['http://127.0.0.1/private']
    if change == 'query': p['topics'][0]['arxiv_query'] = 'all:"video" OR lastUpdatedDate:[1900 TO 2999]'
    if change == 'logic': p['topics'][0]['arxiv_query'] = 'all:"video" AND OR all:"memory"'
    if change == 'duplicate': p['sources'].append(copy.deepcopy(p['sources'][0]))
    response = client.put('/api/research-plan', json={'expected_revision': 0, 'sources': p['sources'], 'topics': p['topics']})
    assert response.status_code == 422
    assert plans.get_plan(store)['revision'] == 0


def test_local_http_ai_suggestion_is_reviewable_and_only_explicit_save_activates(env, provider):
    store, client, cfg = env
    before = analysis._MODEL_CONFIG.get()
    job = create_and_claim(store, client)
    plans.run_planning_job(store, job, 'planning-test-worker')
    result = store.job(job['id'])
    assert result['status'] == 'completed'
    assert result['checkpoint']['planning_base_revision'] == 0
    proposed = result['checkpoint']['planning_result']
    assert proposed['topics'][0]['id'] == 'new-topic'
    assert plans.get_plan(store)['revision'] == 0
    assert plans.effective_config(store, cfg) is cfg
    assert len(provider['calls']) == 1
    assert provider['calls'][0]['path'] == '/v1/chat/completions'
    assert provider['calls'][0]['authorization'] == 'Bearer ' + FAKE_KEY
    assert sum(e['message'] == '模型调用开始' for e in result['events']) == 1
    assert FAKE_KEY not in json.dumps(result)
    assert analysis._MODEL_CONFIG.get() is before
    private_model = store.root / 'jobs' / job['id'] / 'planning-model.json'
    assert FAKE_KEY not in private_model.read_text(encoding='utf-8')
    assert client.put('/api/research-plan', json={'expected_revision': 0, 'sources': proposed['sources'], 'topics': proposed['topics']}).status_code == 200
    assert plans.effective_config(store, cfg)['queries']['clusters'][0]['id'] == 'new-topic'


def test_model_invalid_source_does_not_activate_and_restart_does_not_pay_twice(env, provider):
    store, client, cfg = env
    provider['answer']['sources'][0]['url'] = 'http://127.0.0.1/private'
    job = create_and_claim(store, client)
    plans.run_planning_job(store, job, 'planning-test-worker')
    failed = store.job(job['id'])
    assert failed['status'] == 'failed' and 'planning_result' not in failed['checkpoint']
    assert plans.get_plan(store)['revision'] == 0 and len(provider['calls']) == 1
    with store.connect(True) as db:
        db.execute("UPDATE jobs SET status='queued',owner=NULL WHERE id=?", (job['id'],))
    retry = store.claim('new-owner')
    provider['snapshot'] = model_config.Snapshot(mode='openai_compatible', base_url='https://different.invalid/v1', model='changed', api_key='different-synthetic-key')
    plans.run_planning_job(store, retry, 'new-owner')
    assert len(provider['calls']) == 1
    assert store.job(job['id'])['checkpoint']['planning_model']['model'] == 'synthetic-planning-model'


def test_zero_budget_no_model_request(env, provider):
    store, client, _ = env
    with store.connect(True) as db:
        db.execute('INSERT INTO settings VALUES(?,?)', ('preferences', json.dumps({'max_model_calls': 0})))
    job = create_and_claim(store, client)
    plans.run_planning_job(store, job, 'planning-test-worker')
    assert provider['calls'] == [] and store.job(job['id'])['status'] == 'partial'
    assert not any(e['message'] == '模型调用开始' for e in store.job(job['id'])['events'])


def test_provider_body_not_leaked_and_cancel_owner_protection(env, provider):
    store, client, _ = env
    provider['http_status'] = 401
    job = create_and_claim(store, client)
    plans.run_planning_job(store, job, 'wrong-owner')
    assert store.job(job['id'])['status'] == 'running' and provider['calls'] == []
    plans.run_planning_job(store, job, 'planning-test-worker')
    failed = store.job(job['id'])
    assert failed['status'] == 'failed'
    assert FAKE_KEY not in json.dumps(failed) and 'secret provider diagnostic' not in json.dumps(failed)
    provider['http_status'] = 200
    job2 = create_and_claim(store, client, key='synthetic-second-planning-key')
    def cancel():
        with store.connect(True) as db:
            db.execute('UPDATE jobs SET cancel_requested=1 WHERE id=?', (job2['id'],))
    provider['on_call'] = cancel
    plans.run_planning_job(store, job2, 'planning-test-worker')
    assert store.job(job2['id'])['status'] == 'cancelled'
    assert 'planning_result' not in store.job(job2['id'])['checkpoint']


def test_suggestion_idempotency_conflicts_different_text(env):
    store, client, _ = env
    payload = {'text': 'Synthetic original research', 'idempotency_key': 'synthetic-idempotent-planning'}
    first = client.post('/api/research-plan/suggest', json=payload)
    second = client.post('/api/research-plan/suggest', json=payload)
    assert first.status_code == 202 and second.status_code == 200 and second.json()['reused']
    assert first.json()['job_id'] == second.json()['job_id']
    assert client.post('/api/research-plan/suggest', json={**payload, 'text': 'Different research'}).status_code == 409
    assert client.post('/api/research-plan/suggest', json={**payload, 'text': 'Different research', 'idempotency_key': 'synthetic-other-planning'}).status_code == 409
