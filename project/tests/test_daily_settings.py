"""The visible daily totals match the generated report and its reading subset."""
from backend.app import main, pipeline
from .test_archive_retention import archive_app, candidate


def test_missing_legacy_total_uses_real_default(archive_app, monkeypatch):
    monkeypatch.setattr(main, 'config', lambda: {'preferences': {'deep_read_limit': 2}, 'sources': {}, 'queries': {}})
    prefs = archive_app.client.get('/api/settings').json()['preferences']
    assert prefs['report_limit'] == 23 and prefs['deep_read_limit'] == 2


def test_reading_cannot_exceed_daily_total(archive_app):
    client = archive_app.client
    assert client.patch('/api/settings', json={'preferences': {'report_limit': 10, 'deep_read_limit': 2}}).status_code == 200
    response = client.patch('/api/settings', json={'preferences': {'report_limit': 1}})
    assert response.status_code == 200
    assert response.json()['preferences']['deep_read_limit'] == 1
    rejected = client.patch('/api/settings', json={'preferences': {'deep_read_limit': 2}})
    assert rejected.status_code == 422 and '精读篇数' in rejected.json()['detail']
    assert client.get('/api/settings').json()['preferences']['deep_read_limit'] == 1


def test_report_count_above_23_is_saved_and_controls_the_actual_archive(archive_app):
    h = archive_app
    for count in (24, 50, 100, 1500):
        response = h.client.patch('/api/settings', json={'preferences': {'report_limit': count}})
        assert response.status_code == 200, response.text
        assert response.json()['preferences']['report_limit'] == count
    assert h.client.get('/api/settings').json()['ranges']['report_limit'] == [1, None]
    for value in (0, -1, 2.5, True, '50', None):
        assert h.client.patch('/api/settings', json={'preferences': {'report_limit': value}}).status_code == 422
    h.preferences['report_limit'] = 50
    job = h.run('2026-11-25', [candidate(i) for i in range(1, 31)])
    assert job['status'] == 'completed'
    assert len(h.store.report('2026-11-25')['items']) == 30
    assert len(h.client.get('/api/papers?selection=ids').json()['ids']) == 30
    # The separate candidate budget retains its existing validation.
    assert h.client.patch('/api/settings', json={'preferences': {'max_candidates': 1001}}).status_code == 422


def test_zero_reading_is_an_explicit_skip(archive_app):
    h = archive_app
    assert h.run('2026-11-25', [candidate(1)])['status'] == 'completed'
    report = h.store.report('2026-11-25')
    step = next(step for step in report['prompt_runs'] if step['feature'] == 'deep_read')
    assert step['status'] == 'skipped' and '用户在论文库选择' in step['reason']
    assert report['readings'] == []


def test_daily_never_reads_papers_even_when_old_quota_is_positive(archive_app, monkeypatch):
    h = archive_app
    h.preferences.update(report_limit=1, deep_read_limit=2, max_model_calls=4)
    monkeypatch.setattr(pipeline.analysis, 'status', lambda *_args, **_kwargs: {'configured': True, 'mode': 'openai_compatible'})
    read = []
    def reader(paper, directory, cancelled, emit):
        read.append(paper['title'])
        emit('模型调用开始', {'feature': 'deep_read', 'call_id': 'synthetic-daily-read'})
        return {'status': 'completed', 'paper_id': paper['id'], 'paper_version': paper['version'],
                'reading_level': 'fulltext_partial', 'markdown': 'Synthetic reading fixture', 'evidence': [],
                'gaps': [], 'coverage': {}, 'model_calls_actual': 1}
    monkeypatch.setattr(pipeline.analysis, 'read_paper', reader)
    background = {**candidate(1, score=99), 'published': '2020-01-01T00:00:00+00:00'}
    result = h.run('2026-11-25', [background, candidate(2, score=80), candidate(3, score=70)])
    assert result['status'] == 'completed', result.get('error')
    report = h.store.report('2026-11-25')
    assert read == []
    assert len(report['items']) == 1
    assert report['readings'] == [] and report['summary']['deep_reads'] == 0
    assert len(h.client.get('/api/papers').json()['items']) == 3
