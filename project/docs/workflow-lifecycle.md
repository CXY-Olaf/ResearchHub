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

## Paper-level composition

Full explanation reports and slide decks use one shared evidence-reading
contract and source grouping. Content/style templates are applied at a separate
paper-level composition stage, so changing the output style does not require
reading the same source again. The plan contains ordered argumentative roles,
grounded claims, method-flow steps, experimental tables and speaker notes.
Evidence references must resolve to previously verified source quotations;
table values are checked against the referenced source text. Reader inferences
and proposed experiments are marked separately from paper facts.

Translation remains sequential. It does not use synthesis to shorten the paper,
and the renderer avoids a separate section or quote appendix for every physical
chunk. Builtin output prompts live in `backend/latex/prompts/`; upgrades advance
bindings that follow the current builtin version while retaining custom bindings.

## Provider format and publication boundaries

The transport layer retains provider responses before parsing them. JSON repair
may fix punctuation only when the ordered string, number and literal values are
unchanged; truncated responses remain incomplete. Both chunk and composition
responses are recoverable only with a matching source/model/template context.

Canonicalization preserves every translation paragraph in order. Translation
attribution is generated from the actual input chunk, rather than requiring a
model to copy an unrelated quotation as proof that it translated the paragraph.
Reading/evidence analysis still requires quotations matched to the source.

Page-count and text-density recommendations are layout targets, not document
failure conditions. The renderer paginates long claims and tables without
dropping their text. Comparison rows lacking verifiable numeric evidence are
excluded from the published table, retained in `verification_issues`, and
identified in the document's reading boundaries. Unknown prose references and
fabricated source quotations are still rejected.

Design references: [Paper2Slides stage checkpoints](https://github.com/HKUDS/Paper2Slides/blob/main/paper2slides/core/state.py),
[BabelDOC translation cache](https://github.com/funstory-ai/BabelDOC/blob/main/babeldoc/translator/translator.py),
and [json_repair](https://github.com/mangiucugna/json_repair).

## Cancellation and process loss

A cancellation stops publication of new results, while completed provider
responses are saved and validated before the cancellation guard. Immutable
reading caches may survive cancellation or ownership changes; task state and
document publication still require the live worker's lease. Explicit retries
reuse those cached responses.

After a worker crash, an uncertain source or composition request is not repeated
automatically. A saved response with matching source/model/template context can
be recovered; otherwise the task waits for an explicit retry. Expired jobs with
an existing cancellation request become cancelled instead of being leased again.

Quit/restart acceptance and subsequent job/queue mutations use the same SQLite
writer lock. Once exit is pending, retries, new queue entries and worker claims
are refused. On Windows, the launcher owns a kill-on-close job for its API and
worker process trees, including when the launcher is forcibly ended.
