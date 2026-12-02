"""Local PDFs follow real upload, admission, provenance and reading boundaries."""
import io

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from backend.app import analysis, paper_imports, pipeline, prompt_analysis, reading_queue
from tests.test_archive_retention import archive_app, candidate
from tests.test_manual_reading import complete_reading


@pytest.fixture(autouse=True)
def offline_metadata(monkeypatch):
    monkeypatch.setattr(paper_imports, 'enrich', lambda *_args: {'metadata_lookup': {'version': 1, 'status': 'not_found'}})


def pdf(title='Synthetic uploaded research', blank=False):
    writer = PdfWriter()
    page = writer.add_blank_page(width=600, height=800)
    writer.add_metadata({'/Title': title, '/Author': 'Synthetic Author'})
    if not blank:
        font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
        stream = DecodedStreamObject()
        text = 'Abstract: We study streaming video perception with memory retrieval. ' * 70
        stream.set_data(('BT /F1 10 Tf 20 700 Td (' + text + ') Tj ET').encode())
        page[NameObject('/Contents')] = writer._add_object(stream)
    result = io.BytesIO(); writer.write(result)
    return result.getvalue()


def upload(h, content=None, filename='paper.pdf'):
    response = h.client.post('/api/papers/upload', params={'filename': filename}, content=content or pdf(), headers={'Content-Type': 'application/pdf'})
    assert response.status_code == 202, response.text
    return response.json()


def run(h):
    job = h.store.claim('upload-test')
    assert job
    pipeline.run(h.store, job, 'upload-test')
    return h.store.job(job['id'])


@pytest.fixture
def coarse(monkeypatch):
    calls = []
    def stage(feature, binding, papers, _root, remaining, cancelled, emit, scope):
        assert binding['enabled'] and remaining > 0
        assert not cancelled()
        calls.append(feature)
        paper = papers[0]
        item = {'paper_id': paper['id'], 'quote': 'streaming video perception'}
        if feature == 'screen':
            item.update(overview='通过记忆检索研究流式视频感知。', keywords=['流式视频', '记忆检索'], score=0, reason='Synthetic low relevance must not reject a manually uploaded paper.')
        else:
            item['tags'] = {'domain': ['video_streaming'], 'task': ['continuous_perception'], 'method': ['memory_retrieval']}
        return {'feature': feature, 'status': 'completed', 'items': [item], 'model_calls_actual': 1, 'reason': ''}
    monkeypatch.setattr(prompt_analysis, 'run_stage', stage)
    return calls


def test_upload_review_provenance_original_and_manual_reading(archive_app, coarse, monkeypatch):
    h = archive_app; raw = pdf(); result = upload(h, raw)
    initial = h.client.get('/api/papers?source=uploaded').json()['items']
    assert len(initial) == 1 and initial[0]['id'] == result['paper_id']
    assert initial[0]['library_state'] == 'uploaded' and not initial[0].get('coarse_review')
    job = run(h)
    assert job['status'] == 'completed', job.get('error')
    assert coarse == ['screen', 'classify']
    paper = h.client.get('/api/papers?source=uploaded').json()['items'][0]
    assert paper['source'] == 'uploaded' and paper['tags']['domain'] == ['video_streaming']
    assert paper['coarse_review']['job_id'] == result['job_id']
    assert paper['coarse_review']['report_kind'] == 'import'
    assert h.store.report(job['report_date']) is None
    assert h.client.get('/api/status').json()['latest_report'] is None
    report = h.client.get('/api/history-reports/' + job['id']).json()
    assert report['report_kind'] == 'import' and report['reviewed_count'] == 1
    assert report['reviewed_items'][0]['id'] == paper['id']
    assert h.client.get('/api/task-history?kind=import').json()['total'] == 1
    assert h.client.get('/api/papers/' + paper['id'] + '/pdf').content == raw
    assert h.client.get('/api/document-library?kind=coarse').json()['total'] == 1
    monkeypatch.setattr(analysis, '_download', lambda *_: pytest.fail('Uploaded full text must never be downloaded'))
    extracted = analysis._extract(paper, h.store.root / 'papers' / paper['id'], lambda: False)
    assert 'streaming video' in extracted['units'][0]['text']
    assert extracted['source_url'] == '/api/papers/' + paper['id'] + '/pdf'
    assert not h.store.paper(paper['id'])['readings']
    response = h.client.post('/api/reading-queue', json={'paper_ids': [paper['id']], 'document_kinds': []})
    assert response.status_code == 202
    monkeypatch.setattr(analysis, 'read_paper', complete_reading)
    reading_queue.dispatch(h.store)
    assert run(h)['status'] == 'completed'


