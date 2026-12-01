"""A webpage action controls only the owning instance and cannot race new jobs."""
import json

from fastapi.testclient import TestClient
import pytest

from backend.app import main
from backend.app.db import Store
from backend.app.desktop_control import COMMAND_FILE, read_command


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    store = Store(tmp_path)
    monkeypatch.setattr(main, 'Store', lambda: store)
    monkeypatch.setenv('RESEARCH_DESKTOP_INSTANCE', 'synthetic-desktop-instance')
    monkeypatch.setenv('RESEARCH_DESKTOP_CONTROL_TOKEN', 'synthetic-instance-control-token')
    with TestClient(main.app) as client:
        yield store, client


def test_no_desktop_process_does_not_offer_controls(desktop, monkeypatch):
    _, client = desktop
    monkeypatch.delenv('RESEARCH_DESKTOP_CONTROL_TOKEN')
    assert client.get('/api/desktop-control').json()['available'] is False
    assert client.post('/api/desktop-control', json={'action': 'quit', 'confirmed': True, 'token': ''}).status_code == 409


@pytest.mark.parametrize('action', ['restart', 'quit'])
def test_confirmed_instance_command_and_new_job_guard(desktop, action):
    store, client = desktop
    response = client.get('/api/desktop-control')
    assert response.headers['cache-control'] == 'no-store'
    state = response.json()
    assert state['available']
    body = {'action': action, 'confirmed': True, 'token': state['token']}
    assert client.post('/api/desktop-control', json={**body, 'token': 'stale'}).status_code == 403
    assert client.post('/api/desktop-control', json={**body, 'confirmed': False}).status_code == 422
    assert not (store.root / COMMAND_FILE).exists()
    assert client.post('/api/desktop-control', json=body).status_code == 202
    assert read_command(store.root, state['instance'], state['token']) == action
    assert read_command(store.root, 'different-instance', state['token']) is None
    assert read_command(store.root, state['instance'], 'different-token') is None
    assert client.get('/api/desktop-control').json()['pending'] == action
    with pytest.raises(ValueError, match='重启或退出'):
        store.create_job({'report_date': '2026-01-01', 'kind': 'daily', 'idempotency_key': 'synthetic-after-desktop-control'})
    other = 'quit' if action == 'restart' else 'restart'
    assert client.post('/api/desktop-control', json={**body, 'action': other}).status_code == 409
    (store.root / COMMAND_FILE).write_text(json.dumps({'instance': 'stale-instance', 'action': action, 'token': state['token']}), encoding='utf-8')
    assert client.get('/api/desktop-control').json()['pending'] is None
    assert store.create_job({'report_date': '2026-01-01', 'kind': 'daily', 'idempotency_key': 'synthetic-stale-command'})[0]['status'] == 'queued'


def test_active_tasks_and_nonlocal_page_cannot_exit(desktop):
    store, client = desktop
    state = client.get('/api/desktop-control').json()
    body = {'action': 'quit', 'confirmed': True, 'token': state['token']}
    assert client.post('/api/desktop-control', headers={'Origin': 'https://foreign.invalid'}, json=body).status_code == 403
    store.create_job({'report_date': '2026-01-01', 'kind': 'daily', 'idempotency_key': 'synthetic-active-desktop'})
    assert client.post('/api/desktop-control', json=body).status_code == 409
    assert not (store.root / COMMAND_FILE).exists()


def test_pdf_export_finishes_before_quit_and_cannot_start_after_quit(desktop):
    from backend.app.report_pdf import _exporting, is_busy
    from backend.app.documents.templates import DocumentError
    store, client = desktop
    state = client.get('/api/desktop-control').json()
    body = {'action':'quit','confirmed':True,'token':state['token']}
    with _exporting(store):
        assert is_busy(store.root)
        response = client.post('/api/desktop-control', json=body)
        assert response.status_code == 409
        assert 'PDF' in response.json()['detail']
        assert not (store.root / COMMAND_FILE).exists()
    assert not is_busy(store.root)
    assert client.post('/api/desktop-control', json=body).status_code == 202
    with pytest.raises(DocumentError, match='正在退出'):
        with _exporting(store):
            pytest.fail('must not start PDF after quit')
