CREATE TABLE job_source_counts(
 job_id TEXT NOT NULL REFERENCES jobs(id), source TEXT NOT NULL,
 query TEXT NOT NULL, count INTEGER NOT NULL,
 PRIMARY KEY(job_id,source,query)
);
INSERT INTO job_source_counts(job_id,source,query,count)
 SELECT job_id,source,query,count FROM (
  SELECT job_id,json_extract(data,'$.source') AS source,
   COALESCE(json_extract(data,'$.query'),'') AS query,
   json_extract(data,'$.count') AS count,
   ROW_NUMBER() OVER (
    PARTITION BY job_id,json_extract(data,'$.source'),COALESCE(json_extract(data,'$.query'),'')
    ORDER BY id DESC
   ) AS latest
  FROM job_events
  WHERE json_extract(data,'$.source') IN ('arxiv','github') AND json_type(data,'$.count')='integer'
 ) WHERE latest=1;
CREATE INDEX readings_paper_date ON readings(paper_id,created_at DESC);
CREATE INDEX papers_updated ON papers(updated_at DESC,id);
CREATE INDEX events_job_order ON job_events(job_id,id);
CREATE INDEX events_job_message ON job_events(job_id,message);
INSERT INTO schema_migrations(version,applied_at) VALUES(5,datetime('now'));