def test_reupload_deduplicates_and_uploads_queue_behind_running_daily(archive_app, coarse):
    h = archive_app
    daily = h.client.post('/api/jobs', json={'kind': 'daily', 'report_date': '2026-11-25', 'idempotency_key': 'synthetic-daily-before-uploads'}).json()
    first = upload(h)
    duplicate = upload(h, filename='renamed.pdf')
    assert duplicate['reused'] and duplicate['job_id'] == first['job_id']
    second = upload(h, pdf('Second synthetic paper'))
    assert second['job_id'] != first['job_id']
    assert h.store.claim('daily')['id'] == daily['job_id']
    h.store.finish(daily['job_id'], 'cancelled')
    assert run(h)['status'] == 'completed'
    assert run(h)['status'] == 'completed'
    assert h.client.get('/api/papers?source=uploaded').json()['total'] == 2


def test_failed_classification_keeps_upload_and_retry_reuses_screen(archive_app, coarse, monkeypatch):
    h = archive_app
    original = prompt_analysis.run_stage
    def fail(feature, *args):
        return {'feature': feature, 'status': 'failed', 'reason': 'Synthetic API failure', 'items': []} if feature == 'classify' else original(feature, *args)
    monkeypatch.setattr(prompt_analysis, 'run_stage', fail)
    result = upload(h)
    job = run(h)
    assert job['status'] == 'failed' and 'Synthetic API failure' in job['error']
    assert h.client.get('/api/papers?source=uploaded').json()['total'] == 1
    assert h.client.get('/api/document-library').json()['total'] == 0
    monkeypatch.setattr(prompt_analysis, 'run_stage', original)
    assert h.client.post('/api/jobs/' + result['job_id'] + '/retry').status_code == 200
    assert run(h)['status'] == 'completed'
    assert coarse == ['screen', 'classify']


def test_invalid_scanned_and_oversize_uploads_are_actionable(archive_app, monkeypatch):
    h = archive_app
    assert h.client.post('/api/papers/upload?filename=x.pdf', content=b'not a pdf').status_code == 422
    assert h.client.post('/api/papers/upload?filename=x.txt', content=b'abc').status_code == 422
    monkeypatch.setattr(paper_imports, 'LIMIT', 10)
    assert h.client.post('/api/papers/upload?filename=x.pdf', content=b'%PDF-' + b'0' * 20).status_code == 413
    monkeypatch.setattr(paper_imports, 'LIMIT', 50 * 1024 * 1024)
    scanned = h.client.post('/api/papers/upload?filename=scanned.pdf', content=pdf(blank=True))
    assert scanned.status_code == 422 and 'OCR' in scanned.text
    assert h.client.get('/api/papers').json()['total'] == 0
    assert not list((h.store.root / 'uploaded-papers').glob('*.tmp'))


@pytest.mark.parametrize('deleted', ['trash', 'purge', None])
def test_failed_upload_can_be_resubmitted_without_restoring_old_task(archive_app, coarse, monkeypatch, deleted):
    h = archive_app
    original = prompt_analysis.run_stage
    def fail(feature, *args):
        return {'feature': feature, 'status': 'failed', 'reason': 'Synthetic failed classification', 'items': []} if feature == 'classify' else original(feature, *args)
    monkeypatch.setattr(prompt_analysis, 'run_stage', fail)
    first = upload(h)
    assert run(h)['status'] == 'failed'
    if deleted:
        for action in (['trash', 'purge'] if deleted == 'purge' else ['trash']):
            response = h.client.post('/api/task-history/batch', json={'ids': [first['job_id']], 'action': action, 'confirmed': True})
            assert response.status_code == 200, response.text
    monkeypatch.setattr(prompt_analysis, 'run_stage', original)
    second = upload(h)
    assert second['job_id'] != first['job_id'] and not second['reused']
    assert upload(h)['job_id'] == second['job_id']
    assert run(h)['status'] == 'completed'
    assert h.client.get('/api/papers?source=uploaded').json()['total'] == 1
    assert upload(h)['job_id'] == second['job_id']
    assert h.store.job(first['job_id'])['status'] == 'failed'
    if deleted:
        with h.store.connect() as db:
            old = db.execute('SELECT deleted_at,purged_at FROM task_history WHERE job_id=?', (first['job_id'],)).fetchone()
        assert old['deleted_at'] and bool(old['purged_at']) == (deleted == 'purge')


