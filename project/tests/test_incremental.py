from backend.app import collectors, pipeline
from tests.test_archive_retention import archive_app, candidate


def test_incremental_window_is_short_but_preserves_unfinished_source_page():
    cfg = {'incremental': True, 'preferences': {'overlap_days': 7}, 'checkpoints': {
        'arxiv|done': {'watermark': '2026-11-30T08:00:00+00:00'},
        'arxiv|unfinished': {'next_cursor': 40, 'window_start': '2026-11-23T00:00:00+00:00', 'window_end': '2026-11-30T08:00:00+00:00'},
    }}
    _, start, end = collectors._query_window(cfg, 'arxiv', 'done', '2026-11-23', '2026-11-30T09:00:00+00:00')
    assert start == '2026-11-29T08:00:00+00:00'
    _, start, end = collectors._query_window(cfg, 'arxiv', 'unfinished', '2026-11-23', '2026-11-30T09:00:00+00:00')
    assert start == '2026-11-23T00:00:00+00:00' and end == '2026-11-30T08:00:00+00:00'
    _, start, end = collectors._query_window(cfg, 'arxiv', 'new-source', '2026-11-23', '2026-11-30T09:00:00+00:00')
    assert start == '2026-11-23'


def test_refresh_analyzes_only_changed_papers_and_keeps_original_results(archive_app, monkeypatch):
    h = archive_app
    h.run('2026-11-25', [candidate(1)])
    seen = {}
    def stage(feature, template, papers, *_args):
        seen[feature] = [p['arxiv_id'] for p in papers]
        return {'feature': feature, 'status': 'completed', 'reason': 'synthetic fixture', 'items': [], 'model_calls_actual': 0}
    monkeypatch.setattr(pipeline.prompt_analysis, 'run_stage', stage)
    h.preferences['verify_limit'] = 5
    verified = []
    monkeypatch.setattr(pipeline.collectors, 'verify', lambda p, *_args: verified.append(p['arxiv_id']) or {})
    job = h.run('2026-11-25', [candidate(1), candidate(2)], refresh=True)
    assert job['status'] == 'completed', job['error']
    for feature in ('screen', 'classify', 'verify'):
        assert seen[feature] == [candidate(2)['arxiv_id']]
    assert set(seen['synthesize']) == {candidate(1)['arxiv_id'], candidate(2)['arxiv_id']}
    assert verified == [candidate(2)['arxiv_id']]
    assert len(h.store.report('2026-11-25')['items']) == 2
