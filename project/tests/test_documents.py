"""Exercise document routes and worker with isolated data and synthetic content."""
import io
import json
import zipfile

from fastapi.testclient import TestClient
import pytest

from backend.app import analysis, main, model_config
from backend.app.db import Store
from backend.app.documents import render, service, templates


@pytest.fixture
def documents(tmp_path, monkeypatch):
    store = Store(tmp_path)
    monkeypatch.setattr(main, 'Store', lambda: store)
    with TestClient(main.app) as client:
        yield store, client


def source(number=1):
    return {'id': f'source-{number:03d}', 'heading': f'Method {number}', 'locator': f'Page {number}',
            'text': 'A synthetic source paragraph with enough characters to validate an exact quotation. ' * 2}


def result(s):
    return {'title': 'Synthetic method', 'paragraphs': [{'source_id': s['id'], 'text': '合成中文解读，用于验证输出链路以及引文校验，保持可追溯。' * 3}],
            'citations': [{'source_id': s['id'], 'quote': s['text'][:70]}], 'notes': ['Synthetic speaker note']}


def seed_reading(store, paper):
    """Document-only tests start after a synthetic successful full-text reading."""
    store.save_reading(paper['id'], {'status': 'completed', 'paper_version': paper.get('version'),
                       'paper_version_id': paper.get('version_id'), 'paper_id': paper['id'],
                       'reading_level': 'fulltext_partial', 'markdown': 'Synthetic completed reading fixture'})


def test_real_document_response_format_variations_preserve_content():
    s = source()
    s['text'] *= 4
    value = result(s)
    value['paragraphs'][0]['text'] *= 2
    value['paragraphs'][0]['citations'] = []
    value['paragraphs'].insert(0, {'source_id': s['id'], 'text': '温度为 0.2。'})
    value['citations'][0]['quote'] = s['text'][:300]
    original = [p['text'] for p in value['paragraphs']]
    actual = service.validate_result(value, s, 'translation')
    assert all(text in actual['paragraphs'][0]['text'] for text in original)
    assert actual['citations'][0]['quote'] == s['text'][:240]


def test_template_routes_versions_and_confirmed_binding(documents):
    store, client = documents
    response = client.get('/api/document-templates')
    assert response.status_code == 200
    catalog = response.json()
    assert set(catalog['bindings']) == {'explanation', 'translation', 'slides'}
    builtin = catalog['bindings']['translation']
    payload = {key: builtin[key] for key in ('name', 'kind', 'prompt', 'layout')}
    payload['name'] = 'Synthetic translation'
    payload['layout']['bilingual'] = True
    custom = client.post('/api/document-templates', json=payload).json()
    assert client.get('/api/document-templates').json()['bindings']['translation']['id'] == builtin['id']
    path = '/api/document-templates/bindings/translation'
    binding = {'template_id': custom['id'], 'version': 1, 'confirmed': False}
    assert client.put(path, json=binding).status_code == 422
    assert client.put(path, json={**binding, 'confirmed': True}).status_code == 200
    revised = client.put('/api/document-templates/' + custom['id'], json={'name': custom['name'], 'prompt': 'New instructions', 'expected_version': 1}).json()
    assert revised['version'] == 2
    bound = client.get('/api/document-templates').json()['bindings']['translation']
    assert bound['version'] == 1 and bound['layout']['bilingual']
    assert client.delete('/api/document-templates/' + custom['id']).status_code == 409
    assert client.put('/api/document-templates/' + builtin['id'], json={'name': 'x', 'prompt': 'x', 'expected_version': 1}).status_code == 409


