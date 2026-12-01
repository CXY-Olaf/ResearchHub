CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, report_date TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'daily',
 paper_id TEXT, status TEXT NOT NULL, stage TEXT NOT NULL DEFAULT 'queued',
 idempotency_key TEXT NOT NULL UNIQUE, request TEXT NOT NULL, checkpoint TEXT NOT NULL DEFAULT '{}',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
 lease_until REAL, owner TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0,
 error TEXT, counts TEXT NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_per_day ON jobs(report_date) WHERE status IN ('queued','running');
CREATE TABLE IF NOT EXISTS job_events(id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES jobs(id), time TEXT NOT NULL, message TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS papers(id TEXT PRIMARY KEY, identity TEXT NOT NULL UNIQUE, title TEXT NOT NULL, abstract TEXT NOT NULL, payload TEXT NOT NULL, first_seen_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS identities(identity TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(id));
CREATE TABLE IF NOT EXISTS paper_versions(id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(id), content_hash TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(paper_id,content_hash));
CREATE TABLE IF NOT EXISTS annotations(paper_id TEXT PRIMARY KEY REFERENCES papers(id), payload TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidence(id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(id), payload TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS readings(id TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(id), payload TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reports(id TEXT PRIMARY KEY, report_date TEXT NOT NULL, revision_id TEXT NOT NULL UNIQUE, job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id), payload TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS report_dates ON reports(report_date,created_at);
CREATE TABLE IF NOT EXISTS source_checks(id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT REFERENCES jobs(id), source TEXT NOT NULL, query TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL, checked_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_checkpoints(key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS merge_candidates(id INTEGER PRIMARY KEY AUTOINCREMENT, paper_id TEXT REFERENCES papers(id), candidate TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS papers_fts USING fts5(paper_id UNINDEXED,title,abstract);
INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(1,datetime('now'));
