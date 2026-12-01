"""History management may run beside today's job without changing its execution."""
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.app import main, reports, task_history
from backend.app.db import Store
from backend.app.settings import dumps, now


@pytest.fixture
def hub(tmp_path, monkeypatch):
    store = Store(tmp_path)
    monkeypatch.setattr(main, 'Store', lambda: store)
    with TestClient(main.app) as client:
        yield store, client


def job(store, status='completed', day='2026-11-29', kind='historical'):
    jid = 'job_' + uuid.uuid4().hex
    request = {'kind': kind, 'report_date': day, 'idempotency_key': jid}
    with store.connect(True) as db:
        db.execute('INSERT INTO jobs(id,report_date,kind,status,idempotency_key,request,checkpoint,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                   (jid, day, kind, status, jid, dumps(request), dumps({'papers': [], 'model_runs': ['expensive-call']}), now(), now()))
    store.emit(jid, 'Synthetic task event')
    return jid


def batch(client, ids, action, code=200):
    response = client.post('/api/task-history/batch', json={'ids': ids, 'action': action, 'confirmed': True})
    assert response.status_code == code, response.text
    return response


def test_manual_crud_query_filters_and_revision(hub):
    store, client = hub
    result = client.post('/api/task-history', json={'title': '排查 100%_case', 'notes': '研究备注', 'record_date': '2026-11-29'})
    assert result.status_code == 201, result.text
    item = result.json()
    rid = item['id']
    assert client.get('/api/task-history', params={'q': '%_'}).json()['total'] == 1
    assert client.get('/api/task-history', params={'q': '不匹配'}).json()['total'] == 0
    body = {'title': '手动记录修改后', 'notes': '新备注', 'expected_revision': 1, 'record_date': '2026-11-28'}
    changed = client.patch('/api/task-history/' + rid, json=body)
    assert changed.status_code == 200
    assert changed.json()['record_date'] == '2026-11-28'
    assert client.patch('/api/task-history/' + rid, json=body).status_code == 409
    assert client.get('/api/task-history', params={'date_from': '2026-11-29'}).json()['total'] == 0
    assert client.get('/api/task-history', params={'kind': 'manual', 'status': 'note'}).json()['total'] == 1
    for params in ({'date_from': '2026-11-31'}, {'date_from': '2026-11-30', 'date_to': '2026-11-29'}, {'kind': 'fake'}, {'page_size': 101}):
        assert client.get('/api/task-history', params=params).status_code == 422
    batch(client, [rid], 'purge', 409)
    batch(client, [rid], 'trash')
    assert client.get('/api/task-history').json()['total'] == 0
    assert client.get('/api/task-history', params={'trash': True}).json()['total'] == 1
    assert client.patch('/api/task-history/' + rid, json={**body, 'expected_revision': 3}).status_code == 409
    batch(client, [rid], 'restore')
    batch(client, [rid], 'trash')
    batch(client, [rid], 'purge')
    assert client.get('/api/task-history/' + rid).status_code == 404
    with store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM task_journal').fetchone()[0] == 0


def test_completed_cleanup_beside_active_job_and_atomic_active_protection(hub):
    store, client = hub
    running = job(store, 'running', '2026-11-30')
    old = job(store)
    original = store.job(running)
    response = client.patch('/api/task-history/' + running, json={'title': '今日汇报继续运行', 'notes': '不影响执行', 'expected_revision': 0})
    assert response.status_code == 200, response.text
    assert store.job(running) == original
    batch(client, [old, running], 'trash', 409)
    assert client.get('/api/task-history').json()['total'] == 2
    selection = client.get('/api/task-history', params={'selection': 'ids'}).json()
    assert selection == {'ids': [old], 'total': 1, 'skipped_active': 1}
    batch(client, [old], 'trash')
    assert client.post('/api/jobs/' + old + '/retry').status_code == 409
    assert old not in [item['id'] for item in client.get('/api/jobs').json()['items']]
    batch(client, [old], 'purge')
    assert store.job(running) == original
    assert client.get('/api/jobs/' + old).status_code == 410
    assert client.post('/api/jobs/' + old + '/retry').status_code == 410
    assert client.post('/api/jobs/' + old + '/cancel').status_code == 410
    assert client.post('/api/jobs', json={'kind': 'historical', 'report_date': '2026-11-29', 'idempotency_key': old}).status_code == 409
    assert client.get('/api/task-history', params={'trash': True}).json()['total'] == 0
    with store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM job_events WHERE job_id=?', (old,)).fetchone()[0] == 0


def test_pagination_and_confirmation_no_partial_changes(hub):
    store, client = hub
    ids = [job(store, 'failed' if i % 2 else 'completed', f'2026-11-{i + 1:02d}') for i in range(24)]
    first = client.get('/api/task-history', params={'page_size': 20}).json()
    second = client.get('/api/task-history', params={'page_size': 20, 'page': 2}).json()
    assert first['total'] == 24 and len(first['items']) == 20 and len(second['items']) == 4
    assert len({i['id'] for i in first['items'] + second['items']}) == 24
    assert client.get('/api/task-history', params={'status': 'failed'}).json()['total'] == 12
    assert client.post('/api/task-history/batch', json={'ids': ids, 'action': 'trash'}).status_code == 422
    batch(client, ids + ['missing'], 'trash', 404)
    assert client.get('/api/task-history').json()['total'] == 24
    batch(client, ids, 'trash')
    assert client.get('/api/task-history', params={'trash': True, 'selection': 'ids'}).json()['total'] == 24
    batch(client, ids, 'restore')
    assert client.get('/api/task-history').json()['total'] == 24


def test_purge_preserves_research_archives_documents_and_durable_cursors(hub):
    store, client = hub
    jid = job(store, kind='daily')
    paper, _ = store.upsert_paper({'title': 'Synthetic retention paper', 'authors': ['Synthetic'], 'source': 'fixture', 'url': 'https://example.org/history'})
    checkpoint = {'papers': [{**paper, 'event_type': 'new_paper'}], 'preferences': {'report_limit': 23}, 'window_start': '2026-11-28'}
    with store.connect(True) as db:
        db.execute('UPDATE jobs SET checkpoint=? WHERE id=?', (dumps(checkpoint), jid))
    report = reports.archive(store, {'id': jid, 'report_date': '2026-11-29', 'checkpoint': checkpoint}, checkpoint['papers'], [], [])
    listing = client.get('/api/task-history').json()['items'][0]
    assert listing['report_revision'] == report['revision_id']
    assert listing['reviewed_count'] == len(report['items'])
    detail = client.get('/api/jobs/' + jid).json()
    assert detail['coarse_report']['revision_id'] == report['revision_id']
    with store.connect(True) as db:
        db.execute('INSERT INTO document_tasks VALUES(?,?,?,?,?)', (jid, paper['id'], 'analysis', '{}', now()))
        db.execute('INSERT INTO document_artifacts VALUES(?,?,?,?,?,?)', ('artifact', jid, paper['id'], 'analysis', '{}', now()))
        # Old entries are removed while the latest global coverage remains accessible.
        for status in ('failed', 'success'):
            db.execute('INSERT INTO source_checks(job_id,source,query,status,payload,checked_at) VALUES(?,?,?,?,?,?)', (jid, 'fixture', 'one', status, '{}', now()))
        db.execute('INSERT INTO source_checkpoints VALUES(?,?,?)', ('fixture-cursor', '{"page":17}', now()))
        db.execute('INSERT INTO job_source_counts VALUES(?,?,?,?)', (jid, 'arxiv', 'one', 2))
    folder = store.root / 'jobs' / jid
    folder.mkdir(parents=True)
    (folder / 'temporary.log').write_text('old log')
    doc_folder = store.root / 'documents' / jid
    doc_folder.mkdir(parents=True)
    (doc_folder / 'output.pdf').write_bytes(b'synthetic pdf marker')
    batch(client, [jid], 'trash')
    batch(client, [jid], 'purge')
    assert not folder.exists()
    assert (doc_folder / 'output.pdf').read_bytes() == b'synthetic pdf marker'
    assert store.paper(paper['id'])['title'] == paper['title']
    assert store.report('2026-11-29') == report
    # A same-day refresh must still include discoveries from the cleared task.
    cumulative = reports.snapshot_daily_papers(store, {'id': 'next', 'report_date': '2026-11-29', 'kind': 'daily', 'checkpoint': {'window_start': '2026-11-28'}}, [])
    assert [p['id'] for p in cumulative] == [paper['id']]
    with store.connect() as db:
        assert db.execute('SELECT payload FROM source_checkpoints').fetchone()[0] == '{"page":17}'
        checks = db.execute('SELECT job_id,status FROM source_checks').fetchall()
        assert len(checks) == 1 and checks[0]['job_id'] is None and checks[0]['status'] == 'success'
        assert db.execute('SELECT COUNT(*) FROM document_artifacts').fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM document_tasks').fetchone()[0] == 1
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
        assert json.loads(db.execute('SELECT checkpoint FROM jobs WHERE id=?', (jid,)).fetchone()[0]) == {'papers': checkpoint['papers']}


def test_interrupted_file_cleanup_is_recoverable_without_writer_lock(hub, monkeypatch):
    store, client = hub
    jid = job(store)
    folder = store.root / 'jobs' / jid
    folder.mkdir(parents=True)
    (folder / 'temporary.log').write_text('temporary')
    batch(client, [jid], 'trash')
    original = task_history.shutil.rmtree
    monkeypatch.setattr(task_history.shutil, 'rmtree', lambda *_: (_ for _ in ()).throw(OSError('busy file')))
    assert batch(client, [jid], 'purge').json()['cleanup_pending'] is True
    assert client.get('/api/task-history', params={'trash': True}).json()['total'] == 0
    def remove(path):
        # Another writer can make progress while the directory is being removed.
        with store.connect(True) as db:
            db.execute("INSERT INTO settings VALUES('cleanup-test','{}')")
        original(path)
    monkeypatch.setattr(task_history.shutil, 'rmtree', remove)
    assert task_history.cleanup_history_files(store)['cleanup_pending'] is False
    assert not folder.exists()
