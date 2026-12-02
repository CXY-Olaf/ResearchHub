"""Only papers explicitly selected by the user enter full-text reading."""
import hashlib
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import prompt_templates
from .db import decode
from .settings import dumps, now, today

router = APIRouter(prefix='/api/reading-queue', tags=['reading'])
KINDS = ('explanation', 'translation', 'slides')


def completed_reading(store, paper, db=None):
    if db is None:
        with store.connect() as connection:
            return completed_reading(store, paper, connection)
    rows = db.execute('SELECT payload FROM readings WHERE paper_id=? ORDER BY created_at DESC,rowid DESC', (paper['id'],)).fetchall()
    return next((r for row in rows if (r := decode(row['payload'])).get('status') == 'completed'
                 and (not r.get('paper_version_id') or r['paper_version_id'] == paper.get('version_id'))
                 and r.get('paper_version') in (paper.get('version'), paper.get('version_id'))), None)


def require_reading(store, paper):
    if not paper:
        raise HTTPException(422, '论文不存在。')
    if paper.get('in_trash'):
        raise HTTPException(409, '请先从回收站恢复这篇论文。')
    if not completed_reading(store, paper):
        raise HTTPException(409, '请先在论文库选择这篇论文完成精读，再生成译文和演示稿。')
    return paper


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    paper_ids: list[str] = Field(min_length=1, max_length=100)
    document_kinds: list[Literal['explanation', 'translation', 'slides']] | None = Field(default=None, max_length=3)
    retry: StrictBool = False


@router.post('', status_code=202)
def select(request: Request, payload: Selection):
    store = request.app.state.store
    bindings = prompt_templates.snapshot_bindings(store)
    if not bindings['deep_read'].get('enabled'):
        raise HTTPException(409, '正文精读模板尚未启用，请在设置的精读提示词中启用。')
    requested = payload.document_kinds if payload.document_kinds is not None else (KINDS if store.preferences().get('preferences', {}).get('auto_document_outputs', True) else [])
    kinds = [kind for kind in KINDS if kind in requested]
    result = []
    document_requests = []
    with store.connect(True) as db:
        from .desktop_control import pending
        if pending(store.root):
            raise HTTPException(409, '程序正在退出或重启，请稍后再选择精读。')
        for pid in dict.fromkeys(payload.paper_ids):
            paper = store.paper(pid, db=db)
            if not paper:
                raise HTTPException(404, '选中的论文已不存在，本次未提交。')
            if paper.get('in_trash'):
                raise HTTPException(409, '选中论文在回收站，请恢复后再精读。')
            identity = [pid, paper.get('version_id'), bindings['deep_read']['template_id'], bindings['deep_read']['version'], bindings['deep_read']['content_hash'], kinds]
            qid = 'rq_' + hashlib.sha256(dumps(identity).encode()).hexdigest()[:32]
            previous = db.execute('SELECT q.job_id,q.cancelled_at,j.status,h.purged_at FROM reading_queue q LEFT JOIN jobs j ON j.id=q.job_id LEFT JOIN task_history h ON h.job_id=j.id WHERE q.id=?', (qid,)).fetchone()
            if previous and previous['status'] in ('failed', 'cancelled', 'partial') and not previous['cancelled_at'] and not previous['purged_at'] and not payload.retry:
                raise HTTPException(409, '这篇论文上次精读未成功，请明确选择“重试精读”。')
            data = {'paper_title': paper['title'], 'version_id': paper.get('version_id'),
                    'prompt_bindings': bindings, 'document_kinds': kinds}
            if completed_reading(store, paper, db):
                if previous:
                    db.execute('UPDATE reading_queue SET payload=? WHERE id=?', (dumps(data), qid))
                document_requests.append((paper, kinds))
                result.append(qid)
                continue
            db.execute('INSERT OR IGNORE INTO reading_queue(id,paper_id,payload,created_at) VALUES(?,?,?,?)', (qid, pid, dumps(data), now()))
            if previous and (previous['cancelled_at'] or previous['purged_at'] or (payload.retry and previous['status'] in ('failed', 'cancelled', 'partial'))):
                db.execute('UPDATE reading_queue SET job_id=NULL,cancelled_at=NULL,payload=?,created_at=? WHERE id=?', (dumps(data), now(), qid))
            result.append(qid)
    if document_requests:
        from .documents.queue import enqueue
        from .documents.templates import DocumentError
        for paper, requested_kinds in document_requests:
            if requested_kinds:
                try:
                    enqueue(store, today(), [paper], requested_kinds, restart_cancelled=True)
                except DocumentError as exc:
                    raise HTTPException(exc.status_code, str(exc)) from None
    return {'queued': len(result), 'ids': result}


