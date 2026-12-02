import json
import copy
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import analysis, file_locations, main, model_config, reports
from backend.app.db import Store
from backend.app.documents import queue, service, templates
from backend.app.settings import dumps, today
from tests.test_documents import source, result, seed_reading
from tests.test_document_narrative import material
from tests.test_task_history import job


@pytest.fixture
def hub(tmp_path, monkeypatch):
    store = Store(tmp_path)
    monkeypatch.setattr(main, 'Store', lambda: store)
    with TestClient(main.app) as client:
        yield store, client


def paper(store):
    p = store.upsert_paper({'title': 'Synthetic queue paper', 'authors': ['Fixture'], 'arxiv_id': '2611.45678', 'version': 'v1', 'published': today(), 'relevance': {'score': 80}})[0]
    seed_reading(store, p)
    return p


def mock_worker(monkeypatch):
    monkeypatch.setattr(service, 'engine_status', lambda: {'available': True, 'message': 'synthetic compiler'})
    monkeypatch.setattr(model_config, 'snapshot', lambda *_: model_config.Snapshot(mode='openai_compatible', base_url='http://127.0.0.1/v1', model='fixture', api_key='synthetic-key'))
    monkeypatch.setattr(analysis, '_extract', lambda *_: {'units': [material()[0]], 'gaps': [], 'source_url': 'https://example.org/synthetic'})
    def model(prompt, *_, **_kw):
        if '输入材料:\n' not in prompt:
            return result(json.loads(prompt.split('\n输入资料:\n')[1])['source']), {}
        plan = copy.deepcopy(material()[3])
        if '"document_kind": "slides"' in prompt:
            plan['sections'][2:2] = [copy.deepcopy(plan['sections'][1]) for _ in range(5)]
            for section in plan['sections']: section['speaker_notes'] = 'Explain the evidence and its limitations, then introduce the next slide.'
        return plan, {}
    monkeypatch.setattr(analysis, '_call_api', model)
    monkeypatch.setattr(service, 'compile_pdf', lambda folder, *_args, **_kw: (folder / 'document.pdf').write_bytes(b'%PDF-1.4\nsynthetic pipeline fixture'))


@pytest.mark.parametrize('platform', ['nt', 'posix'])
def test_waiting_docs_do_not_interrupt_active_job_and_all_formats_are_downloadable(hub, monkeypatch, platform):
    store, client = hub
    p = paper(store)
    active = job(store, 'running', today())
    unchanged = store.job(active)
    enqueued = queue.enqueue(store, today(), [p])
    assert enqueued['queued'] == 3
    assert queue.enqueue(store, today(), [p]) == enqueued
    assert queue.dispatch(store) is None
    assert store.job(active) == unchanged
    assert len(client.get('/api/documents').json()['items']) == 3
    store.finish(active, 'completed')
    mock_worker(monkeypatch)
    for kind in queue.KINDS:
        dispatched = queue.dispatch(store)
        assert dispatched and queue.dispatch(store) is None
        claimed = store.claim('document-queue-test')
        assert claimed['request']['document_kind'] == kind
        service.run_document_job(store, claimed, 'document-queue-test')
        assert store.job(claimed['id'])['status'] == 'completed'
    assert queue.dispatch(store) is None
    all_docs = client.get('/api/documents').json()['items']
    assert len(all_docs) == 3
    assert {i['kind'] for i in all_docs} == set(queue.KINDS)
    opened = []
    monkeypatch.setattr(file_locations, 'os', SimpleNamespace(name=platform, startfile=opened.append))
    for item in all_docs:
        assert item['job_status'] == 'completed' and item['paper_title'] == p['title']
        for format in ('pdf', 'tex', 'source', 'manifest'):
            assert client.get(item['downloads'][format]).status_code == 200
        assert client.get(item['downloads']['pdf']).content.startswith(b'%PDF')
        location = client.get('/api/documents/' + item['id'] + '/location')
        assert location.status_code == 200
        response = client.post('/api/documents/' + item['id'] + '/open-folder', json={})
        if platform == 'nt':
            assert response.status_code == 200, response.text
            assert opened[-1] == location.json()['path']
            assert store.root.resolve() in __import__('pathlib').Path(opened[-1]).parents
        else:
            assert response.status_code == 409
            assert location.json()['path'] in response.json()['detail']
            assert not opened
    assert client.post('/api/documents/' + all_docs[0]['id'] + '/open-folder', data={'path': 'C:/Windows'}).status_code == 422


