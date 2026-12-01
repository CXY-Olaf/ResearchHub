"""A saved abstract and keyword matches are candidates, not completed AI reviews."""
def needs_review(paper, bindings):
    suggestions = paper.get('ai_suggestions') or {}
    screen = suggestions.get('screen') or {}
    classify = suggestions.get('classify') or {}
    if (bindings.get('screen') or {}).get('enabled') and not str(screen.get('overview') or '').strip():
        return True
    if (bindings.get('classify') or {}).get('enabled') and not isinstance(classify.get('tags'), dict):
        return True
    return False


def pending_reason(papers, bindings):
    count = sum(needs_review(paper, bindings) for paper in papers)
    return f'{count} 篇尚未完成 AI 粗读，保留为候选资料，未计入已完成粗读或正式论文库。' if count else ''


def reconcile_legacy_candidates(store):
    """Attach old report provenance or move to candidates; never delete content."""
    import json
    key = 'library_ai_admission_v1'
    with store.connect(True) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'settings', 'papers', 'reports', 'paper_trash'} <= tables:
            return  # Migration runner contract tests may use a deliberately partial schema.
        if db.execute('SELECT 1 FROM settings WHERE key=?', (key,)).fetchone():
            return
        rows = db.execute("SELECT p.id,p.payload FROM papers p "
                          "WHERE json_extract(p.payload,'$.library_state') IS NULL "
                          "AND NOT EXISTS(SELECT 1 FROM paper_trash t WHERE t.paper_id=p.id)").fetchall()
        proofs = {}
        for row in db.execute('SELECT payload FROM reports ORDER BY created_at'):
            report = json.loads(row['payload'])
            for paper in report.get('reviewed_items', report.get('items', [])):
                proofs[paper['id']] = {'job_id': report.get('job_id'), 'report_date': report.get('report_date'),
                                       'mode': 'abstract_review'}
        ids = []
        for row in rows:
            paper = json.loads(row['payload'])
            if row['id'] not in proofs or needs_review(paper, {'screen': {'enabled': True}, 'classify': {'enabled': True}}):
                ids.append(row['id'])
            else:
                db.execute("UPDATE papers SET payload=json_set(payload,'$.library_state','reviewed','$.coarse_review',json(?)) WHERE id=?",
                           (json.dumps(proofs[row['id']]), row['id']))
        if ids:
            db.execute("UPDATE papers SET payload=json_set(payload,'$.library_state','candidate') "
                       "WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(ids),))
        db.execute('INSERT INTO settings(key,payload) VALUES(?,?)', (key, json.dumps({'pending': len(ids)})))
