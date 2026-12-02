"""Manage generated documents and imports without editing research snapshots."""
import mimetypes
import re
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .db import decode
from .settings import dumps, now
from .file_locations import output_folder, OpenFolderRequest

router = APIRouter(prefix='/api/document-library', tags=['document-library'])
LIMIT = 50 * 1024 * 1024
EXTENSIONS = {'.pdf', '.pptx', '.ppt', '.tex', '.zip', '.docx'}
CATALOG = """WITH files AS (
 SELECT 'coarse_'||r.revision_id AS id,'coarse' AS kind,
   CASE j.kind WHEN 'historical' THEN '历史回查' WHEN 'import' THEN COALESCE(json_extract(r.payload,'$.reviewed_items[0].title'),'上传论文')||' · 粗读' ELSE '每日汇报' END||' · '||r.report_date AS title,
   r.created_at,'.pdf' AS extension FROM reports r JOIN jobs j ON j.id=r.job_id
   WHERE COALESCE(json_extract(r.payload,'$.reviewed_count'),json_array_length(r.payload,'$.reviewed_items'),json_array_length(r.payload,'$.items'),0)>0
 UNION ALL
 SELECT 'deep_'||a.id,'deep',COALESCE(p.title,'已归档论文')||' · '||CASE a.kind WHEN 'translation' THEN '译文' WHEN 'slides' THEN '演示稿' ELSE '解读' END,a.created_at,'.pdf'
 FROM document_artifacts a LEFT JOIN papers p ON p.id=a.paper_id WHERE json_extract(a.payload,'$.files.pdf') IS NOT NULL
 UNION ALL
 SELECT id,'uploaded',title,created_at,json_extract(payload,'$.extension') FROM document_library WHERE kind='uploaded'
), catalog AS (
 SELECT f.id,f.kind,COALESCE(NULLIF(m.title,''),f.title) AS title,f.created_at,f.extension,
 COALESCE(m.revision,0) AS revision,m.deleted_at,m.purged_at
 FROM files f LEFT JOIN document_library m ON m.id=f.id
) """


def entry(db, ident, deleted=False):
    row = db.execute(CATALOG + 'SELECT * FROM catalog WHERE id=? AND purged_at IS NULL', (ident,)).fetchone()
    if not row or (row['deleted_at'] and not deleted):
        raise HTTPException(404, '文档不存在或已移入回收站。')
    return dict(row)


@router.get('')
def listing(request: Request, q: str = Query('', max_length=250), kind: str = Query('', pattern='^(|coarse|deep|uploaded)$'), trash: bool = False,
            page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), selection: Literal['', 'ids'] = ''):
    where = ' WHERE purged_at IS NULL AND deleted_at IS ' + ('NOT NULL' if trash else 'NULL')
    args = []
    if kind:
        where += ' AND kind=?'; args.append(kind)
    if q.strip():
        term = '%' + q.strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        where += " AND title LIKE ? ESCAPE '\\'"; args.append(term)
    with request.app.state.store.connect() as db:
        db.execute('BEGIN')
        total = db.execute(CATALOG + 'SELECT COUNT(*) FROM catalog' + where, args).fetchone()[0]
        if selection == 'ids':
            if total > 10000:
                raise HTTPException(422, '单次最多选择 10000 项，请缩小筛选范围。')
            rows = db.execute(CATALOG + 'SELECT id FROM catalog' + where + ' ORDER BY created_at DESC,id', args).fetchall()
            return {'ids': [row['id'] for row in rows], 'total': total}
        rows = db.execute(CATALOG + 'SELECT * FROM catalog' + where + ' ORDER BY created_at DESC,id LIMIT ? OFFSET ?', args + [page_size, (page - 1) * page_size]).fetchall()
    return {'items': [dict(row) for row in rows], 'total': total, 'page': page, 'page_size': page_size}


