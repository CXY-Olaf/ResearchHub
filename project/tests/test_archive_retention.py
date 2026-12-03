"""Daily archive retention acceptance with isolated synthetic research records.

The real pipeline, SQLite revisions, HTTP exports, and filesystem materialization
are exercised together. Collectors are stubbed; neither production data nor model
credentials are read.
"""
from copy import deepcopy
import hashlib
import json

from fastapi.testclient import TestClient
import pytest

from backend.app import main, pipeline, reports, prompt_templates
from backend.app.db import Store


class ArchiveHarness:
    def __init__(self, store, client, preferences):
        self.store = store
        self.client = client
        self.preferences = preferences
        self.next_collection = {'papers': [], 'coverage': []}
        self.collection_override = None
        self.clock = '2026-11-25T08:00:00+00:00'
        self.serial = 0

    def collect(self, *args, **kwargs):
        if self.collection_override:
            return self.collection_override(*args, **kwargs)
        return deepcopy(self.next_collection)

    def run(self, day, candidates=(), *, refresh=False, clock=None):
        self.serial += 1
        if clock is not None:
            self.clock = clock
        self.next_collection = {'papers': list(candidates), 'coverage': [{
            'source': 'synthetic-fixture', 'query': 'archive-retention-only',
            'status': 'success' if candidates else 'empty', 'count': len(candidates),
        }]}
        response = self.client.post('/api/jobs', json={
            'report_date': day, 'idempotency_key': f'archive-retention-{self.serial}',
            'kind': 'daily', 'refresh': refresh,
        })
        assert response.status_code == 202, response.text
        job = self.store.claim('archive-fixture-worker')
        assert job['id'] == response.json()['job_id']
        pipeline.run(self.store, job, 'archive-fixture-worker')
        return self.store.job(job['id'])

    def export(self, day, revision):
        result = {}
        for format in ('json', 'markdown', 'manifest'):
            response = self.client.get(f'/api/reports/{day}/export', params={'format': format, 'revision': revision})
            assert response.status_code == 200
            result[format] = response.content
        return result

    def folder(self, day):
        return self.store.root / 'reports' / day[:4] / day[5:7] / day


@pytest.fixture
def archive_app(tmp_path, monkeypatch):
    store = Store(tmp_path)
    prompt_templates.ensure_builtins(store)
    with store.connect(True) as db:
        db.execute("UPDATE prompt_bindings SET enabled=0 WHERE feature<>'deep_read'")
    preferences = {'initialize_history': False, 'verify_limit': 0, 'deep_read_limit': 0,
                   'report_limit': 23, 'min_relevance': 25, 'overlap_days': 7}
    monkeypatch.setattr(main, 'Store', lambda: store)
    monkeypatch.setattr(main, 'today', lambda: '2026-11-26')
    monkeypatch.setattr(pipeline, 'config', lambda: {'preferences': dict(preferences), 'sources': {}, 'queries': {}, 'taxonomy': {}})
    monkeypatch.setattr(pipeline.analysis, 'status', lambda *_args, **_kwargs: {'configured': False, 'mode': 'disabled'})
    monkeypatch.setattr(pipeline.collectors, 'classify', lambda candidate: {})
    monkeypatch.setattr(pipeline.analysis, 'read_paper', lambda *_args, **_kwargs: pytest.fail('archive retention must not call a model'))
    with TestClient(main.app) as client:
        harness = ArchiveHarness(store, client, preferences)
        # Job windows must use the synthetic clock too; fixed-date fixtures
        # otherwise age out of the seven-day window as the real date advances.
        monkeypatch.setattr('backend.app.db.now', lambda: harness.clock)
        monkeypatch.setattr(pipeline.collectors, 'collect', harness.collect)
        monkeypatch.setattr(reports, 'now', lambda: harness.clock)
        yield harness


def candidate(number=1, *, version='v1', title=None, score=80, weights='unknown'):
    return {
        'title': title or f'Synthetic retained research record {number}',
        'authors': [f'Synthetic retention author {number}'],
        'arxiv_id': f'2611.{number:05d}', 'version': version,
        'abstract': 'Synthetic archive-retention test; this is not a real paper.',
        'source': 'synthetic-fixture', 'url': f'https://example.org/synthetic-retention/{number}',
        'published': '2026-11-25T00:00:00+00:00', 'updated': '2026-11-25T00:00:00+00:00',
        'venue_status': 'unknown',
        'tags': {'domain': ['video_streaming'], 'task': ['continuous_perception'], 'method': ['memory_retrieval']},
        'relevance': {'score': score, 'reason': 'Synthetic test data only.'},
        'resources': {'weights': {'status': weights}},
    }


