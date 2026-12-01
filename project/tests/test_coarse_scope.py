"""The full coarse-reading record must cover the works admitted to the library."""
import copy
import json

from backend.app import reports
from .test_archive_retention import archive_app, candidate


def test_background_works_are_reviewed_without_becoming_fake_today_publications(archive_app):
    h = archive_app
    old = candidate(1)
    old['published'] = '2024-01-01'
    h.run('2026-11-25', [old])
    report = h.store.report('2026-11-25')
    assert report['summary']['new_papers'] == 0
    assert report['items'] == []
    assert report['reviewed_count'] == len(report['reviewed_items']) == 1
    assert report['reviewed_items'][0]['event_type'] == 'old_discovered'
    assert old['title'] in report['markdown']
    assert report['reviewed_items'][0]['id'] in {p['id'] for p in h.client.get('/api/papers').json()['items']}


def test_display_budget_and_source_quota_never_discard_full_review_scope(archive_app):
    h = archive_app
    h.preferences['report_limit'] = 1
    h.run('2026-11-25', [{**candidate(i), 'source': 'CVPR'} for i in range(1, 5)])
    report = h.store.report('2026-11-25')
    assert len(report['items']) == 1
    assert len(report['reviewed_items']) == 4
    assert report['summary']['reviewed_count'] == 4
    assert {p['id'] for p in report['reviewed_items']} == {p['id'] for p in h.client.get('/api/papers').json()['items']}


def test_rejected_search_candidates_never_mix_into_formal_library(archive_app):
    h = archive_app
    h.run('2026-11-25', [candidate(1, score=80), candidate(2, score=10), candidate(3, score=0)])
    report = h.store.report('2026-11-25')
    library = h.client.get('/api/papers').json()
    assert library['total'] == report['reviewed_count'] == 1
    assert h.client.get('/api/status').json()['counts']['papers'] == 1
    assert {p['id'] for p in report['reviewed_items']} == {p['id'] for p in library['items']}
    with h.store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM papers WHERE json_extract(payload,'$.library_state')='candidate'").fetchone()[0] == 2


def test_repair_is_an_idempotent_new_revision_without_retrieval_or_model_calls(archive_app, monkeypatch):
    h = archive_app
    old = candidate(1)
    old['published'] = '2024-01-01'
    h.run('2026-11-25', [old])
    original = copy.deepcopy(h.store.report('2026-11-25'))
    # Reproduce a saved report produced before full-review snapshots existed.
    original.pop('reviewed_items', None)
    original.pop('reviewed_count', None)
    with h.store.connect(True) as db:
        db.execute('UPDATE reports SET payload=? WHERE revision_id=?', (json.dumps(original), original['revision_id']))
    h.client.app.state.store = h.store
    from backend.app.review_repair import reconcile_library
    corrected = reconcile_library(h.store, '2026-11-25')
    assert corrected['revision_id'] != original['revision_id']
    assert len(corrected['reviewed_items']) == 1
    assert corrected['summary']['new_papers'] == 0
    assert h.store.report('2026-11-25', original['revision_id']) == original
    assert reconcile_library(h.store, '2026-11-25')['revision_id'] == corrected['revision_id']
    assert not any(e['message'] == '模型调用开始' for e in h.store.job(corrected['job_id'])['events'])