@router.post('/upload', status_code=201)
async def upload(request: Request, filename: str = Query(..., min_length=1, max_length=240)):
    extension = Path(filename).suffix.lower()
    if extension not in EXTENSIONS:
        raise HTTPException(422, '支持 PDF、PPT/PPTX、DOCX、TeX 和 ZIP 文件。')
    store = request.app.state.store
    ident = 'upload_' + uuid.uuid4().hex
    directory = store.root / 'documents' / 'imports' / ident
    directory.mkdir(parents=True)
    target = directory / ('content' + extension)
    size = 0; prefix = b''
    try:
        with target.open('wb') as stream:
            async for chunk in request.stream():
                size += len(chunk)
                if size > LIMIT:
                    raise HTTPException(413, '单个文件最多 50 MB。')
                prefix = (prefix + chunk)[:8]
                stream.write(chunk)
        if not size or (extension == '.pdf' and not prefix.startswith(b'%PDF-')):
            raise HTTPException(422, '文件为空或不是有效的 PDF 文件。')
        title = re.split(r'[/\\]', filename)[-1]
        payload = {'path': str(target.relative_to(store.root)), 'extension': extension}
        stamp = now()
        with store.connect(True) as db:
            db.execute('INSERT INTO document_library(id,kind,title,payload,created_at,updated_at) VALUES(?,?,?,?,?,?)', (ident, 'uploaded', title, dumps(payload), stamp, stamp))
            return entry(db, ident)
    except BaseException:
        target.unlink(missing_ok=True)
        directory.rmdir()
        raise


class Edit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1, max_length=240)
    expected_revision: int = Field(ge=0, strict=True)


class Action(BaseModel):
    model_config = ConfigDict(extra='forbid')
    confirmed: StrictBool


class BatchAction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ids: list[str] = Field(min_length=1, max_length=10000)
    action: Literal['trash', 'restore', 'purge']
    confirmed: StrictBool = False


@router.post('/batch')
def batch(request: Request, body: BatchAction):
    if body.action != 'restore' and not body.confirmed:
        raise HTTPException(422, '请确认要删除的文档。')
    ids = list(dict.fromkeys(body.ids))
    store = request.app.state.store
    staged = []
    try:
        with store.connect(True) as db:
            rows = db.execute(CATALOG + 'SELECT * FROM catalog WHERE purged_at IS NULL AND id IN (SELECT value FROM json_each(?))', (dumps(ids),)).fetchall()
            if len(rows) != len(ids):
                raise HTTPException(404, '部分文档已不存在，请刷新列表后重试。')
            if body.action == 'purge' and any(not row['deleted_at'] for row in rows):
                raise HTTPException(409, '永久删除只适用于回收站文档。')
            for row in rows:
                item = dict(row)
                if body.action == 'purge':
                    path = stored_file(store, db, item)
                    if path.exists():
                        temporary = path.with_name('.purge-' + uuid.uuid4().hex)
                        path.replace(temporary)
                        staged.append((path, temporary))
                save(db, item, **({'purged_at': now()} if body.action == 'purge' else {'deleted_at': None if body.action == 'restore' else now()}))
    except Exception as exc:
        for path, temporary in reversed(staged):
            temporary.replace(path)
        if isinstance(exc, OSError):
            raise HTTPException(409, '部分文件正在使用，关闭后再删除；本次未删除文档。') from None
        raise
    for _, temporary in staged:
        temporary.unlink(missing_ok=True)
    return {'updated': len(ids), 'action': body.action}


def save(db, item, **changes):
    stamp = now()
    db.execute('INSERT OR IGNORE INTO document_library(id,kind,created_at,updated_at) VALUES(?,?,?,?)', (item['id'], item['kind'], item['created_at'], stamp))
    for key, value in changes.items():
        assert key in ('title', 'deleted_at', 'purged_at')
        db.execute(f'UPDATE document_library SET {key}=? WHERE id=?', (value, item['id']))
    db.execute('UPDATE document_library SET revision=revision+1,updated_at=? WHERE id=?', (stamp, item['id']))


@router.patch('/{ident}')
def edit(request: Request, ident: str, body: Edit):
    if not body.title.strip() or any(ord(c) < 32 for c in body.title):
        raise HTTPException(422, '请填写单行文档名称。')
    with request.app.state.store.connect(True) as db:
        item = entry(db, ident)
        if item['revision'] != body.expected_revision:
            raise HTTPException(409, '文档已更新，请重新打开编辑。')
        save(db, item, title=body.title.strip())
        return entry(db, ident)


