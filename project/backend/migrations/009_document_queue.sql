CREATE TABLE document_queue(
 id TEXT PRIMARY KEY, report_date TEXT NOT NULL, paper_id TEXT NOT NULL,
 kind TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,
 job_id TEXT UNIQUE REFERENCES jobs(id), cancelled_at TEXT
);
CREATE INDEX document_queue_pending ON document_queue(job_id,cancelled_at,created_at);
