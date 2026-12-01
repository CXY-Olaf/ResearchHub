"""Backfills are independent tasks, even when repeated on the same calendar day."""
from backend.app import pipeline
from .test_archive_retention import archive_app, candidate


def backfill(h, serial, days=90):
    h.next_collection={'papers':[candidate(serial+1)],'coverage':[]}
    task=h.store.create_job({'report_date':'2026-11-25','kind':'historical','paper_id':None,
                            'refresh':True,'history_days':days,'idempotency_key':f'independent-history-{serial}'})[0]
    claimed=h.store.claim('archive-fixture-worker')
    pipeline.run(h.store,claimed,'archive-fixture-worker')
    result=h.client.get('/api/history-reports/'+task['id'])
    assert result.status_code==200,result.text
    return task,result.json()


def test_repeated_backfills_are_separate_and_never_change_daily_briefing(archive_app):
    h=archive_app
    h.run('2026-11-25',[candidate(1)])
    daily=h.store.report('2026-11-25')
    results=[backfill(h,i,days=30*i) for i in (1,2,3)]
    assert len({r['revision_id'] for _,r in results})==3
    for (task,report),days in zip(results,(30,60,90)):
        assert report['history_days']==days
        assert len(report['reviewed_items'])==1
        assert report['reviewed_items'][0]['id'] not in {p['id'] for p in daily['reviewed_items']}
        assert (h.store.root/'reports/history'/task['id']/'revisions'/report['revision_id']/'report.json').is_file()
    assert h.store.report('2026-11-25')==daily
    assert h.client.get('/api/reports').json()['items'][0]['revision_id']==daily['revision_id']
    assert h.client.get('/api/status').json()['latest_report']==daily
    assert len(h.client.get('/api/reports/2026-11-25/revisions').json()['items'])==1
    first=results[0][0]['id']
    assert h.client.request('DELETE','/api/history-reports/'+first,json={'confirmed':True}).status_code==200
    assert h.client.get('/api/history-reports/'+first).status_code==404
    assert h.client.get('/api/history-reports/'+results[1][0]['id']).status_code==200
    assert h.store.report('2026-11-25')==daily


def test_deleting_daily_archive_does_not_delete_same_day_backfill(archive_app):
    h=archive_app
    h.run('2026-11-25',[candidate(1)])
    task,report=backfill(h,2)
    assert h.client.request('DELETE','/api/reports/2026-11-25',json={'confirmed':True}).status_code==200
    assert h.client.get('/api/reports/2026-11-25').status_code==404
    assert h.client.get('/api/history-reports/'+task['id']).json()==report


def test_legacy_backfill_is_visible_only_as_task_result(archive_app):
    h=archive_app
    task,report=backfill(h,1)
    # Old payloads without report_kind are still isolated using the durable job kind.
    from backend.app.settings import dumps
    legacy={k:v for k,v in report.items() if k not in ('report_kind','history_days','window_start','window_end')}
    with h.store.connect(True) as db:
        db.execute('UPDATE reports SET payload=? WHERE job_id=?',(dumps(legacy),task['id']))
    assert h.client.get('/api/reports').json()['items']==[]
    assert h.client.get('/api/status').json()['latest_report'] is None
    assert h.client.get('/api/history-reports/'+task['id']).json()['history_days']==90


def test_new_backfill_does_not_inherit_another_tasks_pending_cursor_or_window(archive_app):
    h=archive_app;calls=[]
    def collect(cfg,since,until,*args,**kwargs):
        calls.append((dict(cfg.get('checkpoints',{})),since,until))
        return {'papers':[candidate(1)],'coverage':[{'source':'arxiv','query':'independent-history',
                'status':'truncated','next_cursor':100,'window_start':since,'window_end':until}]}
    h.collection_override=collect
    backfill(h,1,days=30)
    backfill(h,2,days=90)
    assert calls[0][0]==calls[1][0]=={}
    from datetime import datetime
    assert (datetime.fromisoformat(calls[1][2])-datetime.fromisoformat(calls[1][1])).days==90


def test_download_catalog_keeps_coarse_files_when_task_logs_are_cleared(archive_app):
    h=archive_app
    h.run('2026-11-25',[candidate(1)])
    task,report=backfill(h,1)
    from backend.app.settings import now
    with h.store.connect(True) as db:
        db.execute('INSERT INTO task_history(job_id,revision,deleted_at,purged_at,updated_at) VALUES(?,1,?,?,?)',(task['id'],now(),now(),now()))
    files=h.client.get('/api/briefing-files').json()
    assert files['total']==2
    assert {item['kind'] for item in files['items']}=={'daily','historical'}
    assert any(item['report_revision']==report['revision_id'] for item in files['items'])
    assert all('reviewed_items' not in item and 'markdown' not in item for item in files['items'])
    assert h.client.get('/api/briefing-files',params={'q':'历史回查'}).json()['total']==1