def dispatch(store):
    from .desktop_control import pending
    with store.connect(True) as db:
        if pending(store.root) or db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running')").fetchone():
            return
        rows = db.execute('SELECT * FROM reading_queue WHERE job_id IS NULL AND cancelled_at IS NULL ORDER BY created_at,rowid').fetchall()
        for row in rows:
            paper = store.paper(row['paper_id'], db=db)
            data = decode(row['payload'])
            if not paper or paper.get('in_trash') or paper.get('version_id') != data['version_id']:
                db.execute('UPDATE reading_queue SET cancelled_at=? WHERE id=?', (now(), row['id']))
                continue
            jid = 'job_' + uuid.uuid4().hex
            request = {'kind': 'reading', 'report_date': today(), 'paper_id': paper['id'],
                       'idempotency_key': row['id'] + ':' + jid.removeprefix('job_'),
                       'reading_document_kinds': data['document_kinds']}
            checkpoint = {'prompt_bindings': data['prompt_bindings'], 'selected_version_id': data['version_id']}
            db.execute('INSERT INTO jobs(id,report_date,kind,paper_id,status,idempotency_key,request,checkpoint,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (jid, today(), 'reading', paper['id'], 'queued', request['idempotency_key'], dumps(request), dumps(checkpoint), now(), now()))
            db.execute('UPDATE reading_queue SET job_id=? WHERE id=?', (jid, row['id']))
            return jid


def list_readings(store):
    with store.connect() as db:
        queue = db.execute("SELECT q.*,j.status,j.error,h.purged_at,json_extract(p.payload,'$.version_id') AS current_version FROM reading_queue q JOIN papers p ON p.id=q.paper_id LEFT JOIN jobs j ON j.id=q.job_id LEFT JOIN task_history h ON h.job_id=j.id WHERE p.id NOT IN (SELECT paper_id FROM paper_trash) ORDER BY q.created_at DESC,q.rowid DESC").fetchall()
        readings = db.execute("SELECT r.paper_id,json_extract(r.payload,'$.status') AS status,json_extract(r.payload,'$.reading_level') AS reading_level,json_extract(r.payload,'$.paper_version') AS paper_version,json_extract(r.payload,'$.paper_version_id') AS reading_version_id,json_extract(r.payload,'$.error') AS error,r.created_at,p.title,json_extract(p.payload,'$.version') AS version,json_extract(p.payload,'$.version_id') AS version_id FROM readings r JOIN papers p ON p.id=r.paper_id WHERE p.id NOT IN (SELECT paper_id FROM paper_trash) AND (json_extract(r.payload,'$.status')='completed' OR json_extract(r.payload,'$.origin')='manual' OR EXISTS(SELECT 1 FROM jobs j WHERE j.kind='reading' AND j.paper_id=r.paper_id AND json_extract(j.checkpoint,'$.reading.id')=r.id)) ORDER BY r.created_at DESC,r.rowid DESC").fetchall()
    items = {}
    for row in readings:
        if row['paper_version'] not in (row['version'], row['version_id']):
            continue
        if row['reading_version_id'] and row['reading_version_id'] != row['version_id']:
            continue
        if row['paper_id'] not in items:
            items[row['paper_id']] = {k: row[k] for k in ('paper_id', 'status', 'reading_level', 'error', 'created_at')}
            items[row['paper_id']]['paper_title'] = row['title']
    seen = set()
    for row in queue:
        pid = row['paper_id']
        data = decode(row['payload'])
        if data['version_id'] != row['current_version']:
            continue
        if pid in seen:
            continue
        seen.add(pid)
        record = items.get(pid, {})
        if row['purged_at']:
            if record:
                items[pid] = {**record, 'document_kinds': data['document_kinds']}
            continue
        if row['cancelled_at']:
            if not record:
                items[pid] = {'paper_id': pid, 'paper_title': data['paper_title'], 'status': 'cancelled', 'error': '已取消排队，或论文版本已更新；可在论文库重新选择。', 'created_at': row['created_at']}
            continue
        status = row['status'] or 'queued'
        if record.get('status') == 'completed' and status not in ('queued', 'running'):
            status = 'completed'
        items[pid] = {**record, 'paper_id': pid, 'paper_title': data['paper_title'], 'status': status,
                      'error': None if status == 'completed' else row['error'] or record.get('error'), 'queue_id': row['id'], 'job_id': row['job_id'],
                      'document_kinds': data['document_kinds'], 'created_at': row['created_at']}
    return list(items.values())


@router.get('')
def listing(request: Request):
    return {'items': list_readings(request.app.state.store)}


@router.post('/{qid}/cancel')
def cancel(request: Request, qid: str):
    with request.app.state.store.connect(True) as db:
        row = db.execute('SELECT q.job_id,j.status FROM reading_queue q LEFT JOIN jobs j ON j.id=q.job_id WHERE q.id=?', (qid,)).fetchone()
        if not row:
            raise HTTPException(404, '精读队列不存在。')
        if row['status'] and row['status'] not in ('queued', 'running'):
            raise HTTPException(409, '精读已经结束，请查看结果或处理尚未完成的文档。')
        if row['status'] == 'running':
            db.execute('UPDATE jobs SET cancel_requested=1,updated_at=? WHERE id=?', (now(), row['job_id']))
        else:
            db.execute('UPDATE reading_queue SET cancelled_at=? WHERE id=?', (now(), qid))
            if row['status'] == 'queued':
                db.execute("UPDATE jobs SET status='cancelled',cancel_requested=1,finished_at=?,updated_at=? WHERE id=?", (now(), now(), row['job_id']))
    return {'cancelled': True}
