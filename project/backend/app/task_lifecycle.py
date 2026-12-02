"""Explicit execution recovery is independent of deleted history records."""
from fastapi import HTTPException
from fastapi.responses import JSONResponse

from .db import decode
from .settings import today


def retry_removed(request, jid):
    store = request.app.state.store
    with store.connect() as db:
        row = db.execute('SELECT j.*,h.deleted_at,h.purged_at FROM jobs j LEFT JOIN task_history h ON h.job_id=j.id WHERE j.id=?', (jid,)).fetchone()
        if not row or not (row['deleted_at'] or row['purged_at']):
            return None
        kind = row['kind']
        if kind == 'document':
            queued = db.execute('SELECT kind,paper_id FROM document_queue WHERE job_id=?', (jid,)).fetchone()
            paper = store.paper(row['paper_id'], db=db) if row['paper_id'] else None
            output_kind = queued['kind'] if queued else decode(row['request']).get('document_kind')
        elif kind == 'reading':
            queued = db.execute('SELECT payload FROM reading_queue WHERE job_id=?', (jid,)).fetchone()
            paper = store.paper(row['paper_id'], db=db) if row['paper_id'] else None
        else:
            return None
    if not paper or paper.get('in_trash'):
        raise HTTPException(409, '论文已删除或在回收站，请先恢复论文；任务历史无需恢复。')
    if kind == 'document':
        from .reading_queue import require_reading
        from .documents.queue import enqueue, dispatch
        require_reading(store, paper)
        if not output_kind:
            raise HTTPException(409, '旧记录未保留文档类型，请在论文中重新选择文档。')
        from .documents.templates import DocumentError
        try:
            outcome = enqueue(store, today(), [paper], [output_kind], restart_cancelled=True)
        except DocumentError as exc:
            raise HTTPException(exc.status_code, str(exc)) from None
        new_id = dispatch(store)
    else:
        from .reading_queue import Selection, select, dispatch
        kinds = decode(queued['payload']).get('document_kinds') if queued else None
        outcome = select(request, Selection(paper_ids=[paper['id']], document_kinds=kinds, retry=True))
        new_id = dispatch(store)
    if new_id:
        return store.job(new_id)
    return JSONResponse(status_code=202, content={**outcome, 'id': None, 'status': 'queued'})
