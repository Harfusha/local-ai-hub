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
