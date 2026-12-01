CREATE TABLE IF NOT EXISTS document_templates(id TEXT PRIMARY KEY,kind TEXT NOT NULL,builtin INTEGER NOT NULL,latest_version INTEGER NOT NULL,deleted_at TEXT);
CREATE TABLE IF NOT EXISTS document_template_versions(template_id TEXT NOT NULL REFERENCES document_templates(id),version INTEGER NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(template_id,version));
CREATE TABLE IF NOT EXISTS document_bindings(kind TEXT PRIMARY KEY,template_id TEXT NOT NULL,version INTEGER NOT NULL,FOREIGN KEY(template_id,version) REFERENCES document_template_versions(template_id,version));
CREATE TABLE IF NOT EXISTS document_tasks(job_id TEXT PRIMARY KEY REFERENCES jobs(id),paper_id TEXT NOT NULL,kind TEXT NOT NULL,payload TEXT NOT NULL,updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS document_artifacts(id TEXT PRIMARY KEY,job_id TEXT NOT NULL REFERENCES jobs(id),paper_id TEXT NOT NULL,kind TEXT NOT NULL,payload TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS documents_paper ON document_artifacts(paper_id,created_at);
CREATE TRIGGER IF NOT EXISTS document_versions_immutable BEFORE UPDATE ON document_template_versions BEGIN SELECT RAISE(ABORT,'document template versions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS document_versions_no_delete BEFORE DELETE ON document_template_versions BEGIN SELECT RAISE(ABORT,'document template versions are immutable'); END;
INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(6,datetime('now'));
