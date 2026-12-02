"""Fault injection at real job/API boundaries; no network or user data."""
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from backend.app import analysis, model_config
from backend.app.documents import service
from tests.test_documents import documents, seed_reading, source, result
from tests.test_document_narrative import material


def prepare(store, client, monkeypatch, *, complete=False):
    paper, _ = store.upsert_paper({'title': 'Interruption fixture', 'url': 'https://example.invalid/paper'})
    seed_reading(store, paper)
    monkeypatch.setattr(service, 'engine_status', lambda: {'available': True})
    monkeypatch.setattr(model_config, 'snapshot', lambda *_: model_config.Snapshot(mode='openai_compatible', base_url='https://fixture.invalid/v1', model='fixture', api_key='test-only'))
    monkeypatch.setattr(analysis, '_extract', lambda *_: {'units': [material()[0] if complete else source()], 'gaps': []})
    monkeypatch.setattr(service, 'compile_pdf', lambda work, *_, **_kw: (work/'document.pdf').write_bytes(b'%PDF-1.4\nfixture'))
    route = '/documents/queue' if complete else '/documents'
    assert client.post('/api/papers/'+paper['id']+route, json={'kind': 'explanation', 'idempotency_key': 'interruption-fixture'}).status_code == 202
    if complete:
        from backend.app.documents.queue import dispatch
        dispatch(store)
    return store.claim('first-worker')


def test_cancel_when_model_returns_retains_paid_chunk_for_explicit_retry(documents, monkeypatch):
    store, client = documents
    job = prepare(store, client, monkeypatch)
    calls = []
    def adapter(prompt, *_):
        calls.append(prompt)
        if len(calls) == 1: client.post('/api/jobs/'+job['id']+'/cancel')
        return result(source()), {}
    monkeypatch.setattr(analysis, '_call_api', adapter)
    service.run_document_job(store, job, 'first-worker')
    assert store.job(job['id'])['status'] == 'cancelled'
    assert client.post('/api/jobs/'+job['id']+'/retry').status_code == 200
    resumed = store.claim('second-worker')
    service.run_document_job(store, resumed, 'second-worker')
    assert store.job(job['id'])['status'] == 'completed'
    assert len(calls) == 1, 'A returned paid response was discarded on cancellation'


def test_composition_crash_does_not_automatically_repeat_uncertain_request(documents, monkeypatch):
    store, client = documents
    job = prepare(store, client, monkeypatch, complete=True)
    calls = []
    def adapter(prompt, *_, **_kw):
        calls.append(prompt)
        if '输入材料:\n' in prompt:
            if len(calls) == 2: raise SystemExit('synthetic worker loss after sending composition')
            return material()[3], {}
        return material()[1]['result'], {}
    monkeypatch.setattr(analysis, '_call_api', adapter)
    with pytest.raises(SystemExit): service.run_document_job(store, job, 'first-worker')
    with store.connect(True) as db: db.execute('UPDATE jobs SET lease_until=0 WHERE id=?', (job['id'],))
    resumed = store.claim('second-worker')
    service.run_document_job(store, resumed, 'second-worker')
    assert len(calls) == 2, 'Recovery silently repeated an uncertain billed composition'
    assert store.job(job['id'])['status'] == 'partial'


def test_cancelled_crashed_job_is_not_reclaimed_as_running(documents):
    store, client = documents
    job, _, _ = store.create_job({'report_date':'2026-12-01','kind':'daily','idempotency_key':'cancelled-crash'})
    store.claim('dead-worker')
    client.post('/api/jobs/'+job['id']+'/cancel')
    with store.connect(True) as db: db.execute('UPDATE jobs SET lease_until=0 WHERE id=?', (job['id'],))
    assert store.claim('replacement-worker') is None
    assert store.job(job['id'])['status'] == 'cancelled'


@pytest.mark.parametrize('action', ['quit', 'restart'])
def test_retry_cannot_sneak_in_after_quit_accepted(documents, monkeypatch, action):
    store, client = documents
    monkeypatch.setenv('RESEARCH_DESKTOP_INSTANCE','fixture-instance')
    monkeypatch.setenv('RESEARCH_DESKTOP_CONTROL_TOKEN','fixture-token')
    job, _, _ = store.create_job({'report_date':'2026-12-01','kind':'daily','idempotency_key':'quit-retry'})
    store.claim('first-worker'); store.finish(job['id'],'failed',owner='first-worker')
    assert client.post('/api/desktop-control',json={'action':action,'confirmed':True,'token':'fixture-token'}).status_code == 202
    assert client.post('/api/jobs/'+job['id']+'/retry').status_code == 409
    assert store.claim('late-worker') is None


