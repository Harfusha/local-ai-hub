# Performance regression budgets

The executable CPU/database microbenchmark ceilings live in
[`BUDGETS_MS` in tools/perf_gate.py](../tools/perf_gate.py).
That dictionary is authoritative; changing a budget requires reviewing its
workload and evidence, not updating a second independent table here.

The gate measures p50/p95 for search-candidate fusion, evidence interval merging,
AST source outline extraction, idle RAG digest handling and content-hash index
lookup. Run it in the prepared development environment:

```bash
python tools/perf_gate.py --help
```

Use the runner's supported arguments and preserve the resulting host, workload
and timing metadata. The gate's synthetic workloads are not a promise for live
HTTP/MCP latency, an entire repository or an active GPU model.

For an opt-in live lexical search measurement against an already-running
configured loopback Hub, run:

```bash
python tools/perf_gate.py --repository-root . --repository-repeats 3 --output /path/outside/checkout/report.json
```

Select individual source-anchored cases with repeated `--repository-case`.
The report separates first and repeated request timings from observed
application-cache misses, hits and unknown states. Repeated requests do not
establish cache hits. Client Git-visible candidate identity is recorded before
and after. Missing coverage, quality or candidate stability makes the run
incomplete. Filesystem cache state and the server candidate remain unverified.
This measurement does not establish a regression budget, model inference
performance, or the separate 10k/100k-file pipeline acceptance requirement.
No live requests run without `--repository-root`.

## Isolated indexing pipeline probe

The [pipeline probe](../tools/pipeline_performance_probe.py) exercises repository
registration, indexing, lexical RAG storage and an unchanged refresh on a
temporary synthetic project. Start with the default 100-file pilot:

```powershell
python -m tools.pipeline_performance_probe --files 100
python -m tools.pipeline_performance_probe --files 100 --synthetic-vectors
```

Large runs require explicit operator authorization and `--allow-large`.
Choose limits for the host before starting. Examples for separately authorized
10k and 100k runs follow. Redirect JSON to an approved location outside the
checkout if a retained receipt is needed.

```powershell
python -m tools.pipeline_performance_probe --files 10000 --allow-large --timeout 3600 --min-free-mib 1024 --max-rss-mib 1024 --synthetic-vectors
python -m tools.pipeline_performance_probe --files 100000 --allow-large --timeout 14400 --min-free-mib 1024 --max-rss-mib 1024 --synthetic-vectors
```

The default timeout is 120 seconds, the default minimum free memory and maximum
process RSS are both 1024 MiB. The probe checks available physical memory,
process RSS, free disk and Windows system commit headroom. It fails when
Windows commit headroom cannot be read or is below the minimum. Checks occur
between steps, so one step can exceed the deadline or resource limit before
the next check. Large runs can consume substantial CPU, disk and time.
Do not start them during other heavy workloads.

The JSON records cold and warm timings, resource observations, source identity
before and after, and coverage. Resource observations include the sample count,
maximum sampled RSS, and minimum sampled physical and Windows commit headroom
when available. Cold and warm phases also report attempted step counts,
total time and maximum step time by preprocessing phase, including a failed
step in partial results. These extrema can miss peaks between checks. Require `success=true`, an unchanged candidate,
complete source/hash and RAG file/chunk coverage, and confirmed cleanup.
A failure can include partial evidence and exits nonzero. Record host, limits,
fixture size and cache conditions with the result. A 100-file pilot establishes
only that pilot, and cold/warm here means initial registration and unchanged
refresh of the fixture. Operating-system cache state is not controlled.

`--synthetic-vectors` uses the deterministic
[fixture encoder](../tools/pipeline_vector_probe.py) to check persisted vector
coverage and sampled exact-symbol retrieval. The warm phase checks that
unchanged files were not re-embedded. This measures vector storage and retrieval
plumbing. It provides no evidence of real embedding quality, model latency,
GPU behavior, reranking or live service performance. Without this option,
vector embeddings are disabled. The probe does not replace full representative
10k/100k production workloads, independent repeated runs, or matched
before/after measurements.

## Evaluate an optimization

Compare the same workload before and after, including setup/allocation costs
that occur in production. Record data size, host/interpreter, cache conditions,
sample independence, quality/parity and latency together. Do not label normal
filesystem caching as a cold application-cache measurement.

Broader benchmark runners include [search quality](SEARCH_BENCHMARK.md) and
[code-index inventory observations](CODE_INDEX_INVENTORY_CACHE_BENCHMARK.md).
Their dated measurements describe their recorded experiments. The native
candidate benchmark has its own sample and tail-latency acceptance requirements;
see [Testing](TESTING.md).

## Runtime limits are configuration, not benchmark results

GPU headroom, queue admission, model context sizes, SQLite wait limits and
response budgets belong to their current configuration and runtime code. There
is no universal zero-millisecond SQLite read-wait guarantee, fixed per-model VRAM
allocation, or single queue-depth ceiling across every worker pool.

Use [Configuration](CONFIGURATION.md), [model capabilities](MODEL_CAPABILITIES.md)
and [token economy](TOKEN_ECONOMY.md) for those contracts. A routing target does
not prove that a model fits or is currently resident.

The former mixed table of historical timings and proposed ceilings is preserved
as [a historical snapshot](history/2026-12-01-performance-budget-snapshot.md).
It is not a current acceptance result.

