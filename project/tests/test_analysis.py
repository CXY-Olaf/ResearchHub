"""Analysis contracts use isolated synthetic source data, never production reports."""
import json
import hashlib
from pathlib import Path

import pytest
import httpx

from backend.app import analysis


@pytest.fixture(autouse=True)
def isolated_model_configuration(monkeypatch, tmp_path):
    # Tests must never read the user's saved provider or credentials.
    monkeypatch.setattr(analysis.model_config.settings, 'DATA', tmp_path)
    for name in ('LLM_API_KEY', 'OPENAI_API_KEY', 'LLM_BASE_URL', 'LLM_MODEL', 'ANALYZER_MODE', 'CODEX_MODEL'):
        monkeypatch.delenv(name, raising=False)


def output(source_id='source-001', quote='A controlled synthetic test sentence with enough characters.'):
    return {'sections': [{'title': '方法', 'text': '【论文主张】这是用于验证证据引用匹配逻辑的合成测试资料。', 'evidence_ids': ['e1']}],
            'evidence': [{'id': 'e1', 'source_id': source_id, 'excerpt': quote, 'claim': '测试资料的原文存在'}],
            'gaps': ['合成资料，不是真实论文']}


def test_disabled_does_not_download_or_call_model(monkeypatch, tmp_path):
    monkeypatch.setenv('ANALYZER_MODE', 'disabled')
    monkeypatch.setattr(analysis, '_extract', lambda *_: pytest.fail('disabled must not download'))
    result = analysis.read_paper({'id': 'test', 'version': 'v1'}, tmp_path)
    assert result['status'] == 'pending'
    assert result['reading_level'] == 'abstract_screened'
    assert not result['markdown'] and not result['evidence']


def test_fabricated_quote_and_missing_citation_rejected():
    source = {'id': 'source-001', 'text': 'A controlled synthetic test sentence with enough characters.'}
    analysis._validate_output(output(), [source])
    with pytest.raises(ValueError, match='不匹配'):
        analysis._validate_output(output(quote='An invented sentence that does not exist in this paper.'), [source])
    value = output()
    value['sections'][0]['evidence_ids'] = ['missing']
    with pytest.raises(ValueError, match='必须引用'):
        analysis._validate_output(value, [source])


def test_pdf_spacing_ligatures_and_word_wrap_quotes_reanchor_to_exact_source():
    text = 'WeintroduceEvent-\nAgent,an online framework with ﬁne-grained hierar-\nchical memory.'
    quote = 'We introduce EventAgent, an online framework with fine-grained hierarchical memory.'
    assert analysis.source_quote(quote, text) == text
    assert analysis.source_quote('We introduce EventAgent, an offline framework with fine-grained hierarchical memory.', text) is None
    value = output(quote=quote)
    value = analysis._validate_output(value, [{'id': 'source-001', 'text': text}])
    assert value['evidence'][0]['excerpt'] == text


def test_pdf_quote_can_stop_at_wrapped_word_after_other_unwrapped_words():
    text = 'Crucially, our agent perceives task-relevant ev-\nidence via a toolkit, over-\ncoming limitations.'
    quote = 'our agent perceives task-relevant evidence via a toolkit, over-'
    assert analysis.source_quote(quote, text) == 'our agent perceives task-relevant ev-\nidence via a toolkit, over-'
    unwrapped = text.replace('over-\n', 'over')
    assert analysis.source_quote(quote, unwrapped) == 'our agent perceives task-relevant ev-\nidence via a toolkit, over'
    assert analysis.source_quote(quote.replace('over-', 'under-'), text) is None


def test_unknown_evidence_source_rejected():
    with pytest.raises(ValueError):
        analysis._validate_output(output(source_id='invented-source'), [{'id': 'source-001', 'text': output()['evidence'][0]['excerpt']}])


def test_untrusted_url_and_id_rejected(tmp_path):
    for url in ['http://arxiv.org/pdf/2501.00001', 'https://localhost/a', 'https://arxiv.org@127.0.0.1/a',
                'https://arxiv.org:123/a', 'file:///C:/secret', 'https://example.com/a']:
        with pytest.raises(ValueError):
            analysis._source_url(url)
    with pytest.raises(ValueError):
        analysis.read_paper({'id': '../secret'}, tmp_path)


