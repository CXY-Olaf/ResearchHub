"""Model settings acceptance. All credentials here are explicit synthetic values."""
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient
import httpx
import pytest

from backend.app import analysis, main, model_config
from backend.app.db import Store

FAKE_KEY = 'synthetic-model-key-not-a-real-credential'


@pytest.fixture
def configured_app(tmp_path, monkeypatch):
    monkeypatch.setattr(model_config.settings, 'DATA', tmp_path)
    monkeypatch.setattr(analysis, '_cli_login_cached', lambda *_: False)
    for name in ('LLM_API_KEY', 'OPENAI_API_KEY', 'LLM_BASE_URL', 'LLM_MODEL', 'ANALYZER_MODE', 'CODEX_MODEL'):
        monkeypatch.delenv(name, raising=False)
    if os.name != 'nt':
        # Explicit isolated test protector only. Production refuses plaintext fallback.
        monkeypatch.setattr(model_config, 'protect', lambda s: 'test-only:' + base64.b64encode(bytes(b ^ 91 for b in s.encode())).decode())
        monkeypatch.setattr(model_config, 'unprotect', lambda s: bytes(b ^ 91 for b in base64.b64decode(s.removeprefix('test-only:'))).decode())
    store = Store(tmp_path)
    monkeypatch.setattr(main, 'Store', lambda: store)
    with TestClient(main.app) as client:
        yield client, store, tmp_path


def payload(**kwargs):
    return {'mode': 'openai_compatible', 'base_url': 'https://models.example/v1',
            'model': 'synthetic-test-model', 'api_key': FAKE_KEY, 'clear_key': False, **kwargs}


def test_save_encrypted_no_secret_response_and_immediate_status(configured_app):
    client, _, folder = configured_app
    response = client.put('/api/model-config', json=payload())
    assert response.status_code == 200
    assert response.json()['has_key'] and response.json()['status']['configured']
    assert response.headers['cache-control'] == 'no-store'
    assert FAKE_KEY not in response.text
    stored = (folder / 'model-config.json').read_text(encoding='utf-8')
    assert FAKE_KEY not in stored and 'key_ciphertext' in stored
    assert model_config.snapshot().api_key == FAKE_KEY
    assert analysis.status()['configured']
    assert FAKE_KEY not in client.get('/api/model-config').text
    assert FAKE_KEY not in client.get('/api/status').text
    assert FAKE_KEY not in repr(model_config.snapshot())


def test_blank_retains_key_clear_suppresses_environment_and_disabled_is_authoritative(configured_app, monkeypatch):
    client, _, _ = configured_app
    monkeypatch.setenv('OPENAI_API_KEY', 'stale-environment-key')
    monkeypatch.setenv('LLM_API_KEY', 'another-stale-key')
    monkeypatch.setenv('ANALYZER_MODE', 'openai_compatible')
    client.put('/api/model-config', json=payload())
    response = client.put('/api/model-config', json=payload(api_key=''))
    assert response.json()['has_key'] and model_config.snapshot().api_key == FAKE_KEY
    response = client.put('/api/model-config', json=payload(api_key='', clear_key=True))
    assert not response.json()['has_key'] and not response.json()['status']['configured']
    assert model_config.snapshot().api_key == ''
    assert model_config.snapshot().getenv('OPENAI_API_KEY') == ''
    response = client.put('/api/model-config', json=payload(mode='disabled'))
    assert response.json()['status']['mode'] == 'disabled'
    assert not response.json()['status']['configured']
    assert client.post('/api/model-config/test').json()['ok'] is False


def test_running_job_blocks_save_and_probe(configured_app):
    client, store, folder = configured_app
    store.create_job({'report_date': '2026-01-01', 'idempotency_key': 'model-config-active-job', 'kind': 'daily'})
    assert client.put('/api/model-config', json=payload()).status_code == 409
    assert client.post('/api/model-config/test').status_code == 409
    assert client.delete('/api/model-config').status_code == 409
    assert not (folder / 'model-config.json').exists()


def test_unreadable_key_keeps_saved_connection_visible(configured_app, monkeypatch):
    client, _, folder = configured_app
    assert client.put('/api/model-config', json=payload()).status_code == 200
    original = (folder / 'model-config.json').read_bytes()
    def unavailable(_):
        raise model_config.ModelConfigError('无法解密已保存密钥；请在原 Windows 用户下运行或重新输入。')
    monkeypatch.setattr(model_config, 'unprotect', unavailable)
    response = client.get('/api/model-config')
    saved = response.json()
    assert saved['model'] == 'synthetic-test-model'
    assert saved['base_url'] == 'https://models.example/v1'
    assert saved['mode'] == 'openai_compatible' and saved['has_key']
    assert saved['key_accessible'] is False and saved['config_error']
    assert not saved['status']['configured']
    assert FAKE_KEY not in response.text and 'key_ciphertext' not in response.text
    assert (folder / 'model-config.json').read_bytes() == original


