from typing import Literal
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import templates
from .service import get_document, list_documents
from .render import engine_status
from ..file_locations import OpenFolderRequest, output_folder
from .queue import enqueue, waiting
from ..reading_queue import list_readings, require_reading
import re

router = APIRouter(tags=['documents'])
Kind = Literal['explanation', 'translation', 'slides']


class Layout(BaseModel):
    model_config = ConfigDict(extra='forbid')
    font_size: Literal[10, 11, 12] = 11
    accent: Literal['blue', 'green', 'slate'] = 'blue'
    aspect_ratio: Literal['169', '43'] = '169'
    show_outline: StrictBool = True
    bilingual: StrictBool = False


class CreateTemplate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=60)
    kind: Kind
    prompt: str = Field(min_length=1, max_length=12000)
    layout: Layout = Field(default_factory=Layout)
    description: str = Field(default='', max_length=240)


class UpdateTemplate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=60)
    prompt: str = Field(min_length=1, max_length=12000)
    expected_version: int = Field(ge=1, strict=True)
    layout: Layout | None = None
    description: str | None = Field(default=None, max_length=240)


class Binding(BaseModel):
    model_config = ConfigDict(extra='forbid')
    template_id: str = Field(min_length=1, max_length=100)
    version: int = Field(ge=1, strict=True)
    confirmed: StrictBool


class Generate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Kind
    template_id: str | None = Field(default=None, max_length=100)
    template_version: int | None = Field(default=None, ge=1, strict=True)
    idempotency_key: str = Field(min_length=8, max_length=160, pattern=r'^[A-Za-z0-9_.:-]+$')


class GenerateReport(BaseModel):
    model_config = ConfigDict(extra='forbid')
    paper_ids: list[str] = Field(min_length=1, max_length=23)
    kinds: list[Kind] = Field(default=['explanation', 'translation', 'slides'], min_length=1, max_length=3)


def call(request, function, *args, **kwargs):
    try:
        return function(request.app.state.store, *args, **kwargs)
    except templates.DocumentError as exc:
        raise HTTPException(exc.status_code, str(exc)) from None


@router.get('/api/document-templates')
def catalog(request: Request):
    return {**call(request, templates.catalog), 'engine_status': engine_status()}


@router.post('/api/document-templates', status_code=201)
def create(request: Request, payload: CreateTemplate):
    return call(request, templates.create, **payload.model_dump())


@router.put('/api/document-templates/bindings/{kind}')
def bind(request: Request, kind: Kind, payload: Binding):
    return call(request, templates.bind, kind, **payload.model_dump())


@router.get('/api/document-templates/{template_id}')
def get_template(request: Request, template_id: str, version: int | None = Query(None, ge=1)):
    # Explicit kind check belongs to creation; detail lookup accepts the stored kind.
    templates.ensure(request.app.state.store)
    with request.app.state.store.connect() as db:
        try:
            return templates._revision(db, template_id, version)
        except templates.DocumentError as exc:
            raise HTTPException(exc.status_code, str(exc)) from None


@router.put('/api/document-templates/{template_id}')
def update(request: Request, template_id: str, payload: UpdateTemplate):
    return call(request, templates.update, template_id, **payload.model_dump())


@router.delete('/api/document-templates/{template_id}')
def delete(request: Request, template_id: str):
    return call(request, templates.delete, template_id)


@router.get('/api/papers/{paper_id}/documents')
def documents(request: Request, paper_id: str):
    # Artifacts remain queryable after the original paper is moved/purged.
    result = call(request, list_documents, paper_id)
    with request.app.state.store.connect() as db:
        states = {row['id']: dict(row) for row in db.execute('SELECT j.id,j.status,h.purged_at FROM jobs j LEFT JOIN task_history h ON h.job_id=j.id WHERE j.paper_id=?', (paper_id,))}
    for item in result['items']:
        state = states.get(item['job_id'], {})
        item['job_status'] = state.get('status')
        item['job_purged'] = bool(state.get('purged_at'))
    result['items'] += [item for item in waiting(request.app.state.store) if item['paper_id'] == paper_id]
    return result


