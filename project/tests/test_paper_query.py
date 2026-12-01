"""Isolated query regression/performance contracts; synthetic fixture data only."""
from contextlib import contextmanager
import json

import pytest

from backend.app.db import Store
from backend.app.paper_query import query_papers

TAXONOMY = {'method': [{'id': 'memory'}, {'id': 'retrieval', 'parent': 'memory'}, {'id': 'episodic', 'parent': 'retrieval'}]}


@pytest.fixture
def store(tmp_path):
    result = Store(tmp_path)
    yield result
    result.engine.dispose()


def insert(store, ident, **extra):
    p = {'id': ident, 'title': 'Synthetic paper ' + ident, 'abstract': 'Synthetic streaming research.',
         'version': 'v2', 'version_id': ident + '_version2', 'reading_level': 'abstract_screened',
         'tags': {'domain': ['video'], 'task': ['perception'], 'method': ['episodic']},
         'source': 'arxiv', 'sources': ['arxiv'], 'published': '2026-01-02', **extra}
    with store.connect(True) as db:
        db.execute('INSERT INTO papers VALUES(?,?,?,?,?,?,?)', (ident, ident, p['title'], p['abstract'], json.dumps(p), '2026-01-01', extra.get('updated_at', '2026-01-02')))
        db.execute('INSERT INTO papers_fts VALUES(?,?,?)', (ident, p['title'], p['abstract']))
    return p


def annotate(store, ident, **value):
    with store.connect(True) as db:
        db.execute('INSERT OR REPLACE INTO annotations VALUES(?,?,?)', (ident, json.dumps(value), '2026-01-02'))


def reading(store, ident, rid, version, level, date, status='completed'):
    with store.connect(True) as db:
        db.execute('INSERT INTO readings VALUES(?,?,?,?)', (rid, ident, json.dumps({'paper_version': version, 'reading_level': level, 'status': status, 'markdown': 'large review fixture ' * 10000}), date))


def ids(store, **filters):
    return query_papers(store, {**filters, 'selection': 'ids'}, TAXONOMY)['ids']


def test_sql_pagination_constant_statements_and_only_page_payload_decoding(store, monkeypatch):
    for i in range(65):
        insert(store, f'p{i:03}')
    reading(store, 'p000', 'r0', 'v2', 'fulltext_read', '2026-01-03')
    def no_single_paper_calls(*args, **kwargs):
        raise AssertionError('N+1 Store.paper access')
    monkeypatch.setattr(store, 'paper', no_single_paper_calls)
    original_connect = store.connect
    statements = []
    @contextmanager
    def traced(*args, **kwargs):
        with original_connect(*args, **kwargs) as db:
            db.set_trace_callback(statements.append)
            try:
                yield db
            finally:
                db.set_trace_callback(None)
    monkeypatch.setattr(store, 'connect', traced)
    import backend.app.paper_query as module
    original_loads = module.json.loads
    decoded = []
    def loads(value, *args, **kwargs):
        decoded.append(value)
        return original_loads(value, *args, **kwargs)
    monkeypatch.setattr(module.json, 'loads', loads)
    first = query_papers(store, {'page_size': 5, 'page': 2}, TAXONOMY)
    assert first['total'] == 65 and len(first['items']) == 5
    assert [p['id'] for p in first['items']] == ['p005', 'p006', 'p007', 'p008', 'p009']
    assert len(decoded) == 5
    assert sum(s.lstrip().upper().startswith('SELECT ') for s in statements) == 2
    statements.clear()
    decoded.clear()
    second = query_papers(store, {'page_size': 50}, TAXONOMY)
    assert len(second['items']) == len(decoded) == 50
    assert sum(s.lstrip().upper().startswith('SELECT ') for s in statements) == 2
    assert second['items'][0]['reading_level'] == 'fulltext_read'
    assert all('large review fixture' not in text for text in decoded)
    assert not any('SELECT payload FROM readings' in statement for statement in statements)


