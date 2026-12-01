# Code-index admission, budget and coverage

The built-in SQLite code index is intentionally partial. A completed preprocessing
pass does not mean every repository file or dependency is indexed. Inspect
coverage, freshness and degradation fields, and use current source evidence when
an indexed candidate is absent or stale.

## Which files enter the index

The [preprocessing adapter](../src/local_ai_hub/preprocess_code_index.py) first
filters the project inventory through the effective path policy. It then selects
recently served evidence paths. When no eligible recent evidence exists, it can
seed a bounded set of changed Git paths and recognized entry-point/shallow source
files through [proactive selection](../src/local_ai_hub/preprocess_indexes.py).
Repository inventory alone is not a request to index every file.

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

Writes reserve conservative space for parse payloads, symbols, references,
edges and indexes. Near the cap, a bounded eviction pass can remove low-use,
then older indexed files. The current preprocessing root and other running
roots are protected; unavailable active-root evidence prevents that eviction.
If a write still cannot fit, it is deferred with `budget_limited=true` and
`coverage_complete=false`. The preprocessing adapter schedules a five-minute
retry instead of spinning at the cap. Removed source files can still be pruned.

Eviction changes derived rows and query generations, not source files or
worktrees. A parse blob is removed only when no indexed file references its
content hash, analyzer version and language. Shared parse-cache entries are
therefore distinct from the file-derived rows selected for eviction.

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
