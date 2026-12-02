"""Save a user's PDF first, then enrich its metadata and produce a coarse review."""
from __future__ import annotations

import hashlib
import io
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pypdf import PdfReader

from . import analysis, prompt_analysis, prompt_templates
from .preferences import daily_preferences
from .research_plan import get_plan
from .paper_metadata import enrich
from .settings import config, today

router = APIRouter(prefix='/api/papers', tags=['paper-imports'])
LIMIT = 50 * 1024 * 1024


def pdf_path(root, digest):
    if not re.fullmatch(r'[a-f0-9]{64}', str(digest)):
        raise ValueError('上传 PDF 标识无效。')
    root = Path(root).resolve()
    path = root / 'uploaded-papers' / (digest + '.pdf')
    if not path.resolve().is_relative_to(root):
        raise ValueError('上传 PDF 路径无效。')
    return path


@router.post('/upload', status_code=202)
async def upload(request: Request, filename: str = Query(..., min_length=1, max_length=240)):
    if Path(filename).suffix.lower() != '.pdf':
        raise HTTPException(422, '请选择论文 PDF 文件。')
    store = request.app.state.store
    folder = store.root / 'uploaded-papers'
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / (uuid.uuid4().hex + '.tmp')
    digest = hashlib.sha256()
    size = 0
    prefix = b''
    try:
        with temporary.open('wb') as stream:
            async for chunk in request.stream():
                size += len(chunk)
                if size > LIMIT:
                    raise HTTPException(413, '单篇论文最多 50 MB。')
                prefix = (prefix + chunk)[:5]
                digest.update(chunk)
                stream.write(chunk)
        if not size or prefix != b'%PDF-':
            raise HTTPException(422, '文件为空或不是有效的 PDF。')
        sha = digest.hexdigest()
        key = 'upload-' + sha
        with store.connect() as db:
            old = db.execute("SELECT j.id,j.paper_id,j.status,h.deleted_at,h.purged_at FROM jobs j "
                "LEFT JOIN task_history h ON h.job_id=j.id "
                "WHERE j.idempotency_key=? OR j.idempotency_key LIKE ? "
                "ORDER BY j.created_at DESC,j.rowid DESC LIMIT 1", (key, key + '-%')).fetchone()
            if old:
                paper = store.paper(old['paper_id'], db, detail=False) if old['paper_id'] else None
                if paper and paper.get('in_trash'):
                    raise HTTPException(409, '这篇论文已在回收站，请先恢复。')
                hidden = old['deleted_at'] or old['purged_at']
                if not hidden and (old['status'] in ('queued', 'running') or (old['status'] == 'completed' and paper and paper.get('library_state') == 'reviewed' and paper.get('coarse_review', {}).get('job_id') == old['id'] and paper.get('metadata_lookup', {}).get('version') == 1)):
                    return {'job_id': old['id'], 'paper_id': old['paper_id'], 'reused': True}
                # A deleted/failed attempt is history, not a permanent ban on
                # this file. Keep it untouched and deduplicate the next attempt
                # by its predecessor, including concurrent resubmissions.
                key += '-' + old['id']
        target = pdf_path(store.root, sha)
        try:
            local = metadata(temporary, filename)
        except Exception as exc:
            raise HTTPException(422, str(exc)[:250] if isinstance(exc, ValueError) else '无法读取这份 PDF，请检查文件是否完整。') from None
        temporary.replace(target)
        try:
            job, reused, _ = store.create_job({'kind': 'import', 'report_date': today(),
                'idempotency_key': key, 'upload_sha256': sha,
                'upload_filename': re.split(r'[/\\]', filename)[-1]})
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        paper = register_upload(store, sha, re.split(r'[/\\]', filename)[-1], local)
        with store.connect(True) as db:
            db.execute('UPDATE jobs SET paper_id=? WHERE id=?', (paper['id'], job['id']))
        return {'job_id': job['id'], 'paper_id': paper['id'], 'reused': reused}
    finally:
        temporary.unlink(missing_ok=True)


@router.get('/{pid}/pdf')
def original(request: Request, pid: str):
    store = request.app.state.store
    paper = store.paper(pid, detail=False)
    if not paper or paper.get('in_trash') or not paper.get('uploaded_pdf_sha256'):
        raise HTTPException(404, '上传的原文不存在。')
    path = pdf_path(store.root, paper['uploaded_pdf_sha256'])
    if not path.is_file():
        raise HTTPException(404, '上传的原文文件已不存在。')
    return FileResponse(path, media_type='application/pdf', filename=paper.get('upload_filename') or 'paper.pdf', content_disposition_type='inline')


