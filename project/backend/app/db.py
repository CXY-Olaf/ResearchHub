from __future__ import annotations

import hashlib
import copy
import json
import re
import shutil
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event

from .settings import DATA, ROOT, atomic_json, dumps, now
from .migrations import apply_migrations

ACTIVE = ('queued', 'running')
TERMINAL = ('completed', 'partial', 'failed', 'cancelled')


def decode(text, default=None):
    return json.loads(text) if text else ({} if default is None else default)


def identities(paper: dict) -> list[str]:
    result = []
    if re.fullmatch(r'[a-f0-9]{64}', str(paper.get('uploaded_pdf_sha256') or '')):
        # Keep an explicitly uploaded copy stable while online metadata adds
        # identifiers that may already belong to an automatically collected row.
        return ['uploaded_pdf:' + paper['uploaded_pdf_sha256']]
    aid = paper.get('arxiv_id')
    if aid:
        aid = re.sub(r'v\d+$', '', aid.removeprefix('https://arxiv.org/abs/'))
        result.append('arxiv:' + aid)
    if paper.get('doi'):
        result.append('doi:' + paper['doi'].lower().removeprefix('https://doi.org/'))
    for key, value in (paper.get('source_ids') or {}).items():
        if value and key.lower() in ('openreview', 'anthology', 'cvf'):
            result.append(f'{key}:{value}')
    # Exact normalized title AND author identity is a conservative fallback.
    title = re.sub(r'[^\w]', '', paper.get('title', '').lower())
    authors = paper.get('authors') or []
    authors = sorted(str(a.get('name', a) if isinstance(a, dict) else a).lower().strip() for a in authors)
    fallback = 'title_author:' + hashlib.sha256(dumps([title, authors]).encode()).hexdigest()
    if title and authors:
        result.append(fallback)
    return result or ['url:' + str(paper.get('url') or uuid.uuid4().hex)]


def substantive(value):
    """Verification time and request diagnostics are not research events."""
    if isinstance(value, dict):
        return {k: substantive(v) for k, v in value.items() if k not in ('checked_at', 'retrieved_at', 'verified_at', 'last_checked', 'last_success', 'elapsed_seconds', 'cache_hit')}
    if isinstance(value, list):
        return [substantive(v) for v in value]
    return value


def resource_signature(resources):
    # A README-only commit or a changed evidence URL is not a resource release.
    result = {}
    for key, value in (resources or {}).items():
        if isinstance(value, dict):
            if value.get('status', 'unknown') == 'unknown' and not value.get('paths'):
                continue
            result[key] = {k: value[k] for k in ('status', 'paths', 'gated', 'license') if k in value}
            if isinstance(result[key].get('paths'), list):
                result[key]['paths'] = sorted(result[key]['paths'])
        else:
            result[key] = value
    return result