def test_delete_interface_clears_address_model_and_key_without_environment_fallback(configured_app, monkeypatch):
    client, _, _ = configured_app
    client.put('/api/model-config', json=payload())
    monkeypatch.setenv('LLM_API_KEY', 'stale-synthetic-environment-key')
    monkeypatch.setenv('LLM_BASE_URL', 'https://stale.example/v1')
    monkeypatch.setenv('LLM_MODEL', 'stale-synthetic-model')
    response = client.delete('/api/model-config')
    assert response.status_code == 200
    value = response.json()
    assert value['mode'] == 'disabled'
    assert value['base_url'] == value['model'] == ''
    assert not value['has_key'] and not value['status']['configured']
    assert model_config.snapshot().api_key == ''
    assert client.get('/api/model-config').json() == value
    assert client.delete('/api/model-config').status_code == 200


@pytest.mark.parametrize('base', ['http://remote.example/v1', 'ftp://models.example',
    'https://user:password@models.example/v1', 'https://models.example/v1?key=secret',
    'https://models.example/v1#secret', 'https://models.example:bad/v1'])
def test_reject_unsafe_endpoint_without_reflecting_key(configured_app, base):
    client, _, folder = configured_app
    response = client.put('/api/model-config', json=payload(base_url=base))
    assert response.status_code == 422
    assert FAKE_KEY not in response.text and 'password' not in response.text
    assert not (folder / 'model-config.json').exists()


def test_invalid_payload_does_not_reflect_request_values(configured_app):
    client, _, _ = configured_app
    response = client.put('/api/model-config', json=payload(api_key={'value': FAKE_KEY}))
    assert response.status_code == 422 and FAKE_KEY not in response.text


def test_saved_snapshot_stays_consistent_while_new_config_is_written(configured_app, monkeypatch):
    client, _, _ = configured_app
    client.put('/api/model-config', json=payload())
    original = model_config.snapshot()
    token = analysis._MODEL_CONFIG.set(original)
    try:
        client.put('/api/model-config', json=payload(model='new-synthetic-model', api_key='new-synthetic-key'))
        assert analysis._getenv('LLM_MODEL') == 'synthetic-test-model'
        assert analysis._getenv('LLM_API_KEY') == FAKE_KEY
    finally:
        analysis._MODEL_CONFIG.reset(token)
    assert analysis._getenv('LLM_MODEL') == 'new-synthetic-model'


def test_connection_uses_saved_model_key_and_does_not_expose_provider_body(configured_app, monkeypatch):
    client, _, _ = configured_app
    client.put('/api/model-config', json=payload())
    requests = []
    def response(request):
        requests.append(request)
        assert request.headers['authorization'] == 'Bearer ' + FAKE_KEY
        assert json.loads(request.content)['model'] == 'synthetic-test-model'
        return httpx.Response(200, json={'choices': [{'message': {'content': 'OK'}}]})
    real_client = httpx.Client
    monkeypatch.setattr(analysis.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(response), **kwargs))
    tested = client.post('/api/model-config/test')
    assert tested.json()['ok'] and len(requests) == 1 and FAKE_KEY not in tested.text
    def unauthorized(request):
        return httpx.Response(401, json={'error': {'message': FAKE_KEY}})
    monkeypatch.setattr(analysis.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(unauthorized), **kwargs))
    tested = client.post('/api/model-config/test')
    assert tested.json()['ok'] is False and '401' in tested.json()['message'] and FAKE_KEY not in tested.text


def test_local_model_without_key_supported_and_corrupt_config_no_env_fallback(configured_app, monkeypatch):
    client, _, folder = configured_app
    result = client.put('/api/model-config', json=payload(base_url='http://127.0.0.1:1234/v1', api_key='', clear_key=True))
    assert result.json()['status']['configured'] and not result.json()['has_key']
    monkeypatch.setenv('OPENAI_API_KEY', 'must-not-fallback')
    (folder / 'model-config.json').write_text('{broken', encoding='utf-8')
    assert not model_config.snapshot().api_key
    assert not analysis.status()['configured']
    repaired = client.put('/api/model-config', json=payload())
    assert repaired.status_code == 200 and repaired.json()['has_key']


@pytest.mark.skipif(os.name != 'nt', reason='Actual DPAPI is Windows-only')
def test_actual_dpapi_survives_fresh_worker_process(configured_app):
    client, _, folder = configured_app
    assert client.put('/api/model-config', json=payload()).status_code == 200
    environment = dict(os.environ)
    environment['RESEARCH_DATA_DIR'] = str(folder)
    code = "from backend.app.model_config import snapshot; s=snapshot(); print(s.model == 'synthetic-test-model' and bool(s.api_key) and s.saved)"
    proc = subprocess.run([sys.executable, '-c', code], env=environment, capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0 and proc.stdout.strip() == 'True'


def test_pdf_fallback_without_external_tools(tmp_path, monkeypatch):
    pypdf = pytest.importorskip('pypdf')
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    writer = pypdf.PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
    stream = DecodedStreamObject()
    stream.set_data(b'BT /F1 12 Tf 20 250 Td (Synthetic PDF fallback extraction test.) Tj ET')
    page[NameObject('/Contents')] = writer._add_object(stream)
    data = io.BytesIO()
    writer.write(data)
    monkeypatch.setattr(analysis.shutil, 'which', lambda *_: None)
    pages = analysis._pdf_pages(data.getvalue(), tmp_path / 'unused.pdf')
    assert len(pages) == 1 and 'Synthetic PDF fallback' in pages[0]