@router.get('/api/documents')
def all_documents(request: Request, report_date: str | None = None):
    store = request.app.state.store
    with store.connect() as db:
        papers = {r['id']: r['title'] for r in db.execute('SELECT id,title FROM papers')}
        jobs = {r['id']: dict(r) for r in db.execute('SELECT j.id,j.report_date,j.status,j.stage,h.purged_at FROM jobs j LEFT JOIN task_history h ON h.job_id=j.id')}
        ids = [r['paper_id'] for r in db.execute('SELECT DISTINCT paper_id FROM document_artifacts UNION SELECT DISTINCT paper_id FROM document_tasks').fetchall()]
        generated = {}
        for row in db.execute("SELECT paper_id,kind FROM document_artifacts WHERE json_extract(payload,'$.files.pdf') IS NOT NULL"):
            generated.setdefault(row['paper_id'], set()).add(row['kind'])
    items = []
    for pid in ids:
        for item in list_documents(store, pid)['items']:
            job = jobs.get(item['job_id'], {})
            if report_date and job.get('report_date') != report_date:
                continue
            items.append({**item, 'paper_title': papers.get(pid, '已归档论文'), 'report_date': job.get('report_date'),
                          'job_status': job.get('status'), 'job_purged': bool(job.get('purged_at')), 'stage': job.get('stage')})
    items += [item for item in waiting(store) if not report_date or item['report_date'] == report_date]
    readings = [{**row, 'generated_kinds': sorted(generated.get(row['paper_id'], set()))} for row in list_readings(store)]
    return {'items': sorted(items, key=lambda item: item.get('created_at', ''), reverse=True), 'readings': readings, 'engine_status': engine_status()}


@router.post('/api/reports/{day}/documents', status_code=202)
def generate_report_documents(request: Request, day: str, payload: GenerateReport):
    raise HTTPException(409, '日报只做粗读汇总。请在论文库选择精读，再生成文档。')


@router.post('/api/document-queue/{queue_id}/cancel')
def cancel_waiting(request: Request, queue_id: str):
    with request.app.state.store.connect(True) as db:
        row = db.execute('SELECT q.job_id,j.status FROM document_queue q LEFT JOIN jobs j ON j.id=q.job_id WHERE q.id=?', (queue_id,)).fetchone()
        if not row:
            raise HTTPException(404, '排队文档不存在。')
        if row['status'] == 'running':
            raise HTTPException(409, '文档已开始处理，请在任务记录中取消。')
        from ..settings import now
        db.execute('UPDATE document_queue SET cancelled_at=? WHERE id=?', (now(), queue_id))
        if row['status'] == 'queued':
            db.execute("UPDATE jobs SET status='cancelled',cancel_requested=1,finished_at=?,updated_at=? WHERE id=?", (now(), now(), row['job_id']))
    return {'cancelled': True}


@router.post('/api/papers/{paper_id}/documents')
def generate(request: Request, paper_id: str, payload: Generate):
    selected = call(request, templates.snapshot, payload.kind, payload.template_id, payload.template_version)
    require_reading(request.app.state.store, request.app.state.store.paper(paper_id))
    payload = payload.model_copy(update={'template_id': selected['id'], 'template_version': selected['version']})
    hook = getattr(request.app.state, 'create_document_job', None)
    if hook is None:
        raise HTTPException(503, '文档任务创建入口尚未就绪。')
    return hook(request, paper_id, payload)


@router.post('/api/papers/{paper_id}/documents/queue', status_code=202)
def queue_paper_document(request: Request, paper_id: str, payload: Generate):
    paper = request.app.state.store.paper(paper_id)
    if not paper:
        raise HTTPException(404, '论文不存在。')
    require_reading(request.app.state.store, paper)
    if payload.template_id or payload.template_version:
        raise HTTPException(422, '排队生成使用当前已绑定文档模板，请在设置中修改。')
    from ..settings import today
    return call(request, enqueue, today(), [paper], [payload.kind], restart_cancelled=True)


@router.get('/api/documents/{document_id}/download')
def download(request: Request, document_id: str, format: Literal['pdf', 'tex', 'source', 'manifest'] = 'pdf'):
    item = call(request, get_document, document_id)
    relative = item.get('files', {}).get(format)
    if not relative:
        raise HTTPException(409, '此格式尚未生成，不能下载未完成文件。')
    root = request.app.state.store.root.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root / 'documents') or not path.is_file():
        raise HTTPException(404, '文档文件不存在。')
    with request.app.state.store.connect() as db:
        row = db.execute('SELECT title FROM papers WHERE id=?', (item['paper_id'],)).fetchone()
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', row['title'] if row else '论文')[:65].strip(' .')
    purpose = {'explanation': '解读', 'translation': '译文', 'slides': '演示稿'}.get(item['kind'], '文档')
    filename = f'{title}-{purpose}{"-源码" if format == "source" else ""}{path.suffix}'
    return FileResponse(path, media_type={'pdf': 'application/pdf', 'tex': 'application/x-tex', 'source': 'application/zip', 'manifest': 'application/json'}[format], filename=filename)


def document_folder(request, document_id, open_folder=False):
    item = call(request, get_document, document_id)
    relative = next(iter(item.get('files', {}).values()), None)
    if not relative:
        raise HTTPException(409, '这份文档尚未生成文件；请查看生成状态和失败原因。')
    return output_folder(request.app.state.store, 'documents', str(Path(relative).parent), open_folder=open_folder)


@router.get('/api/documents/{document_id}/location')
def location(request: Request, document_id: str):
    return document_folder(request, document_id)


@router.post('/api/documents/{document_id}/open-folder')
def open_document_folder(request: Request, document_id: str, payload: OpenFolderRequest):
    return document_folder(request, document_id, True)
