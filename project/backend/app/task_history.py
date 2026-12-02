"""Manage the history view without changing executable task state or research artifacts."""
from datetime import date
from pathlib import Path
import re
import shutil
import uuid

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from typing import Literal

from .settings import dumps, now, today

router = APIRouter(prefix='/api/task-history', tags=['task-history'])
ACTIVE = ('queued', 'running')
KINDS = ('daily', 'historical', 'reading', 'planning', 'document', 'import', 'manual')
STATUSES = ACTIVE + ('completed', 'partial', 'failed', 'cancelled', 'note')
RECORDS = """WITH records AS (
 SELECT j.id,'job' AS record_type,j.report_date AS record_date,j.kind,j.status,j.stage,
 COALESCE(NULLIF(h.title,''),j.report_date || ' · ' || CASE j.kind
 WHEN 'daily' THEN '每日汇报' WHEN 'historical' THEN '历史回查' WHEN 'reading' THEN COALESCE(p.title,'论文')||' · 精读'
 WHEN 'import' THEN COALESCE(p.title,json_extract(j.request,'$.upload_filename'),'论文')||' · 上传粗读'
 WHEN 'planning' THEN '研究方案建议'
 WHEN 'document' THEN COALESCE(p.title,json_extract(j.request,'$.document_paper_snapshot.title'),'论文')||' · '||CASE json_extract(j.request,'$.document_kind') WHEN 'translation' THEN '译文 PDF' WHEN 'slides' THEN '演示稿' ELSE '精读报告' END ELSE '任务' END) AS title,
 COALESCE(h.notes,'') AS notes,COALESCE(h.revision,0) AS revision,h.deleted_at,
 j.created_at,COALESCE(h.updated_at,j.updated_at) AS updated_at,j.started_at,j.finished_at,j.error,
 json_extract(j.checkpoint,'$.preferences.history_days') AS history_days,r.revision_id AS report_revision,
 COALESCE(json_extract(r.payload,'$.reviewed_count'),json_array_length(r.payload,'$.items')) AS reviewed_count,
 j.paper_id,COALESCE(p.title,json_extract(j.request,'$.document_paper_snapshot.title')) AS paper_title
 FROM jobs j LEFT JOIN task_history h ON h.job_id=j.id LEFT JOIN reports r ON r.job_id=j.id LEFT JOIN papers p ON p.id=j.paper_id WHERE h.purged_at IS NULL
 UNION ALL
 SELECT id,'manual',record_date,'manual','note','手动记录',title,notes,revision,deleted_at,
 created_at,updated_at,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL FROM task_journal
) """


def _day(value):
    if value:
        try:
            if date.fromisoformat(value).isoformat() != value:
                raise ValueError()
        except ValueError:
            raise HTTPException(422, '日期请使用年-月-日格式。') from None
    return value


def query(store, *, q='', kind='', status='', date_from='', date_to='', trash=False, page=1, page_size=20, selection=''):
    _day(date_from); _day(date_to)
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, '开始日期不能晚于结束日期。')
    if kind and kind not in KINDS or status and status not in STATUSES + ('active', 'finished'):
        raise HTTPException(422, '任务类型或状态无效。')
    conditions = ['deleted_at IS NOT NULL' if trash else 'deleted_at IS NULL']
    args = []
    if q.strip():
        pattern = '%' + q.strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        conditions.append("(title LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\' OR id LIKE ? ESCAPE '\\')")
        args.extend((pattern,) * 3)
    if kind:
        conditions.append('kind=?'); args.append(kind)
    if status == 'active':
        conditions.append("status IN ('queued','running')")
    elif status == 'finished':
        conditions.append("status NOT IN ('queued','running')")
    elif status:
        conditions.append('status=?'); args.append(status)
    for field, operator, value in (('record_date', '>=', date_from), ('record_date', '<=', date_to)):
        if value:
            conditions.append(f'{field}{operator}?'); args.append(value)
    where = ' WHERE ' + ' AND '.join(conditions)
    with store.connect() as db:
        db.execute('BEGIN')
        total = db.execute(RECORDS + 'SELECT COUNT(*) FROM records' + where, args).fetchone()[0]
        if selection == 'ids':
            eligible = where + " AND status NOT IN ('queued','running')"
            count = db.execute(RECORDS + 'SELECT COUNT(*) FROM records' + eligible, args).fetchone()[0]
            if count > 10000:
                raise HTTPException(422, '单次最多选择10000条，请缩小日期或状态范围。')
            rows = db.execute(RECORDS + 'SELECT id FROM records' + eligible + ' ORDER BY record_date DESC,created_at DESC,id', args).fetchall()
            return {'ids': [row['id'] for row in rows], 'total': count, 'skipped_active': total - count}
        rows = db.execute(RECORDS + "SELECT * FROM records" + where + " ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END,CASE WHEN status='queued' THEN created_at END ASC,record_date DESC,created_at DESC,id LIMIT ? OFFSET ?", args + [page_size, (page - 1) * page_size]).fetchall()
    return {'items': [dict(row) for row in rows], 'total': total, 'page': page, 'page_size': page_size, 'today': today()}