@router.post('/{pid}/metadata', status_code=202)
def refresh_metadata(request: Request, pid: str):
    store = request.app.state.store
    paper = store.paper(pid, detail=False)
    if not paper or paper.get('in_trash') or not paper.get('uploaded_pdf_sha256'):
        raise HTTPException(404, '上传的论文不存在或已移入回收站。')
    sha = paper['uploaded_pdf_sha256']
    with store.connect() as db:
        row = db.execute("SELECT id FROM jobs WHERE kind='import' AND status IN ('queued','running') AND json_extract(request,'$.upload_sha256')=?", (sha,)).fetchone()
    if row:
        return {'job_id': row['id'], 'reused': True}
    job, reused, _ = store.create_job({'kind': 'import', 'report_date': today(),
        'idempotency_key': 'upload-' + sha + '-' + uuid.uuid4().hex,
        'upload_sha256': sha, 'upload_filename': paper.get('upload_filename') or 'paper.pdf'})
    return {'job_id': job['id'], 'reused': reused}


def register_upload(store, sha, filename, local=None):
    paper, _ = store.upsert_paper({**(local if local is not None else metadata(pdf_path(store.root, sha), filename)),
        'uploaded_pdf_sha256': sha, 'upload_filename': filename,
        'source': 'uploaded', 'url': '/api/papers/uploaded/' + sha,
        'venue_status': 'unknown'}, candidate=True, manual_upload=True)
    if not str(paper.get('url', '')).startswith('https://'):
        paper, _ = store.upsert_paper({**paper, 'url': '/api/papers/' + paper['id'] + '/pdf'})
    return paper


def metadata(path, filename):
    raw = path.read_bytes()
    reader = PdfReader(io.BytesIO(raw), strict=False)
    if reader.is_encrypted and not reader.decrypt(''):
        raise ValueError('PDF 已加密，请上传可读取的版本。')
    if not 1 <= len(reader.pages) <= 300:
        raise ValueError('支持 1–300 页的论文 PDF。')
    runs = []
    def visitor(value, _cm, _tm, _font, size):
        value = value.strip()
        if value and 8 <= len(value) <= 400 and 8 <= size <= 60:
            runs.append((size, value))
    first_page = reader.pages[0].extract_text(visitor_text=visitor) or ''
    text = first_page + '\n' + '\n'.join((page.extract_text() or '') for page in reader.pages[1:3])
    if len(text.strip()) < 100:
        raise ValueError('未能提取论文文字；扫描版请先完成 OCR 后再上传。')
    # Use the actual abstract when identifiable; otherwise label the excerpt
    # honestly rather than inventing a publisher abstract or publication date.
    match = re.search(r'(?:\babstract\b|摘\s*要)\s*[:：—\-]?\s*(.+?)(?=\n\s*(?:\d[.\s]*)?(?:introduction\b|引言|keywords\b|index terms\b|关键词)|\Z)', text, re.I | re.S)
    excerpt = match.group(1).strip() if match else text.strip()
    meta = reader.metadata or {}
    title = str(meta.get('/Title') or '').strip()
    title_origin = 'pdf_metadata'
    if not title or title.lower() in ('untitled', 'main', 'paper') or len(title) > 400:
        largest = max((size for size, _ in runs), default=0)
        heading = ' '.join(value for size, value in runs if size >= largest - .1)
        if largest >= 14 and 12 <= len(heading) <= 400:
            title, title_origin = heading, 'pdf_heading'
        else:
            title, title_origin = Path(filename).stem, 'filename'
    authors = [str(meta['/Author']).strip()] if meta.get('/Author') else []
    links = re.findall(r'https?://[^\s<>"{}]+', first_page)
    for page in reader.pages[:1]:
        annotations = page.get('/Annots') or []
        if hasattr(annotations, 'get_object'): annotations = annotations.get_object()
        for annotation in annotations:
            action = annotation.get_object().get('/A') or {}
            if hasattr(action, 'get_object'): action = action.get_object()
            if action.get('/URI'): links.append(str(action['/URI']))
    arxiv_ids = re.findall(r'(?:arXiv\s*:\s*|arxiv\.org/(?:abs|pdf)/)(\d{4}\.\d{4,5}(?:v\d+)?)', first_page, re.I)
    return {'title': title, 'authors': authors, 'abstract': excerpt[:6000],
            'abstract_origin': 'pdf_abstract' if match else 'pdf_opening_excerpt',
            'pdf_page_count': len(reader.pages), 'title_origin': title_origin,
            'pdf_identifiers': {'arxiv': list(dict.fromkeys(arxiv_ids)), 'links': links[:30]}}


def enrich_uploaded_reading(store, paper, cancelled, emit):
    """Repair pre-upgrade upload metadata when the user explicitly reads it."""
    if not paper.get('uploaded_pdf_sha256') or paper.get('metadata_lookup'):
        return paper
    local = metadata(pdf_path(store.root, paper['uploaded_pdf_sha256']), paper.get('upload_filename') or 'paper.pdf')
    candidate = {**paper, **{k: v for k, v in local.items() if not paper.get(k)}}
    updated, _ = store.upsert_paper({**candidate, **enrich(candidate, store.root, cancelled, emit)})
    return updated


