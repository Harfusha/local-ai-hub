# Code-index admission, budget and coverage

The built-in SQLite code index is bounded by the current project inventory,
path policy, supported source types and shared storage budget. During the
`code_index` phase it scans every inventory entry that has a content hash and is
allowed by the effective path policy; it does not stop after only demand or Git
seeds. A project does not leave that phase while eligible entries remain
unindexed. This does not mean every repository file or dependency is represented:
ignored, disallowed, unhashed and unsupported paths stay out, and dependency
resolution remains heuristic. Inspect coverage, freshness and degradation
fields, and use current source evidence when an indexed candidate is absent or
stale.

## Which files enter the index

The [preprocessing adapter](../src/local_ai_hub/preprocess_code_index.py) first
filters the project inventory through the effective path policy. Recently served
evidence paths, changed Git paths and recognized entry points are processed
first, followed by every other allowed, hashed inventory entry. The scan uses
bounded pages and a per-project cursor; it yields after at most eight files so
large projects share scheduler time instead of being silently left partial.
Dependency expansion through
[proactive selection](../src/local_ai_hub/preprocess_indexes.py) sets priority,
not eligibility.

The adapter adds eligible local dependencies from
[code_index_demand.py](../src/local_ai_hub/code_index_demand.py). The default is one
hop; `preprocessing.demand_hops >= 2` selects the bounded two-hop path. The module
contains language-specific resolvers for Python, JavaScript/TypeScript, PHP,
Ruby, C/C++, Rust, C#, Java and Go. Unresolved or ambiguous dependencies remain
unknown; these source heuristics do not establish whole-project semantic coverage.

Direct deterministic affected-test queries can inspect an existing index without
admitting every project file. An absent or partial dependency graph keeps
`selection_complete=false`; heuristic test matches remain a fallback. Changing
an admission setting does not retroactively turn a partial graph into proof of
complete test selection.

## Shared storage budget

`code_index.max_index_bytes` defaults to 536,870,912 bytes (512 MiB), covering the
code-index SQLite file plus WAL/SHM sidecars. Other state, RAG and preprocessing
databases have separate lifecycles. The current source of the setting is
[defaults.toml](../src/local_ai_hub/defaults.toml).

Symbol search stores each project and relative file path once in
`symbol_trigram_paths`. The posting table uses a numeric path ID and a
single primary key for lookup. The `symbol_trigrams` view resolves each
posting to its owning root and path for search and maintenance.

On the first offline upgrade from the previous layout, initialization archives
the derived index as `code-index.sqlite3.corrupt-<timestamp>` and creates a
fresh cache. This suffix also covers schema changes. Allow space for both
files and expect reduced coverage until indexing runs. If an old connection
holds the WAL open, close the old Hub writers before rebuilding. Keep the
database and its journal files together. Never remove these files manually
to clear a lock.

Writes reserve conservative space for parse payloads, symbols, references,
edges and indexes. Near the cap, a bounded eviction pass can remove low-use,
then older indexed files. The current preprocessing root and other running
roots are protected; unavailable active-root evidence prevents that eviction.
If a combined write does not fit, preprocessing splits the batch and keeps
processing files that fit individually. Remaining over-budget paths are deferred
while the rest of the project is scanned. Independent phases, including lexical
indexing, can proceed. The project stays incomplete and returns to `code_index`
for a retry after five minutes. Removed source files can still be pruned.

A parser timeout splits the batch down to individual files. A file that still
times out is skipped for the rest of that pass so later pages can progress.
Symbol coverage reports `code_index_timeout` during the deferral. After the
independent phases finish, the scheduler retries the graph after one minute.
Only a successful pass clears the deferral and allows project completion.
If a checked file changed or disappeared, preprocessing returns to inventory
even if another file in the same batch was temporarily inaccessible.

Eviction changes derived rows and query generations, not source files or
worktrees. A parse blob is removed only when no indexed file references its
content hash, analyzer version and language. Shared parse-cache entries are
therefore distinct from the file-derived rows selected for eviction.

When a write evicts rows from a completed registered root, preprocessing marks
that root's code-index coverage as evicted without immediately starting another
full scan. A later symbol lookup or indexed skeleton request queues a bounded
rebuild for that root and returns `coverage.complete=false` with
`reason=lru_eviction` until the rebuild finishes. This keeps the shared LRU
from continuously reindexing every project when their combined indexes exceed
the storage budget. Successful code-index
completion clears the eviction marker; source files and inventories remain
untouched by the recovery request.

## Logical deletion versus physical size

SQLite can retain freed pages for reuse. Deleting index rows does not promise an
immediate decrease in physical database size. Size maintenance reports before
and after bytes/pages, reclaim estimates and `within_budget`; inspect those
fields rather than treating successful deletion as proof of a restored budget.
Existing reusable pages contribute to the estimate before additional live files
are selected for eviction.

New indexes use incremental auto-vacuum. Hub startup preserves the storage
mode of existing indexes. Small databases can use bounded vacuum work. Larger
databases with incremental auto-vacuum use bounded incremental passes. Offline
compaction can enable incremental auto-vacuum on an existing code index.
See [cleanup](CODE_INDEX_STORAGE.md) for stale/orphan rows and
[compaction](CODE_INDEX_MAINTENANCE.md) for physical reclamation.

Implementation: [code_index.py](../src/local_ai_hub/code_index.py),
[maintenance](../src/local_ai_hub/code_index_maintenance.py),
[file writes](../src/local_ai_hub/code_index_files.py), and
[preprocessing](../src/local_ai_hub/preprocess_code_index.py).

## Validation and historical measurements

Synthetic inventory and budget probes are available as
[benchmark_code_index_inventory.py](../tools/benchmark_code_index_inventory.py)
and [benchmark_code_index_budget.py](../tools/benchmark_code_index_budget.py).
They operate on their own fixtures; their measurements do not describe the
installed database's size or end-to-end repository-search latency.

The [historical code-index snapshot](history/2026-12-01-code-index.md) retains
earlier installation observations and synthetic benchmark results. Use fresh
read-only measurements for the active installation and fresh focused tests for
the current revision.