def _record(db, rid):
    row = db.execute(RECORDS + 'SELECT * FROM records WHERE id=?', (rid,)).fetchone()
    if not row:
        raise HTTPException(404, '记录已不存在或已永久清理。')
    return dict(row)


def _text(title, notes):
    if any(ord(char) < 32 and char not in '\n\t' for char in title + notes) or '\n' in title or '\t' in title:
        raise HTTPException(422, '名称需为单行文字，备注不能包含控制字符。')
    return title.strip(), notes


class NoteInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1, max_length=120)
    notes: str = Field(default='', max_length=8000)
    record_date: str = Field(min_length=10, max_length=10)


class UpdateInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(max_length=120)
    notes: str = Field(default='', max_length=8000)
    expected_revision: int = Field(ge=0, strict=True)
    record_date: str | None = None


class BatchInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ids: list[str] = Field(min_length=1, max_length=10000)
    action: Literal['trash', 'restore', 'purge']
    confirmed: StrictBool = False


@router.get('')
def listing(request: Request, q: str = Query('', max_length=300), kind: str = '', status: str = '',
            date_from: str = '', date_to: str = '', trash: bool = False,
            page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), selection: Literal['', 'ids'] = ''):
    return query(request.app.state.store, q=q, kind=kind, status=status, date_from=date_from, date_to=date_to,
                 trash=trash, page=page, page_size=page_size, selection=selection)


@router.post('', status_code=201)
def create_note(request: Request, payload: NoteInput):
    title, notes = _text(payload.title, payload.notes)
    if not title:
        raise HTTPException(422, '请填写记录名称。')
    _day(payload.record_date)
    rid, timestamp = 'log_' + uuid.uuid4().hex, now()
    with request.app.state.store.connect(True) as db:
        db.execute('INSERT INTO task_journal VALUES(?,?,?,?,1,?,?,NULL)', (rid, payload.record_date, title, notes, timestamp, timestamp))
        return _record(db, rid)


@router.get('/{rid}')
def detail(request: Request, rid: str):
    with request.app.state.store.connect() as db:
        return _record(db, rid)


@router.patch('/{rid}')
def edit(request: Request, rid: str, payload: UpdateInput):
    title, notes = _text(payload.title, payload.notes)
    with request.app.state.store.connect(True) as db:
        record = _record(db, rid)
        if record['deleted_at']:
            raise HTTPException(409, '请先从回收站恢复此记录，再修改名称和备注。')
        if record['revision'] != payload.expected_revision:
            raise HTTPException(409, '记录已更新，请重新打开后编辑。')
        if record['record_type'] == 'manual':
            if not title:
                raise HTTPException(422, '请填写记录名称。')
            day = _day(payload.record_date or record['record_date'])
            db.execute('UPDATE task_journal SET title=?,notes=?,record_date=?,revision=revision+1,updated_at=? WHERE id=?', (title, notes, day, now(), rid))
        else:
            if payload.record_date and payload.record_date != record['record_date']:
                raise HTTPException(422, '任务执行日期由程序记录，不能修改。')
            db.execute('INSERT INTO task_history(job_id,title,notes,revision,updated_at) VALUES(?,?,?,1,?) ON CONFLICT(job_id) DO UPDATE SET title=excluded.title,notes=excluded.notes,revision=task_history.revision+1,updated_at=excluded.updated_at', (rid, title, notes, now()))
        return _record(db, rid)


