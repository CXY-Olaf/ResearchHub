"""Independent acceptance tests. All papers below are explicit synthetic fixtures."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, timedelta
import importlib
import json

from fastapi.testclient import TestClient
import pytest

from backend.app.db import Store
from backend.app import main, reports, prompt_templates
from backend.app.settings import dumps


@pytest.fixture
def db(tmp_path):
    store = Store(tmp_path)
    yield store
    store.engine.dispose()


@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setattr(main, 'Store', lambda: db)
    monkeypatch.setattr(main.analysis, 'status', lambda: {'mode': 'disabled', 'configured': False})
    with TestClient(main.app) as client:
        yield client


def request(key='independent-test-key', day='2026-01-02', **kwargs):
    return {'report_date': day, 'idempotency_key': key, 'kind': 'daily', 'refresh': False, 'paper_id': None, **kwargs}


def paper(number=1, **kwargs):
    return {'title': f'Synthetic acceptance fixture {number}', 'authors': [f'Synthetic Author {number}'],
            'arxiv_id': f'2601.{number:05d}', 'version': 'v1', 'abstract': 'Synthetic streaming research fixture, not a real paper.',
            'published': '2026-01-01T10:00:00+00:00', 'updated': '2026-01-01T10:00:00+00:00',
            'url': 'https://arxiv.org/abs/synthetic-fixture', 'source': 'arxiv', 'venue_status': 'preprint',
            'source_ids': {}, 'tags': {'domain': ['video_streaming'], 'task': ['continuous_perception'], 'method': ['memory_retrieval']},
            'relevance': {'score': 80, 'reason': 'Synthetic test only'}, **kwargs}


def archived(db, job, papers=None):
    job = {**job, 'checkpoint': {'window_start': '2025-12-26T00:00:00+00:00', 'preferences': {}}}
    result = reports.archive(db, job, papers or [], [{'source': 'synthetic', 'query': 'fixture', 'status': 'empty', 'count': 0}], [])
    db.finish(job['id'], result['status'])
    return result


def test_concurrent_clients_only_one_active_job_and_key_conflict(db):
    with ThreadPoolExecutor(max_workers=8) as executor:
        values = list(executor.map(lambda i: db.create_job(request(key=f'concurrent-key-{i}')), range(16)))
    assert len({j['id'] for j, _, _ in values}) == 1
    assert sum(not reused for _, reused, _ in values) == 1
    first = values[0][0]
    db.finish(first['id'], 'failed')
    old_key = first['idempotency_key']
    assert db.create_job(request(key=old_key))[0]['id'] == first['id']
    with pytest.raises(ValueError, match='幂等键'):
        db.create_job(request(key=old_key, day='2026-01-03'))


def test_source_failure_cannot_advance_watermark_truncation_retains_cursor(db):
    job = db.create_job(request())[0]
    base = {'source': 'synthetic', 'query': 'fixture', 'window_start': '2026-01-01', 'window_end': '2026-01-02'}
    db.save_coverage(job['id'], [{**base, 'status': 'success'}])
    prior = db.checkpoint_map()['synthetic|fixture']
    db.save_coverage(job['id'], [{**base, 'status': 'failed', 'window_end': '2026-01-03', 'error': 'synthetic timeout'}])
    assert db.checkpoint_map()['synthetic|fixture'] == prior
    db.save_coverage(job['id'], [{**base, 'status': 'truncated', 'window_end': '2026-01-04', 'next_cursor': 40}])
    current = db.checkpoint_map()['synthetic|fixture']
    assert current['watermark'] == '2026-01-02' and current['next_cursor'] == 40


def test_dedup_versions_cross_source_and_similar_titles(db):
    first, _ = db.upsert_paper(paper())
    second, _ = db.upsert_paper(paper(version='v2'))
    assert first['id'] == second['id'] and first['version_id'] != second['version_id']
    same, _ = db.upsert_paper(paper(arxiv_id='2601.00001v2', version='v2', source='official', source_ids={'openreview': 'fixture-forum'}))
    assert same['id'] == first['id']
    other, _ = db.upsert_paper(paper(2, title=first['title']))
    assert other['id'] != first['id']
    official, _ = db.upsert_paper({'title': first['title'], 'authors': first['authors'], 'source_ids': {'openreview': 'fixture-forum'}, 'source': 'official'})
    assert official['id'] == first['id']


def test_annotation_survives_refresh_and_or_within_and_between_axes(client, db, monkeypatch):
    first, _ = db.upsert_paper(paper(1))
    second, _ = db.upsert_paper(paper(2, tags={'domain': ['speech_streaming'], 'task': ['turn_interrupt'], 'method': ['memory_retrieval']}))
    third, _ = db.upsert_paper(paper(3, tags={'domain': ['interactive_agent'], 'task': ['continuous_perception'], 'method': ['memory_retrieval']}))
    response = client.patch(f'/api/papers/{first["id"]}/annotation', json={'notes': '人工测试笔记', 'reading_status': 'favorite', 'manual_tags': {'task': ['proactive_reminder']}})
    assert response.status_code == 200
    db.upsert_paper(paper(1, version='v2', tags={'domain': ['video_streaming'], 'task': ['continuous_perception'], 'method': ['memory_retrieval']}))
    refreshed = db.paper(first['id'])
    assert refreshed['annotation']['notes'] == '人工测试笔记'
    assert refreshed['tags']['task'] == ['proactive_reminder']
    response = client.get('/api/papers', params={'domain': 'video_streaming,speech_streaming', 'method': 'memory_retrieval'})
    assert {p['id'] for p in response.json()['items']} == {first['id'], second['id']}
    response = client.get('/api/papers', params={'domain': 'video_streaming,speech_streaming', 'task': 'proactive_reminder', 'method': 'memory_retrieval'})
    assert [p['id'] for p in response.json()['items']] == [first['id']]
    assert client.patch(f'/api/papers/{third["id"]}/annotation', json={'manual_tags': {'domain': ['made-up-tag']}}).status_code == 422


def test_date_api_export_and_report_revisions_fixed_across_midnight(client, db, monkeypatch):
    monkeypatch.setattr(main, 'today', lambda: '2026-01-02')
    assert client.post('/api/jobs', json=request(day='2026-01-03')).status_code == 422
    response = client.post('/api/jobs', json=request())
    assert response.status_code == 202
    job = response.json()['job']
    monkeypatch.setattr(reports, 'now', lambda: '2026-01-03T01:00:00+00:00')
    first = archived(db, job)
    folder = db.root / 'reports' / '2026' / '01' / '2026-01-02'
    assert (folder / 'report.md').is_file()
    assert first['report_date'] == '2026-01-02'
    assert json.loads((folder / 'manifest.json').read_text(encoding='utf-8')) == first['manifest']
    reused = client.post('/api/jobs', json=request(key='another-click-key'))
    assert reused.status_code == 200 and reused.json()['report']['revision_id'] == first['revision_id']
    response = client.post('/api/jobs', json=request(key='refresh-click-key', refresh=True))
    assert response.status_code == 202
    monkeypatch.setattr(reports, 'now', lambda: '2026-01-03T02:00:00+00:00')
    second = archived(db, response.json()['job'])
    revisions = client.get('/api/reports/2026-01-02/revisions').json()['items']
    assert len(revisions) == 2
    assert client.get('/api/reports/2026-01-02').json()['revision_id'] == second['revision_id']
    assert client.get('/api/reports/2026-01-02', params={'revision': first['revision_id']}).json()['revision_id'] == first['revision_id']
    exported = client.get('/api/reports/2026-01-02/export', params={'format': 'json'}).json()
    assert exported['manifest']['revision_id'] == second['revision_id']
    assert (folder / 'revisions' / first['revision_id'] / 'report.md').is_file()


def test_queued_cancel_retry_and_source_origin(client, db):
    response = client.post('/api/jobs', json=request())
    jid = response.json()['job_id']
    assert client.post(f'/api/jobs/{jid}/cancel').json()['status'] == 'cancelled'
    assert db.claim('worker-test') is None
    assert client.post(f'/api/jobs/{jid}/retry').json()['status'] == 'queued'
    claimed = db.claim('worker-test')
    assert claimed['id'] == jid
    assert client.post('/api/jobs', json=request(key='foreign-origin-key'), headers={'Origin': 'https://foreign.example'}).status_code == 403


def test_lease_reclaim_retains_checkpoint_and_stale_owner_stops(db):
    job = db.create_job(request())[0]
    first = db.claim('old-worker')
    checkpoint = {'collected': {'papers': [], 'coverage': []}, 'finished_source': True}
    db.stage(job['id'], '检索完成', checkpoint)
    with db.connect(True) as conn:
        conn.execute('UPDATE jobs SET lease_until=0 WHERE id=?', (job['id'],))
    second = db.claim('new-worker')
    assert second['id'] == first['id'] and second['checkpoint'] == checkpoint
    assert db.cancelled(job['id'], 'old-worker')
    assert not db.cancelled(job['id'], 'new-worker')
    assert not db.stage(job['id'], 'stale overwrite', {}, owner='old-worker')
    assert not db.finish(job['id'], 'cancelled', owner='old-worker')
    current = db.job(job['id'])
    assert current['status'] == 'running' and current['checkpoint'] == checkpoint


def test_verification_timestamp_is_not_substantive_paper_update(db):
    first, _ = db.upsert_paper(paper(resources={'weights': {'status': 'unknown', 'checked_at': '2026-01-01'}}))
    second, event = db.upsert_paper(paper(resources={'weights': {'status': 'unknown', 'checked_at': '2026-01-02'}}))
    assert event == 'unchanged' and first['version_id'] == second['version_id']


def test_weaker_source_does_not_erase_official_venue_evidence(db):
    first, _ = db.upsert_paper(paper(source='official', venue='CVPR', venue_status='published', track='main'))
    second, _ = db.upsert_paper(paper(source='arxiv', venue_status='preprint', track='unknown'))
    assert second['venue_status'] == 'published' and second['track'] == 'main'


def test_replaying_old_archive_cannot_roll_back_latest_files(db, monkeypatch):
    first_job = db.create_job(request())[0]
    monkeypatch.setattr(reports, 'now', lambda: '2026-01-02T01:00:00+00:00')
    first = archived(db, first_job)
    second_job = db.create_job(request(key='refresh-archive-key', refresh=True))[0]
    monkeypatch.setattr(reports, 'now', lambda: '2026-01-02T02:00:00+00:00')
    second = archived(db, second_job)
    reports.archive(db, first_job, [], [], [])
    folder = db.root / 'reports' / '2026' / '01' / '2026-01-02'
    assert json.loads((folder / 'report.json').read_text(encoding='utf-8'))['revision_id'] == second['revision_id']
    assert (folder / 'revisions' / first['revision_id'] / 'report.json').is_file()


@pytest.fixture
def pipeline_module(monkeypatch, db):
    prompt_templates.ensure_builtins(db)
    with db.connect(True) as connection:
        connection.execute("UPDATE prompt_bindings SET enabled=0 WHERE feature<>'deep_read'")
    module = importlib.import_module('backend.app.pipeline')
    monkeypatch.setattr(module, 'config', lambda: {'preferences': {'verify_limit': 0, 'deep_read_limit': 2, 'max_model_calls': 1},
                                                  'sources': {}, 'queries': {}, 'taxonomy': {}})
    monkeypatch.setattr(module.collectors, 'classify', lambda p: {})
    monkeypatch.setattr(module.collectors, 'verify', lambda *_: {})
    monkeypatch.setattr(module.analysis, 'status', lambda: {'mode': 'disabled', 'configured': False})
    return module


def test_pipeline_hard_exit_during_merge_resumes_without_losing_new_events(db, monkeypatch, pipeline_module):
    pipeline = pipeline_module
    job = db.create_job(request())[0]
    job = db.claim('first-worker')
    candidates = [paper(1, published=job['created_at'], source='synthetic-fixture'), paper(2, published=job['created_at'], source='synthetic-fixture')]
    calls = []
    monkeypatch.setattr(pipeline.collectors, 'collect', lambda *_args, **_kwargs: calls.append('collect') or {
        'papers': candidates, 'coverage': [{'source': 'synthetic', 'query': 'fixture', 'status': 'success'}]})
    real_upsert = db.upsert_paper
    def crash_after_commit(paper_candidate, *args, **kwargs):
        result = real_upsert(paper_candidate, *args, **kwargs)
        raise SystemExit('synthetic hard worker termination after paper commit')
    monkeypatch.setattr(db, 'upsert_paper', crash_after_commit)
    with pytest.raises(SystemExit):
        pipeline.run(db, job, 'first-worker')
    assert len(calls) == 1
    with db.connect(True) as conn:
        conn.execute('UPDATE jobs SET lease_until=0 WHERE id=?', (job['id'],))
    recovered = db.claim('second-worker')
    monkeypatch.setattr(db, 'upsert_paper', real_upsert)
    pipeline.run(db, recovered, 'second-worker')
    assert len(calls) == 1
    assert db.job(job['id'])['status'] == 'completed'
    report = db.report(job['report_date'])
    assert report['summary']['new_papers'] == 2
    assert len(report['items']) == 2


def test_stale_worker_cannot_cancel_new_lease_owner(db, pipeline_module):
    job = db.create_job(request())[0]
    old_job = db.claim('old-worker')
    with db.connect(True) as conn:
        conn.execute('UPDATE jobs SET lease_until=0 WHERE id=?', (job['id'],))
    db.claim('new-worker')
    pipeline_module.run(db, old_job, 'old-worker')
    current = db.job(job['id'])
    assert current['owner'] == 'new-worker' and current['status'] == 'running'


def test_pipeline_cancel_stops_before_analysis_and_archive(db, monkeypatch, pipeline_module):
    job = db.create_job(request())[0]
    job = db.claim('worker')
    def cancelled_collection(*_args, **_kwargs):
        with db.connect(True) as conn:
            conn.execute('UPDATE jobs SET cancel_requested=1 WHERE id=?', (job['id'],))
        return {'papers': [paper()], 'coverage': []}
    monkeypatch.setattr(pipeline_module.collectors, 'collect', cancelled_collection)
    monkeypatch.setattr(pipeline_module.analysis, 'read_paper', lambda *_: pytest.fail('cancelled must not analyze'))
    pipeline_module.run(db, job, 'worker')
    assert db.job(job['id'])['status'] == 'cancelled'
    assert db.report(job['report_date']) is None


def test_pipeline_actual_model_call_budget_includes_failed_attempt(db, monkeypatch, pipeline_module):
    pipeline = pipeline_module
    selected, _ = db.upsert_paper(paper())
    job = db.create_job(request(kind='reading', paper_id=selected['id']))[0]
    job = db.claim('worker')
    monkeypatch.setattr(pipeline.collectors, 'collect', lambda *_args, **_kwargs: {
        'papers': [paper(1, published=job['created_at']), paper(2, published=job['created_at'])], 'coverage': []})
    monkeypatch.setattr(pipeline.analysis, 'status', lambda: {'configured': True, 'mode': 'synthetic-test'})
    calls = []
    def failed_read(p, *_):
        calls.append(p['_reading_call_budget'])
        db.emit(job['id'], '模型调用开始', {'paper_id': p['id'], 'call_id': 'synthetic-test-call'})
        return {'id': 'synthetic-reading-' + p['id'], 'paper_id': p['id'], 'paper_version': p['version'],
                'status': 'failed', 'reading_level': 'abstract_screened', 'model_calls_actual': 1,
                'error': 'synthetic timeout', 'coverage': {}, 'evidence': [], 'gaps': []}
    monkeypatch.setattr(pipeline.analysis, 'read_paper', failed_read)
    pipeline.run(db, job, 'worker')
    assert calls == [1]
    assert db.job(job['id'])['status'] in ('completed', 'partial')
    assert db.report(job['report_date']) is None
    assert db.paper(selected['id'])['readings'][0]['status'] == 'failed'


def test_model_budget_reservation_survives_hard_worker_recovery(db, monkeypatch, pipeline_module):
    selected, _ = db.upsert_paper(paper())
    job = db.create_job(request(kind='reading', paper_id=selected['id']))[0]
    first = db.claim('first-worker')
    db.emit(job['id'], '模型调用开始', {'paper_id': 'synthetic-fixture', 'call_id': 'reserved-before-synthetic-crash'})
    # Simulate a hard exit after billing may have begun but before a Reading/checkpoint is saved.
    with db.connect(True) as conn:
        conn.execute('UPDATE jobs SET lease_until=0 WHERE id=?', (job['id'],))
    recovered = db.claim('second-worker')
    monkeypatch.setattr(pipeline_module.analysis, 'status', lambda: {'configured': True, 'mode': 'synthetic-test'})
    monkeypatch.setattr(pipeline_module.collectors, 'collect', lambda *_args, **_kwargs: {'papers': [paper(published=job['created_at'])], 'coverage': []})
    budgets = []
    def reader(p, *_args):
        budgets.append(p['_reading_call_budget'])
        assert p['_reading_call_budget'] == 0
        return {'paper_id': p['id'], 'paper_version': p.get('version'), 'status': 'pending', 'reading_level': 'abstract_screened', 'model_calls_actual': 0, 'error': 'No remaining calls'}
    monkeypatch.setattr(pipeline_module.analysis, 'read_paper', reader)
    pipeline_module.run(db, recovered, 'second-worker')
    assert db.job(job['id'])['status'] in ('completed', 'partial')
    assert budgets == [0]
    assert db.report(job['report_date']) is None
    assert db.paper(selected['id'])['readings'][0]['model_calls_actual'] == 0


def test_daily_never_queues_history_and_explicit_history_has_separate_cursors(db, monkeypatch, pipeline_module):
    pipeline = pipeline_module
    def collect(_cfg, since, until, *_args, **_kwargs):
        return {'papers': [], 'coverage': [{'source': 'arxiv', 'query': 'synthetic-history-test',
                                            'status': 'empty', 'window_start': since, 'window_end': until}]}
    monkeypatch.setattr(pipeline.collectors, 'collect', collect)
    first = db.create_job(request(day='2026-01-01'))[0]
    pipeline.run(db, db.claim('worker'), 'worker')
    assert db.job(first['id'])['status'] == 'completed'
    assert db.claim('worker') is None
    db.create_job({**request(day='2026-01-01', key='manual-history'), 'kind':'historical', 'history_days':90})
    historical = db.claim('worker')
    assert historical['kind'] == 'historical'
    pipeline.run(db, historical, 'worker')
    checkpoints = db.checkpoint_map()
    assert 'arxiv|synthetic-history-test' in checkpoints
    assert f"historical:{historical['id']}|arxiv|synthetic-history-test" in checkpoints
    second = db.create_job(request(key='next-day-user-click', day='2026-01-02'))[0]
    pipeline.run(db, db.claim('worker'), 'worker')
    assert db.job(second['id'])['status'] == 'completed'
    assert db.report('2026-01-02') is not None
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE kind='historical'").fetchone()[0] == 1
