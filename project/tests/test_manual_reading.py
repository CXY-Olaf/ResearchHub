"""Coarse collection cannot spend on full-text work until papers are selected."""
import json

import pytest

from backend.app import pipeline, reading_queue
from backend.app.documents import queue as documents
from tests.test_archive_retention import archive_app, candidate
from tests.test_task_history import job


def complete_reading(paper, *_args, **_kwargs):
    return {'status': 'completed', 'paper_id': paper['id'], 'paper_version': paper.get('version'),
            'reading_level': 'fulltext_partial', 'markdown': 'Synthetic full-text analysis.', 'coverage': {}, 'gaps': [], 'evidence': [], 'model_calls_actual': 1}


def test_daily_and_history_are_coarse_even_with_legacy_automatic_reading_settings(archive_app, monkeypatch):
    h = archive_app
    h.preferences.update(deep_read_limit=8, max_model_calls=16, auto_document_outputs=True)
    monkeypatch.setattr(pipeline.analysis, 'status', lambda *_: {'configured': True})
    monkeypatch.setattr(pipeline.analysis, 'read_paper', lambda *_args, **_kw: pytest.fail('Unselected coarse paper must never be read'))
    first = h.run('2026-11-25', [candidate(1), candidate(2)])
    assert first['status'] == 'completed'
    report = h.store.report('2026-11-25')
    assert report['reading_mode'] == 'coarse' and report['readings'] == []
    assert not any('未完成模型全文精读' in gap for gap in report['gaps'])
    assert next(r for r in report['prompt_runs'] if r['feature'] == 'deep_read')['status'] == 'skipped'
    response = h.client.post('/api/jobs', json={'kind': 'historical', 'report_date': '2026-11-25', 'idempotency_key': 'synthetic-manual-history'})
    claimed = h.store.claim('history-test')
    pipeline.run(h.store, claimed, 'history-test')
    assert h.store.job(claimed['id'])['status'] == 'completed'
    with h.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM readings').fetchone()[0] == 0
        assert db.execute('SELECT COUNT(*) FROM document_queue').fetchone()[0] == 0


def test_selected_reading_waits_and_only_success_queues_chosen_outputs(archive_app, monkeypatch):
    h = archive_app
    h.run('2026-11-25', [candidate(1), candidate(2)])
    papers = h.client.get('/api/papers').json()['items']
    active = job(h.store, 'running', '2026-11-30')
    original = h.store.job(active)
    payload = {'paper_ids': [p['id'] for p in papers], 'document_kinds': ['slides', 'explanation']}
    result = h.client.post('/api/reading-queue', json=payload)
    assert result.status_code == 202, result.text
    assert h.client.post('/api/reading-queue', json=payload).json() == result.json()
    reordered = {**payload, 'document_kinds': ['explanation', 'slides']}
    assert h.client.post('/api/reading-queue', json=reordered).json() == result.json()
    assert reading_queue.dispatch(h.store) is None
    assert h.store.job(active) == original
    h.store.finish(active, 'completed')
    monkeypatch.setattr(pipeline.analysis, 'read_paper', complete_reading)
    calls = []
    def reader(p, *_a, **_kw):
        calls.append(p['id']); return complete_reading(p)
    monkeypatch.setattr(pipeline.analysis, 'read_paper', reader)
    reading_queue.dispatch(h.store)
    claimed = h.store.claim('selected-reading-test')
    pipeline.run(h.store, claimed, 'selected-reading-test')
    assert h.store.job(claimed['id'])['status'] == 'completed'
    assert calls == [papers[0]['id']]
    with h.store.connect() as db:
        rows = db.execute('SELECT paper_id,kind FROM document_queue').fetchall()
    assert {r['kind'] for r in rows} == {'explanation', 'slides'}
    assert {r['paper_id'] for r in rows} == {papers[0]['id']}
    statuses = {r['paper_id']: r['status'] for r in h.client.get('/api/documents').json()['readings']}
    assert statuses == {papers[0]['id']: 'completed', papers[1]['id']: 'queued'}


@pytest.mark.parametrize('success,outputs', [(False, ['translation']), (True, [])])
def test_failed_or_read_only_selection_never_generates_files(archive_app, monkeypatch, success, outputs):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    p = h.client.get('/api/papers').json()['items'][0]
    response = h.client.post('/api/reading-queue', json={'paper_ids': [p['id']], 'document_kinds': outputs})
    assert response.status_code == 202
    monkeypatch.setattr(pipeline.analysis, 'read_paper', lambda paper, *_: {**complete_reading(paper), 'status': 'completed' if success else 'failed', 'error': None if success else 'Synthetic model failed'})
    reading_queue.dispatch(h.store)
    claimed = h.store.claim('read-only-test')
    pipeline.run(h.store, claimed, 'read-only-test')
    with h.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM document_queue').fetchone()[0] == 0
    if not success:
        assert h.client.post(f'/api/papers/{p["id"]}/documents/queue', json={'kind': 'translation', 'idempotency_key': 'synthetic-no-coarse-files'}).status_code == 409
        assert h.client.post('/api/reading-queue', json={'paper_ids': [p['id']], 'document_kinds': outputs}).status_code == 409
        assert h.client.post('/api/reading-queue', json={'paper_ids': [p['id']], 'document_kinds': outputs, 'retry': True}).status_code == 202


