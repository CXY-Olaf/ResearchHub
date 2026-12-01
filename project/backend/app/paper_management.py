"""Atomic collection management and recoverable, evidence-aware permanent deletion."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil

from fastapi import HTTPException

from .settings import dumps, now

READING_STATUSES = frozenset(('unread', 'read', 'favorite', 'later', 'irrelevant'))
ACTIONS = READING_STATUSES | {'trash', 'restore', 'purge'}
SAFE_ID = re.compile(r'paper_[a-f0-9]{24}')


def _idle(db):
    if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone():
        raise HTTPException(409, '有任务正在排队或运行，请等待完成或取消后再管理资料。')


def _retained(db, encoded):
    # Inspect references inside SQLite, without loading report/review/document
    # payloads into Python. Generated documents and historical reports survive.
    sql = """
      SELECT json_extract(item.value,'$.id') AS paper_id
        FROM reports r,json_each(r.payload,'$.items') item
        WHERE json_extract(item.value,'$.id') IN (SELECT value FROM json_each(?))
      UNION SELECT json_extract(item.value,'$.id') FROM reports r,json_each(r.payload,'$.reviewed_items') item
        WHERE json_extract(item.value,'$.id') IN (SELECT value FROM json_each(?))
      UNION SELECT json_extract(item.value,'$.paper_id') FROM reports r,json_each(r.payload,'$.readings') item
        WHERE json_extract(item.value,'$.paper_id') IN (SELECT value FROM json_each(?))
      UNION SELECT paper_id FROM document_artifacts WHERE paper_id IN (SELECT value FROM json_each(?))
      UNION SELECT paper_id FROM document_tasks WHERE paper_id IN (SELECT value FROM json_each(?))
    """
    return {row['paper_id'] for row in db.execute(sql, (encoded,) * 5)}


def manage_papers(store, ids, action, confirmed=False):
    if action not in ACTIONS:
        raise HTTPException(422, '不支持的论文管理操作。')
    if not isinstance(ids, (list, tuple)) or not 1 <= len(ids) <= 10000 or any(not isinstance(pid, str) or not pid or len(pid) > 200 for pid in ids):
        raise HTTPException(422, '请选择1至10000篇有效论文。')
    ids = list(dict.fromkeys(ids))
    if action in ('trash', 'purge') and confirmed is not True:
        raise HTTPException(422, '删除前请明确确认所选论文。')
    encoded = dumps(ids)
    retained = set()
    with store.connect(True) as db:
        _idle(db)
        rows = db.execute('SELECT p.id,t.paper_id AS trashed FROM papers p LEFT JOIN paper_trash t ON t.paper_id=p.id WHERE p.id IN (SELECT value FROM json_each(?))', (encoded,)).fetchall()
        if len(rows) != len(ids):
            raise HTTPException(404, '部分论文已不存在，请刷新后重试；本次未修改任何论文。')
        if action == 'purge' and any(row['trashed'] is None for row in rows):
            raise HTTPException(409, '永久删除只适用于回收站中的论文；本次未修改任何论文。')
        if action in READING_STATUSES and any(row['trashed'] is not None for row in rows):
            raise HTTPException(409, '请先恢复回收站中的论文。')
        timestamp = now()
        if action == 'trash':
            db.execute('INSERT OR IGNORE INTO paper_trash(paper_id,deleted_at) SELECT id,? FROM papers WHERE id IN (SELECT value FROM json_each(?))', (timestamp, encoded))
        elif action == 'restore':
            db.execute('DELETE FROM paper_trash WHERE paper_id IN (SELECT value FROM json_each(?))', (encoded,))
        elif action in READING_STATUSES:
            # json_set modifies only the reading flag. Notes/manual labels and
            # any future annotation keys remain unchanged, in one statement.
            db.execute("INSERT INTO annotations(paper_id,payload,updated_at) SELECT p.id,json_set(COALESCE(a.payload,?), '$.reading_status',?),? FROM papers p LEFT JOIN annotations a ON a.paper_id=p.id WHERE p.id IN (SELECT value FROM json_each(?)) ON CONFLICT(paper_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at",
                       (dumps({'reading_status': 'unread', 'notes': '', 'manual_tags': {}}), action, timestamp, encoded))
        else:
            retained = _retained(db, encoded)
            db.execute('INSERT INTO paper_purges(paper_id,deleted_at,retained_evidence,cleanup_pending) SELECT p.id,?,CASE WHEN p.id IN (SELECT value FROM json_each(?)) THEN 1 ELSE 0 END,CASE WHEN p.id IN (SELECT value FROM json_each(?)) THEN 0 ELSE 1 END FROM papers p WHERE p.id IN (SELECT value FROM json_each(?)) ON CONFLICT(paper_id) DO UPDATE SET deleted_at=excluded.deleted_at,retained_evidence=excluded.retained_evidence,cleanup_pending=excluded.cleanup_pending',
                       (timestamp, dumps(sorted(retained)), dumps(sorted(retained)), encoded))
            db.execute('INSERT OR IGNORE INTO paper_exclusions(identity,paper_id,deleted_at) SELECT identity,paper_id,? FROM identities WHERE paper_id IN (SELECT value FROM json_each(?))', (timestamp, encoded))
            # Keep the canonical identity too, including older rows with an
            # incomplete identities table. Purged works cannot be rediscovered.
            db.execute('INSERT OR IGNORE INTO paper_exclusions(identity,paper_id,deleted_at) SELECT identity,id,? FROM papers WHERE id IN (SELECT value FROM json_each(?))', (timestamp, encoded))
            for table in ('job_paper_events', 'merge_candidates', 'evidence', 'readings', 'paper_versions', 'annotations', 'paper_trash', 'identities', 'papers_fts'):
                db.execute(f'DELETE FROM {table} WHERE paper_id IN (SELECT value FROM json_each(?))', (encoded,))
            db.execute('DELETE FROM papers WHERE id IN (SELECT value FROM json_each(?))', (encoded,))
    result = {'updated': len(ids), 'ids': ids, 'action': action}
    if action == 'purge':
        cleanup_purged_files(store)
        with store.connect() as db:
            pending = db.execute('SELECT COUNT(*) FROM paper_purges WHERE cleanup_pending=1 AND paper_id IN (SELECT value FROM json_each(?))', (encoded,)).fetchone()[0]
        result.update(cleanup_pending=bool(pending), retained_evidence=len(retained))
    return result


def cleanup_purged_files(store, limit=128):
    """Clean a bounded batch; failed/unsafe paths remain in the durable queue.

    Call on startup and periodically when idle to drain a large backlog. The
    write transaction excludes new active jobs during filesystem deletion.
    Shared evidence/cache and archived reports/documents are never touched.
    """
    cleaned = []
    with store.connect(True) as db:
        if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone():
            return {'cleaned': 0, 'cleanup_pending': bool(db.execute('SELECT 1 FROM paper_purges WHERE cleanup_pending=1 LIMIT 1').fetchone())}
        rows = db.execute('SELECT paper_id FROM paper_purges WHERE cleanup_pending=1 AND retained_evidence=0 ORDER BY deleted_at,paper_id LIMIT ?', (max(1, min(10000, int(limit))),)).fetchall()
        data_root = Path(store.root).resolve()
        paper_root = (data_root / 'papers').resolve()
        safe_root = paper_root.is_relative_to(data_root) and paper_root != data_root and paper_root.name == 'papers'
        for row in rows:
            pid = row['paper_id']
            if not safe_root or not SAFE_ID.fullmatch(pid):
                continue
            unresolved = paper_root / pid
            try:
                if unresolved.is_symlink() or getattr(unresolved, 'is_junction', lambda: False)():
                    continue
                target = unresolved.resolve()
                if not target.is_relative_to(paper_root) or target.parent != paper_root or target.name != pid:
                    continue
                if target.exists():
                    shutil.rmtree(target)
                cleaned.append(pid)
            except (OSError, ValueError, RuntimeError):
                # Interrupted cleanup remains recoverable. Never delete elsewhere
                # or substitute another shell/tool when a file is locked.
                continue
        if cleaned:
            db.execute('UPDATE paper_purges SET cleanup_pending=0 WHERE paper_id IN (SELECT value FROM json_each(?))', (dumps(cleaned),))
        pending = bool(db.execute('SELECT 1 FROM paper_purges WHERE cleanup_pending=1 LIMIT 1').fetchone())
    return {'cleaned': len(cleaned), 'cleanup_pending': pending}
