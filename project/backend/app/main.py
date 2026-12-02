from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from datetime import date
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from . import analysis, model_config
from .manual import get_manual, ManualUnavailable
from .prompt_api import router as prompt_router
from .management_api import router as management_router
from .db import ACTIVE, Store, decode
from .preferences import BUDGET_RANGES, daily_preferences
from .paper_query import LIBRARY_VISIBLE_SQL, filter_options, query_papers
from .research_plan import effective_config
from .research_plan_api import router as research_plan_router
from .documents.api import router as documents_router
from .desktop_control import router as desktop_router
from .task_history import router as task_history_router
from .reading_queue import router as reading_queue_router
from .history_reports import router as history_reports_router
from .document_library import router as document_library_router
from .paper_imports import router as paper_imports_router
from .file_locations import OpenFolderRequest, output_folder
from .schemas import AnnotationRequest, JobCreationResponse, JobRequest, JobResponse, ReadingRequest, SettingsRequest
from .settings import DATA, ROOT, config, dumps, now, today


@asynccontextmanager
async def lifespan(app):
    app.state.store = Store()
    app.state.create_document_job = create_document_job
    yield
    app.state.store.engine.dispose()


app = FastAPI(title='ResearchHub 研究工作台', version='1.0.0', lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['localhost', '127.0.0.1', '[::1]', 'testserver'])
app.include_router(prompt_router)
app.include_router(history_reports_router)
app.include_router(document_library_router)
app.include_router(paper_imports_router)
app.include_router(management_router)
app.include_router(research_plan_router)
app.include_router(documents_router)
app.include_router(desktop_router)
app.include_router(task_history_router)
app.include_router(reading_queue_router)


@app.get('/api/manual')
def manual(response: Response):
    try:
        content = get_manual()
    except ManualUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    response.headers['Cache-Control'] = 'no-cache'
    return content


@app.get('/api/desktop-instance')
def desktop_instance():
    return {'instance': os.getenv('RESEARCH_DESKTOP_INSTANCE', ''), 'data_dir': str(DATA)}


@app.exception_handler(RequestValidationError)
async def validated_request_error(request: Request, exc: RequestValidationError):
    if request.url.path.startswith('/api/model-config'):
        return JSONResponse({'detail': '模型配置请求格式无效；请检查字段类型和执行方式。'}, status_code=422)
    if request.url.path.startswith('/api/prompt-templates'):
        return JSONResponse({'detail': '模板请求格式无效，请检查名称、正文与版本。'}, status_code=422)
    return await request_validation_exception_handler(request, exc)


class ModelConfigurationRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: Literal['auto', 'disabled', 'codex_cli', 'openai_compatible']
    base_url: str = Field(default='', max_length=2048)
    model: str = Field(default='', max_length=200)
    api_key: SecretStr = SecretStr('')
    clear_key: bool = False


def model_configuration(s):
    snapshot = model_config.snapshot(s.root)
    return {**snapshot.public(), 'status': analysis.status(snapshot)}


