"""User PDFs enter the library only after a saved, controlled coarse review."""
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
        with store.connect() as db:
            old = db.execute('SELECT id,paper_id FROM jobs WHERE idempotency_key=?', ('upload-' + sha,)).fetchone()
            if old:
                paper = store.paper(old['paper_id'], db, detail=False) if old['paper_id'] else None
                if paper and paper.get('in_trash'):
                    raise HTTPException(409, '这篇论文已在回收站，请先恢复。')
                hidden = db.execute('SELECT 1 FROM task_history WHERE job_id=? AND (deleted_at IS NOT NULL OR purged_at IS NOT NULL)', (old['id'],)).fetchone()
                if hidden:
                    raise HTTPException(409, '这份 PDF 的上传任务已删除，请先恢复该任务。')
                return {'job_id': old['id'], 'paper_id': old['paper_id'], 'reused': True}
        target = pdf_path(store.root, sha)
        temporary.replace(target)
        try:
            job, reused, _ = store.create_job({'kind': 'import', 'report_date': today(),
                'idempotency_key': 'upload-' + sha, 'upload_sha256': sha,
                'upload_filename': re.split(r'[/\\]', filename)[-1]})
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {'job_id': job['id'], 'paper_id': job.get('paper_id'), 'reused': reused}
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


def metadata(path, filename):
    raw = path.read_bytes()
    reader = PdfReader(io.BytesIO(raw), strict=False)
    if reader.is_encrypted and not reader.decrypt(''):
        raise ValueError('PDF 已加密，请上传可读取的版本。')
    if not 1 <= len(reader.pages) <= 300:
        raise ValueError('支持 1–300 页的论文 PDF。')
    text = '\n'.join((page.extract_text() or '') for page in reader.pages[:3])
    if len(text.strip()) < 100:
        raise ValueError('未能提取论文文字；扫描版请先完成 OCR 后再上传。')
    # Use the actual abstract when identifiable; otherwise label the excerpt
    # honestly rather than inventing a publisher abstract or publication date.
    match = re.search(r'(?:\babstract\b|摘\s*要)\s*[:：—\-]?\s*(.+?)(?=\n\s*(?:\d[.\s]*)?(?:introduction\b|引言|keywords\b|index terms\b|关键词)|\Z)', text, re.I | re.S)
    excerpt = match.group(1).strip() if match else text.strip()
    meta = reader.metadata or {}
    title = str(meta.get('/Title') or '').strip()
    if not title or title.lower() in ('untitled', 'main', 'paper') or len(title) > 400:
        title = Path(filename).stem
    authors = [str(meta['/Author']).strip()] if meta.get('/Author') else []
    return {'title': title, 'authors': authors, 'abstract': excerpt[:6000],
            'abstract_origin': 'pdf_abstract' if match else 'pdf_opening_excerpt',
            'pdf_page_count': len(reader.pages)}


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
            paper, _ = store.upsert_paper({**metadata(path, job['request']['upload_filename']),
                'uploaded_pdf_sha256': sha, 'upload_filename': job['request']['upload_filename'],
                'source': 'uploaded', 'url': '/api/papers/uploaded/' + sha,
                'venue_status': 'unknown', 'tags': {'domain': [], 'task': [], 'method': []}}, candidate=True)
            if paper.get('in_trash'):
                raise ValueError('这篇论文已在回收站，请先恢复。')
            paper, _ = store.upsert_paper({**paper, 'url': '/api/papers/' + paper['id'] + '/pdf'})
            state['paper_id'] = paper['id']
            with store.connect(True) as db:
                db.execute('UPDATE jobs SET paper_id=? WHERE id=? AND owner=?', (paper['id'], jid, owner))
            stage('PDF 已读取')
        paper = store.paper(state['paper_id'])
        if not paper or paper.get('in_trash'):
            raise ValueError('上传的论文已删除，请先恢复。')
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
        stage('归档完成')
        store.finish(jid, report['status'], counts={'papers': 1, 'reviewed_count': report['reviewed_count']}, owner=owner)
    except analysis.ReadingCancelled:
        store.finish(jid, 'cancelled', owner=owner)
    except Exception as exc:
        store.finish(jid, 'failed', error=str(exc)[:500], owner=owner)
