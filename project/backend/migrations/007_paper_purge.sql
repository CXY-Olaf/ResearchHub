CREATE TABLE IF NOT EXISTS paper_purges(
 paper_id TEXT PRIMARY KEY,
 deleted_at TEXT NOT NULL,
 retained_evidence INTEGER NOT NULL CHECK(retained_evidence IN (0,1)),
 cleanup_pending INTEGER NOT NULL CHECK(cleanup_pending IN (0,1))
);
CREATE INDEX IF NOT EXISTS paper_purges_pending ON paper_purges(cleanup_pending,retained_evidence);
CREATE TABLE IF NOT EXISTS paper_exclusions(
 identity TEXT PRIMARY KEY,
 paper_id TEXT NOT NULL,
 deleted_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS paper_exclusions_paper ON paper_exclusions(paper_id);
INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(7,datetime('now'));
