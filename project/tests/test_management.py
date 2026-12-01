"""Deletion and bulk operations use isolated DBs and archived synthetic fixtures."""
import json

from backend.app import management_api, reports
from .test_archive_retention import archive_app, candidate


def test_actual_purge_route_removes_trashed_papers_but_retains_archive(archive_app):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    snapshot = h.store.report('2026-11-25')
    pid = snapshot['items'][0]['id']
    body = {'ids': [pid], 'action': 'purge', 'confirmed': True}
    assert h.client.post('/api/papers/batch', json=body).status_code == 409
    assert h.client.post('/api/papers/batch', json={'ids': [pid], 'action': 'trash', 'confirmed': True}).status_code == 200
    assert h.client.post('/api/papers/batch', json={**body, 'confirmed': False}).status_code == 422
    response = h.client.post('/api/papers/batch', json=body)
    assert response.status_code == 200, response.text
    assert response.json()['retained_evidence'] == 1
    assert h.client.get('/api/papers?trash=true').json()['total'] == 0
    assert h.store.paper(pid) is None
    assert h.store.report('2026-11-25') == snapshot
    h.run('2026-11-25', [candidate(1)], refresh=True)
    assert h.store.paper(pid) is None
    assert h.store.report('2026-11-25')['items'] == []
    assert h.store.report('2026-11-25', snapshot['revision_id']) == snapshot


def test_purge_without_archive_removes_exclusive_files(archive_app):
    h = archive_app
    paper, _ = h.store.upsert_paper(candidate(7))
    pid = paper['id']
    directory = h.store.root / 'papers' / pid
    assert directory.is_dir()
    assert h.client.post('/api/papers/batch', json={'ids': [pid], 'action': 'trash', 'confirmed': True}).status_code == 200
    response = h.client.post('/api/papers/batch', json={'ids': [pid], 'action': 'purge', 'confirmed': True})
    assert response.status_code == 200, response.text
    assert not response.json()['cleanup_pending'] and response.json()['retained_evidence'] == 0
    assert not directory.exists()
    assert h.store.paper(pid) is None


def test_paper_trash_bulk_annotation_restore_and_retrieval_do_not_rewrite_history(archive_app):
    h = archive_app
    h.run('2026-11-25', [candidate(1), candidate(2)])
    original = h.store.report('2026-11-25')
    frozen = json.dumps(original, sort_keys=True)
    ids = [p['id'] for p in original['items']]
    assert h.client.post('/api/papers/batch', json={'ids': ids, 'action': 'favorite'}).json()['updated'] == 2
    assert set(h.client.get('/api/papers?reading_status=favorite&selection=ids').json()['ids']) == set(ids)
    assert h.client.post('/api/papers/batch', json={'ids': ids, 'action': 'trash'}).status_code == 422
    assert h.client.post('/api/papers/batch', json={'ids': ids, 'action': 'trash', 'confirmed': True}).status_code == 200
    assert h.client.get('/api/papers').json()['total'] == 0
    assert h.client.get('/api/papers?trash=true').json()['total'] == 2
    assert h.client.get('/api/status').json()['counts']['papers'] == 0
    assert h.client.post(f'/api/papers/{ids[0]}/read', json={'idempotency_key': 'trashed-reading'}).status_code == 409
    h.run('2026-11-25', [candidate(1), candidate(2)], refresh=True, clock='2026-11-25T09:00:00+00:00')
    assert h.client.get('/api/papers').json()['total'] == 0
    assert h.store.report('2026-11-25')['items'] == []
    assert json.dumps(h.store.report('2026-11-25', original['revision_id']), sort_keys=True) == frozen
    assert h.client.post('/api/papers/batch', json={'ids': ids, 'action': 'restore'}).json()['updated'] == 2
    assert h.client.get('/api/papers?reading_status=favorite').json()['total'] == 2


