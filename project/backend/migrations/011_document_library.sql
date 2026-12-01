CREATE TABLE IF NOT EXISTS document_library(
 id TEXT PRIMARY KEY,kind TEXT NOT NULL,title TEXT,
 revision INTEGER NOT NULL DEFAULT 0,deleted_at TEXT,purged_at TEXT,
 payload TEXT NOT NULL DEFAULT '{}',created_at TEXT NOT NULL,updated_at TEXT NOT NULL
);
