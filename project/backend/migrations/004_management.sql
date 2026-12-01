CREATE TABLE IF NOT EXISTS paper_trash(
 paper_id TEXT PRIMARY KEY REFERENCES papers(id), deleted_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deleted_report_revisions(
 revision_id TEXT PRIMARY KEY, report_date TEXT NOT NULL, job_id TEXT NOT NULL, deleted_at TEXT NOT NULL
);
INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(4,datetime('now'));
