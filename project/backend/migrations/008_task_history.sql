CREATE TABLE IF NOT EXISTS task_history(
 job_id TEXT PRIMARY KEY REFERENCES jobs(id),
 title TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 0,
 deleted_at TEXT, purged_at TEXT, updated_at TEXT NOT NULL,
 cleanup_pending INTEGER NOT NULL DEFAULT 0 CHECK(cleanup_pending IN (0,1))
);
CREATE INDEX IF NOT EXISTS task_history_deleted ON task_history(deleted_at,purged_at);
CREATE TABLE IF NOT EXISTS task_journal(
 id TEXT PRIMARY KEY, record_date TEXT NOT NULL, title TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
 revision INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS task_journal_dates ON task_journal(record_date,created_at);
