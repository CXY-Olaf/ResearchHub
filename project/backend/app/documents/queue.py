"""User-requested document work waits durably for the running daily job to finish."""
import hashlib
import uuid

from ..db import decode
from ..settings import dumps, now
from . import templates
from ..reading_queue import completed_reading

KINDS = ('explanation', 'translation', 'slides')


def enqueue(store, day, papers, kinds=KINDS, *, restart_cancelled=False):
    bindings = {kind: templates.snapshot(store, kind) for kind in dict.fromkeys(kinds)}
    records = []
    for paper in papers:
        frozen = {k: v for k, v in paper.items() if k not in ('readings', 'versions')}
        for kind, template in bindings.items():
            identity = [day, paper['id'], paper.get('version_id'), paper.get('content_hash'), kind, template['id'], template['version']]
            qid = 'dq_' + hashlib.sha256(dumps(identity).encode()).hexdigest()[:32]
            payload = {'paper': frozen, 'template_id': template['id'], 'template_version': template['version']}
            records.append((qid, day, paper['id'], kind, dumps(payload), now()))
    with store.connect(True) as db:
        from ..desktop_control import pending
        if pending(store.root):
            raise templates.DocumentError('程序正在退出或重启，请稍后再生成文档。', 409)
        for record in records:
            if db.execute('SELECT 1 FROM paper_trash WHERE paper_id=? UNION SELECT 1 FROM paper_purges WHERE paper_id=?', (record[2], record[2])).fetchone():
                raise templates.DocumentError('请先恢复回收站论文，再生成文档。', 409)
            if not completed_reading(store, decode(record[4])['paper'], db):
                raise templates.DocumentError('请先在论文库完成这篇论文的精读，再生成文档。', 409)
            db.execute('INSERT OR IGNORE INTO document_queue(id,report_date,paper_id,kind,payload,created_at) VALUES(?,?,?,?,?,?)', record)
            if restart_cancelled:
                previous = db.execute('SELECT q.job_id,q.cancelled_at,j.status,h.deleted_at,h.purged_at FROM document_queue q LEFT JOIN jobs j ON j.id=q.job_id LEFT JOIN task_history h ON h.job_id=q.job_id WHERE q.id=?', (record[0],)).fetchone()
                if previous and not previous['job_id']:
                    prior = db.execute('SELECT q.job_id,q.cancelled_at,j.status,h.deleted_at,h.purged_at FROM document_queue q LEFT JOIN jobs j ON j.id=q.job_id LEFT JOIN task_history h ON h.job_id=q.job_id WHERE q.paper_id=? AND q.kind=? AND q.job_id IS NOT NULL AND json_extract(q.payload,\'$.paper.version_id\') IS ? AND json_extract(q.payload,\'$.template_id\')=? AND json_extract(q.payload,\'$.template_version\')=? ORDER BY q.created_at DESC LIMIT 1', (record[2], record[3], decode(record[4])['paper'].get('version_id'), decode(record[4])['template_id'], decode(record[4])['template_version'])).fetchone()
                    if prior: previous = prior
                removed_output = previous and previous['job_id'] and db.execute("SELECT 1 FROM document_artifacts a JOIN document_library m ON m.id='deep_'||a.id WHERE a.job_id=? AND m.deleted_at IS NOT NULL", (previous['job_id'],)).fetchone()
                if previous and previous['status'] not in ('queued', 'running') and (removed_output or previous['cancelled_at'] or previous['deleted_at'] or previous['purged_at'] or previous['status'] in ('failed', 'partial', 'cancelled')):
                    payload = {**decode(record[4]), 'resume_from_job_id': previous['job_id']}
                    db.execute('UPDATE document_queue SET job_id=NULL,cancelled_at=NULL,payload=?,created_at=? WHERE id=?', (dumps(payload), now(), record[0]))
    return {'queued': len(records), 'ids': [record[0] for record in records]}


def dispatch(store):
    """At most one new job per call, under the same active-slot writer lock."""
    from ..desktop_control import pending
    with store.connect(True) as db:
        if pending(store.root):
            return
        rows = db.execute("SELECT q.* FROM document_queue q WHERE q.job_id IS NULL AND q.cancelled_at IS NULL AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.report_date=q.report_date AND j.status IN ('queued','running')) ORDER BY q.created_at,q.rowid").fetchall()
        for row in rows:
            if not db.execute('SELECT 1 FROM papers WHERE id=?', (row['paper_id'],)).fetchone() or db.execute('SELECT 1 FROM paper_trash WHERE paper_id=? UNION SELECT 1 FROM paper_purges WHERE paper_id=?', (row['paper_id'], row['paper_id'])).fetchone():
                db.execute('UPDATE document_queue SET cancelled_at=? WHERE id=?', (now(), row['id']))
                continue
            data = decode(row['payload'])
            if not completed_reading(store, data['paper'], db):
                db.execute('UPDATE document_queue SET cancelled_at=? WHERE id=?', (now(), row['id']))
                continue
            jid = 'job_' + uuid.uuid4().hex
            request = {'kind': 'document', 'paper_id': row['paper_id'], 'report_date': row['report_date'],
                       'document_kind': row['kind'], 'document_template_id': data['template_id'],
                       'document_template_version': data['template_version'], 'idempotency_key': row['id'] + ':' + jid.removeprefix('job_'),
                       'document_paper_snapshot': data['paper']}
            request['complete_document'] = True
            if data.get('resume_from_job_id'):
                request['resume_from_job_id'] = data['resume_from_job_id']
            db.execute('INSERT INTO jobs(id,report_date,kind,paper_id,status,idempotency_key,request,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                       (jid, row['report_date'], 'document', row['paper_id'], 'queued', request['idempotency_key'], dumps(request), now(), now()))
            db.execute('UPDATE document_queue SET job_id=? WHERE id=?', (jid, row['id']))
            return jid


def waiting(store):
    with store.connect() as db:
        rows = db.execute("SELECT q.*,j.status AS job_status,j.error FROM document_queue q LEFT JOIN jobs j ON j.id=q.job_id WHERE q.cancelled_at IS NULL AND (j.id IS NULL OR NOT EXISTS(SELECT 1 FROM document_tasks t WHERE t.job_id=j.id)) AND NOT EXISTS(SELECT 1 FROM task_history h WHERE h.job_id=j.id AND h.purged_at IS NOT NULL) ORDER BY q.created_at DESC").fetchall()
    return [{'id': row['id'], 'queue_id': row['id'], 'job_id': row['job_id'], 'paper_id': row['paper_id'],
             'paper_title': decode(row['payload'])['paper']['title'], 'kind': row['kind'],
             'status': row['job_status'] or 'queued', 'job_status': row['job_status'], 'report_date': row['report_date'],
             'created_at': row['created_at'], 'downloads': {}, 'error': row['error'], 'partial': False} for row in rows]
