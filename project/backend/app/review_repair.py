"""Create a new full-review revision from retained library records, without AI."""
import copy
import hashlib
import time
import uuid

from fastapi import HTTPException

from .db import decode
from .paper_query import LIBRARY_VISIBLE_SQL
from .preferences import daily_preferences
from .reports import archive, materialize_committed
from .settings import config, dumps, now


def reconcile_library(store, day):
    owner = 'coarse_repair_' + uuid.uuid4().hex
    with store.connect(True) as db:
        if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone():
            raise HTTPException(409, '请等待当前任务完成或取消后再补齐粗读。')
        previous = store.report(day, db=db)
        if previous is None:
            raise HTTPException(404, '该日期没有可补齐的粗读汇报。')
        original_job = store.job(previous['job_id'], db)
        state = copy.deepcopy((original_job or {}).get('checkpoint') or {})
        original_events = {p['id']: p.get('event_type', 'unchanged') for p in state.get('papers', [])}
        rows = db.execute("SELECT json_remove(p.payload,'$.readings','$.versions') AS payload,a.payload AS annotation "
                          'FROM papers p LEFT JOIN annotations a ON a.paper_id=p.id '
                          "WHERE p.id NOT IN (SELECT paper_id FROM paper_trash) AND (" + LIBRARY_VISIBLE_SQL +
                          " OR (length(trim(COALESCE(json_extract(p.payload,'$.ai_suggestions.screen.overview'),'')))>0 "
                          "AND json_type(p.payload,'$.ai_suggestions.classify.tags')='object')) ORDER BY p.id").fetchall()
        papers = []
        for row in rows:
            paper = decode(row['payload'])
            paper['annotation'] = decode(row['annotation']) if row['annotation'] else {'reading_status': 'unread', 'notes': '', 'manual_tags': {}}
            paper['tags'] = {**paper.get('tags', {}), **paper['annotation'].get('manual_tags', {})}
            paper['event_type'] = original_events.get(paper['id'], 'unchanged')
            paper['in_trash'] = False
            papers.append(paper)
        fingerprint = hashlib.sha256(dumps([day, [(p['id'], p.get('version_id'), p['annotation']) for p in papers]]).encode()).hexdigest()
        key = 'coarse-repair-' + fingerprint
        existing = db.execute('SELECT id FROM jobs WHERE idempotency_key=?', (key,)).fetchone()
        if existing:
            row = db.execute('SELECT payload FROM reports WHERE job_id=?', (existing['id'],)).fetchone()
            if row:
                result = decode(row['payload'])
            else:
                raise HTTPException(409, '这次补齐尚未完成，请查看任务记录。')
        else:
            result = None
            jid = 'job_' + uuid.uuid4().hex
            stamp = now()
            preferences = daily_preferences(config().get('preferences'), store.preferences().get('preferences'))
            state.update(workflow='coarse', papers=papers, readings=[], preferences=preferences,
                         review_repair={'source_revision': previous['revision_id'], 'scope': 'current_library', 'model_calls': 0})
            for run in state.get('prompt_runs', []):
                run['model_calls_actual'] = 0
                run['reason'] = '沿用原任务已校验结果；本次只补齐粗读范围，未调用模型。'
            request = {'report_date': day, 'kind': 'daily', 'paper_id': None, 'refresh': True,
                       'idempotency_key': key, 'review_repair': previous['revision_id']}
            db.execute('INSERT INTO jobs(id,report_date,kind,status,idempotency_key,request,checkpoint,created_at,updated_at,started_at,owner,lease_until) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                       (jid, day, 'daily', 'running', key, dumps(request), dumps(state), stamp, stamp, stamp, owner, time.time() + 45))
    if result:
        materialize_committed(store, result)
        return result
    job = store.job(jid)
    try:
        store.emit(jid, '补齐当前论文库粗读范围；不重新检索，不调用模型', {'papers': len(papers)})
        result = archive(store, job, papers, previous.get('coverage', []), [])
        store.finish(jid, result['status'], counts=result['summary'], owner=owner)
        return result
    except Exception:
        store.finish(jid, 'failed', '补齐粗读未完成；原有汇报与论文仍保留。', owner=owner)
        raise
