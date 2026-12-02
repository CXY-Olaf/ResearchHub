-- Local PDF imports can queue behind an existing task and each other.
-- Preserve the existing single active daily/research task constraint.
DROP INDEX IF EXISTS one_active_per_day;
CREATE UNIQUE INDEX one_active_per_day ON jobs(report_date)
 WHERE status IN ('queued','running') AND kind<>'import';