def test_api_response_is_saved_even_if_cancel_arrives_during_request(tmp_path, monkeypatch):
    cancelled = [False]
    real_client = httpx.Client
    def respond(request):
        cancelled[0] = True
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'{"ok":true}'}}]})
    monkeypatch.setattr(httpx,'Client',lambda **kwargs: real_client(transport=httpx.MockTransport(respond),**kwargs))
    token = analysis._MODEL_CONFIG.set(model_config.Snapshot(mode='openai_compatible',base_url='https://fixture.invalid/v1',model='fixture'))
    path = tmp_path/'transport.json'
    try:
        try: analysis._call_api('fixture',lambda:cancelled[0],response_path=path)
        except (InterruptedError, analysis.ReadingCancelled): pass
        assert path.is_file(), 'A completed provider response must survive cancellation'
        assert json.loads(path.read_text())['choices'][0]['message']['content'] == '{"ok":true}'
    finally: analysis._MODEL_CONFIG.reset(token)


def test_cancel_during_pdf_compile_never_publishes_partial_file(documents, monkeypatch):
    store, client = documents
    job = prepare(store, client, monkeypatch)
    monkeypatch.setattr(analysis, '_call_api', lambda *_: (result(source()), {}))
    def compile_then_cancel(work, *_, **_kw):
        client.post('/api/jobs/'+job['id']+'/cancel')
        (work/'document.pdf').write_bytes(b'%PDF-1.4\nunfinished fixture')
    monkeypatch.setattr(service, 'compile_pdf', compile_then_cancel)
    service.run_document_job(store, job, 'first-worker')
    assert store.job(job['id'])['status'] == 'cancelled'
    with store.connect() as db:
        assert db.execute('SELECT count(*) FROM document_artifacts WHERE job_id=?',(job['id'],)).fetchone()[0] == 0


def test_reading_cancel_keeps_returned_segment(tmp_path, monkeypatch):
    from tests.test_analysis import output
    for name,value in {'ANALYZER_MODE':'openai_compatible','LLM_BASE_URL':'https://fixture.invalid/v1','LLM_MODEL':'fixture','LLM_API_KEY':'test-only'}.items(): monkeypatch.setenv(name,value)
    value = output(); quote = value['evidence'][0]['excerpt']
    monkeypatch.setattr(analysis,'_extract',lambda *_:{'units':[{'text':quote,'heading':'Method','locator':'Page 1','source_url':'https://fixture.invalid/paper'}],'format':'pdf','gaps':[],'retrieved_at':'2026-12-01'})
    cancelled=[False]; calls=[]
    def adapter(*_): calls.append(1); cancelled[0]=True; return value, {}
    monkeypatch.setattr(analysis,'_call_api',adapter)
    paper={'id':'paper_cancel_reading','version':'v1','_reading_call_budget':1}
    first=analysis.read_paper(paper,tmp_path,lambda:cancelled[0])
    assert first['status']=='cancelled'
    cancelled[0]=False
    second=analysis.read_paper(paper,tmp_path,lambda:cancelled[0])
    assert second['status']=='completed' and calls==[1]


def test_saved_composition_response_survives_crash_before_validation(documents, monkeypatch):
    store, client = documents
    job = prepare(store, client, monkeypatch, complete=True)
    calls=[]
    def adapter(prompt, *_, **kwargs):
        calls.append(prompt)
        if '输入材料:\n' in prompt:
            from backend.app.settings import atomic_json
            atomic_json(kwargs['response_path'],{'context':kwargs['response_context'],'response':{'choices':[{'finish_reason':'stop','message':{'content':json.dumps(material()[3])}}]}})
            raise SystemExit('synthetic crash after completed provider response')
        return material()[1]['result'], {}
    monkeypatch.setattr(analysis,'_call_api',adapter)
    with pytest.raises(SystemExit):service.run_document_job(store,job,'first-worker')
    with store.connect(True) as db:db.execute('UPDATE jobs SET lease_until=0 WHERE id=?',(job['id'],))
    resumed=store.claim('second-worker')
    service.run_document_job(store,resumed,'second-worker')
    assert store.job(job['id'])['status']=='completed' and len(calls)==2


@pytest.mark.parametrize('attempt', range(6))
def test_concurrent_quit_and_retry_cannot_both_be_accepted(documents, monkeypatch, attempt):
    store,client=documents
    monkeypatch.setenv('RESEARCH_DESKTOP_INSTANCE','fixture-instance')
    monkeypatch.setenv('RESEARCH_DESKTOP_CONTROL_TOKEN','fixture-token')
    job,_,_=store.create_job({'report_date':'2026-12-01','kind':'daily','idempotency_key':str(attempt)})
    store.claim('first-worker');store.finish(job['id'],'failed',owner='first-worker')
    with ThreadPoolExecutor(max_workers=2) as pool:
        stop=pool.submit(client.post,'/api/desktop-control',json={'action':'quit','confirmed':True,'token':'fixture-token'})
        retry=pool.submit(client.post,'/api/jobs/'+job['id']+'/retry')
        stop_status,retry_status=stop.result().status_code,retry.result().status_code
    assert (stop_status,retry_status) in ((202,409),(409,200))