def test_chunks_all_retained_no_silent_truncation():
    chunks = analysis._chunks([{'text': 'x' * 35000, 'locator': 'HTML section method'}])
    assert len(chunks) == 3
    assert ''.join(c['text'] for c in chunks) == 'x' * 35000


def test_bound_reading_template_is_sent_and_revision_invalidates_cached_reading(monkeypatch, tmp_path):
    monkeypatch.setenv('ANALYZER_MODE', 'openai_compatible')
    monkeypatch.setenv('LLM_BASE_URL', 'http://localhost:9999/v1')
    monkeypatch.setenv('LLM_MODEL', 'synthetic-test-only')
    text = output()['evidence'][0]['excerpt']
    monkeypatch.setattr(analysis, '_extract', lambda *_: {'units': [{'text': text, 'heading': 'Method',
        'locator': 'HTML section method', 'source_url': 'https://arxiv.org/html/synthetic'}],
        'format': 'html', 'gaps': [], 'retrieved_at': '2026-01-01'})
    prompts = []
    monkeypatch.setattr(analysis, '_call_api', lambda prompt, *_: (prompts.append(prompt) or output(), {}))
    def template(version, body):
        return {'feature': 'deep_read', 'template_id': 'tpl_synthetic', 'version': version, 'name': 'Synthetic reader',
                'body': body, 'enabled': True, 'content_hash': hashlib.sha256(body.encode()).hexdigest()}
    first = template(1, 'CUSTOM FIRST READING TEMPLATE')
    paper = {'id': 'synthetic-template-reading', 'version': 'v1', '_prompt_snapshot': first}
    reading = analysis.read_paper(paper, tmp_path)
    assert reading['status'] == 'completed' and first['body'] in prompts[0]
    assert analysis.reading_matches_template(reading, first)
    again = analysis.read_paper(paper, tmp_path)
    assert again['id'] == reading['id'] and len(prompts) == 1 and again['model_calls_actual'] == 0
    second = template(2, 'CUSTOM SECOND READING TEMPLATE')
    newer = analysis.read_paper({**paper, '_prompt_snapshot': second}, tmp_path)
    assert newer['status'] == 'completed' and second['body'] in prompts[-1] and len(prompts) == 2
    assert newer['id'] != reading['id'] and not analysis.reading_matches_template(reading, second)


def test_disabled_reading_binding_never_downloads_or_calls_model(monkeypatch, tmp_path):
    monkeypatch.setenv('ANALYZER_MODE', 'openai_compatible')
    monkeypatch.setenv('LLM_BASE_URL', 'http://localhost:9999/v1')
    monkeypatch.setenv('LLM_MODEL', 'synthetic-test-only')
    monkeypatch.setattr(analysis, '_extract', lambda *_: pytest.fail('disabled template must not download'))
    monkeypatch.setattr(analysis, '_call_api', lambda *_: pytest.fail('disabled template must not call model'))
    result = analysis.read_paper({'id': 'synthetic-disabled', '_prompt_snapshot': {'feature': 'deep_read', 'enabled': False}}, tmp_path)
    assert result['status'] == 'pending' and result['model_calls_actual'] == 0


