"""Retry output work without reviving deleted history or losing paid content."""
import copy
import json
import pytest

from tests.test_documents import documents, seed_reading, source, result
from backend.app.documents import service
from backend.app.documents.queue import dispatch
from backend.app.documents import templates


def test_nested_notes_and_short_source_quotes_are_valid():
    s = source(); value = result(s)
    value['paragraphs'][0]['notes'] = ['Only a suggestion, not an experiment result.']
    value['paragraphs'][0]['source_id_note'] = ''
    value['paragraphs'][0]['source_reference'] = s['id']
    value['type'] = 'json_object'
    value['paragraphs'][0]['transport_metadata'] = {'ignored': True}
    actual = service.validate_result(value, s, 'explanation')
    assert any('Only a suggestion, not an experiment result.' in note for note in actual['notes'])
    assert 'type' not in actual and 'transport_metadata' not in actual['paragraphs'][0]
    tiny = {**s, 'text': 'ntic reasoning.\n3'}
    value = result(tiny); value['citations'][0]['quote'] = tiny['text']
    assert service.validate_result(value, tiny, 'translation')['citations'][0]['quote'] == tiny['text']
    too_short = result(s); too_short['citations'][0]['quote'] = 'xyz'
    translated = service.validate_result(too_short, s, 'translation')
    assert translated['citations'][0]['quote'] == s['text'].strip()[:240]
    assert 'xyz' not in translated['citations'][0]['quote']


def test_captured_response_reused_across_task_ids(tmp_path):
    from backend.app.documents.cache import content_key, load_content
    s = source(); template = {'content_hash': 'fixture-template'}; model = {'mode': 'fixture', 'model': 'fixture'}
    legacy_schema = copy.deepcopy(service.SCHEMA)
    legacy_schema['properties']['citations']['items']['properties']['quote']['minLength'] = 20
    key = content_key(template, s, model, legacy_schema)
    previous = 'job_' + 'a' * 32
    folder = tmp_path / 'documents' / previous / 'work' / 'chunks'; folder.mkdir(parents=True)
    value = result(s); value['paragraphs'][0]['notes'] = ['Saved paid response, not a new model request.']
    (folder / (key + '.response.json')).write_text(json.dumps({'result': value, 'usage': {}}), encoding='utf-8')
    actual = load_content(tmp_path, tmp_path / 'new-work', previous, template, s, model, 'explanation')
    assert actual and actual['paragraphs'][0]['text'] == value['paragraphs'][0]['text']
    assert any('Saved paid response' in note for note in actual['notes'])


def test_scientific_symbols_use_supported_fonts_and_long_literals_can_wrap():
    from backend.app.documents.render import escape, render_tex
    assert r'\researchsymbols ρ' in escape('ρ')
    assert r'\researchmarks ✓' in escape('✓')
    assert r'\researchletters ḡ' in escape('ḡ')
    assert '原文缺字' in escape('\ufffd')
    assert r'\allowbreak{}' in escape('https://example.org/' + 'a' * 80)
    assert r'\textbackslash{}write18' in escape(r'\write18{unsafe}')
    from backend.app.documents.render import _parts, _short_title
    text = '端到端方法在单张 40GB A100 上服务，即使视频延长至 30 分钟。' * 10
    assert ''.join(_parts(text, 120)) == text
    assert all(not (part.endswith('A10') or part.startswith('0 ')) for part in _parts(text, 120))
    assert len(_short_title('过长的标题' * 30)) < 30


def test_deleted_output_task_can_be_restarted_without_restoring_history(documents):
    store, client = documents
    paper, _ = store.upsert_paper({'title': 'Deleted output recovery', 'url': 'https://example.org/recovery'})
    seed_reading(store, paper)
    url = f'/api/papers/{paper["id"]}/documents/queue'
    assert client.post(url, json={'kind': 'translation', 'idempotency_key': 'first-recovery'}).status_code == 202
    assert dispatch(store)
    first = store.claim('recovery-test'); store.finish(first['id'], 'failed', 'Synthetic invalid model format', owner='recovery-test')
    for action in ('trash', 'purge'):
        assert client.post('/api/task-history/batch', json={'action': action, 'ids': [first['id']], 'confirmed': True}).status_code == 200
    retry = client.post('/api/jobs/' + first['id'] + '/retry')
    assert retry.status_code in (200, 202), retry.text
    second = store.claim('recovery-test')
    assert second and second['id'] != first['id']
    assert second['request']['resume_from_job_id'] == first['id']
    with store.connect() as db:
        assert db.execute('SELECT purged_at FROM task_history WHERE job_id=?', (first['id'],)).fetchone()[0]


def test_failed_document_queue_can_be_explicitly_resubmitted(documents):
    store, client = documents
    paper, _ = store.upsert_paper({'title': 'Failed output recovery', 'url': 'https://example.org/failed'})
    seed_reading(store, paper)
    url = f'/api/papers/{paper["id"]}/documents/queue'
    client.post(url, json={'kind': 'explanation', 'idempotency_key': 'first-recovery'})
    dispatch(store); first = store.claim('recovery-test'); store.finish(first['id'], 'failed', owner='recovery-test')
    client.post(url, json={'kind': 'explanation', 'idempotency_key': 'retry-recovery'})
    assert dispatch(store)
    second = store.claim('recovery-test')
    assert second['id'] != first['id'] and second['request']['resume_from_job_id'] == first['id']


def test_completed_reading_retry_queues_missing_documents(documents):
    store, client = documents
    paper, _ = store.upsert_paper({'title': 'Read once output retry', 'url': 'https://example.org/read-once'})
    seed_reading(store, paper)
    response = client.post('/api/reading-queue', json={'paper_ids': [paper['id']], 'document_kinds': ['slides'], 'retry': True})
    assert response.status_code == 202
    with store.connect() as db:
        assert db.execute('SELECT count(*) FROM document_queue WHERE paper_id=?', (paper['id'],)).fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM jobs WHERE kind='reading'").fetchone()[0] == 0