def test_same_day_findings_and_all_revisions_survive_quota_change_and_next_day_updates(archive_app):
    h = archive_app
    day1, day2 = '2026-11-25', '2026-11-26'
    first = h.run(day1, [candidate(1), candidate(2, score=70)])
    assert first['status'] == 'completed'
    original = h.store.report(day1)
    original_ids = {p['id'] for p in original['items']}
    assert len(original_ids) == 2
    frozen = {original['revision_id']: h.export(day1, original['revision_id'])}

    # A successful check with zero new candidates must preserve today's findings.
    no_delta = h.run(day1, [], refresh=True, clock='2026-11-25T09:00:00+00:00')
    assert no_delta['status'] == 'completed'
    cumulative = h.store.report(day1)
    assert {p['id'] for p in cumulative['items']} == original_ids
    assert cumulative['summary']['new_papers'] == 2
    assert cumulative['summary']['processed_this_run'] == 0
    frozen[cumulative['revision_id']] = h.export(day1, cumulative['revision_id'])

    # An explicitly smaller display limit may change the latest list, but cannot
    # remove the previously exported findings or their immutable source snapshots.
    h.preferences['report_limit'] = 1
    h.run(day1, [candidate(3, score=99)], refresh=True, clock='2026-11-25T10:00:00+00:00')
    limited = h.store.report(day1)
    assert len(limited['items']) == 1 and limited['items'][0]['title'].endswith('3')
    assert limited['summary']['new_papers'] == 3
    frozen[limited['revision_id']] = h.export(day1, limited['revision_id'])

    # Next-day canonical updates deliberately replace title and artifact state.
    h.preferences['report_limit'] = 23
    updated = candidate(1, version='v2', title='Synthetic next-day renamed research record', weights='available')
    h.run(day2, [updated], clock='2026-11-26T08:00:00+00:00')
    current_paper = h.store.paper(original['items'][0]['id'])
    assert current_paper['title'] == updated['title']
    assert current_paper['resources']['weights']['status'] == 'available'
    assert current_paper['version_id'] != original['items'][0]['version_id']

    revisions = h.client.get(f'/api/reports/{day1}/revisions').json()['items']
    assert {r['revision_id'] for r in revisions} == set(frozen)
    assert {r['report_date'] for r in h.client.get('/api/reports').json()['items']} == {day1, day2}
    for revision, exports in frozen.items():
        assert h.export(day1, revision) == exports
        old_report = json.loads(exports['json'])
        old_manifest = json.loads(exports['manifest'])
        assert old_report['manifest'] == old_manifest
        assert updated['title'].encode() not in exports['markdown']
        for reference in old_manifest['papers']:
            with h.store.connect() as db:
                version = db.execute('SELECT content_hash,payload FROM paper_versions WHERE id=?', (reference['version_id'],)).fetchone()
            assert version is not None and version['content_hash'] == reference['content_hash']
            snapshot = json.loads(version['payload'])
            assert snapshot['version_id'] == reference['version_id']
            assert snapshot['content_hash'] == reference['content_hash']


def test_cancelled_or_failed_refresh_leaves_successful_report_and_files_untouched(archive_app):
    h = archive_app
    day = '2026-11-25'
    h.run(day, [candidate()])
    successful = h.store.report(day)
    before = h.export(day, successful['revision_id'])
    folder = h.folder(day)
    files_before = {name: (folder / name).read_bytes() for name in ('report.json', 'report.md', 'manifest.json')}

    def failed_collection(*_args, **_kwargs):
        raise TimeoutError('Synthetic failed refresh before any report is produced')
    h.collection_override = failed_collection
    failed = h.run(day, refresh=True, clock='2026-11-25T11:00:00+00:00')
    assert failed['status'] == 'failed'

    def cancelled_collection(*_args, **_kwargs):
        with h.store.connect(True) as db:
            db.execute("UPDATE jobs SET cancel_requested=1 WHERE status='running'")
        return {'papers': [candidate(99)], 'coverage': []}
    h.collection_override = cancelled_collection
    cancelled = h.run(day, refresh=True, clock='2026-11-25T12:00:00+00:00')
    assert cancelled['status'] == 'cancelled'
    assert h.client.get(f'/api/reports/{day}').json()['revision_id'] == successful['revision_id']
    assert h.export(day, successful['revision_id']) == before
    assert len(h.client.get(f'/api/reports/{day}/revisions').json()['items']) == 1
    assert {name: (folder / name).read_bytes() for name in files_before} == files_before


def test_reconcile_recovers_every_day_revision_and_old_replay_keeps_latest(archive_app):
    h = archive_app
    day1, day2 = '2026-11-25', '2026-11-26'
    first_job = h.run(day1, [candidate()])
    first = h.store.report(day1)
    h.run(day1, [candidate(2)], refresh=True, clock='2026-11-25T10:00:00+00:00')
    latest_day1 = h.store.report(day1)
    h.run(day2, [candidate(3)], clock='2026-11-26T08:00:00+00:00')

    expected = {}
    for folder in (h.folder(day1), h.folder(day2)):
        for path in folder.rglob('*'):
            if path.is_file():
                assert path.resolve().is_relative_to(h.store.root.resolve())
                expected[path] = hashlib.sha256(path.read_bytes()).hexdigest()
    assert len(expected) == 15  # 2 current-date bundles + 3 immutable revision bundles.
    for path in expected:
        path.unlink()
    assert not any(path.exists() for path in expected)

    reports.reconcile(h.store)
    assert {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in expected} == expected
    # Recovery followed by replay of an old committed job cannot roll back the
    # current-day bundle or the API's current revision pointer.
    replay = reports.archive(h.store, first_job, [], [], [])
    assert replay['revision_id'] == first['revision_id']
    assert h.store.report(day1)['revision_id'] == latest_day1['revision_id']
    assert json.loads((h.folder(day1) / 'report.json').read_text(encoding='utf-8'))['revision_id'] == latest_day1['revision_id']
    assert {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in expected} == expected