def test_unselected_coarse_papers_cannot_generate_documents_from_any_entry(archive_app):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    pid = h.client.get('/api/papers').json()['items'][0]['id']
    body = {'kind': 'slides', 'idempotency_key': 'synthetic-coarse-rejected'}
    assert h.client.post(f'/api/papers/{pid}/documents', json=body).status_code == 409
    assert h.client.post(f'/api/papers/{pid}/documents/queue', json=body).status_code == 409
    assert h.client.post('/api/jobs', json={'kind': 'document', 'paper_id': pid, 'document_kind': 'slides', 'idempotency_key': 'synthetic-bypass-rejected'}).status_code == 409
    assert h.client.post('/api/reports/2026-11-25/documents', json={'paper_ids': [pid]}).status_code == 409


def test_selection_is_atomic_cancelable_and_respects_paper_versions(archive_app):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    p = h.client.get('/api/papers').json()['items'][0]
    assert h.client.post('/api/reading-queue', json={'paper_ids': [p['id'], 'missing']}).status_code == 404
    with h.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM reading_queue').fetchone()[0] == 0
    response = h.client.post('/api/reading-queue', json={'paper_ids': [p['id']], 'document_kinds': []})
    qid = response.json()['ids'][0]
    assert h.client.post('/api/reading-queue/' + qid + '/cancel').status_code == 200
    assert reading_queue.dispatch(h.store) is None
    assert h.client.post('/api/reading-queue', json={'paper_ids': [p['id']], 'document_kinds': []}).status_code == 202
    updated, _ = h.store.upsert_paper({**p, 'abstract': p['abstract'] + ' A substantive new text.'})
    assert updated['version_id'] != p['version_id']
    assert reading_queue.dispatch(h.store) is None
    h.store.save_reading(p['id'], {**complete_reading(updated), 'paper_version_id': updated['version_id']})
    result = reading_queue.list_readings(h.store)
    assert len(result) == 1 and result[0]['status'] == 'completed'
    assert 'queue_id' not in result[0]  # Older cancelled selection cannot override the new reading.


def test_selected_template_is_frozen_and_running_cancel_stops_before_model(archive_app, monkeypatch):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    p = h.client.get('/api/papers').json()['items'][0]
    original = h.client.get('/api/prompt-templates').json()['bindings']['deep_read']
    response = h.client.post('/api/reading-queue', json={'paper_ids': [p['id']]})
    qid = response.json()['ids'][0]
    custom = h.client.post('/api/prompt-templates', json={'feature': 'deep_read', 'name': 'Synthetic copied template', 'body': original['body']}).json()
    assert h.client.put('/api/prompt-templates/bindings/deep_read', json={'template_id': custom['id'], 'version': custom['version'], 'enabled': True, 'confirmed': True}).status_code == 200
    fresh = h.client.post('/api/reading-queue', json={'paper_ids': [p['id']]})
    assert fresh.status_code == 202 and fresh.json()['ids'][0] != qid
    reading_queue.dispatch(h.store)
    claimed = h.store.claim('frozen-cancel-test')
    assert claimed['checkpoint']['prompt_bindings']['deep_read']['content_hash'] == original['content_hash']
    assert claimed['checkpoint']['prompt_bindings']['deep_read']['template_id'] == original['template_id']
    assert h.client.post('/api/reading-queue/' + qid + '/cancel').status_code == 200
    monkeypatch.setattr(pipeline.analysis, 'read_paper', lambda *_: pytest.fail('Cancelled reading must not call model'))
    pipeline.run(h.store, claimed, 'frozen-cancel-test')
    assert h.store.job(claimed['id'])['status'] == 'cancelled'
    with h.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM document_queue').fetchone()[0] == 0


def test_old_failed_automatic_attempt_is_not_presented_as_manual_selection(archive_app):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    p = h.client.get('/api/papers').json()['items'][0]
    legacy = {**complete_reading(p), 'status': 'failed', 'error': 'Synthetic old daily failure'}
    h.store.save_reading(p['id'], legacy)
    assert reading_queue.list_readings(h.store) == []
    assert len(h.store.paper(p['id'])['readings']) == 1  # Research history is preserved.
    h.store.save_reading(p['id'], {**legacy, 'origin': 'manual'})
    assert reading_queue.list_readings(h.store)[0]['status'] == 'failed'