@router.post('/batch')
def batch(request: Request, payload: BatchInput):
    if payload.action != 'restore' and payload.confirmed is not True:
        raise HTTPException(422, '请确认要整理的记录及操作范围。')
    ids = list(dict.fromkeys(payload.ids))
    if any(not rid or len(rid) > 200 for rid in ids):
        raise HTTPException(422, '记录标识无效。')
    store = request.app.state.store
    with store.connect(True) as db:
        rows = db.execute(RECORDS + 'SELECT * FROM records WHERE id IN (SELECT value FROM json_each(?))', (dumps(ids),)).fetchall()
        if len(rows) != len(ids):
            raise HTTPException(404, '部分记录已不存在，本次未修改任何记录。')
        if any(row['status'] in ACTIVE for row in rows):
            raise HTTPException(409, '运行中或排队中的任务不能删除，请保留它们继续执行。')
        if payload.action == 'purge' and any(not row['deleted_at'] for row in rows):
            raise HTTPException(409, '永久清理只适用于回收站记录。')
        timestamp = now()
        job_ids = [row['id'] for row in rows if row['record_type'] == 'job']
        manual_ids = [row['id'] for row in rows if row['record_type'] == 'manual']
        jobs, manual = dumps(job_ids), dumps(manual_ids)
        if payload.action == 'purge':
            db.execute('DELETE FROM task_journal WHERE id IN (SELECT value FROM json_each(?))', (manual,))
            for table in ('job_events', 'job_source_counts', 'job_paper_events'):
                db.execute(f'DELETE FROM {table} WHERE job_id IN (SELECT value FROM json_each(?))', (jobs,))
            # Preserve the latest coverage per source/query and all durable cursors.
            db.execute('DELETE FROM source_checks WHERE job_id IN (SELECT value FROM json_each(?)) AND id NOT IN (SELECT MAX(id) FROM source_checks GROUP BY source,query)', (jobs,))
            db.execute('UPDATE source_checks SET job_id=NULL WHERE job_id IN (SELECT value FROM json_each(?))', (jobs,))
            # Reports use checkpoint.papers for same-day cumulative snapshots.
            # Jobs remain as non-retryable FK/idempotency stubs; research records survive.
            db.execute("UPDATE jobs SET checkpoint=CASE WHEN EXISTS(SELECT 1 FROM reports WHERE reports.job_id=jobs.id) THEN json_object('papers',COALESCE(json_extract(checkpoint,'$.papers'),json('[]'))) ELSE '{}' END, request='{}',counts='{}',error=NULL,stage='记录已清理',owner=NULL,lease_until=NULL WHERE id IN (SELECT value FROM json_each(?))", (jobs,))
            for rid in job_ids:
                db.execute('INSERT INTO task_history(job_id,revision,deleted_at,purged_at,updated_at,cleanup_pending) VALUES(?,1,?,?,?,1) ON CONFLICT(job_id) DO UPDATE SET title=\'\',notes=\'\',revision=task_history.revision+1,purged_at=excluded.purged_at,updated_at=excluded.updated_at,cleanup_pending=1', (rid, timestamp, timestamp, timestamp))
        else:
            deleted_at = timestamp if payload.action == 'trash' else None
            db.execute('UPDATE task_journal SET deleted_at=?,revision=revision+1,updated_at=? WHERE id IN (SELECT value FROM json_each(?))', (deleted_at, timestamp, manual))
            for rid in job_ids:
                db.execute('INSERT INTO task_history(job_id,revision,deleted_at,updated_at) VALUES(?,1,?,?) ON CONFLICT(job_id) DO UPDATE SET deleted_at=excluded.deleted_at,revision=task_history.revision+1,updated_at=excluded.updated_at', (rid, deleted_at, timestamp))
    cleanup = cleanup_history_files(store) if payload.action == 'purge' else {}
    return {'updated': len(ids), 'action': payload.action, **cleanup}


def cleanup_history_files(store, limit=128):
    cleaned = []
    with store.connect() as db:
        rows = db.execute('SELECT job_id FROM task_history WHERE purged_at IS NOT NULL AND cleanup_pending=1 LIMIT ?', (max(1, min(limit, 1000)),)).fetchall()
    # File removal must not hold SQLite's writer lock while today's job progresses.
    data_root = Path(store.root).resolve()
    jobs_root = (data_root / 'jobs').resolve()
    for row in rows:
        rid = row['job_id']
        if not re.fullmatch(r'job_[a-f0-9]{32}', rid) or jobs_root.parent != data_root:
            continue
        path = jobs_root / rid
        try:
            if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
                continue
            target = path.resolve()
            if target.parent != jobs_root or target.name != rid:
                continue
            if target.exists():
                shutil.rmtree(target)
            cleaned.append(rid)
        except (OSError, ValueError, RuntimeError):
            continue
    with store.connect(True) as db:
        if cleaned:
            db.execute('UPDATE task_history SET cleanup_pending=0 WHERE job_id IN (SELECT value FROM json_each(?))', (dumps(cleaned),))
        pending = bool(db.execute('SELECT 1 FROM task_history WHERE cleanup_pending=1 LIMIT 1').fetchone())
    return {'cleanup_pending': pending}
