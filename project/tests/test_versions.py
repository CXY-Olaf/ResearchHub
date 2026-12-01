"""Version changes must represent research/resource changes, not checking noise."""
from backend.app.db import Store
from backend.app.reports import archive


def work(**overrides):
    return {'title': 'Synthetic exact version fixture', 'authors': ['Fixture Author'], 'abstract': 'Synthetic test only',
            'arxiv_id': '2601.00001', 'version': 'v2', 'source': 'arxiv', **overrides}


def test_old_arxiv_version_does_not_replace_canonical_new_version(tmp_path):
    store = Store(tmp_path)
    newer, _ = store.upsert_paper(work())
    older, _ = store.upsert_paper(work(version='v1', title='Older metadata fixture'))
    assert older['version'] == 'v2'
    assert older['title'] == newer['title']


def test_metadata_refresh_retains_verified_resources_and_commit_noise_is_unchanged(tmp_path):
    store = Store(tmp_path)
    first, _ = store.upsert_paper(work(resources={'inference_code': {'status': 'available', 'paths': ['inference.py'], 'commit': 'aaa', 'evidence_id': 'ev_a'}}))
    refreshed, event = store.upsert_paper(work(resources={}))
    assert refreshed['resources']['inference_code']['status'] == 'available'
    assert event == 'unchanged'
    newer, event = store.upsert_paper(work(resources={'inference_code': {'status': 'available', 'paths': ['inference.py'], 'commit': 'bbb', 'evidence_id': 'ev_b'}}))
    assert event == 'unchanged' and newer['version_id'] == first['version_id']


def test_real_file_availability_is_release_event(tmp_path):
    store = Store(tmp_path)
    store.upsert_paper(work(resources={'inference_code': {'status': 'unknown'}}))
    saved, event = store.upsert_paper(work(resources={'inference_code': {'status': 'available', 'paths': ['inference.py']}}))
    assert event == 'new_code'
    assert saved['change_events'] == ['new_code']


def test_distinct_arxiv_ids_with_same_title_authors_remain_separate(tmp_path):
    store = Store(tmp_path)
    first, _ = store.upsert_paper(work())
    second, _ = store.upsert_paper(work(arxiv_id='2601.00002'))
    assert first['id'] != second['id']
    with store.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM merge_candidates').fetchone()[0] == 1


def test_refresh_preserves_same_day_findings_in_latest_revision(tmp_path):
    store = Store(tmp_path)
    day = '2026-01-02'
    request = {'report_date': day, 'kind': 'daily', 'refresh': False, 'paper_id': None, 'idempotency_key': 'cumulative-first'}
    first = store.create_job(request)[0]
    p, _ = store.upsert_paper(work(published='2026-01-01', relevance={'score': 90}))
    p['event_type'] = 'new_paper'
    checkpoint = {'window_start': '2025-12-26', 'papers': [p], 'preferences': {}}
    store.stage(first['id'], '归档完成', checkpoint)
    first = store.job(first['id'])
    archive(store, first, [p], [], [])
    store.finish(first['id'], 'completed')
    second = store.create_job({**request, 'idempotency_key': 'cumulative-second', 'refresh': True})[0]
    q, _ = store.upsert_paper(work(arxiv_id='2601.00002', title='Another synthetic fixture', published='2026-01-02', relevance={'score': 80}))
    q['event_type'] = 'new_paper'
    second['checkpoint'] = {'window_start': '2025-12-26', 'preferences': {}}
    report = archive(store, second, [q], [], [])
    assert report['summary']['new_papers'] == 2
    assert report['summary']['processed_this_run'] == 1
    assert {p['id'] for p in report['items']} == {p['id'], q['id']}
