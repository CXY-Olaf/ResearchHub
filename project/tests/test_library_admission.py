"""Unreviewed collection candidates stay outside the formal paper library."""
from contextlib import contextmanager

import pytest

from backend.app.db import Store
from backend.app.paper_query import filter_options, query_papers
from backend.app.paper_management import manage_papers
from backend.app.settings import dumps


@pytest.fixture
def store(tmp_path):
    result = Store(tmp_path)
    yield result
    result.engine.dispose()


def work(number=1, **extra):
    return {'title': f'Synthetic admission fixture {number}', 'authors': ['Synthetic Author'],
            'arxiv_id': f'2611.{number:05d}', 'version': 'v1',
            'abstract': 'Synthetic data for library admission; no real research claim.',
            'source': 'arxiv', 'published': '2026-11-30',
            'tags': {'domain': ['video_streaming'], 'task': [], 'method': []},
            'relevance': {'score': 5, 'reason': 'Synthetic candidate.'}, **extra}


def job(store, key='admission-test'):
    return store.create_job({'report_date': '2026-12-01', 'kind': 'daily', 'paper_id': None,
                             'refresh': True, 'idempotency_key': key})[0]


def page(store, **filters):
    return query_papers(store, filters, {})


def save_review(store, task, ids, db=None):
    if db is None:
        with store.connect(True) as connection:
            return save_review(store, task, ids, connection)
    rid = 'rev_' + task['id'].removeprefix('job_')
    payload = {'job_id': task['id'], 'report_date': task['report_date'], 'revision_id': rid,
               'reviewed_items': [{'id': pid} for pid in ids]}
    db.execute('INSERT INTO reports VALUES(?,?,?,?,?,?)', (rid, task['report_date'], rid, task['id'], dumps(payload), '2026-12-01'))


def test_candidate_is_hidden_from_pages_search_ids_and_filter_options(store):
    collected, _ = store.upsert_paper(work(), candidate=True)
    manual, _ = store.upsert_paper(work(2, source='CVPR'))
    assert collected['library_state'] == 'candidate'
    assert manual['library_state'] == 'reviewed'
    assert [p['id'] for p in page(store)['items']] == [manual['id']]
    assert page(store, q='fixture 1')['total'] == 0
    assert page(store, selection='ids')['ids'] == [manual['id']]
    options = filter_options(store)
    assert options['total'] == 1
    assert options['sources'] == [{'value': 'CVPR', 'count': 1}]
    with store.connect(True) as db:
        db.execute('INSERT INTO paper_trash VALUES(?,?)', (collected['id'], '2026-12-01'))
    assert page(store, trash=True)['total'] == 0
    assert page(store, trash=True, selection='ids')['ids'] == []
    assert filter_options(store, trash=True)['total'] == 0


def test_admission_keeps_content_versions_notes_and_manual_tags(store):
    task = job(store)
    collected, _ = store.upsert_paper(work(), task['id'], candidate=True)
    pid = collected['id']
    store.annotation(pid, {'notes': 'Keep this note.', 'manual_tags': {'domain': []}})
    before = store.paper(pid)
    save_review(store, task, [pid])
    change = store.admit_papers([pid, pid], task['id'])
    assert list(change) == [pid]
    assert change[pid] == {'library_state': 'reviewed', 'coarse_review': {
        'job_id': task['id'], 'report_date': '2026-12-01', 'mode': 'abstract_review', 'report_kind': 'daily'}}
    after = store.paper(pid)
    assert after['annotation'] == before['annotation']
    assert after['versions'] == before['versions']
    assert after['version_id'] == before['version_id']
    assert after['content_hash'] == before['content_hash']
    assert page(store)['total'] == 1
    assert page(store, selection='ids')['ids'] == [pid]
    assert page(store)['items'][0]['coarse_review']['job_id'] == task['id']


def test_candidate_refresh_cannot_downgrade_an_existing_formal_paper(store):
    old, _ = store.upsert_paper(work())
    updated, event = store.upsert_paper(work(library_state='candidate'), candidate=True)
    assert updated['id'] == old['id']
    assert updated['library_state'] == 'reviewed'
    assert event == 'unchanged'
    assert page(store)['total'] == 1


def test_refresh_without_candidate_flag_cannot_admit_a_pending_candidate(store):
    pending, _ = store.upsert_paper(work(), candidate=True)
    refreshed, _ = store.upsert_paper(work(library_state='reviewed'))
    assert refreshed['id'] == pending['id']
    assert refreshed['library_state'] == 'candidate'
    assert page(store)['total'] == 0


def test_restart_retains_pending_state_and_can_admit_from_saved_stage(store):
    task = job(store)
    pending, _ = store.upsert_paper(work(), task['id'], candidate=True)
    store.stage(task['id'], 'Collected candidates', {'papers': [pending]})
    reopened = Store(store.root)
    try:
        assert page(reopened)['total'] == 0
        snapshot = reopened.job(task['id'])['checkpoint']['papers'][0]
        save_review(reopened, task, [snapshot['id']])
        changes = reopened.admit_papers([snapshot['id']], task['id'])
        snapshot.update(changes[snapshot['id']])
        assert snapshot['library_state'] == 'reviewed'
        assert page(reopened)['total'] == 1
    finally:
        reopened.engine.dispose()