@pytest.mark.parametrize('kind', ['explanation', 'translation', 'slides'])
@pytest.mark.parametrize('budget', [1, 2])
def test_real_routes_create_worker_task_and_downloads(documents, monkeypatch, kind, budget):
    store, client = documents
    paper, _ = store.upsert_paper({'title': 'Synthetic document test', 'authors': ['Fixture'], 'arxiv_id': '2611.12345', 'version': 'v1'})
    seed_reading(store, paper)
    sources = [source(1), source(2)]
    with store.connect(True) as db:
        db.execute('INSERT INTO settings VALUES(?,?)', ('preferences', json.dumps({'max_model_calls': budget})))
    monkeypatch.setattr(service, 'engine_status', lambda: {'available': True, 'message': 'Synthetic compiler'})
    monkeypatch.setattr(model_config, 'snapshot', lambda *_: model_config.Snapshot(mode='openai_compatible', base_url='https://synthetic.invalid/v1', model='synthetic-model', api_key='synthetic-document-key-never-real'))
    monkeypatch.setattr(analysis, '_extract', lambda *_: {'units': sources, 'gaps': [], 'source_url': 'https://example.org/synthetic'})
    calls = []
    def model(prompt, *_):
        calls.append(prompt)
        s = json.loads(prompt.split('\n输入资料:\n')[1])['source']
        return result(s), {}
    monkeypatch.setattr(analysis, '_call_api', model)
    def compile_fixture(folder, *_args, **_kwargs):
        (folder / 'document.pdf').write_bytes(b'%PDF-1.4\nsynthetic test fixture')
        return folder / 'document.pdf'
    monkeypatch.setattr(service, 'compile_pdf', compile_fixture)
    create = client.post(f'/api/papers/{paper["id"]}/documents', json={'kind': kind, 'idempotency_key': 'synthetic-document-request'})
    assert create.status_code == 202, create.text
    job = store.claim('document-fixture-worker')
    assert job['kind'] == 'document' and job['request']['document_template_version'] == 1
    service.run_document_job(store, job, 'document-fixture-worker')
    finished = store.job(job['id'])
    assert finished['status'] == ('partial' if budget == 1 else 'completed'), finished.get('error')
    assert len(calls) == budget
    item = client.get(f'/api/papers/{paper["id"]}/documents').json()['items'][0]
    assert item['coverage']['completed_chunks'] == budget and item['partial'] == (budget == 1)
    assert set(item['downloads']) == {'pdf', 'tex', 'source', 'manifest'}
    assert client.get(item['downloads']['pdf']).content.startswith(b'%PDF')
    with zipfile.ZipFile(io.BytesIO(client.get(item['downloads']['source']).content)) as bundle:
        assert 'document.tex' in bundle.namelist()
    manifest = client.get(item['downloads']['manifest']).json()
    assert manifest['template']['prompt'] in calls[0]
    assert manifest['kind'] == kind
    # A rerun reuses validated chunks and the immutable artifact without spending again.
    with store.connect(True) as db:
        db.execute('UPDATE settings SET payload=? WHERE key=?', (json.dumps({'max_model_calls': budget}), 'preferences'))
    client.post(f'/api/jobs/{job["id"]}/retry')
    retry = store.claim('document-fixture-worker')
    service.run_document_job(store, retry, 'document-fixture-worker')
    assert len(calls) == 2
    assert len(client.get('/api/documents').json()['items']) == (2 if budget == 1 else 1)


def test_grouped_document_chunks_preserve_every_source_character():
    units = [{**source(i), 'text': ('Source page %s. ' % i) * 700} for i in range(1, 7)]
    expected = ''.join(''.join(u['text'].split()) for u in units)
    for kind in ('explanation', 'slides', 'translation'):
        chunks = service.document_chunks(units, kind)
        assert ''.join(''.join(c['text'].split()) for c in chunks) == expected
    assert len(service.document_chunks(units, 'slides')) < len(service.document_chunks(units, 'translation'))


