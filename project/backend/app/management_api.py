"""Explicit, atomic collection management. Archived paper snapshots stay independent."""
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .db import decode
from .reports import cleanup_deleted_reports
from .settings import dumps, now
from .paper_management import manage_papers

router = APIRouter(prefix='/api', tags=['management'])


class PaperBatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ids: list[str] = Field(min_length=1, max_length=10000)
    action: Literal['trash', 'restore', 'purge', 'unread', 'read', 'favorite', 'later', 'irrelevant']
    confirmed: StrictBool = False


class Confirmation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    confirmed: StrictBool


class ReportBatch(Confirmation):
    dates: list[str] = Field(min_length=1, max_length=3660)


def idle(db):
    if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone():
        raise HTTPException(409, '有任务正在排队或运行，请等待完成或取消后再管理资料。')


@router.post('/papers/batch')
def paper_batch(request: Request, payload: PaperBatch):
    return manage_papers(request.app.state.store, payload.ids, payload.action, payload.confirmed)


def remove_reports(s, dates, revision=None):
    dates = list(dict.fromkeys(dates))
    try:
        if any(date.fromisoformat(d).isoformat() != d for d in dates):
            raise ValueError()
    except (ValueError, TypeError):
        raise HTTPException(422, '日期应为 YYYY-MM-DD。') from None
    with s.connect(True) as db:
        idle(db)
        rows = []
        for day in dates:
            found = db.execute('SELECT * FROM reports WHERE report_date=?' + (' AND revision_id=?' if revision else " AND job_id IN (SELECT id FROM jobs WHERE kind<>'historical')"), (day, revision) if revision else (day,)).fetchall()
            if not found:
                raise HTTPException(404, '所选归档已不存在，请刷新后重试；本次未删除任何归档。')
            rows.extend(found)
        for row in rows:
            db.execute('INSERT OR IGNORE INTO deleted_report_revisions VALUES(?,?,?,?)', (row['revision_id'], row['report_date'], row['job_id'], now()))
            db.execute('DELETE FROM reports WHERE revision_id=?', (row['revision_id'],))
        # Disk cleanup shares the write lock with archiving. Tombstones make an
        # interrupted cleanup recoverable at startup, without recreating reports.
        try:
            cleanup_deleted_reports(s, db)
        except OSError:
            # The DB deletion is final; the worker retries file cleanup on startup.
            return {'deleted': len(rows), 'dates': dates, 'cleanup_pending': True}
    return {'deleted': len(rows), 'dates': dates, 'cleanup_pending': False}


@router.post('/reports/batch-delete')
def report_batch(request: Request, payload: ReportBatch):
    if not payload.confirmed:
        raise HTTPException(422, '删除前请确认所选日期的全部修订。')
    return remove_reports(request.app.state.store, payload.dates)


@router.delete('/reports/{report_date}')
def delete_report(request: Request, report_date: str, payload: Confirmation, revision: str | None = None):
    if not payload.confirmed:
        raise HTTPException(422, '删除前请确认归档范围。')
    return remove_reports(request.app.state.store, [report_date], revision)