def test_partial_chunk_coverage_cache_and_cancellation(monkeypatch, tmp_path):
    monkeypatch.setenv('ANALYZER_MODE', 'openai_compatible')
    monkeypatch.setenv('LLM_BASE_URL', 'http://localhost:9999/v1')
    monkeypatch.setenv('LLM_MODEL', 'synthetic-test-only')
    monkeypatch.setenv('READING_MAX_CALLS', '1')
    text = output()['evidence'][0]['excerpt']
    monkeypatch.setattr(analysis, '_extract', lambda *_: {'units': [
        {'text': text, 'heading': 'Method', 'locator': 'HTML section method', 'source_url': 'https://arxiv.org/html/test'},
        {'text': text, 'heading': 'Experiments', 'locator': 'HTML section experiment', 'source_url': 'https://arxiv.org/html/test'}],
        'format': 'html', 'gaps': [], 'retrieved_at': '2026-01-01'})
    calls = []
    events = []
    monkeypatch.setattr(analysis, '_call_api', lambda *args: (calls.append(1) or output(), {'total_tokens': 10}))
    result = analysis.read_paper({'id': 'synthetic-fixture', 'version': 'v1'}, tmp_path, emit=lambda message, data: events.append((message, data)))
    assert result['status'] == 'completed'
    assert result['reading_level'] == 'fulltext_partial'
    assert result['coverage']['read_chunks'] == 1
    assert result['coverage']['total_chunks'] == 2
    assert not result['coverage']['all_text_chunks_read']
    assert result['evidence'][0]['verified']
    assert result['model_calls_actual'] == 1
    # Source links work both in a hash-routed safe Markdown UI and portable exports.
    assert '<a ' not in result['markdown'] and '](#' not in result['markdown']
    assert '](https://arxiv.org/html/test)' in result['markdown']
    assert 'HTML section method' in result['markdown']
    again = analysis.read_paper({'id': 'synthetic-fixture', 'version': 'v1'}, tmp_path, emit=lambda message, data: events.append((message, data)))
    assert again['id'] == result['id'] and len(calls) == 1 and again['model_calls_actual'] == 0
    reservations = [e for e in events if e[0] == '模型调用开始']
    assert len(reservations) == 1 and reservations[0][1]['call_id']
    monkeypatch.setattr(analysis, 'VERSION', 'synthetic-next-render-version')
    rerendered = analysis.read_paper({'id': 'synthetic-fixture', 'version': 'v1'}, tmp_path)
    assert rerendered['id'] != result['id']
    assert rerendered['model_calls_actual'] == 0 and len(calls) == 1
    cancelled = analysis.read_paper({'id': 'cancelled-fixture'}, tmp_path, cancelled=lambda: True)
    assert cancelled['status'] == 'cancelled' and len(calls) == 1


def test_compatible_adapter_http_contract(monkeypatch):
    monkeypatch.setenv('LLM_BASE_URL', 'http://localhost:9999/v1')
    monkeypatch.setenv('LLM_MODEL', 'synthetic-test-only')
    monkeypatch.setenv('LLM_API_KEY', 'test-credential-not-a-real-key')
    requests = []
    def respond(request):
        requests.append(request)
        body = json.loads(request.content)
        assert body['model'] == 'synthetic-test-only'
        assert body['messages'][0]['content'] == 'synthetic isolated test'
        assert body['response_format'] == {'type': 'json_object'}
        assert body['max_tokens'] >= 8192
        assert str(request.url) == 'http://localhost:9999/v1/chat/completions'
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(output())}}],
                                        'usage': {'total_tokens': 42}})
    real_client = httpx.Client
    monkeypatch.setattr(analysis.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs))
    value, usage = analysis._call_api('synthetic isolated test', lambda: False)
    assert value == output() and usage['total_tokens'] == 42 and len(requests) == 1
    with pytest.raises(analysis.ReadingCancelled):
        analysis._call_api('do not send', lambda: True)
    assert len(requests) == 1


def test_deepseek_json_calls_disable_default_thinking_without_extra_requests(monkeypatch):
    monkeypatch.setenv('LLM_BASE_URL', 'https://api.deepseek.com/v1')
    monkeypatch.setenv('LLM_MODEL', 'deepseek-flash')
    captured = []
    def respond(request):
        body = json.loads(request.content); captured.append(body)
        assert body['thinking'] == {'type': 'disabled'}
        assert body['max_tokens'] == 8192
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(output())}, 'finish_reason': 'stop'}]})
    real_client = httpx.Client
    monkeypatch.setattr(analysis.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs))
    value, _ = analysis._call_api('Return a bounded JSON record.', lambda: False)
    assert value == output() and len(captured) == 1


