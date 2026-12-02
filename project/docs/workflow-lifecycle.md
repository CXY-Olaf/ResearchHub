# Work execution and record management

Paper selection, document generation, history visibility and downloadable files
have separate lifetimes. Deleting a history record does not delete the paper,
cancel an active worker, or invalidate a generated PDF.

- Explicit retry of failed or removed output work creates a new execution ID.
  Removed history stays removed. The queue retains a source and template snapshot
  and a reference to the previous execution for cache reuse.
- A completed reading is reused when requesting missing documents. Reading and
  output generation have distinct progress states; the interface selects the
  newest execution for each paper and document kind.
- `documents/content.py` owns model content normalization and source quote
  verification. It removes unused transport metadata and preserves nested notes
  before enforcing the canonical content schema. Unknown source IDs, missing
  required content and unsupported evidence still fail validation.
- `documents/cache.py` owns content-addressed reuse across retries. Every cached
  or captured response is revalidated against the exact source and current
  contract before use. Source, template and model identify each cache entry.
- `task_lifecycle.py` handles explicit recovery from removed history, without
  undoing trash or purge actions. Removing a paper still prevents execution.
- Collection screens share search and management controls. Polling errors and
  action errors are separate so background refresh cannot hide failed actions.
  Old task links normalize before rendering; invalid route IDs cannot crash the
  page. Task completion shows a result with usable actions on the same page.