def test_bulk_admission_uses_constant_sql_and_never_loads_paper_payloads(store, monkeypatch):
    task = job(store)
    ids = [store.upsert_paper(work(i), task['id'], candidate=True)[0]['id'] for i in range(1, 26)]
    save_review(store, task, ids)
    statements = []
    connect = store.connect
    @contextmanager
    def trace(*args, **kwargs):
        with connect(*args, **kwargs) as db:
            db.set_trace_callback(statements.append)
            try:
                yield db
            finally:
                db.set_trace_callback(None)
    monkeypatch.setattr(store, 'connect', trace)
    monkeypatch.setattr(store, 'paper', lambda *_a, **_k: pytest.fail('admission must not load papers individually'))
    changes = store.admit_papers(ids, task['id'])
    assert len(changes) == 25
    assert sum(s.lstrip().upper().startswith('SELECT ') for s in statements) <= 2
    assert sum(s.lstrip().upper().startswith('UPDATE PAPERS ') for s in statements) == 1
    assert page(store, page_size=5)['total'] == 25


def test_invalid_or_trashed_admission_is_atomic_and_owner_is_respected(store):
    task = job(store)
    pending, _ = store.upsert_paper(work(), task['id'], candidate=True)
    pid = pending['id']
    with pytest.raises(KeyError):
        store.admit_papers([pid, 'missing'], task['id'])
    assert store.paper(pid)['library_state'] == 'candidate'
    claimed = store.claim('live-owner')
    with pytest.raises(RuntimeError):
        store.admit_papers([pid], task['id'], owner='stale-owner')
    assert store.paper(pid)['library_state'] == 'candidate'
    save_review(store, task, [pid])
    assert store.admit_papers([pid], claimed['id'], owner='live-owner')[pid]['library_state'] == 'reviewed'
    with store.connect(True) as db:
        db.execute('INSERT INTO paper_trash VALUES(?,?)', (pid, '2026-12-01'))
    before = store.paper(pid)
    with pytest.raises(ValueError):
        store.admit_papers([pid], task['id'], owner='live-owner')
    assert store.paper(pid) == before


def test_purge_retains_files_referenced_only_by_complete_coarse_review(store):
    task = job(store)
    paper, _ = store.upsert_paper(work())
    snapshot = {'items': [], 'readings': [], 'reviewed_items': [paper]}
    with store.connect(True) as db:
        db.execute("UPDATE jobs SET status='completed' WHERE id=?", (task['id'],))
        db.execute('INSERT INTO reports VALUES(?,?,?,?,?,?)', ('rev_admission', task['report_date'], 'rev_admission', task['id'], dumps(snapshot), '2026-12-01'))
    directory = store.root / 'papers' / paper['id']
    assert directory.is_dir()
    manage_papers(store, [paper['id']], 'trash', confirmed=True)
    outcome = manage_papers(store, [paper['id']], 'purge', confirmed=True)
    assert outcome['retained_evidence'] == 1
    assert not outcome['cleanup_pending']
    assert store.paper(paper['id']) is None
    assert directory.is_dir()
    assert store.report(task['report_date']) == snapshot


def test_admission_can_share_report_transaction_and_roll_back_with_it(store):
    task = job(store)
    paper, _ = store.upsert_paper(work(), task['id'], candidate=True)
    pid = paper['id']
    with pytest.raises(RuntimeError, match='synthetic archive failure'):
        with store.connect(True) as db:
            save_review(store, task, [pid], db)
            store.admit_papers([pid], task['id'], db=db)
            assert store.paper(pid, db=db)['library_state'] == 'reviewed'
            raise RuntimeError('synthetic archive failure')
    assert store.paper(pid)['library_state'] == 'candidate'
    assert page(store)['total'] == 0
    assert store.report(task['report_date']) is None
    with store.connect(True) as db:
        save_review(store, task, [pid], db)
        metadata = store.admit_papers([pid], task['id'], db=db)[pid]
    assert page(store)['total'] == 1
    assert metadata['coarse_review']['job_id'] == task['id']


def test_legacy_imports_need_completed_review_and_report_proof_without_deleting_notes(store):
    from backend.app.coarse_reading import reconcile_legacy_candidates
    task = job(store)
    raw, _ = store.upsert_paper(work(), task['id'])
    noted, _ = store.upsert_paper(work(2), task['id'])
    complete, _ = store.upsert_paper(work(3, ai_suggestions={
        'screen': {'overview': 'Synthetic introduction.'},
        'classify': {'tags': {'domain': [], 'task': [], 'method': []}}}), task['id'])
    manual, _ = store.upsert_paper(work(4))
    store.annotation(noted['id'], {'notes': 'Keep my notes.'})
    save_review(store, task, [complete['id']])
    before = store.paper(raw['id'])
    with store.connect(True) as db:
        db.execute("UPDATE papers SET payload=json_remove(payload,'$.library_state')")
        db.execute("DELETE FROM settings WHERE key='library_ai_admission_v1'")
    reconcile_legacy_candidates(store)
    assert {p['id'] for p in page(store)['items']} == {complete['id']}
    assert store.paper(noted['id'])['annotation']['notes'] == 'Keep my notes.'
    after = store.paper(raw['id'])
    assert after['library_state'] == 'candidate'
    assert after['versions'] == before['versions']
    assert after['content_hash'] == before['content_hash']
    reconcile_legacy_candidates(store)
    assert page(store)['total'] == 1


def test_admission_without_committed_report_or_without_membership_is_rejected(store):
    task = job(store)
    pending, _ = store.upsert_paper(work(), task['id'], candidate=True)
    other, _ = store.upsert_paper(work(2), task['id'], candidate=True)
    with pytest.raises(ValueError, match='粗读汇报'):
        store.admit_papers([pending['id']], task['id'])
    save_review(store, task, [other['id']])
    with pytest.raises(ValueError, match='粗读汇报'):
        store.admit_papers([other['id'], pending['id']], task['id'])
    assert page(store)['total'] == 0
