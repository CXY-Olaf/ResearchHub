"""Per-task backfill results, independent of the dated daily briefing."""
from fastapi import APIRouter, HTTPException, Request, Response, Query

from .db import decode
from .file_locations import OpenFolderRequest, output_folder
from .management_api import Confirmation, remove_reports
from .reports import materialize

router = APIRouter(prefix='/api/history-reports', tags=['history-reports'])


def result(store, jid):
    with store.connect() as db:
        row = db.execute("SELECT r.payload,j.checkpoint FROM reports r JOIN jobs j ON j.id=r.job_id WHERE j.id=? AND j.kind IN ('historical','import')", (jid,)).fetchone()
    if not row:
        raise HTTPException(404, '这次回查尚无已保存的粗读结果，或结果已删除。')
    report = decode(row['payload'])
    state = decode(row['checkpoint'])
    # Legacy snapshots remain stored unchanged; their dedicated view identifies
    # the task correctly without exposing them as the day's latest briefing.
    return {**report, 'report_kind': report.get('report_kind', 'historical'), 'history_days': report.get('history_days', state.get('preferences', {}).get('history_days', 90)),
            'window_start': report.get('window_start', state.get('window_start')), 'window_end': report.get('window_end', state.get('window_end'))}


@router.get('/{jid}')
def get(request: Request, jid: str):
    return result(request.app.state.store, jid)


@router.get('/{jid}/export')
def export(request: Request, jid: str, format: str = Query('pdf', pattern='^(pdf|json|manifest|markdown)$')):
    store = request.app.state.store
    report = result(store, jid)
    if format == 'pdf':
        from .report_pdf import export_pdf
        from .documents.templates import DocumentError
        try:
            data = export_pdf(store, report['report_date'], report['revision_id'], report=report)
        except DocumentError as exc:
            raise HTTPException(exc.status_code, str(exc)) from None
        return Response(data, media_type='application/pdf')
    if format == 'json':
        return report
    if format == 'manifest':
        return report['manifest']
    from .reports import render
    return Response(render(report), media_type='text/markdown; charset=utf-8')


@router.post('/{jid}/open-folder')
def open_folder(request: Request, jid: str, payload: OpenFolderRequest):
    store = request.app.state.store
    report = result(store, jid)
    materialize(store.root, report)
    return output_folder(store, 'reports', f'reports/history/{jid}/revisions/{report["revision_id"]}', open_folder=True)


@router.delete('/{jid}')
def delete(request: Request, jid: str, payload: Confirmation):
    if not payload.confirmed:
        raise HTTPException(422, '请确认删除这一次回查结果。')
    report = result(request.app.state.store, jid)
    return remove_reports(request.app.state.store, [report['report_date']], report['revision_id'])
