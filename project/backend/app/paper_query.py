"""SQL-filtered, ranked paper pages without per-paper reads or reading payloads."""
from __future__ import annotations

import json
import re

# Rows without this derived workflow field are pre-upgrade/manual library
# records. Pending collection rows are recovery cache, not formal library.
LIBRARY_VISIBLE_SQL = "COALESCE(json_extract(p.payload,'$.library_state'),'reviewed') <> 'candidate'"

def _split(value):
    return set(str(value).split(',')) if value else set()


def _scalar(path, default='unknown', document='p.payload'):
    # Preserve Python str() semantics for present JSON null/booleans, while
    # absent values use the original endpoint's field-specific default.
    return (f"CASE json_type({document},'{path}') WHEN 'null' THEN 'None' "
            f"WHEN 'true' THEN 'True' WHEN 'false' THEN 'False' "
            f"ELSE COALESCE(CAST(json_extract({document},'{path}') AS TEXT),'{default}') END")


def _array(path, document='p.payload'):
    return (f"CASE json_type({document},'{path}') WHEN 'array' THEN json_extract({document},'{path}') "
            f"WHEN 'text' THEN json_array(json_extract({document},'{path}')) ELSE '[]' END")


def _effective_tags(axis):
    """Manual tags override automatic coarse tags for one controlled axis."""
    return (f"CASE WHEN json_type(a.payload,'$.manual_tags.{axis}') IS NOT NULL "
            f"THEN COALESCE(json_extract(a.payload,'$.manual_tags.{axis}'),'[]') "
            f"ELSE COALESCE(json_extract(p.payload,'$.tags.{axis}'),'[]') END")


def _parsed_tags(value):
    try:
        tags = json.loads(value) if value else []
    except (TypeError, ValueError):
        return set()
    if not isinstance(tags, list):
        return set()
    return {str(tag) for tag in tags if isinstance(tag, str) and tag}


def _root_map(taxonomy):
    """Map every tag to its top-level group; method tags can be nested."""
    result = {}
    for axis in ('domain', 'task', 'method'):
        items = {tag['id']: tag for tag in (taxonomy or {}).get(axis, [])
                 if isinstance(tag, dict) and tag.get('id')}
        for tag_id in items:
            current, seen = tag_id, set()
            while (current in items and current not in seen
                   and isinstance(items[current].get('parent'), str)
                   and items[current]['parent'] in items):
                seen.add(current)
                current = items[current]['parent']
            result[(axis, tag_id)] = current
    return result


def _reading_level():
    # JSON only extracts the level, never materializes full review text in Python.
    # IS (rather than =) also preserves None-version equality in Store.paper.
    return ("COALESCE((SELECT json_extract(r.payload,'$.reading_level') FROM readings r "
            "WHERE r.paper_id=p.id AND json_extract(r.payload,'$.status')='completed' "
            "AND (json_extract(r.payload,'$.paper_version') IS json_extract(p.payload,'$.version') "
            "OR json_extract(r.payload,'$.paper_version') IS json_extract(p.payload,'$.version_id')) "
            "AND (json_extract(r.payload,'$.paper_version_id') IS NULL OR json_extract(r.payload,'$.paper_version_id')=json_extract(p.payload,'$.version_id')) "
            "ORDER BY r.created_at DESC LIMIT 1), "
            "json_extract(p.payload,'$.reading_level'),'abstract_screened')")


def filter_options(store, trash=False, taxonomy=None):
    """Offer values actually present in this library, without decoding full papers."""
    from collections import Counter
    axes = ('domain', 'task', 'method')
    tag_columns = ','.join(_effective_tags(axis) + f' AS {axis}_tags' for axis in axes)
    with store.connect() as db:
        rows = db.execute(
            "SELECT json_extract(p.payload,'$.source') AS source,"
            "substr(json_extract(p.payload,'$.published'),1,4) AS year,"
            "json_extract(p.payload,'$.venue') AS venue," + tag_columns +
            " FROM papers p LEFT JOIN annotations a ON a.paper_id=p.id WHERE " +
            ('' if trash else 'NOT ') + 'EXISTS(SELECT 1 FROM paper_trash t WHERE t.paper_id=p.id) AND ' + LIBRARY_VISIBLE_SQL).fetchall()
    result = {}
    for field, name in (('source', 'sources'), ('year', 'years'), ('venue', 'venues')):
        values = Counter(row[field] for row in rows if isinstance(row[field], str) and row[field].strip()
                         and (field != 'year' or re.fullmatch(r'\d{4}', row[field])))
        result[name] = [{'value': value, 'count': values[value]} for value in sorted(values, reverse=field == 'year')]
    # Coarse-reading tags are the library's classification vocabulary. Counts
    # use the same manual-override precedence as the paper filters.
    tag_counts = {axis: Counter() for axis in axes}
    group_counts = {axis: Counter() for axis in axes}
    roots = _root_map(taxonomy)
    untagged = 0
    for row in rows:
        paper_values = {}
        for axis in axes:
            values = _parsed_tags(row[axis + '_tags'])
            paper_values[axis] = values
            tag_counts[axis].update(values)
        if not any(paper_values.values()):
            untagged += 1
        for axis, values in paper_values.items():
            if values:
                group_counts[axis].update({roots.get((axis, value), value) for value in values})
    result['total'] = len(rows)
    result['untagged'] = untagged
    result['tags'] = {axis: [{'value': value, 'count': count} for value, count in
                              sorted(tag_counts[axis].items(), key=lambda item: (-item[1], item[0]))]
                      for axis in axes}
    result['groups'] = {axis: [{'value': value, 'count': count} for value, count in
                                sorted(group_counts[axis].items(), key=lambda item: (-item[1], item[0]))]
                        for axis in axes}
    return result