def run_import(store, job, owner):
    from .reports import archive
    state = dict(job.get('checkpoint') or {})
    jid = job['id']
    cancelled = lambda: store.cancelled(jid, owner)
    emit = lambda message, data=None: store.emit(jid, message, data)

    def stage(name):
        analysis._check(cancelled)
        if not store.stage(jid, name, state, owner=owner):
            raise analysis.ReadingCancelled()

    try:
        current_preferences = daily_preferences(config().get('preferences', {}), store.preferences().get('preferences', {}))
        state.setdefault('preferences', current_preferences)
        state['preferences']['max_model_calls'] = current_preferences['max_model_calls']
        if state['preferences']['max_model_calls'] < 2:
            raise ValueError('上传粗读需要介绍和分类两次调用，请在常规设置中将模型调用上限设为至少 2。')
        state.setdefault('research_plan', get_plan(store))
        state.setdefault('research_plan_revision', state['research_plan']['revision'])
        if 'prompt_bindings' not in state:
            state['prompt_bindings'] = prompt_templates.snapshot_bindings(store)
            # Upload explicitly requests both coarse stages; keep the user's
            # chosen templates without altering their global enabled settings.
            for feature in ('screen', 'classify'):
                state['prompt_bindings'][feature]['enabled'] = True
        state.setdefault('prompt_runs', [])
        stage('读取上传 PDF')
        if 'paper_id' not in state:
            sha = job['request']['upload_sha256']
            path = pdf_path(store.root, sha)
            if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
                raise ValueError('上传 PDF 校验失败，请重新上传。')
            existing = store.paper(job.get('paper_id')) if job.get('paper_id') else None
            local = existing if existing and existing.get('uploaded_pdf_sha256') == sha else None
            paper = register_upload(store, sha, job['request']['upload_filename'], local)
            if paper.get('in_trash'):
                raise ValueError('这篇论文已在回收站，请先恢复。')
            if not str(paper.get('url', '')).startswith('https://'):
                paper, _ = store.upsert_paper({**paper, 'url': '/api/papers/' + paper['id'] + '/pdf'})
            state['paper_id'] = paper['id']
            with store.connect(True) as db:
                db.execute('UPDATE jobs SET paper_id=? WHERE id=? AND owner=?', (paper['id'], jid, owner))
            stage('PDF 已读取')
        paper = store.paper(state['paper_id'])
        if not paper or paper.get('in_trash'):
            raise ValueError('上传的论文已删除，请先恢复。')
        if not state.get('metadata_enriched'):
            stage('补全论文来源')
            updates = enrich(paper, store.root, cancelled, emit)
            paper, _ = store.upsert_paper({**paper, **updates})
            state['metadata_enriched'] = True
            stage('来源补全已保存')
        for feature, name in (('screen', '论文粗读'), ('classify', '整理粗读标签')):
            stage(name)
            result = next((r for r in state['prompt_runs'] if r['feature'] == feature and r['status'] == 'completed'), None)
            if result is None:
                # Each explicit attempt honors the same configured call cap.
                used = sum(r.get('model_calls_actual', 0) for r in state['prompt_runs'])
                remaining = max(0, state['preferences']['max_model_calls'] - used)
                result = prompt_analysis.run_stage(feature, state['prompt_bindings'][feature], [paper],
                    store.root, remaining, cancelled, emit, state['research_plan'].get('topics', []))
                if result['status'] != 'completed' or not result.get('items'):
                    raise ValueError(result.get('reason') or 'AI 粗读未完成，请检查 API 设置后重试。')
                state['prompt_runs'].append(result)
                stage(name)
            item = result['items'][0]
            if item['paper_id'] != paper['id']:
                raise ValueError('粗读结果与上传论文不匹配。')
            paper.setdefault('ai_suggestions', {})[feature] = item
            if feature == 'screen':
                paper['relevance'] = {'score': item['score'], 'reason': item['reason'], 'method': 'model_candidate'}
            else:
                paper['tags'] = item['tags']
            paper, _ = store.upsert_paper(paper)
        # Deliberately keep manually chosen papers even when their research
        # relevance score is low. They still require a real saved coarse report.
        state.update(workflow='coarse', papers=[paper], coarse_review_target_ids=[paper['id']])
        stage('保存上传粗读')
        report = archive(store, {**job, 'checkpoint': state}, [paper], [], [])
        if not report.get('reviewed_count'):
            raise ValueError('上传粗读未保存任何论文，请重试；不能将空结果标记为完成。')
        stage('归档完成')
        store.finish(jid, report['status'], counts={'papers': 1, 'reviewed_count': report['reviewed_count']}, owner=owner)
    except (analysis.ReadingCancelled, InterruptedError):
        store.finish(jid, 'cancelled', owner=owner)
    except Exception as exc:
        store.finish(jid, 'failed', error=str(exc)[:500], owner=owner)
