"""Review findings reproduced at real API, worker and SQLite boundaries."""
import json
import sqlite3

from backend.app import collectors, main
from backend.app.db import Store
from backend.app.settings import ROOT
from .test_integration import db, client, pipeline_module, request as job_request, paper, archived


def test_settings_exposes_the_same_ranges_used_for_validation(client):
    ranges = client.get('/api/settings').json()['ranges']
    assert 'max_model_calls' in ranges
    for key, bounds in ranges.items():
        lo, hi = bounds
        for value in (lo, hi if hi is not None else max(1500, lo + 1)):
            assert client.patch('/api/settings', json={'preferences': {key: value}}).status_code == 200
        invalid = [lo - 1, True, '1', None]
        if hi is not None:
            invalid.append(hi + 1)
        for value in invalid:
            assert client.patch('/api/settings', json={'preferences': {key: value}}).status_code == 422


def test_classifier_fallback_uses_taxonomy_version(monkeypatch):
    monkeypatch.setattr(collectors, '_taxonomy', lambda: {'version': '9.7', 'domain': [], 'task': [], 'method': []})
    result = collectors.classify({'title': 'Streaming audio and video', 'abstract': 'Continuous audio and visual processing.'})
    assert result['tag_evidence']
    assert {item['classifier_version'] for item in result['tag_evidence']} == {'rules-9.7'}


def test_partial_historical_retry_continues_source_cursor_with_immutable_coarse_reports(db, client, pipeline_module, monkeypatch):
    calls = []
    def collect(cfg, since, until, *_args, **_kwargs):
        calls.append(cfg.get('checkpoints', {}))
        partial = len(calls) == 1
        return {'papers': [paper(len(calls))], 'coverage': [{'source': 'arxiv', 'query': 'history-resume',
                'status': 'truncated' if partial else 'success', 'next_cursor': 20 if partial else None,
                'window_start': since, 'window_end': until}]}
    monkeypatch.setattr(pipeline_module.collectors, 'collect', collect)
    job = db.create_job(job_request(kind='historical'))[0]
    pipeline_module.run(db, db.claim('first'), 'first')
    assert db.job(job['id'])['status'] == 'partial'
    original = db.report(job['report_date'], 'rev_' + job['id'].removeprefix('job_'))
    assert original is not None
    binding_snapshot = db.job(job['id'])['checkpoint']['prompt_bindings']
    response = client.post('/api/jobs/' + job['id'] + '/retry')
    assert response.status_code == 200, response.text
    assert response.json()['checkpoint']['prompt_bindings'] == binding_snapshot
    pipeline_module.run(db, db.claim('second'), 'second')
    assert len(calls) == 2
    assert calls[1]['arxiv|history-resume']['next_cursor'] == 20
    assert response.json()['id'] != job['id']
    assert db.job(response.json()['id'])['status'] == 'completed'
    assert db.report(job['report_date'], original['revision_id']) == original
    assert db.report(job['report_date']) is None
    assert client.get('/api/history-reports/'+response.json()['id']).json()['revision_id'] != original['revision_id']
    assert client.get('/api/papers').json()['total'] == 2


def test_retry_recollects_empty_failed_sources_but_keeps_valid_results(db, client):
    from backend.app.settings import dumps
    job = db.create_job(job_request())[0]
    frozen = {'window_start': '2026-01-01', 'research_plan_revision': 7,
              'execution_config': {'sources': {}, 'queries': {}}, 'prompt_bindings': {'fixture': 1}}
    failed = {**frozen, 'collected': {'papers': [], 'coverage': [{'source': 'CVPR', 'status': 'failed'}]},
              'papers': [], 'coverage_saved': True, 'prompt_runs': [{'feature': 'screen', 'status': 'completed'}]}
    with db.connect(True) as connection:
        connection.execute("UPDATE jobs SET status='failed',checkpoint=? WHERE id=?", (dumps(failed),job['id']))
    retried = client.post('/api/jobs/'+job['id']+'/retry')
    assert retried.status_code == 200
    assert retried.json()['checkpoint'] == frozen
    # Successful retrieval plus a later analysis error must resume, not recrawl.
    valid = {**failed, 'collected': {'papers': [paper()], 'coverage': [{'source': 'CVPR', 'status': 'success'}]}}
    with db.connect(True) as connection:
        connection.execute("UPDATE jobs SET status='failed',checkpoint=? WHERE id=?", (dumps(valid),job['id']))
    resumed = client.post('/api/jobs/'+job['id']+'/retry')
    assert resumed.json()['checkpoint'] == valid


