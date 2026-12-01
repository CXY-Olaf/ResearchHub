CREATE TABLE IF NOT EXISTS prompt_templates(
 id TEXT PRIMARY KEY,
 feature TEXT NOT NULL CHECK(feature IN ('screen','classify','deep_read','verify','synthesize')),
 builtin INTEGER NOT NULL CHECK(builtin IN (0,1)),
 latest_version INTEGER NOT NULL CHECK(latest_version > 0),
 created_at TEXT NOT NULL,
 deleted_at TEXT
);
CREATE TABLE IF NOT EXISTS prompt_template_versions(
 template_id TEXT NOT NULL REFERENCES prompt_templates(id),
 version INTEGER NOT NULL CHECK(version > 0),
 name TEXT NOT NULL,
 description TEXT NOT NULL DEFAULT '',
 body TEXT NOT NULL,
 content_hash TEXT NOT NULL,
 created_at TEXT NOT NULL,
 PRIMARY KEY(template_id,version)
);
CREATE TABLE IF NOT EXISTS prompt_bindings(
 feature TEXT PRIMARY KEY CHECK(feature IN ('screen','classify','deep_read','verify','synthesize')),
 template_id TEXT NOT NULL,
 version INTEGER NOT NULL,
 enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
 updated_at TEXT NOT NULL,
 FOREIGN KEY(template_id,version) REFERENCES prompt_template_versions(template_id,version)
);
CREATE TRIGGER IF NOT EXISTS prompt_versions_no_update
BEFORE UPDATE ON prompt_template_versions BEGIN
 SELECT RAISE(ABORT,'prompt template versions are immutable');
END;
CREATE TRIGGER IF NOT EXISTS prompt_versions_no_delete
BEFORE DELETE ON prompt_template_versions BEGIN
 SELECT RAISE(ABORT,'prompt template versions are immutable');
END;
INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(3,datetime('now'));