def test_paper_batch_is_atomic_and_preserves_notes_versions_and_tags(archive_app):
    h = archive_app
    a, _ = h.store.upsert_paper(candidate(1))
    h.store.annotation(a['id'], {'notes': 'keep notes', 'manual_tags': {'domain': ['video_streaming']}})
    before = h.store.paper(a['id'])
    response = h.client.post('/api/papers/batch', json={'ids': [a['id'], 'missing'], 'action': 'read'})
    assert response.status_code == 404
    assert h.store.paper(a['id']) == before
    assert h.client.post('/api/papers/batch', json={'ids': [a['id'], a['id']], 'action': 'read'}).json()['updated'] == 1
    after = h.store.paper(a['id'])
    assert after['annotation']['notes'] == 'keep notes'
    assert after['annotation']['manual_tags'] == before['annotation']['manual_tags']
    assert after['versions'] == before['versions']


def test_delete_current_revision_updates_latest_files_and_never_resurrects_deleted_revision(archive_app):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    original = h.store.report('2026-11-25')
    h.run('2026-11-25', [candidate(2)], refresh=True, clock='2026-11-25T09:00:00+00:00')
    latest = h.store.report('2026-11-25')
    assert latest['revision_id'] != original['revision_id']
    path = '/api/reports/2026-11-25?revision=' + latest['revision_id']
    assert h.client.request('DELETE', path, json={'confirmed': False}).status_code == 422
    assert h.client.request('DELETE', path, json={'confirmed': True}).json()['deleted'] == 1
    assert h.store.report('2026-11-25') == original
    assert json.loads((h.folder('2026-11-25') / 'report.json').read_text(encoding='utf-8')) == original
    assert not (h.folder('2026-11-25') / 'revisions' / latest['revision_id']).exists()
    reports.materialize_committed(h.store, latest)
    reports.reconcile(h.store)
    assert not (h.folder('2026-11-25') / 'revisions' / latest['revision_id']).exists()
    assert h.client.get(path.replace('?revision=', '/export?format=json&revision=')).status_code == 404
    h.run('2026-11-25', [], refresh=True, clock='2026-11-25T10:00:00+00:00')
    # Findings from a deleted revision's job checkpoint must not be brought back.
    assert len(h.store.report('2026-11-25')['items']) == 1


def test_delete_dates_atomic_active_guard_and_restart_file_cleanup(archive_app, monkeypatch):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    h.run('2026-11-26', [candidate(2)], clock='2026-11-26T08:00:00+00:00')
    body = {'dates': ['2026-11-25', '2026-11-24'], 'confirmed': True}
    assert h.client.post('/api/reports/batch-delete', json=body).status_code == 404
    assert len(h.client.get('/api/reports').json()['items']) == 2
    queued = h.client.post('/api/jobs', json={'report_date': '2026-11-26', 'idempotency_key': 'active-management', 'refresh': True}).json()['job_id']
    body['dates'] = ['2026-11-25', '2026-11-26']
    assert h.client.post('/api/reports/batch-delete', json=body).status_code == 409
    pid = h.client.get('/api/papers').json()['items'][0]['id']
    assert h.client.post('/api/papers/batch', json={'ids': [pid], 'action': 'trash', 'confirmed': True}).status_code == 409
    h.client.post('/api/jobs/' + queued + '/cancel')
    def fail_disk(*_):
        raise OSError('synthetic interrupted cleanup')
    monkeypatch.setattr(management_api, 'cleanup_deleted_reports', fail_disk)
    assert h.client.post('/api/reports/batch-delete', json=body).json()['cleanup_pending']
    assert h.client.get('/api/reports').json()['items'] == []
    assert h.folder('2026-11-25').exists()
    reports.reconcile(h.store)
    assert not h.folder('2026-11-25').exists()
    assert not h.folder('2026-11-26').exists()
    assert h.client.get('/api/papers').json()['total'] == 2
    assert h.client.get('/api/status').json()['latest_report'] is None