def test_import_does_not_replace_daily_report_and_original_is_verified(archive_app, coarse):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    before = h.store.report('2026-11-25')
    upload(h)
    assert run(h)['status'] == 'completed'
    assert h.store.report('2026-11-25') == before
    paper = h.client.get('/api/papers?source=uploaded').json()['items'][0]
    path = paper_imports.pdf_path(h.store.root, paper['uploaded_pdf_sha256'])
    path.write_bytes(b'changed')
    with pytest.raises(ValueError, match='校验失败'):
        analysis._extract(paper, h.store.root / 'papers' / paper['id'], lambda: False)
    with pytest.raises(ValueError):
        paper_imports.pdf_path(h.store.root, '../outside')


def test_online_identifier_enrichment_does_not_merge_away_uploaded_copy(archive_app, coarse, monkeypatch):
    h = archive_app
    existing, _ = h.store.upsert_paper(candidate(1))
    monkeypatch.setattr(paper_imports, 'enrich', lambda *_: {'arxiv_id': existing['arxiv_id'], 'title': existing['title'], 'metadata_lookup': {'version': 1, 'status': 'matched'}})
    upload(h)
    assert run(h)['status'] == 'completed'
    uploaded = h.client.get('/api/papers?source=uploaded').json()['items']
    assert len(uploaded) == 1 and uploaded[0]['id'] != existing['id']
    assert uploaded[0]['uploaded_pdf_sha256']
    assert h.store.paper(existing['id'])['source'] == existing['source']


def test_cancellation_during_source_lookup_is_cancelled_not_failed(archive_app, monkeypatch):
    def cancel(*_): raise InterruptedError('Synthetic cancellation')
    monkeypatch.setattr(paper_imports, 'enrich', cancel)
    upload(archive_app)
    assert run(archive_app)['status'] == 'cancelled'
    assert archive_app.client.get('/api/papers?source=uploaded').json()['total'] == 1


def test_purged_pdf_can_be_explicitly_reuploaded_and_produces_nonempty_report(archive_app, coarse):
    h = archive_app
    first = upload(h); assert run(h)['status'] == 'completed'
    pid = h.client.get('/api/papers?source=uploaded').json()['items'][0]['id']
    for action in ('trash', 'purge'):
        assert h.client.post('/api/papers/batch', json={'ids': [pid], 'action': action, 'confirmed': True}).status_code == 200
    second = upload(h)
    assert second['job_id'] != first['job_id']
    assert h.client.get('/api/papers?source=uploaded').json()['total'] == 1
    assert run(h)['status'] == 'completed'
    report = h.client.get('/api/history-reports/' + second['job_id']).json()
    assert report['reviewed_count'] == 1 and report['reviewed_items'][0]['id'] == pid
    with h.store.connect() as db:
        assert not db.execute('SELECT 1 FROM paper_purges WHERE paper_id=?', (pid,)).fetchone()


def test_upload_metadata_completion_preserves_source_version_and_reading_selection(archive_app, coarse):
    h = archive_app
    upload(h); assert run(h)['status'] == 'completed'
    paper = h.client.get('/api/papers?source=uploaded').json()['items'][0]
    response = h.client.post('/api/reading-queue', json={'paper_ids': [paper['id']], 'document_kinds': []})
    assert response.status_code == 202
    updated, event = h.store.upsert_paper({**paper, 'published': '2026-09-08', 'arxiv_id': '2609.08977', 'abstract': 'Verified online abstract replaces the PDF opening excerpt.'})
    assert updated['version_id'] == paper['version_id'] and event == 'unchanged'
    assert reading_queue.dispatch(h.store)