def test_explicit_full_document_queue_is_not_limited_by_daily_call_budget(documents, monkeypatch):
    from backend.app.documents.queue import dispatch
    store, client = documents
    paper, _ = store.upsert_paper({'title': 'Synthetic full translation', 'authors': ['Fixture'], 'url': 'https://example.org/full-translation'})
    seed_reading(store, paper)
    with store.connect(True) as db:
        db.execute('INSERT INTO settings VALUES(?,?)', ('preferences', json.dumps({'max_model_calls': 1})))
    monkeypatch.setattr(service, 'engine_status', lambda: {'available': True, 'message': 'Synthetic compiler'})
    monkeypatch.setattr(model_config, 'snapshot', lambda *_: model_config.Snapshot(mode='openai_compatible', base_url='https://synthetic.invalid/v1', model='synthetic-model', api_key='synthetic-test-only'))
    monkeypatch.setattr(analysis, '_extract', lambda *_: {'units': [source(1), source(2), source(3)], 'gaps': []})
    calls = []
    def model(prompt, *_):
        item = json.loads(prompt.split('\n输入资料:\n')[1])['source']; calls.append(item['id'])
        return result(item), {}
    monkeypatch.setattr(analysis, '_call_api', model)
    def compile_fixture(folder, *_args, **_kwargs):
        (folder / 'document.pdf').write_bytes(b'%PDF-1.4\nSynthetic completed translation')
    monkeypatch.setattr(service, 'compile_pdf', compile_fixture)
    response = client.post(f'/api/papers/{paper["id"]}/documents/queue', json={'kind': 'translation', 'idempotency_key': 'synthetic-complete-translation'})
    assert response.status_code == 202
    assert dispatch(store)
    job = store.claim('full-document-test')
    service.run_document_job(store, job, 'full-document-test')
    assert store.job(job['id'])['status'] == 'completed'
    assert len(calls) == 3 and len(set(calls)) == 3
    item = client.get('/api/documents').json()['items'][0]
    assert item['coverage']['all_extracted_text_processed']
    assert store.preferences()['preferences']['max_model_calls'] == 1


def test_unknown_paper_and_cross_kind_template_are_rejected(documents):
    _, client = documents
    response = client.post('/api/papers/paper_000000000000000000000000/documents', json={'kind': 'slides', 'idempotency_key': 'synthetic-missing-paper'})
    assert response.status_code == 422
    response = client.post('/api/papers/paper_000000000000000000000000/documents', json={'kind': 'slides', 'template_id': 'builtin_document_translation', 'idempotency_key': 'synthetic-wrong-template'})
    assert response.status_code == 422


def test_compiler_failure_keeps_validated_source_downloadable(documents, monkeypatch):
    store, client = documents
    paper, _ = store.upsert_paper({'title': 'Synthetic pending compiler fixture', 'arxiv_id': '2611.54321'})
    seed_reading(store, paper)
    monkeypatch.setattr(service, 'engine_status', lambda: {'available': True})
    monkeypatch.setattr(model_config, 'snapshot', lambda *_: model_config.Snapshot(mode='openai_compatible', base_url='http://localhost/v1', model='synthetic-model'))
    monkeypatch.setattr(analysis, '_extract', lambda *_: {'units': [source()], 'gaps': []})
    monkeypatch.setattr(analysis, '_call_api', lambda prompt, *_: (result(json.loads(prompt.split('\n输入资料:\n')[1])['source']), {}))
    def unavailable(*_args, **_kwargs):
        raise templates.DocumentError('Synthetic compiler unavailable', 503)
    monkeypatch.setattr(service, 'compile_pdf', unavailable)
    assert client.post(f'/api/papers/{paper["id"]}/documents', json={'kind': 'explanation', 'idempotency_key': 'synthetic-pending-compiler'}).status_code == 202
    job = store.claim('pending-compiler-worker')
    service.run_document_job(store, job, 'pending-compiler-worker')
    assert store.job(job['id'])['status'] == 'partial'
    item = client.get(f'/api/papers/{paper["id"]}/documents').json()['items'][0]
    assert item['status'] == 'pending' and item['coverage']['completed_chunks'] == 1
    assert set(item['downloads']) == {'tex', 'source'}
    assert client.get(item['downloads']['source']).status_code == 200
    assert client.get(f'/api/documents/{item["id"]}/download?format=pdf').status_code == 409