def stored_file(store, db, item):
    if item['kind'] == 'coarse':
        row = db.execute('SELECT report_date,job_id FROM reports WHERE revision_id=?', (item['id'].removeprefix('coarse_'),)).fetchone()
        job = db.execute('SELECT kind FROM jobs WHERE id=?', (row['job_id'],)).fetchone()
        folder = store.root / 'reports' / 'history' / row['job_id'] if job['kind'] in ('historical', 'import') else store.root / 'reports' / row['report_date'][:4] / row['report_date'][5:7] / row['report_date']
        return folder / 'revisions' / item['id'].removeprefix('coarse_') / 'report.pdf'
    table = 'document_artifacts' if item['kind'] == 'deep' else 'document_library'
    key = item['id'].removeprefix('deep_') if item['kind'] == 'deep' else item['id']
    data = decode(db.execute(f'SELECT payload FROM {table} WHERE id=?', (key,)).fetchone()['payload'])
    relative = data['files']['pdf'] if item['kind'] == 'deep' else data['path']
    path = (store.root / relative).resolve()
    if not path.is_relative_to((store.root / 'documents').resolve()):
        raise HTTPException(404, '文档路径无效。')
    return path


@router.delete('/{ident}')
def remove(request: Request, ident: str, body: Action, permanent: bool = False):
    if not body.confirmed:
        raise HTTPException(422, '请确认删除文档。')
    store = request.app.state.store
    with store.connect(True) as db:
        item = entry(db, ident, deleted=True)
        if permanent:
            if not item['deleted_at']:
                raise HTTPException(409, '请先将文档移入回收站。')
            path = stored_file(store, db, item)
            try:
                path.unlink(missing_ok=True)
            except OSError:
                raise HTTPException(409, '文件正在使用，关闭后再删除。') from None
            save(db, item, purged_at=now())
        else:
            save(db, item, deleted_at=now())
    return {'deleted': True}


@router.post('/{ident}/restore')
def restore(request: Request, ident: str):
    with request.app.state.store.connect(True) as db:
        item = entry(db, ident, deleted=True)
        save(db, item, deleted_at=None)
        return entry(db, ident)


@router.get('/{ident}/download')
def download(request: Request, ident: str):
    store = request.app.state.store
    with store.connect() as db:
        item = entry(db, ident)
        path = stored_file(store, db, item)
        if item['kind'] == 'coarse':
            source = db.execute('SELECT report_date,job_id FROM reports WHERE revision_id=?', (ident.removeprefix('coarse_'),)).fetchone()
            job = db.execute('SELECT kind FROM jobs WHERE id=?', (source['job_id'],)).fetchone()
    filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', item['title']).strip(' .') or '文档'
    if not filename.lower().endswith(item['extension']):
        filename += item['extension']
    if item['kind'] == 'coarse':
        from .report_pdf import export_pdf
        from .documents.templates import DocumentError
        from fastapi.responses import Response
        report = None
        if job['kind'] in ('historical', 'import'):
            from .history_reports import result
            report = result(store, source['job_id'])
        try:
            data = export_pdf(store, source['report_date'], ident.removeprefix('coarse_'), report=report)
        except DocumentError as exc:
            raise HTTPException(exc.status_code, str(exc)) from None
        from urllib.parse import quote
        return Response(data, media_type='application/pdf', headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(filename)})
    if not path.is_file():
        raise HTTPException(404, '文件不存在。')
    return FileResponse(path, filename=filename, media_type=mimetypes.guess_type(filename)[0] or 'application/octet-stream')


@router.post('/{ident}/open-folder')
def folder(request: Request, ident: str, body: OpenFolderRequest):
    store = request.app.state.store
    with store.connect() as db:
        item = entry(db, ident)
        path = stored_file(store, db, item)
        source = db.execute('SELECT payload,job_id FROM reports WHERE revision_id=?', (ident.removeprefix('coarse_'),)).fetchone() if item['kind'] == 'coarse' else None
        historical = source and db.execute('SELECT kind FROM jobs WHERE id=?', (source['job_id'],)).fetchone()['kind'] in ('historical', 'import')
    if source and not path.parent.is_dir():
        from .reports import materialize
        report = decode(source['payload'])
        if historical:
            report = {**report, 'report_kind': report.get('report_kind', 'historical')}
        materialize(store.root, report)
    return output_folder(store, 'reports' if item['kind'] == 'coarse' else 'documents', str(path.parent.relative_to(store.root)), open_folder=True)