def test_fts_uses_bm25_relevance_before_update_time_and_stable_ties(store):
    insert(store, 'weak', title='Synthetic long filler ' + 'unrelated ' * 80, abstract='memory ' + 'filler ' * 80, updated_at='2026-12-01')
    insert(store, 'strong', title='memory memory memory memory', abstract='memory memory', updated_at='2026-01-01')
    result = query_papers(store, {'q': 'memory'}, TAXONOMY)
    with store.connect() as db:
        expected = [r[0] for r in db.execute("SELECT paper_id FROM papers_fts WHERE papers_fts MATCH 'memory' ORDER BY bm25(papers_fts)")]
    assert [p['id'] for p in result['items']] == expected == ['strong', 'weak']
    assert ids(store, q='memory AND') == []  # user text is tokenized as literals
    assert ids(store, q='!!!') == []


def test_cross_axis_or_and_manual_override_and_method_descendants(store):
    insert(store, 'video')
    insert(store, 'speech', tags={'domain': ['speech'], 'task': ['turn'], 'method': ['retrieval']})
    insert(store, 'other', tags={'domain': ['video'], 'task': ['turn'], 'method': ['compression']})
    assert set(ids(store, domain='video,speech', method='memory')) == {'video', 'speech'}
    assert ids(store, domain='video,speech', task='turn', method='memory') == ['speech']
    annotate(store, 'video', notes='user note', manual_tags={'domain': ['speech'], 'method': []})
    assert 'video' not in ids(store, domain='video')
    assert 'video' not in ids(store, method='memory')
    actual = query_papers(store, {'domain': 'speech'}, TAXONOMY)['items']
    changed = next(p for p in actual if p['id'] == 'video')
    assert changed['tags']['method'] == [] and changed['suggested_tags']['method'] == ['episodic']
    assert changed['annotation']['notes'] == 'user note'


def test_reading_filter_is_annotation_or_latest_completed_current_version(store):
    insert(store, 'a')
    insert(store, 'b')
    insert(store, 'c')
    annotate(store, 'b', reading_status='favorite')
    reading(store, 'a', 'old', 'v1', 'reproduced', '2026-01-09')
    reading(store, 'a', 'current', 'a_version2', 'fulltext_read', '2026-01-03')
    reading(store, 'a', 'pending', 'v2', 'code_checked', '2026-01-10', status='pending')
    assert ids(store, reading_status='reproduced') == []
    assert ids(store, reading_status='fulltext_read') == ['a']
    assert set(ids(store, reading_status='fulltext_read,favorite')) == {'a', 'b'}
    assert set(ids(store, reading_status='abstract_screened')) == {'b', 'c'}
    reading(store, 'a', 'newer', 'v2', 'code_checked', '2026-01-04')
    assert ids(store, reading_status='fulltext_read') == []
    assert ids(store, reading_status='code_checked') == ['a']


def test_json_capability_modality_and_resource_filters(store):
    insert(store, 'av', input_modalities='audio', output_modalities=['text'], venue='ACL', track='findings', sources=['arxiv', 'ACL'],
           capabilities={'input_modalities': ['video'], 'output_modalities': ['audio'], 'duplex_scope': 'audio_visual', 'duplex': 'audio_only', 'runtime_av_only': True, 'continuous_input': {'status': 'claimed'}, 'streaming_output': 'unknown'},
           resources={'weights': {'status': 'partial'}, 'license': 'available'})
    insert(store, 'unknown', capabilities={}, resources={})
    assert ids(store, input='audio', output='text', source='ACL', venue='ACL', year='2026', track='findings') == ['av']
    assert ids(store, input='video') == []  # top-level modality overrides caps
    assert ids(store, duplex='audio_visual', runtime_av_only='true', capability='continuous_input:claimed,streaming_output:unknown') == ['av']
    assert ids(store, duplex='audio_only') == []  # explicit scope has precedence
    assert ids(store, openness='partial') == ['av']
    assert ids(store, openness='available') == ['av']
    assert ids(store, openness='unknown') == ['unknown']
    assert ids(store, capability="x'); DROP TABLE papers;--:unknown") == ['av', 'unknown']


def test_trash_and_id_selection_do_not_load_payloads(store, monkeypatch):
    insert(store, 'active')
    insert(store, 'trash')
    with store.connect(True) as db:
        db.execute('INSERT INTO paper_trash VALUES(?,?)', ('trash', '2026-01-01'))
    import backend.app.paper_query as module
    monkeypatch.setattr(module.json, 'loads', lambda *args: (_ for _ in ()).throw(AssertionError('ids must not decode payloads')))
    assert ids(store) == ['active']
    assert ids(store, trash=True) == ['trash']