## Installed model verification (2026-12-24)

- Installed local artifacts are verified at first use during a Hub process, not
  for every request, placement change, resident-model switch or worker restart.
  Keep verification keyed by exact configured artifact identity, independent of
  residency. A genuinely different assigned model, revision, quantization or
  changed file must establish its own proof. A fresh Hub process has a fresh
  cache; explicit acquisition and verification remain separate.
- Reuse cheap file metadata to detect actual replacement, including Windows
  native change time. Do not retry missing/corrupt local artifacts over the
  network just because they failed integrity verification; acquire only when
  the explicitly allowed exact snapshot is missing.
- The 2026-12-24 matched local reranker workload removed a repeated 2.27 GB
  weight-file hash: median 4.563 s to 0.485 s (9.4x), same twelve requests.
  Subsequent source audit removed a 133 MB trained-BGE admission read and
  repeated GGUF verification (two full reads of 3.03/3.35 GB artifacts on
  reactivation). The latter are byte counts from the paths, not measured
  end-to-end speedups. Focused source tests check repeat loads, A/B/A model
  switches, changed bytes (including restored mtime), concurrency and restart.
- Existing Basalt hot-path proof is already stat-only; do not rehash entire
  packs merely because models move between RAM/VRAM or roles become active.
  `2c7fc107` removes the duplicate renderer-tree observation in execution
  identity. On AdamPC's retained verified experimental MiniCPM native tree
  (346 renderer files, five samples each), the median for two consecutive
  stat-only observations was 98.784 ms versus 52.049 ms for one. The existing
  receipt remained valid; no model/engine byte hashing, loading or inference
  occurred, and this route was not configured in the current live Hub. The
  actual post-inventory metadata/membership proof remains authoritative because
  a configured identity or directory timestamp alone cannot detect an in-place
  source-file change. No new watcher, cache, or residency-based rehash is needed.
- Whisper checks its execution settings before decoding every chunk; recheck
  settings each time but reuse the installed tokenizer digest until its file
  changes. On AdamPC, five paired runs of twelve identity checks on the real
  816,730-byte multilingual tokenizer took 23.177 ms median with repeated
  reads versus 8.693 ms with one cold read per process, identical identities
  throughout. This measures identity checks only, not transcription latency.
  The isolated worker still verifies the actual model checkpoint it opens.

Measured AdamPC verification-only comparison (2026-12-24, exact configured
Qwen3.5:4B Q4_K_M, 3,032,091,584 bytes, identical pinned digest): old full SHA
4996.381/4910.641 ms; new fresh first-use 4928.254 ms (one full SHA), subsequent
0.4459/0.5414/0.4064 ms (no full read). Both paths verified the same bytes; the
machine was idle after a temporary natural drain. This is file verification
latency only, not inference throughput or end-to-end startup. The ONNX fallback
cache also reuses verified source/export tree identities; its targeted tests
passed but no current AdamPC/NTB ONNX execution was measured.

Post-update runtime witness (2026-12-24): the existing AdamPC and NTB installs
were updated in place to backend source 856f87f7 with identical configured
roles and model/state locations, without model downloads or reindexing. Both
reported ready and returned to active mode after a natural drain. On NTB-HP08
(Intel NPU, AC power), two tiny synthetic embedding requests computed distinct
384-dimensional unit vectors in 16.672 s cold and 483.1 ms warm using the
configured trained BGE; stock BGE-v2-M3 reranked two documents with the correct
top result in both distinct requests (30.969 s cold, 852.2 ms warm). The Hub
reported actual OpenVINO/NPU with no fallback or result-cache hit. This proves
that the existing route works after the update, not a full-quality benchmark.

NTB Laya component witness (2026-12-24): using the existing production Laya
advisory budget, an isolated synthetic managed CPU decision completed in
21.887 s cold, including device discovery 3.072 s, parent verification 0.719 s,
worker load 17.692 s and prediction 347 ms. The parent generated a reusable
receipt and managed child accepted it; the trained checkpoint produced a
valid typed advisory, then shutdown and admission release succeeded. This is
a component witness, not a live repository-evidence API or GPU kernel proof.
The earlier isolated 15-second generic harness deadline expired during startup;
no live failure was established. Production already retains its shared managed
worker until 600 seconds idle after inference, so repeated advisory calls need
not pay this cold-start cost. No changed retention or device claim is warranted.

## Managed E5 incremental PHP witness (2026-12-24)

At source `791d46d6`, an isolated synthetic multi-method PHP fixture exercised
actual managed structural SQLite publication and search with the deterministic
fake encoder and synthetic tokenizer. Inserting a separate 84-byte method
changed five spans to six: all five byte/context-identical inputs were reused
from storage; only one new input reached one fake document-embedding batch.
The Czech query returned the same exact raw citation at its moved UTF-8 byte
range (86–169 to 170–253), verified against the updated source SHA and bytes.
An independent clean store encoded all six inputs and produced identical chunk
vectors, structural span records and citation (excluding workspace identity).
The legacy store was unchanged. This establishes incremental identity and
citation correctness, not physical E5 performance or semantic quality; no real
embedding/card model calls, live E5 activation or reindexing occurred. Local
receipt: `managed-e5-incremental-php-20261224-220623/result.json`.