def test_empty_failed_run_recovers_through_actual_pipeline_and_archive(db, client, pipeline_module, monkeypatch):
    import zlib
    calls = []
    def collect(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            return {'papers': [], 'coverage': [{'source':'CVPR','status':'failed','error':'synthetic archive import failure'}]}
        return {'papers':[paper(source='CVPR',venue='CVPR',venue_status='published',published=job['created_at'],updated=job['created_at'])],
                'coverage':[{'source':'CVPR','status':'success','count':1}]}
    monkeypatch.setattr(pipeline_module.collectors,'collect',collect)
    archive = pipeline_module.archive
    monkeypatch.setattr(pipeline_module,'archive',lambda *_: (_ for _ in ()).throw(zlib.error('Error -3 while decompressing data: incorrect header check')))
    job = db.create_job(job_request())[0]
    pipeline_module.run(db,db.claim('broken'),'broken')
    assert db.job(job['id'])['status'] == 'failed'
    assert client.post('/api/jobs/'+job['id']+'/retry').status_code == 200
    monkeypatch.setattr(pipeline_module,'archive',archive)
    pipeline_module.run(db,db.claim('recovered'),'recovered')
    assert len(calls) == 2
    assert db.job(job['id'])['status'] == 'completed'
    assert db.report(job['report_date'])['items'][0]['venue'] == 'CVPR'


def test_event_aggregation_survives_corrections_finish_and_restart_without_scanning_events(db):
    job = db.create_job(job_request())[0]
    statements = []
    with db.connect() as connection:
        connection.set_trace_callback(statements.append)
    for source, query, count in [('arxiv', 'a', 5), ('arxiv', 'a', 8), ('arxiv', 'b', 3), ('github', 'x', 2)]:
        db.emit(job['id'], 'source result', {'source': source, 'query': query, 'count': count})
    assert db.job(job['id'])['counts']['arxiv_received'] == 11
    assert db.job(job['id'])['counts']['github_repositories'] == 2
    db.stage(job['id'], 'fixture', {'keep': True})
    assert not (db.root / 'jobs' / job['id'] / 'checkpoint.json').exists()
    assert not (db.root / 'jobs' / job['id'] / 'events.jsonl').exists()
    assert not any('SELECT DATA FROM JOB_EVENTS' in sql.upper() for sql in statements)
    db.finish(job['id'], 'partial', counts={'papers': 1})
    reopened = Store(db.root)
    try:
        reopened.emit(job['id'], 'source result', {'source': 'arxiv', 'query': 'a', 'count': 10})
        assert reopened.job(job['id'])['counts']['arxiv_received'] == 13
        assert reopened.job(job['id'])['checkpoint']['keep'] is True
    finally:
        reopened.engine.dispose()


def test_archive_index_decodes_only_one_revision_per_date(db, client, monkeypatch):
    a = db.create_job(job_request())[0]
    archived(db, a)
    b = db.create_job(job_request(key='same-date-next', refresh=True))[0]
    archived(db, b)
    c = db.create_job(job_request(key='other-date', day='2026-01-03'))[0]
    archived(db, c)
    decoded = []
    real_decode = main.decode
    def track(value, *args):
        decoded.append(value)
        return real_decode(value, *args)
    monkeypatch.setattr(main, 'decode', track)
    result = client.get('/api/reports').json()['items']
    assert len(result) == len(decoded) == 2
    assert result[0]['report_date'] == '2026-01-03'
    assert result[1]['job_id'] == b['id']
    assert all('prompt_bindings' not in item for item in result)


def test_exact_localhost_allowlist_rejects_subdomains(client):
    assert client.get('/api/taxonomy', headers={'host': 'evil.localhost'}).status_code == 400
    assert client.get('/api/taxonomy', headers={'host': 'localhost'}).status_code == 200


def test_unused_sse_endpoint_is_not_advertised(client):
    assert '/api/jobs/{jid}/events' not in client.get('/openapi.json').json()['paths']


def test_existing_event_history_is_backfilled_once_on_upgrade(tmp_path):
    with sqlite3.connect(tmp_path / 'research.db') as connection:
        for path in sorted((ROOT / 'backend' / 'migrations').glob('*.sql')):
            if int(path.stem.split('_')[0]) <= 4:
                connection.executescript(path.read_text(encoding='utf-8'))
        connection.execute("INSERT INTO jobs(id,report_date,kind,status,idempotency_key,request,created_at,updated_at) VALUES('legacy','2026-01-02','historical','partial','legacy','{}','now','now')")
        for query, count in [('a', 4), ('b', 3), ('a', 8)]:
            connection.execute("INSERT INTO job_events(job_id,time,message,data) VALUES('legacy','now','source',?)", (json.dumps({'source': 'arxiv', 'query': query, 'count': count}),))
    upgraded = Store(tmp_path)
    try:
        upgraded.emit('legacy', 'source', {'source': 'arxiv', 'query': 'a', 'count': 10})
        assert upgraded.job('legacy')['counts']['arxiv_received'] == 13
        with upgraded.connect() as connection:
            assert connection.execute('SELECT COUNT(*) FROM job_source_counts').fetchone()[0] == 2
    finally:
        upgraded.engine.dispose()
