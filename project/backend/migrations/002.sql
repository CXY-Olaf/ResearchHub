CREATE TABLE IF NOT EXISTS job_paper_events(job_id TEXT NOT NULL REFERENCES jobs(id), paper_id TEXT NOT NULL REFERENCES papers(id), event_type TEXT NOT NULL, PRIMARY KEY(job_id,paper_id));
INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(2,datetime('now'));