@pytest.mark.parametrize('content', ['```json\n{"valid":true}\n```', '\ufeff{"valid": true}', [{'type': 'text', 'text': '{"valid":true}'}]])
def test_compatible_transport_wrappers_are_normalized(content):
    assert analysis._compatible_json({'choices': [{'message': {'content': content}}]}) == {'valid': True}


@pytest.mark.parametrize('value,message', [
    ({'choices': [{'message': {'content': '{'}, 'finish_reason': 'length'}]}, '长度上限'),
    ({'choices': [{'message': {'content': '', 'reasoning_content': 'private reasoning must never be accepted'}}]}, '思考内容'),
    ({'choices': [{'message': {'content': ''}}]}, '空内容'),
    ({'choices': [{'message': {'content': 'provider secret response'}}]}, '有效的 JSON'),
    ({'choices': [{'message': {'content': '[]'}}]}, 'JSON 对象'),
    ({'choices': []}, '最终消息'),
])
def test_compatible_malformed_reply_has_actionable_error_without_hidden_retry(value, message):
    with pytest.raises(ValueError, match=message) as error:
        analysis._compatible_json(value)
    assert 'private reasoning' not in str(error.value) and 'provider secret' not in str(error.value)


def test_zero_budget_never_downloads_and_failed_call_counts(monkeypatch, tmp_path):
    monkeypatch.setenv('ANALYZER_MODE', 'openai_compatible')
    monkeypatch.setenv('LLM_BASE_URL', 'http://localhost:9999/v1')
    monkeypatch.setenv('LLM_MODEL', 'synthetic-test-only')
    monkeypatch.setattr(analysis, '_extract', lambda *_: pytest.fail('zero budget should not download'))
    result = analysis.read_paper({'id': 'zero-budget', '_reading_call_budget': 0}, tmp_path)
    assert result['status'] == 'pending' and result['model_calls_actual'] == 0
    text = output()['evidence'][0]['excerpt']
    monkeypatch.setattr(analysis, '_extract', lambda *_: {'units': [
        {'text': text, 'heading': 'Method', 'locator': 'HTML section method', 'source_url': 'https://arxiv.org/html/test'}],
        'format': 'html', 'gaps': [], 'retrieved_at': '2026-01-01'})
    def failure(*_):
        raise TimeoutError('synthetic adapter timeout')
    monkeypatch.setattr(analysis, '_call_api', failure)
    result = analysis.read_paper({'id': 'failed-budget', '_reading_call_budget': 1}, tmp_path)
    assert result['status'] == 'failed' and result['model_calls_actual'] == 1


def test_expanding_budget_reuses_previously_paid_chunks(monkeypatch, tmp_path):
    monkeypatch.setenv('ANALYZER_MODE', 'openai_compatible')
    monkeypatch.setenv('LLM_BASE_URL', 'http://localhost:9999/v1')
    monkeypatch.setenv('LLM_MODEL', 'synthetic-test-only')
    monkeypatch.setenv('READING_MAX_CALLS', '4')
    text = output()['evidence'][0]['excerpt']
    monkeypatch.setattr(analysis, '_extract', lambda *_: {'units': [
        {'text': text, 'heading': 'Method', 'locator': 'HTML section method', 'source_url': 'https://arxiv.org/html/test'},
        {'text': text, 'heading': 'Experiments', 'locator': 'HTML section experiment', 'source_url': 'https://arxiv.org/html/test'}],
        'format': 'html', 'gaps': [], 'retrieved_at': '2026-01-01'})
    calls = []
    def adapter(prompt, _cancelled):
        source_id = 'source-002' if '"id": "source-002"' in prompt else 'source-001'
        calls.append(source_id)
        return output(source_id=source_id), None
    monkeypatch.setattr(analysis, '_call_api', adapter)
    first = analysis.read_paper({'id': 'expanding-budget', '_reading_call_budget': 1}, tmp_path)
    second = analysis.read_paper({'id': 'expanding-budget', '_reading_call_budget': 2}, tmp_path)
    assert first['model_calls_actual'] == second['model_calls_actual'] == 1
    assert second['coverage']['all_text_chunks_read']
    assert calls == ['source-001', 'source-002']