def query_papers(store, filters: dict, taxonomy: dict) -> dict:
    """Keep OR-within/AND-across semantics; run two SELECTs regardless of page size.

    The caller retains FastAPI's usual parameter validation. This module also
    bounds pagination when called directly and parameterizes every filter value.
    """
    page = max(1, int(filters.get('page', 1)))
    page_size = max(1, min(100, int(filters.get('page_size', 20))))
    ids_only = filters.get('selection') == 'ids'
    empty = {'ids': [], 'total': 0} if ids_only else {'items': [], 'total': 0, 'page': page, 'page_size': page_size}
    conditions, args = [LIBRARY_VISIBLE_SQL], []

    def isin(expression, values):
        args.append(json.dumps(sorted(values), ensure_ascii=False))
        return f"({expression}) IN (SELECT value FROM json_each(?))"

    def intersects(array, values):
        return f"EXISTS (SELECT 1 FROM json_each({array}) actual WHERE {isin('actual.value', values)})"

    joins = 'papers p LEFT JOIN annotations a ON a.paper_id=p.id'
    order = 'p.updated_at DESC,p.id ASC'
    query = str(filters.get('q') or '')
    if query.strip():
        terms = re.findall(r'\w+', query, re.UNICODE)[:20]
        if not terms:
            return empty
        joins += ' JOIN papers_fts ON papers_fts.paper_id=p.id'
        conditions.append('papers_fts MATCH ?')
        args.append(' AND '.join('"' + term + '"' for term in terms))
        order = 'bm25(papers_fts) ASC,p.updated_at DESC,p.id ASC'

    trash = filters.get('trash', False)
    if isinstance(trash, str):
        trash = trash.lower() in ('true', '1', 'yes', 'on')
    conditions.append(('' if trash else 'NOT ') + 'EXISTS (SELECT 1 FROM paper_trash t WHERE t.paper_id=p.id)')
    selected = {axis: _split(filters.get(axis)) for axis in ('domain', 'task', 'method')}
    registry = {**taxonomy, **taxonomy.get('axes', {})}.get('method', [])
    if selected['method']:
        while True:
            expanded = selected['method'] | {tag['id'] for tag in registry if tag.get('parent') in selected['method']}
            if expanded == selected['method']:
                break
            selected['method'] = expanded
    for axis, requested in selected.items():
        if requested:
            conditions.append(intersects(_effective_tags(axis), requested))
    if filters.get('untagged'):
        conditions.append('(' + ' AND '.join(
            f"(json_type({_effective_tags(axis)}) IS NULL OR json_type({_effective_tags(axis)}) <> 'array' "
            f"OR json_array_length({_effective_tags(axis)})=0)" for axis in ('domain', 'task', 'method')) + ')')
    reading = _reading_level()
    if filters.get('reading_status'):
        requested = _split(filters['reading_status'])
        annotation_status = "CASE WHEN json_type(a.payload,'$.reading_status') IS NULL THEN 'unread' ELSE json_extract(a.payload,'$.reading_status') END"
        conditions.append('(' + isin(annotation_status, requested) + ' OR ' + isin(reading, requested) + ')')
    for key in ('venue', 'track'):
        if filters.get(key):
            conditions.append(isin(_scalar('$.' + key), _split(filters[key])))
    if filters.get('year'):
        conditions.append(isin("substr(" + _scalar('$.published', default='') + ",1,4)", _split(filters['year'])))
    if filters.get('source'):
        requested = _split(filters['source'])
        conditions.append('(' + intersects(_array('$.sources'), requested) + ' OR ' + isin("json_extract(p.payload,'$.source')", requested) + ')')
    for filter_key, key in (('input', 'input_modalities'), ('output', 'output_modalities')):
        if filters.get(filter_key):
            actual = (f"CASE WHEN json_type(p.payload,'$.{key}') IS NOT NULL THEN {_array('$.' + key)} "
                      f"ELSE {_array('$.capabilities.' + key)} END")
            conditions.append(intersects(actual, _split(filters[filter_key])))
    if filters.get('duplex'):
        # Presence (including explicit null) determines the precedence, as dict.get.
        actual = ("CASE WHEN json_type(p.payload,'$.capabilities.duplex_scope') IS NOT NULL THEN json_extract(p.payload,'$.capabilities.duplex_scope') "
                  "WHEN json_type(p.payload,'$.capabilities.duplex') IS NOT NULL THEN json_extract(p.payload,'$.capabilities.duplex') "
                  "WHEN json_type(p.payload,'$.capabilities.full_duplex') IS NOT NULL THEN json_extract(p.payload,'$.capabilities.full_duplex') ELSE 'unknown' END")
        conditions.append(isin(actual, _split(filters['duplex'])))
    if filters.get('runtime_av_only'):
        conditions.append(isin('lower(' + _scalar('$.capabilities.runtime_av_only') + ')', _split(filters['runtime_av_only'])))
    if filters.get('capability'):
        for condition in str(filters['capability']).split(','):
            key, _, expected = condition.partition(':')
            # Dynamic keys are data to json_each, never interpolated JSON/SQL paths.
            actual = ("COALESCE((SELECT CASE c.type WHEN 'object' THEN " + _scalar('$.status', document='c.value') +
                      " WHEN 'null' THEN 'None' WHEN 'true' THEN 'True' WHEN 'false' THEN 'False' ELSE CAST(c.value AS TEXT) END "
                      "FROM json_each(COALESCE(json_extract(p.payload,'$.capabilities'),'{}')) c WHERE c.key=? LIMIT 1),'unknown')")
            conditions.append('(' + actual + ')=?')
            args.extend((key, expected or 'unknown'))
    if filters.get('openness'):
        resources = "CASE WHEN json_type(p.payload,'$.resources')='object' THEN json_extract(p.payload,'$.resources') ELSE '{}' END"
        state = ("CASE res.type WHEN 'object' THEN " + _scalar('$.status', document='res.value') +
                 " WHEN 'null' THEN 'None' WHEN 'true' THEN 'True' WHEN 'false' THEN 'False' ELSE CAST(res.value AS TEXT) END")
        requested = _split(filters['openness'])
        conditions.append('(EXISTS (SELECT 1 FROM json_each(' + resources + ') res WHERE ' + isin(state, requested) + ')' +
                          (' OR NOT EXISTS (SELECT 1 FROM json_each(' + resources + '))' if 'unknown' in requested else '') + ')')
    where = ' WHERE ' + ' AND '.join(conditions)
    with store.connect() as db:
        # Count and page share one read snapshot during concurrent worker updates.
        db.execute('BEGIN')
        total = db.execute('SELECT COUNT(*) FROM ' + joins + where, args).fetchone()[0]
        if ids_only:
            if total > 10000:
                raise ValueError('请缩小筛选范围后选择，单次最多管理 10000 篇。')
            rows = db.execute('SELECT p.id FROM ' + joins + where + ' ORDER BY ' + order + ' LIMIT 10000', args).fetchall()
            return {'ids': [row['id'] for row in rows], 'total': total}
        rows = db.execute("SELECT json_remove(p.payload,'$.readings','$.versions') AS payload,a.payload AS annotation," + reading +
                          ' AS reading_level FROM ' + joins + where + ' ORDER BY ' + order + ' LIMIT ? OFFSET ?',
                          args + [page_size, (page - 1) * page_size]).fetchall()
    items = []
    for row in rows:
        item = json.loads(row['payload'])
        annotation = json.loads(row['annotation']) if row['annotation'] else {'reading_status': 'unread', 'notes': '', 'manual_tags': {}}
        auto = item.get('tags', {'domain': [], 'task': [], 'method': []})
        item.update(in_trash=bool(trash), annotation=annotation, suggested_tags=auto,
                    tags={**auto, **annotation.get('manual_tags', {})}, reading_level=row['reading_level'])
        items.append(item)
    return {'items': items, 'total': total, 'page': page, 'page_size': page_size}