@app.get('/api/model-config')
def get_model_configuration(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return model_configuration(store(request))


@app.put('/api/model-config')
def put_model_configuration(request: Request, payload: ModelConfigurationRequest, response: Response):
    s = store(request)
    try:
        # Same write lock as job creation closes the active-check/save race.
        with s.connect(True) as db:
            if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone():
                raise HTTPException(409, '有任务正在排队或运行，请等待完成或取消后再修改模型配置。')
            model_config.save({'mode': payload.mode, 'base_url': payload.base_url, 'model': payload.model,
                               'api_key': payload.api_key.get_secret_value(), 'clear_key': payload.clear_key}, s.root)
    except model_config.ModelConfigError as exc:
        raise HTTPException(422, str(exc)) from None
    except OSError:
        raise HTTPException(503, '模型配置无法写入；请检查数据目录权限。') from None
    response.headers['Cache-Control'] = 'no-store'
    return model_configuration(s)


@app.post('/api/model-config/test')
def test_model_configuration(request: Request):
    s = store(request)
    with s.connect(True) as db:
        if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone():
            raise HTTPException(409, '有任务正在排队或运行，请等待完成或取消后再测试模型连接。')
        # Snapshot and one bounded request are serialized with configuration saves.
        return analysis.test_connection(model_config.snapshot(s.root), s.root)


@app.delete('/api/model-config')
def delete_model_configuration(request: Request, response: Response):
    s = store(request)
    try:
        with s.connect(True) as db:
            if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone():
                raise HTTPException(409, '有任务正在排队或运行，请等待完成或取消后再删除接口。')
            # Explicit tombstone also suppresses legacy .env credentials.
            model_config.save({'mode': 'disabled', 'base_url': '', 'model': '', 'clear_key': True}, s.root)
    except model_config.ModelConfigError as exc:
        raise HTTPException(422, str(exc)) from None
    except OSError:
        raise HTTPException(503, '接口无法删除；请检查数据目录权限。') from None
    response.headers['Cache-Control'] = 'no-store'
    return model_configuration(s)


@app.middleware('http')
async def origin_check(request: Request, call_next):
    if request.method in ('POST', 'PATCH', 'PUT', 'DELETE'):
        origin = request.headers.get('origin')
        if origin:
            from urllib.parse import urlsplit
            parsed = urlsplit(origin)
            if parsed.hostname not in ('localhost', '127.0.0.1', '::1'):
                return JSONResponse({'detail': '拒绝非本地页面的写请求'}, status_code=403)
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


def store(request: Request) -> Store:
    return request.app.state.store


def require_job(s, jid):
    with s.connect() as db:
        history_guard(db, jid)
    job = s.job(jid)
    if job is None:
        raise HTTPException(404, '任务不存在')
    return job


def history_guard(db, jid, retrying=False):
    history = db.execute('SELECT deleted_at,purged_at FROM task_history WHERE job_id=?', (jid,)).fetchone()
    if history and history['purged_at']:
        raise HTTPException(410, '任务记录已永久清理，不能恢复或重试；论文、日报和文档仍保留。')
    if retrying and history and history['deleted_at']:
        raise HTTPException(409, '请先从任务回收站恢复记录，再继续或重试。')


def validate_date(value):
    try:
        parsed = date.fromisoformat(value)
    except (ValueError, TypeError):
        raise HTTPException(422, '日期应为 YYYY-MM-DD')
    if parsed.isoformat() != value or parsed > date.fromisoformat(today()):
        raise HTTPException(422, '不允许未来日期或非标准日期')
    return value


def create(request: Request, payload: JobRequest):
    data = payload.model_dump(mode='json')
    data['report_date'] = validate_date(data['report_date'] or today())
    if data['kind'] in ('reading', 'document') and (not data['paper_id'] or not store(request).paper(data['paper_id'])):
        raise HTTPException(422, '论文任务需要存在的 paper_id')
    if data['kind'] in ('reading', 'document') and store(request).paper(data['paper_id'], detail=False).get('in_trash'):
        raise HTTPException(409, '请先从回收站恢复这篇论文。')
    if data['kind'] == 'document':
        from .reading_queue import require_reading
        require_reading(store(request), store(request).paper(data['paper_id']))
    if data['kind'] == 'planning' and not (data['planning_text'] or '').strip():
        raise HTTPException(422, '请先描述你的研究需求。')
    if data['kind'] == 'document' and not data['document_kind']:
        raise HTTPException(422, '请选择要生成的文档类型。')
    try:
        job, reused, report = store(request).create_job(data)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    result = {'job_id': job['id'], 'job': job, 'reused': reused}
    if report:
        result['report'] = report
    return JSONResponse(result, status_code=200 if reused else 202)


def create_document_job(request: Request, paper_id, payload):
    return create(request, JobRequest(kind='document', paper_id=paper_id,
                  document_kind=payload.kind, document_template_id=payload.template_id,
                  document_template_version=payload.template_version,
                  idempotency_key=payload.idempotency_key))


@app.get('/api/status')
def status(request: Request):
    s = store(request)
    with s.connect() as db:
        active = db.execute("SELECT id FROM jobs WHERE status IN ('queued','running') ORDER BY CASE WHEN status='running' THEN 0 ELSE 1 END,created_at LIMIT 1").fetchone()
        latest = db.execute("SELECT r.payload FROM reports r JOIN jobs j ON j.id=r.job_id WHERE j.kind='daily' ORDER BY r.report_date DESC,r.created_at DESC,r.rowid DESC LIMIT 1").fetchone()
        counts = {'papers': db.execute('SELECT COUNT(*) FROM papers p WHERE p.id NOT IN (SELECT paper_id FROM paper_trash) AND ' + LIBRARY_VISIBLE_SQL).fetchone()[0], 'reports': db.execute("SELECT COUNT(DISTINCT r.report_date) FROM reports r JOIN jobs j ON j.id=r.job_id WHERE j.kind='daily'").fetchone()[0]}
    return {'today': today(), 'timezone': 'Asia/Shanghai', 'active_job': s.job(active['id']) if active else None,
            'latest_report': decode(latest['payload']) if latest else None, 'model': analysis.status(), 'counts': counts}


@app.post('/api/jobs', response_model=JobCreationResponse, responses={202: {'model': JobCreationResponse}})
def create_job(request: Request, payload: JobRequest):
    return create(request, payload)


@app.get('/api/jobs')
def jobs(request: Request):
    s = store(request)
    with s.connect() as db:
        ids = [r['id'] for r in db.execute('SELECT j.id FROM jobs j LEFT JOIN task_history h ON h.job_id=j.id WHERE h.deleted_at IS NULL AND h.purged_at IS NULL ORDER BY j.created_at DESC LIMIT 100').fetchall()]
    return {'items': [s.job(jid) for jid in ids]}


@app.get('/api/jobs/{jid}', response_model=JobResponse)
def job(request: Request, jid: str):
    s = store(request)
    result = require_job(s, jid)
    with s.connect() as db:
        row = db.execute("SELECT revision_id,COALESCE(json_extract(payload,'$.reviewed_count'),json_array_length(payload,'$.items')) AS reviewed_count FROM reports WHERE job_id=?", (jid,)).fetchone()
    result['coarse_report'] = dict(row) if row else None
    return result


@app.post('/api/jobs/{jid}/cancel', response_model=JobResponse)
def cancel(request: Request, jid: str):
    s = store(request)
    with s.connect(True) as db:
        history_guard(db, jid)
        job = s.job(jid, db)
        if not job:
            raise HTTPException(404, '任务不存在')
        if job['status'] in ACTIVE:
            db.execute("UPDATE jobs SET cancel_requested=1,status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END,updated_at=? WHERE id=?", (now(), jid))
            db.execute('INSERT INTO job_events(job_id,time,message,data) VALUES(?,?,?,?)', (jid, now(), '已请求取消；保留完成阶段与下载缓存', '{}'))
    return s.job(jid)


@app.post('/api/jobs/{jid}/retry', response_model=JobResponse)
def retry(request: Request, jid: str):
    s = store(request)
    from .desktop_control import pending
    if pending(s.root):
        raise HTTPException(409, '程序正在退出或重启，请稍后重试。')
    from .task_lifecycle import retry_removed
    recovered = retry_removed(request, jid)
    if recovered is not None:
        return recovered
    with s.connect(True) as db:
        if pending(s.root):
            raise HTTPException(409, '程序正在退出或重启，请稍后重试。')
        history_guard(db, jid, retrying=True)
        job = s.job(jid, db)
        if not job:
            raise HTTPException(404, '任务不存在')
        if job['status'] in ACTIVE:
            return job
        other = None if job['kind'] == 'import' else db.execute("SELECT id FROM jobs WHERE report_date=? AND kind<>'import' AND status IN ('queued','running')", (job['report_date'],)).fetchone()
        if other:
            raise HTTPException(409, '该日期已有活动任务，请先完成或取消')
        checkpoint = job['checkpoint']
        if job['status'] in ('partial', 'completed') and job['kind'] == 'daily':
            raise HTTPException(409, '已有归档报告；请使用“检查今日新增”创建新修订')
        collected = checkpoint.get('collected') or {}
        checks = collected.get('coverage') or []
        empty_failed_collection = (job['kind'] in ('daily', 'historical') and job['status'] == 'failed'
                                   and not collected.get('papers') and checks
                                   and any(c.get('status') in ('failed', 'blocked') for c in checks)
                                   and not any(c.get('status') in ('success', 'empty', 'truncated') for c in checks))
        if empty_failed_collection or (job['kind'] == 'historical' and job['status'] in ('partial', 'completed')):
            # A terminal historical pass consumed its collection. Re-collect from
            # durable source cursors instead of replaying the same truncated batch.
            checkpoint = {key: value for key, value in checkpoint.items()
                          if key in ('window_start', 'window_end', 'preferences', 'prompt_bindings', 'execution_config', 'research_plan', 'research_plan_revision', 'history_scan_id')}
        if job['kind'] == 'reading' and checkpoint.get('reading', {}).get('status') != 'completed':
            checkpoint.pop('reading', None)
        if job['kind'] == 'historical' and db.execute('SELECT 1 FROM reports WHERE job_id=?', (jid,)).fetchone():
            # A committed coarse report cannot be overwritten by a continuation.
            previous_id = jid
            jid = 'job_' + uuid.uuid4().hex
            request_data = {**job['request'], 'idempotency_key': 'history-continue-' + jid, 'refresh': True}
            checkpoint['continued_from'] = previous_id
            stamp = now()
            db.execute('INSERT INTO jobs(id,report_date,kind,status,idempotency_key,request,checkpoint,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                       (jid, job['report_date'], 'historical', 'queued', request_data['idempotency_key'], dumps(request_data), dumps(checkpoint), stamp, stamp))
        else:
            db.execute("UPDATE jobs SET status='queued',cancel_requested=0,owner=NULL,lease_until=NULL,error=NULL,finished_at=NULL,checkpoint=?,updated_at=? WHERE id=?", (dumps(checkpoint), now(), jid))
    s.emit(jid, '来源全部失败且没有资料，重新检索；保留研究方案和模板版本' if empty_failed_collection else '从已完成阶段继续')
    return s.job(jid)


@app.get('/api/briefing-files')
def briefing_files(request: Request, q: str = Query('', max_length=200), page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    # Files belong to saved research results, not disposable task logs.
    sql = """WITH files AS (
      SELECT r.job_id AS id,r.report_date AS record_date,r.revision_id AS report_revision,
             r.created_at,j.kind,
             CASE WHEN j.kind='historical' THEN COALESCE(json_extract(r.payload,'$.history_days'),json_extract(j.checkpoint,'$.preferences.history_days'),90) END AS history_days,
             COALESCE(json_extract(r.payload,'$.reviewed_count'),json_array_length(r.payload,'$.reviewed_items'),json_array_length(r.payload,'$.items'),0) AS reviewed_count
      FROM reports r JOIN jobs j ON j.id=r.job_id WHERE j.kind IN ('daily','historical','import')
    ), ranked AS (
      SELECT *,ROW_NUMBER() OVER(PARTITION BY CASE WHEN kind IN ('historical','import') THEN id ELSE record_date END ORDER BY created_at DESC,report_revision DESC) AS latest
      FROM files WHERE reviewed_count>0
    ) """
    condition = " WHERE latest=1 AND (record_date LIKE ? OR CASE kind WHEN 'historical' THEN '历史回查' WHEN 'import' THEN '上传论文' ELSE '每日汇报' END LIKE ?)"
    term = '%' + q.strip() + '%'
    with store(request).connect() as db:
        db.execute('BEGIN')
        total = db.execute(sql + 'SELECT COUNT(*) FROM ranked' + condition, (term, term)).fetchone()[0]
        rows = db.execute(sql + 'SELECT id,record_date,report_revision,created_at,kind,history_days,reviewed_count FROM ranked' + condition + ' ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?', (term, term, page_size, (page - 1) * page_size)).fetchall()
    return {'items': [dict(row) for row in rows], 'total': total, 'page': page, 'page_size': page_size}


@app.get('/api/reports')
def reports(request: Request):
    with store(request).connect() as db:
        rows = db.execute("""SELECT payload FROM (
            SELECT payload,report_date,ROW_NUMBER() OVER (
                PARTITION BY report_date ORDER BY created_at DESC,rowid DESC) AS latest
            FROM reports WHERE job_id IN (SELECT id FROM jobs WHERE kind='daily')) WHERE latest=1 ORDER BY report_date DESC""").fetchall()
    result = []
    for row in rows:
        report = decode(row['payload'])
        item = {k: v for k, v in report.items() if k not in ('items', 'readings', 'markdown', 'coverage', 'manifest',
                                                           'prompt_bindings', 'prompt_runs', 'ai_summary', 'reviewed_items', 'research_plan')}
        item['recommendation_count'] = len(report.get('items') or [])
        item['reviewed_count'] = report.get('reviewed_count', len(report.get('items') or []))
        result.append(item)
    return {'items': result}


@app.post('/api/reports/{report_date}/reconcile-library')
def reconcile_report_library(request: Request, report_date: str):
    validate_date(report_date)
    if report_date != today():
        raise HTTPException(409, '历史修订保持固定；请在今日汇报补齐当前论文库粗读。')
    from .review_repair import reconcile_library
    return reconcile_library(store(request), report_date)



@app.get('/api/reports/{report_date}/revisions')
def revisions(request: Request, report_date: str):
    validate_date(report_date)
    with store(request).connect() as db:
        rows = db.execute("SELECT r.payload FROM reports r JOIN jobs j ON j.id=r.job_id WHERE r.report_date=? AND j.kind='daily' ORDER BY r.created_at DESC,r.rowid DESC", (report_date,)).fetchall()
    return {'items': [{k: decode(r['payload'])[k] for k in ('revision_id', 'created_at', 'status', 'summary')} for r in rows]}


@app.post('/api/reports/{report_date}/open-folder')
def open_report_folder(request: Request, report_date: str, payload: OpenFolderRequest, revision: str | None = None):
    report = get_report(request, report_date, revision)
    day = report['report_date']
    relative = f'reports/{day[:4]}/{day[5:7]}/{day}/revisions/{report["revision_id"]}'
    return output_folder(store(request), 'reports', relative, open_folder=True)


@app.get('/api/reports/{report_date}/export')
def export(request: Request, report_date: str, format: str = Query('markdown', pattern='^(pdf|markdown|json|manifest)$'), revision: str | None = None):
    item = get_report(request, report_date, revision)
    if format == 'pdf':
        from .report_pdf import export_pdf
        from .documents.templates import DocumentError
        try:
            value = export_pdf(store(request), report_date, item['revision_id'])
        except DocumentError as exc:
            raise HTTPException(exc.status_code, str(exc))
        return Response(value, media_type='application/pdf', headers={
            'Content-Disposition': f'attachment; filename="{report_date}-briefing.pdf"'})
    value = item['markdown'] if format == 'markdown' else dumps(item['manifest'] if format == 'manifest' else item)
    ext = 'md' if format == 'markdown' else 'json'
    return Response(value, media_type='text/markdown; charset=utf-8' if ext == 'md' else 'application/json', headers={'Content-Disposition': f'attachment; filename="{report_date}-{format}.{ext}"'})


@app.get('/api/reports/{report_date}/selection')
def report_selection(request: Request, report_date: str, revision: str | None = None):
    from .report_selection import report_diagnostics
    return report_diagnostics(store(request), get_report(request, report_date, revision))


@app.get('/api/reports/{report_date}')
def get_report(request: Request, report_date: str, revision: str | None = None):
    validate_date(report_date)
    item = store(request).report(report_date, revision)
    if item is None:
        raise HTTPException(404, '该日期尚无报告')
    return item


def taxonomy():
    data = config()['taxonomy']
    # Accept registry's grouped or direct axes shape.
    return {**data, **data.get('axes', {})}


@app.get('/api/taxonomy')
def get_taxonomy():
    return taxonomy()


@app.get('/api/papers')
def papers(request: Request, q: str = '', domain: str = '', task: str = '', method: str = '', reading_status: str = '',
           venue: str = '', source: str = '', year: str = '', track: str = '', openness: str = '', input: str = '', output: str = '',
           duplex: str = '', runtime_av_only: str = '', capability: str = '', trash: bool = False, untagged: bool = False,
           selection: str = '', page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    filters = {key: value for key, value in locals().items() if key != 'request'}
    try:
        return query_papers(store(request), filters, taxonomy())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.get('/api/paper-filters')
def paper_filter_options(request: Request, trash: bool = False):
    return filter_options(store(request), trash, taxonomy())



@app.get('/api/papers/{pid}')
def get_paper(request: Request, pid: str):
    paper = store(request).paper(pid)
    if not paper:
        raise HTTPException(404, '论文不存在')
    return paper


@app.patch('/api/papers/{pid}/annotation')
def annotation(request: Request, pid: str, payload: AnnotationRequest):
    update = payload.model_dump(exclude_none=True)
    registry = taxonomy()
    for axis, tags in (update.get('manual_tags') or {}).items():
        if axis not in ('domain', 'task', 'method') or not isinstance(tags, list):
            raise HTTPException(422, '不支持的标签轴')
        allowed = {t['id'] for t in registry.get(axis, [])}
        if not set(tags).issubset(allowed):
            raise HTTPException(422, '标签不在受控词表中')
    try:
        return store(request).annotation(pid, update)
    except KeyError:
        raise HTTPException(404, '论文不存在')


@app.post('/api/papers/{pid}/read', response_model=JobCreationResponse)
def read_paper(request: Request, pid: str, payload: ReadingRequest):
    paper = store(request).paper(pid, detail=False)
    if paper and paper.get('in_trash'):
        raise HTTPException(409, '请先从回收站恢复这篇论文。')
    return create(request, JobRequest(kind='reading', paper_id=pid, idempotency_key=payload.idempotency_key))


@app.get('/api/sources')
def sources(request: Request):
    with store(request).connect() as db:
        rows = db.execute('SELECT * FROM source_checks ORDER BY id DESC').fetchall()
        checks = db.execute('SELECT * FROM source_checkpoints').fetchall()
    unique = {}
    for row in rows:
        unique.setdefault(row['source'] + '|' + row['query'], decode(row['payload']))
    return {'items': list(unique.values()), 'registry': effective_config(store(request), config())['sources'], 'checkpoints': {r['key']: decode(r['payload']) for r in checks}}


DEFAULT_VIEWS = [
    {'name': '音视频全双工＋记忆＋主动提醒', 'filters': {'domain': 'audiovisual_streaming', 'method': 'memory_retrieval', 'task': 'proactive_reminder', 'duplex': 'audio_visual'}},
    {'name': '推理仅需音视频', 'filters': {'runtime_av_only': 'true'}},
]


@app.get('/api/settings')
def get_settings(request: Request):
    cfg = effective_config(store(request), config())
    saved = store(request).preferences()
    # Source config is declarative and contains no secrets. Env credentials never leave analysis.status.
    return {'preferences': daily_preferences(cfg['preferences'], saved.get('preferences', {})), 'model': analysis.status(),
            'sources': cfg['sources'], 'queries': cfg['queries'], 'saved_views': saved.get('saved_views', DEFAULT_VIEWS), 'ranges': BUDGET_RANGES}


@app.patch('/api/settings')
def settings(request: Request, payload: SettingsRequest):
    update = payload.model_dump(exclude_none=True)
    for key, value in update.get('preferences', {}).items():
        if key == 'auto_document_outputs' and type(value) is bool:
            continue
        bounds = BUDGET_RANGES.get(key)
        if not bounds or type(value) is not int or value < bounds[0] or (bounds[1] is not None and value > bounds[1]):
            raise HTTPException(422, f'预算字段或范围无效：{key}')
    with store(request).connect(True) as db:
        for key, value in update.items():
            if key == 'preferences':
                old = db.execute('SELECT payload FROM settings WHERE key=?', (key,)).fetchone()
                value = {**(decode(old['payload']) if old else {}), **value}
                effective = daily_preferences(config().get('preferences', {}), value)
                if 'deep_read_limit' in update['preferences'] and update['preferences']['deep_read_limit'] > effective['report_limit']:
                    raise HTTPException(422, '精读篇数不能超过日报推荐篇数；精读论文包含在日报推荐中。')
                if 'report_limit' in update['preferences'] and value.get('deep_read_limit', 2) > effective['report_limit']:
                    value['deep_read_limit'] = effective['deep_read_limit']
            db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET payload=excluded.payload', (key, dumps(value)))
    return get_settings(request)


@app.get('/{path:path}', include_in_schema=False)
def frontend(path: str):
    if path.startswith('api/'):
        raise HTTPException(404, '接口不存在')
    dist = (ROOT / 'frontend' / 'dist').resolve()
    candidate = (dist / path).resolve()
    if not candidate.is_relative_to(dist):
        raise HTTPException(403, '非法路径')
    if candidate.is_file():
        return FileResponse(candidate)
    if not (dist / 'index.html').exists():
        return JSONResponse({'detail': '前端尚未构建。请执行 npm.cmd run build（frontend 目录）。'}, status_code=503)
    return FileResponse(dist / 'index.html')
