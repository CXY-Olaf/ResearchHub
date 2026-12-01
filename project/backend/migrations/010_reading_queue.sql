CREATE TABLE reading_queue(
 id TEXT PRIMARY KEY, paper_id TEXT NOT NULL, payload TEXT NOT NULL,
 created_at TEXT NOT NULL, job_id TEXT UNIQUE REFERENCES jobs(id), cancelled_at TEXT
);
CREATE INDEX reading_queue_pending ON reading_queue(job_id,cancelled_at,created_at);
CREATE INDEX reading_jobs_lookup ON jobs(kind,paper_id);