def test_fabricated_document_citation_is_rejected():
    s = source()
    value = result(s)
    value['citations'][0]['quote'] = 'An invented quotation that never appeared in the actual source.'
    with pytest.raises(templates.DocumentError):
        service.validate_result(value, s, 'explanation')


def test_worker_recovery_does_not_repeat_an_uncertain_billed_document_chunk(documents, monkeypatch):
    store, client = documents
    paper, _ = store.upsert_paper({'title': 'Synthetic interrupted document', 'arxiv_id': '2611.54321'})
    seed_reading(store, paper)
    monkeypatch.setattr(service, 'engine_status', lambda: {'available': True})
    monkeypatch.setattr(model_config, 'snapshot', lambda *_: model_config.Snapshot(mode='openai_compatible', base_url='http://localhost/v1', model='synthetic-model'))
    monkeypatch.setattr(analysis, '_extract', lambda *_: {'units': [source()], 'gaps': []})
    calls = []
    def model(prompt, *_):
        calls.append(prompt)
        return result(json.loads(prompt.split('\n输入资料:\n')[1])['source']), {}
    monkeypatch.setattr(analysis, '_call_api', model)
    original_atomic = service.atomic_json
    def crash_before_result_cache(path, value):
        if path.parent.name == 'chunks':
            raise SystemExit('synthetic hard exit after provider response')
        return original_atomic(path, value)
    monkeypatch.setattr(service, 'atomic_json', crash_before_result_cache)
    response = client.post(f'/api/papers/{paper["id"]}/documents', json={'kind': 'explanation', 'idempotency_key': 'uncertain-document-request'})
    assert response.status_code == 202
    claimed = store.claim('initial-worker')
    with pytest.raises(SystemExit):
        service.run_document_job(store, claimed, 'initial-worker')
    assert len(calls) == 1
    with store.connect(True) as db:
        db.execute('UPDATE jobs SET lease_until=0 WHERE id=?', (claimed['id'],))
    monkeypatch.setattr(service, 'atomic_json', original_atomic)
    recovered = store.claim('recovered-worker')
    service.run_document_job(store, recovered, 'recovered-worker')
    assert len(calls) == 1
    assert store.job(claimed['id'])['status'] == 'partial'
    assert '避免自动重复消费' in store.job(claimed['id'])['error']


def test_tex_escaping_bilingual_and_slide_outline(tmp_path):
    s = source()
    value = result(s)
    value['paragraphs'][0]['text'] += r'\input{secret} 10% $x_1$ & #'
    outputs = [{'source': s, 'result': value}]
    coverage = {'completed_chunks': 1, 'total_chunks': 1}
    template = {'kind': 'translation', 'layout': {**templates.DEFAULT_LAYOUT, 'bilingual': True}}
    tex = render.render_tex({'title': r'Unsafe \write18{command}'}, template, outputs, coverage)
    assert r'\input{secret}' not in tex and r'\write18{command}' not in tex
    assert '\\subsection*{原文}' in tex and '\\subsection*{译文}' in tex
    template['kind'] = 'slides'
    assert '\\begin{frame}{汇报提纲}' in render.render_tex({}, template, outputs, coverage)
    template['layout']['show_outline'] = False
    assert '\\begin{frame}{汇报提纲}' not in render.render_tex({}, template, outputs, coverage)
    # A portable source download contains the referenced theme dependencies.
    (tmp_path / 'document.tex').write_text(tex, encoding='utf-8')
    (tmp_path / 'theme').mkdir()
    (tmp_path / 'theme' / 'logo.pdf').write_bytes(b'%PDF-test')
    with zipfile.ZipFile(render.bundle_source(tmp_path, tmp_path / 'source.zip')) as bundle:
        assert {'document.tex', 'theme/logo.pdf', 'README.txt'} <= set(bundle.namelist())