def test_queue_freezes_paper_and_template_and_cancels_waiting(hub, monkeypatch):
    store, client = hub
    p = paper(store)
    response = client.post(f'/api/papers/{p["id"]}/documents/queue', json={'kind': 'translation', 'idempotency_key': 'synthetic-queue-request'})
    assert response.status_code == 202
    qid = response.json()['ids'][0]
    assert client.post('/api/document-queue/' + qid + '/cancel').status_code == 200
    assert client.get('/api/documents').json()['items'] == []
    assert queue.dispatch(store) is None
    # Automatic daily refresh respects a user's queue cancellation.
    queue.enqueue(store, today(), [p], ['translation'])
    assert queue.dispatch(store) is None
    queue.enqueue(store, today(), [p], ['translation'], restart_cancelled=True)
    binding = templates.snapshot(store, 'translation')
    custom = templates.create(store, name='Synthetic changed template', kind='translation', prompt='A new translation requirement', layout={})
    templates.bind(store, 'translation', template_id=custom['id'], version=custom['version'], confirmed=True)
    store.upsert_paper({**p, 'version': 'v2', 'title': 'Updated paper title'})
    jid = queue.dispatch(store)
    claimed = store.claim('frozen-queue')
    assert claimed['id'] == jid
    assert claimed['request']['document_template_id'] == binding['id']
    assert claimed['request']['document_paper_snapshot']['version'] == 'v1'
    assert claimed['request']['document_paper_snapshot']['title'] == p['title']
    assert client.post('/api/document-queue/' + qid + '/cancel').status_code == 409


@pytest.mark.parametrize('platform', ['nt', 'posix'])
def test_report_bulk_generation_and_report_folder(hub, monkeypatch, platform):
    store, client = hub
    p = paper(store)
    jid = job(store, day=today(), kind='daily')
    checkpoint = {'papers': [{**p, 'event_type': 'new_paper'}], 'preferences': {'report_limit': 23}}
    with store.connect(True) as db:
        db.execute('UPDATE jobs SET checkpoint=? WHERE id=?', (dumps(checkpoint), jid))
    report = reports.archive(store, {'id': jid, 'report_date': today(), 'checkpoint': checkpoint}, checkpoint['papers'], [], [])
    response = client.post('/api/reports/' + today() + '/documents', json={'paper_ids': [p['id']]})
    assert response.status_code == 409
    assert client.post('/api/reports/' + today() + '/documents', json={'paper_ids': ['missing']}).status_code == 409
    opened = []
    monkeypatch.setattr(file_locations, 'os', SimpleNamespace(name=platform, startfile=opened.append))
    response = client.post('/api/reports/' + today() + '/open-folder', params={'revision': report['revision_id']}, json={})
    if platform == 'nt':
        assert response.status_code == 200, response.text
        assert opened[-1].endswith(report['revision_id'])
    else:
        assert response.status_code == 409
        assert report['revision_id'] in response.json()['detail']
        assert not opened
    assert client.post('/api/reports/' + today() + '/open-folder', params={'revision': '../escape'}, json={}).status_code == 404
    assert client.patch('/api/settings', json={'preferences': {'auto_document_outputs': False}}).json()['preferences']['auto_document_outputs'] is False
    assert client.patch('/api/settings', json={'preferences': {'auto_document_outputs': 'false'}}).status_code == 422


def test_manual_generation_after_permanent_log_cleanup_creates_new_attempt(hub):
    store, client = hub
    p = paper(store)
    queue.enqueue(store, today(), [p], ['slides'])
    first = queue.dispatch(store)
    store.finish(first, 'failed')
    for action in ('trash', 'purge'):
        response = client.post('/api/task-history/batch', json={'ids': [first], 'action': action, 'confirmed': True})
        assert response.status_code == 200, response.text
    assert queue.dispatch(store) is None
    response = client.post(f'/api/papers/{p["id"]}/documents/queue', json={'kind': 'slides', 'idempotency_key': 'synthetic-new-attempt'})
    assert response.status_code == 202
    second = queue.dispatch(store)
    assert second and second != first
    assert store.job(second)['status'] == 'queued'
    assert store.job(second)['idempotency_key'] != store.job(first)['idempotency_key']
    # The old queue pointer has moved to the explicit new attempt. Do not
    # revive a purged record or accidentally create a duplicate execution.
    assert client.post('/api/jobs/' + first + '/retry').status_code == 409
    assert store.job(second)['status'] == 'queued'