def test_ids_selection_limit_is_checked_in_sql(store):
    with store.connect(True) as db:
        db.executemany('INSERT INTO papers VALUES(?,?,?,?,?,?,?)', ((str(i), str(i), 'Synthetic', '', '{}', '', '') for i in range(10001)))
    with pytest.raises(ValueError, match='10000'):
        ids(store)
    with store.connect(True) as db:
        db.execute("DELETE FROM papers WHERE id='10000'")
    assert len(ids(store)) == 10000


def test_top_level_null_input_does_not_fallback_and_missing_unknowns(store):
    insert(store, 'p', input_modalities=None, venue=None, resources={'weights': {'status': None}}, capabilities={'input_modalities': ['audio'], 'runtime_av_only': False})
    assert ids(store, input='audio') == []
    assert ids(store, venue='None', openness='None', runtime_av_only='false') == ['p']
    assert ids(store, venue='unknown') == []


def test_null_and_missing_capability_and_date_keep_legacy_distinction(store):
    insert(store, 'null', published=None, capabilities={'full_duplex': None, 'continuous_input': None})
    insert(store, 'missing')
    assert ids(store, duplex='unknown') == ['missing']
    assert ids(store, year='None', capability='continuous_input:None') == ['null']


def test_filter_options_come_from_active_or_trashed_papers(store):
    from backend.app.paper_query import filter_options
    insert(store, 'a', venue='ACL')
    insert(store, 'b', source='openreview', sources=['openreview'], published='2025-10-01', venue='ICLR')
    with store.connect(True) as db:
        db.execute('INSERT INTO paper_trash VALUES(?,?)', ('b', '2026-01-01'))
    options = filter_options(store)
    assert options['sources'] == [{'value':'arxiv','count':1}]
    assert options['years'] == [{'value':'2026','count':1}]
    assert options['venues'] == [{'value':'ACL','count':1}]
    assert filter_options(store, trash=True)['sources'] == [{'value':'openreview','count':1}]


def test_filter_options_expose_coarse_tag_groups_and_untagged(store):
    from backend.app.paper_query import filter_options
    insert(store, 'tagged', tags={'domain': ['video'], 'task': ['perception'], 'method': ['episodic']})
    insert(store, 'manual', tags={'domain': ['video'], 'task': ['perception'], 'method': ['episodic']})
    annotate(store, 'manual', manual_tags={'domain': ['speech'], 'task': [], 'method': []})
    insert(store, 'blank', tags={})
    options = filter_options(store, taxonomy=TAXONOMY)
    assert options['total'] == 3 and options['untagged'] == 1
    assert {item['value']: item['count'] for item in options['tags']['domain']} == {'speech': 1, 'video': 1}
    assert {item['value']: item['count'] for item in options['tags']['task']} == {'perception': 1}
    assert {item['value']: item['count'] for item in options['tags']['method']} == {'episodic': 1}
    assert options['groups']['method'] == [{'value': 'memory', 'count': 1}]


def test_untagged_filter_uses_effective_manual_tags(store):
    insert(store, 'tagged', tags={'domain': ['video'], 'task': [], 'method': []})
    insert(store, 'blank', tags={})
    insert(store, 'manual', tags={'domain': ['video'], 'task': [], 'method': ['episodic']})
    annotate(store, 'manual', manual_tags={'domain': [], 'task': [], 'method': []})
    assert set(ids(store, untagged=True)) == {'blank', 'manual'}
    assert set(ids(store)) == {'tagged', 'blank', 'manual'}


def test_reading_with_old_content_version_does_not_mark_current_paper_as_read(store):
    insert(store, 'a')
    payload = {'paper_version':'v2','paper_version_id':'a_version1','reading_level':'fulltext_read','status':'completed'}
    with store.connect(True) as db:
        db.execute('INSERT INTO readings VALUES(?,?,?,?)', ('read-old','a',json.dumps(payload),'2026-01-03'))
    assert ids(store, reading_status='fulltext_read') == []
    assert ids(store, reading_status='abstract_screened') == ['a']
