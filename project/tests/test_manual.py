from fastapi.testclient import TestClient
from backend.app import main, manual


def test_manual_endpoint_serves_backend_document_without_database(tmp_path, monkeypatch):
    monkeypatch.setattr(manual, 'APP_HOME', tmp_path / 'workspace')
    monkeypatch.setattr(manual, 'ROOT', tmp_path / 'bundle')
    path = tmp_path / 'bundle' / 'docs' / 'USER_MANUAL.md'
    path.parent.mkdir(parents=True)
    path.write_text('# Fixture user manual\n', encoding='utf-8')
    client = TestClient(main.app)
    response = client.get('/api/manual')
    client.close()
    assert response.status_code == 200
    assert response.json() == {'title': '使用手册', 'markdown': '# Fixture user manual\n'}
    assert response.headers['cache-control'] == 'no-cache'


def test_manual_prefers_editable_document_over_bundled_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(manual, 'APP_HOME', tmp_path)
    monkeypatch.setattr(manual, 'ROOT', tmp_path / 'bundle')
    editable = tmp_path / 'project' / 'docs' / 'USER_MANUAL.md'
    editable.parent.mkdir(parents=True)
    editable.write_text('Updated fixture manual', encoding='utf-8')
    assert manual.get_manual()['markdown'] == 'Updated fixture manual'


def test_missing_manual_returns_short_error_without_local_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(manual, 'APP_HOME', tmp_path / 'workspace')
    monkeypatch.setattr(manual, 'ROOT', tmp_path / 'bundle')
    client = TestClient(main.app)
    response = client.get('/api/manual')
    client.close()
    assert response.status_code == 503
    assert response.json() == {'detail': '使用手册暂不可用'}