class Store:
    def __init__(self, data_dir: Path = DATA):
        self.root = Path(data_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine('sqlite:///' + str(self.root / 'research.db'), connect_args={'timeout': 30, 'check_same_thread': False})

        @event.listens_for(self.engine, 'connect')
        def pragmas(connection, _):
            connection.row_factory = sqlite3.Row
            connection.execute('PRAGMA foreign_keys=ON')
            connection.execute('PRAGMA busy_timeout=30000')
            connection.execute('PRAGMA journal_mode=WAL')

        with self.connect() as db:
            apply_migrations(db, ROOT / 'backend' / 'migrations')
        from .coarse_reading import reconcile_legacy_candidates
        reconcile_legacy_candidates(self)
        with self.connect(True) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='papers'").fetchone():
                db.execute("UPDATE papers SET payload=json_set(payload,'$.coarse_review.report_kind',COALESCE((SELECT kind FROM jobs WHERE id=json_extract(papers.payload,'$.coarse_review.job_id')),'daily')) WHERE json_type(payload,'$.coarse_review')='object' AND json_type(payload,'$.coarse_review.report_kind') IS NULL")

    def preserve_sources(self, value):
        """Move references out of disposable cache while retaining a single shared raw blob."""
        value = copy.deepcopy(value)

        def visit(item):
            if isinstance(item, dict):
                path = item.get('raw_path')
                if isinstance(path, str):
                    source = Path(path).resolve()
                    cache = (self.root / 'cache').resolve()
                    if source.is_relative_to(cache) and source.is_file():
                        with source.open('rb') as stream:
                            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                        target = self.root / 'evidence' / (digest + source.suffix)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        if not target.exists():
                            shutil.copy2(source, target)
                        item['raw_path'] = str(target.resolve())
                        item['raw_sha256'] = digest
                for nested in item.values():
                    visit(nested)
            elif isinstance(item, list):
                for nested in item:
                    visit(nested)
        visit(value)
        return value

    @contextmanager
    def connect(self, write=False):
        connection = self.engine.raw_connection()
        try:
            if write:
                connection.execute('BEGIN IMMEDIATE')
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def job(self, jid: str, db=None):
        if db is None:
            with self.connect() as connection:
                return self.job(jid, connection)
        row = db.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone()
        if not row:
            return None
        item = dict(row)
        for key in ('counts', 'checkpoint', 'request'):
            item[key] = decode(item[key])
        item['events'] = [dict(e) | {'data': decode(e['data'])} for e in db.execute('SELECT * FROM job_events WHERE job_id=? ORDER BY id', (jid,)).fetchall()]
        return item

    def create_job(self, request: dict):
        date = request['report_date']
        identity_fields = ('report_date', 'kind', 'paper_id', 'refresh', 'planning_text',
                           'document_kind', 'document_template_id', 'document_template_version', 'history_days')
        with self.connect(True) as db:
            from .desktop_control import pending
            if pending(self.root):
                raise ValueError('程序正在重启或退出，请稍后再创建任务。')
            row = db.execute('SELECT id,request FROM jobs WHERE idempotency_key=?', (request['idempotency_key'],)).fetchone()
            if row:
                history = db.execute('SELECT deleted_at,purged_at FROM task_history WHERE job_id=?', (row['id'],)).fetchone()
                if history and (history['deleted_at'] or history['purged_at']):
                    raise ValueError('此请求对应的任务记录已删除；请恢复记录，或重新发起一个新任务。')
                previous = decode(row['request'])
                if any(previous.get(k) != request.get(k) for k in identity_fields):
                    raise ValueError('幂等键已用于不同请求')
                return self.job(row['id'], db), True, None
            row = None if request.get('kind') == 'import' else db.execute("SELECT id,kind,paper_id,request FROM jobs WHERE report_date=? AND kind<>'import' AND status IN ('queued','running')", (date,)).fetchone()
            if row:
                active_request = decode(row['request'])
                if row['kind'] != request.get('kind', 'daily') or row['paper_id'] != request.get('paper_id') or any(active_request.get(key) != request.get(key) for key in ('planning_text', 'document_kind', 'document_template_id', 'document_template_version')):
                    raise ValueError('该日期已有其他任务在运行，请等待完成或取消后再提交')
                return self.job(row['id'], db), True, None
            if request.get('kind', 'daily') == 'daily' and not request.get('refresh'):
                report = self.report(date, db=db)
                if report:
                    return self.job(report['job_id'], db), True, report
            jid = 'job_' + uuid.uuid4().hex
            timestamp = now()
            db.execute('INSERT INTO jobs(id,report_date,kind,paper_id,status,idempotency_key,request,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                       (jid, date, request.get('kind', 'daily'), request.get('paper_id'), 'queued', request['idempotency_key'], dumps(request), timestamp, timestamp))
            return self.job(jid, db), False, None

    def emit(self, jid, message, data=None):
        with self.connect(True) as db:
            if db.execute('SELECT 1 FROM task_history WHERE job_id=? AND purged_at IS NOT NULL', (jid,)).fetchone():
                return False
            timestamp = now()
            db.execute('INSERT INTO job_events(job_id,time,message,data) VALUES(?,?,?,?)', (jid, timestamp, message, dumps(data or {})))
            row = db.execute('SELECT counts FROM jobs WHERE id=?', (jid,)).fetchone()
            counts = decode(row['counts']) if row else {}
            source = (data or {}).get('source')
            if source in ('arxiv', 'github') and isinstance((data or {}).get('count'), int):
                db.execute('INSERT INTO job_source_counts VALUES(?,?,?,?) ON CONFLICT(job_id,source,query) DO UPDATE SET count=excluded.count',
                           (jid, source, str((data or {}).get('query', '')), data['count']))
                # Sum one latest value per configured query, never the event history.
                counts['arxiv_received' if source == 'arxiv' else 'github_repositories'] = db.execute(
                    'SELECT COALESCE(SUM(count),0) FROM job_source_counts WHERE job_id=? AND source=?', (jid, source)).fetchone()[0]
            for key in ('papers', 'candidates', 'relevant'):
                if isinstance((data or {}).get(key), int):
                    counts[key] = data[key]
            db.execute('UPDATE jobs SET updated_at=?,counts=? WHERE id=?', (timestamp, dumps(counts), jid))
        # SQLite is the sole job log/checkpoint source, including crash recovery.
        # Do not maintain unconsumed JSONL mirrors on every event.

    def claim(self, owner: str):
        with self.connect(True) as db:
            from .desktop_control import pending
            if pending(self.root):
                return None
            # Cancellation remains authoritative even if its worker died before
            # acknowledging it. Never lease cancelled work to a new worker.
            stamp = now()
            db.execute("UPDATE jobs SET status='cancelled',stage='已取消',finished_at=?,updated_at=?,owner=NULL,lease_until=NULL WHERE cancel_requested=1 AND (status='queued' OR (status='running' AND lease_until<?))", (stamp, stamp, time.time()))
            # A dead worker's persisted checkpoint remains available for resumption.
            db.execute("UPDATE jobs SET status='queued',owner=NULL,error='worker lease expired; resumed from checkpoint' WHERE status='running' AND lease_until<?", (time.time(),))
            row = db.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY created_at LIMIT 1").fetchone()
            if not row:
                return None
            jid = row['id']
            db.execute("UPDATE jobs SET status='running',owner=?,lease_until=?,started_at=COALESCE(started_at,?),updated_at=? WHERE id=?", (owner, time.time() + 45, now(), now(), jid))
            return self.job(jid, db)

    def heartbeat(self, jid, owner):
        with self.connect(True) as db:
            result = db.execute("UPDATE jobs SET lease_until=? WHERE id=? AND status='running' AND owner=?", (time.time() + 45, jid, owner))
            return result.rowcount == 1

    def cancelled(self, jid, owner=None):
        with self.connect() as db:
            row = db.execute('SELECT cancel_requested,owner,status FROM jobs WHERE id=?', (jid,)).fetchone()
            return not row or bool(row['cancel_requested']) or row['status'] != 'running' or (owner is not None and row['owner'] != owner)

    def stage(self, jid, name, checkpoint, owner=None):
        with self.connect(True) as db:
            if owner is not None:
                row = db.execute('SELECT owner FROM jobs WHERE id=?', (jid,)).fetchone()
                if not row or row['owner'] != owner:
                    return False
            db.execute('UPDATE jobs SET stage=?,checkpoint=?,updated_at=? WHERE id=?', (name, dumps(checkpoint), now(), jid))
        self.emit(jid, name)
        return True

    def finish(self, jid, status, error=None, counts=None, owner=None):
        with self.connect(True) as db:
            if owner is not None:
                row = db.execute('SELECT owner FROM jobs WHERE id=?', (jid,)).fetchone()
                if not row or row['owner'] != owner:
                    return
            db.execute('UPDATE jobs SET status=?,error=?,counts=?,finished_at=?,updated_at=?,lease_until=NULL WHERE id=?', (status, error, dumps(counts or {}), now(), now(), jid))
        self.emit(jid, status, {'error': error, 'counts': counts or {}})

    def upsert_paper(self, paper: dict, job_id=None, *, candidate=False, manual_upload=False):
        # Collection may persist an unreviewed candidate for crash recovery,
        # without making it part of the formal library. Only admit_papers can
        # promote that state; later metadata/model refreshes cannot bypass it.
        as_candidate = candidate is True
        if manual_upload and not (paper.get('source') == 'uploaded' and re.fullmatch(r'[a-f0-9]{64}', str(paper.get('uploaded_pdf_sha256') or ''))):
            raise ValueError('手动收录必须来自已上传的 PDF。')
        paper = self.preserve_sources(paper)
        keys = identities(paper)
        with self.connect(True) as db:
            matches = {r['paper_id'] for key in keys for r in db.execute('SELECT paper_id FROM identities WHERE identity=?', (key,)).fetchall()}
            explicit_matches = {r['paper_id'] for key in keys if not key.startswith('title_author:') for r in db.execute('SELECT paper_id FROM identities WHERE identity=?', (key,)).fetchall()}
            if matches and not explicit_matches:
                compatible = set()
                for candidate_id in matches:
                    candidate = decode(db.execute('SELECT payload FROM papers WHERE id=?', (candidate_id,)).fetchone()['payload'])
                    current_arxiv = re.sub(r'v\d+$', '', str(paper.get('arxiv_id') or ''))
                    candidate_arxiv = re.sub(r'v\d+$', '', str(candidate.get('arxiv_id') or ''))
                    if current_arxiv and candidate_arxiv and current_arxiv != candidate_arxiv:
                        db.execute('INSERT INTO merge_candidates(paper_id,candidate,reason,created_at) VALUES(?,?,?,?)', (candidate_id, dumps(paper), 'same title/authors but different arXiv IDs; kept separate', now()))
                    else:
                        compatible.add(candidate_id)
                matches = compatible
            if len(matches) > 1:
                # Preserve ambiguous cross-source associations for review; no silent destructive merge.
                primary = next(iter(sorted(matches)))
                db.execute('INSERT INTO merge_candidates(paper_id,candidate,reason,created_at) VALUES(?,?,?,?)', (primary, dumps(paper), 'conflicting exact identifiers', now()))
                return self.paper(primary, db=db), 'merge_pending'
            pid = next(iter(matches)) if matches else 'paper_' + hashlib.sha256(keys[0].encode()).hexdigest()[:24]
            if manual_upload:
                if db.execute('SELECT 1 FROM paper_trash WHERE paper_id=?', (pid,)).fetchone():
                    raise ValueError('这篇论文已在回收站，请先恢复。')
                # An explicit reupload is a new user request; automatic searches
                # must continue to respect permanent-deletion tombstones.
                db.execute('DELETE FROM paper_purges WHERE paper_id=?', (pid,))
            old = db.execute('SELECT * FROM papers WHERE id=?', (pid,)).fetchone()
            timestamp = now()
            previous = decode(old['payload']) if old else {}
            # Late discovery of arXiv v1 must not replace a canonical v2 record.
            def version_number(value):
                match = re.search(r'(\d+)$', str(value or ''))
                return int(match[1]) if match else 0
            if previous.get('arxiv_id') and paper.get('arxiv_id') and version_number(previous.get('version')) > version_number(paper.get('version')):
                paper = {**paper, **{k: previous[k] for k in ('title', 'abstract', 'authors', 'published', 'updated', 'arxiv_id', 'version', 'pdf_url', 'url', 'doi') if k in previous}}
            resources = {**previous.get('resources', {})}
            for key, value in (paper.get('resources') or {}).items():
                older = resources.get(key, {})
                if isinstance(older, dict) and isinstance(value, dict) and older.get('status') in ('available', 'partial') and value.get('status') == 'unknown':
                    continue
                resources[key] = value
            paper['resources'] = resources
            for field in ('evidence', 'repositories'):
                combined = {str(v.get('id') or v.get('url') or dumps(v)): v for v in previous.get(field, []) if isinstance(v, dict)}
                combined.update({str(v.get('id') or v.get('url') or dumps(v)): v for v in paper.get(field, []) if isinstance(v, dict)})
                if combined:
                    paper[field] = list(combined.values())
            strength = {'unknown': 0, 'preprint': 1, 'arxiv_preprint': 1, 'submitted': 2, 'under_review': 2, 'author_claimed': 3, 'author_claimed_accepted': 3, 'accepted': 4, 'officially_accepted': 4, 'published': 5}
            if strength.get(previous.get('venue_status', 'unknown'), 0) > strength.get(paper.get('venue_status', 'unknown'), 0):
                paper = {**paper, **{k: previous[k] for k in ('venue_status', 'venue', 'track', 'venue_evidence') if k in previous}}
            paper = {**previous, **{k: v for k, v in paper.items() if v is not None and v != ''}}
            paper['library_state'] = previous.get('library_state', 'reviewed') if old else ('candidate' if as_candidate else 'reviewed')
            if manual_upload and paper['library_state'] != 'reviewed':
                paper['library_state'] = 'uploaded'
            if previous.get('coarse_review'):
                paper['coarse_review'] = previous['coarse_review']
            else:
                paper.pop('coarse_review', None)
            paper['source_ids'] = {**previous.get('source_ids', {}), **paper.get('source_ids', {})}
            paper['sources'] = sorted(set(previous.get('sources', []) + [paper.get('source', 'unknown')]))
            paper.update(id=pid, first_seen_at=old['first_seen_at'] if old else timestamp, retrieved_at=timestamp)
            # Retrieval timestamps and derived classifications are not substantive version changes.
            content = {key: paper.get(key) for key in ('title', 'abstract', 'authors', 'arxiv_id', 'version', 'doi', 'updated', 'venue', 'venue_status', 'track', 'resources')}
            if paper.get('uploaded_pdf_sha256'):
                content['uploaded_pdf_sha256'] = paper['uploaded_pdf_sha256']
            content['resources'] = resource_signature(paper.get('resources'))
            digest = hashlib.sha256(dumps(substantive(content)).encode()).hexdigest()
            # A user PDF's source version is its immutable file, not a later
            # correction to its title, date or online abstract. Keep existing
            # selections and verified full-text analyses when filling metadata.
            same_uploaded_file = bool(old and paper.get('uploaded_pdf_sha256') and
                                      paper.get('uploaded_pdf_sha256') == previous.get('uploaded_pdf_sha256'))
            if same_uploaded_file:
                digest = previous['content_hash']
            version_id = 'pv_' + hashlib.sha256((pid + digest).encode()).hexdigest()[:24]
            old_version = db.execute('SELECT id FROM paper_versions WHERE paper_id=? AND content_hash=?', (pid, digest)).fetchone()
            prior_content = {key: previous.get(key) for key in content}
            prior_content['resources'] = resource_signature(previous.get('resources'))
            same_content = bool(old) and hashlib.sha256(dumps(substantive(prior_content)).encode()).hexdigest() == digest
            same_content = same_content or same_uploaded_file
            event_type = 'unchanged' if old_version or same_content else ('new_version' if old else 'new_paper')
            if old and not old_version and not same_content:
                released = []
                for kind, value in (paper.get('resources') or {}).items():
                    older = previous.get('resources', {}).get(kind) or {}
                    if isinstance(value, dict) and value.get('status') == 'available' and (not isinstance(older, dict) or older.get('status') != 'available'):
                        released.append({'weights': 'new_weights', 'inference_code': 'new_code', 'training_code': 'training_release', 'evaluation_code': 'evaluation_release', 'dataset': 'dataset_release', 'demo': 'new_demo', 'license': 'license_update'}.get(kind, 'resource_update'))
                if paper.get('venue_status') in ('published', 'accepted', 'officially_accepted') and paper.get('venue_status') != previous.get('venue_status'):
                    released.insert(0, 'venue_confirmed')
                if released:
                    event_type = released[0]
                    paper['change_events'] = list(dict.fromkeys(released))
            if job_id:
                saved_event = db.execute('SELECT event_type FROM job_paper_events WHERE job_id=? AND paper_id=?', (job_id, pid)).fetchone()
                if saved_event:
                    event_type = saved_event['event_type']
                if event_type == 'unchanged':
                    # Collector rules must not erase already validated AI analysis.
                    paper.update({key: previous[key] for key in ('relevance', 'tags', 'ai_suggestions') if key in previous})
            paper.update(content_hash=digest, version_id=version_id)
            db.execute('INSERT INTO papers VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,abstract=excluded.abstract,payload=excluded.payload,updated_at=excluded.updated_at',
                       (pid, keys[0], paper.get('title', ''), paper.get('abstract', ''), dumps(paper), paper['first_seen_at'], timestamp))
            for key in keys:
                db.execute('INSERT OR IGNORE INTO identities VALUES(?,?)', (key, pid))
            db.execute('INSERT OR IGNORE INTO paper_versions VALUES(?,?,?,?,?)', (version_id, pid, digest, dumps(paper), timestamp))
            if job_id:
                db.execute('INSERT OR IGNORE INTO job_paper_events VALUES(?,?,?)', (job_id, pid, event_type))
            evidence_items = list(paper.get('evidence') or [])
            evidence_items.extend(t['evidence'] for t in paper.get('tag_evidence', []) if isinstance(t, dict) and t.get('evidence'))
            for ev in evidence_items:
                if isinstance(ev, dict) and ev.get('id'):
                    db.execute('INSERT OR IGNORE INTO evidence VALUES(?,?,?,?)', (ev['id'], pid, dumps(ev), timestamp))
            atomic_json(self.root / 'papers' / pid / 'source' / 'source-record.json',
                        {'paper_id': pid, 'source_record': paper.get('source_record'), 'url': paper.get('url'), 'retrieved_at': timestamp})
            db.execute('DELETE FROM papers_fts WHERE paper_id=?', (pid,))
            db.execute('INSERT INTO papers_fts VALUES(?,?,?)', (pid, paper.get('title', ''), paper.get('abstract', '')))
            return self.paper(pid, db=db), event_type

    def admit_papers(self, pids, job_id, owner=None, *, db=None):
        """Atomically admit one reviewed batch without rewriting content versions.

        Return only the workflow metadata needed by the caller's immutable job
        snapshots. No per-paper reads, annotations or review text are loaded.
        A missing/trashed paper or lost worker ownership changes nothing. Supply
        the caller's write connection to commit admission with its report snapshot.
        """
        if not isinstance(pids, (list, tuple)) or len(pids) > 10000 or any(not isinstance(pid, str) or not pid for pid in pids):
            raise ValueError('粗读入库需要不超过10000个有效论文标识。')
        pids = list(dict.fromkeys(pids))
        if not pids:
            return {}
        encoded = dumps(pids)
        if db is None:
            with self.connect(True) as connection:
                return self.admit_papers(pids, job_id, owner=owner, db=connection)
        job = db.execute('SELECT report_date,kind,status,owner,cancel_requested FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not job:
            raise KeyError(job_id)
        if owner is not None and (job['status'] != 'running' or job['owner'] != owner or job['cancel_requested']):
            raise RuntimeError('粗读入库前任务已取消或所有权已变更。')
        rows = db.execute("SELECT p.id,t.paper_id AS trashed,EXISTS(SELECT 1 FROM reports r,json_each(r.payload,'$.reviewed_items') v "
                          "WHERE r.job_id=? AND json_extract(v.value,'$.id')=p.id) AS reported "
                          "FROM papers p LEFT JOIN paper_trash t ON t.paper_id=p.id WHERE p.id IN (SELECT value FROM json_each(?))", (job_id, encoded)).fetchall()
        if len(rows) != len(pids):
            raise KeyError('部分待入库论文已不存在。')
        if any(row['trashed'] is not None for row in rows):
            raise ValueError('回收站论文不能自动重新入库。')
        if any(not row['reported'] for row in rows):
            raise ValueError('论文必须出现在本任务已保存的完整粗读汇报中，才能正式入库。')
        review = {'job_id': job_id, 'report_date': job['report_date'], 'mode': 'abstract_review', 'report_kind': job['kind']}
        db.execute("UPDATE papers SET payload=json_set(payload,'$.library_state','reviewed','$.coarse_review',json(?)) WHERE id IN (SELECT value FROM json_each(?))", (dumps(review), encoded))
        return {pid: {'library_state': 'reviewed', 'coarse_review': dict(review)} for pid in pids}

    def paper(self, pid, db=None, detail=True):
        if db is None:
            with self.connect() as conn:
                return self.paper(pid, conn, detail)
        row = db.execute('SELECT payload FROM papers WHERE id=?', (pid,)).fetchone()
        if not row:
            return None
        item = decode(row['payload'])
        item['in_trash'] = bool(db.execute('SELECT 1 FROM paper_trash WHERE paper_id=?', (pid,)).fetchone())
        annotation = db.execute('SELECT payload FROM annotations WHERE paper_id=?', (pid,)).fetchone()
        item['annotation'] = decode(annotation['payload']) if annotation else {'reading_status': 'unread', 'notes': '', 'manual_tags': {}}
        auto = item.get('tags', {'domain': [], 'task': [], 'method': []})
        item['suggested_tags'] = auto
        item['tags'] = {**auto, **item['annotation'].get('manual_tags', {})}
        readings = [decode(r['payload']) for r in db.execute('SELECT payload FROM readings WHERE paper_id=? ORDER BY created_at DESC', (pid,)).fetchall()]
        item['reading_level'] = next((r['reading_level'] for r in readings if r.get('status') == 'completed' and r.get('paper_version') in (item.get('version'), item.get('version_id'))), item.get('reading_level', 'abstract_screened'))
        if detail:
            item['readings'] = readings
            item['versions'] = [decode(r['payload']) for r in db.execute('SELECT payload FROM paper_versions WHERE paper_id=? ORDER BY created_at DESC', (pid,)).fetchall()]
            item['evidence'] = [decode(r['payload']) for r in db.execute('SELECT payload FROM evidence WHERE paper_id=?', (pid,)).fetchall()]
        return item

    def annotation(self, pid, update):
        with self.connect(True) as db:
            paper = self.paper(pid, db)
            if not paper:
                raise KeyError(pid)
            value = {**paper['annotation'], **update}
            db.execute('INSERT INTO annotations VALUES(?,?,?) ON CONFLICT(paper_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at', (pid, dumps(value), now()))
            return self.paper(pid, db)

    def save_reading(self, pid, reading):
        reading = dict(reading)
        reading.setdefault('id', 'reading_' + uuid.uuid4().hex)
        reading.setdefault('created_at', now())
        with self.connect(True) as db:
            db.execute('INSERT OR REPLACE INTO readings VALUES(?,?,?,?)', (reading['id'], pid, dumps(reading), reading['created_at']))
            for item in reading.get('evidence', []):
                db.execute('INSERT OR REPLACE INTO evidence VALUES(?,?,?,?)', (item['id'], pid, dumps(item), now()))
        atomic_json(self.root / 'papers' / pid / 'analyses' / reading['id'] / 'analysis.json', reading)
        return reading

    def save_coverage(self, jid, coverage):
        coverage = self.preserve_sources(coverage)
        with self.connect(True) as db:
            job_kind = db.execute('SELECT kind,checkpoint FROM jobs WHERE id=?', (jid,)).fetchone()
            revision = decode(job_kind['checkpoint']).get('research_plan_revision', 0) if job_kind else 0
            history_id = decode(job_kind['checkpoint']).get('history_scan_id', jid) if job_kind else jid
            namespace = (f'plan:{revision}|' if revision else '') + (f'historical:{history_id}|' if job_kind and job_kind['kind'] == 'historical' else '')
            for item in coverage:
                source = str(item.get('source', 'unknown'))
                query = str(item.get('query', 'default'))
                checked = item.get('checked_at') or now()
                db.execute('INSERT INTO source_checks(job_id,source,query,status,payload,checked_at) VALUES(?,?,?,?,?,?)', (jid, source, query, item['status'], dumps(item), checked))
                key = namespace + source + '|' + query
                if item['status'] in ('success', 'empty', 'truncated'):
                    previous = db.execute('SELECT payload FROM source_checkpoints WHERE key=?', (key,)).fetchone()
                    checkpoint = decode(previous['payload']) if previous else {}
                    if item['status'] in ('success', 'empty'):
                        checkpoint.update(watermark=item.get('window_end', checked), next_cursor=None)
                    else:
                        checkpoint.update(next_cursor=item.get('next_cursor'), window_start=item.get('window_start'), window_end=item.get('window_end'))
                    db.execute('INSERT INTO source_checkpoints VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at', (key, dumps(checkpoint), now()))

    def checkpoint_map(self):
        with self.connect() as db:
            return {r['key']: decode(r['payload']) for r in db.execute('SELECT * FROM source_checkpoints').fetchall()}

    def report(self, report_date, revision=None, db=None):
        if db is None:
            with self.connect() as conn:
                return self.report(report_date, revision, conn)
        if revision:
            row = db.execute('SELECT payload FROM reports WHERE report_date=? AND revision_id=?', (report_date, revision)).fetchone()
        else:
            row = db.execute("SELECT r.payload FROM reports r JOIN jobs j ON j.id=r.job_id WHERE r.report_date=? AND j.kind='daily' ORDER BY r.created_at DESC,r.rowid DESC LIMIT 1", (report_date,)).fetchone()
        return decode(row['payload']) if row else None

    def preferences(self):
        with self.connect() as db:
            return {row['key']: decode(row['payload']) for row in db.execute('SELECT * FROM settings').fetchall()}
