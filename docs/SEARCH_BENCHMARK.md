# Search quality and performance benchmarks

Choose a benchmark that matches the question. Synthetic search, HTTP transport,
live retrieval and offline model reranking measure different paths. Prepare the
development environment in [Contributing](../CONTRIBUTING.md); model-based
comparisons also need the applicable local NLP runtime and cached weights.
Do not run benchmarks, load models or rebuild an installation just to edit this
guide.

## Benchmark surfaces

| Tool | Scope | Prerequisites and limits |
| --- | --- | --- |
| [benchmark_search_quality.py](../tools/benchmark_search_quality.py) | Temporary synthetic fixture through the service facade or repository engine. | No running Hub. Optional retrieval backends are absent; this is not an embedding, reranker or HTTP/MCP result. |
| [benchmark_http_search.py](../tools/benchmark_http_search.py) | Synthetic search through its own temporary loopback supervisor. | Starts and stops an isolated process; it does not test the operator's running installation. See the source-status limitation below. |
| [benchmark_live_search.py](../tools/benchmark_live_search.py) | Actual HTTP searches against an already-running configured Hub. | Valid source-anchored labels, authorized repository root, ready service and requested retrieval backends. It does not start the Hub or measure MCP projection. |
| [benchmark_rag_reranker.py](../tools/benchmark_rag_reranker.py) | Active Hub RAG with reranking off/on, plus an offline cross-encoder and optional local embedding comparison. | Cached `BAAI/bge-reranker-v2-m3`, configured Hub/root/workspace and explicit CPU/CUDA placement. The offline model is distinct from the Hub's configured trained reranker. |
| [qualify_embedding_retrieval.py](../tools/qualify_embedding_retrieval.py) | Candidate-only retrieval metrics for a hashed local embedding snapshot tree. | Windows and CPU only; requires an existing local snapshot and an independently labelled dataset supplied by the operator (up to 128 cases and 500 documents). Run with `--help` for the dataset format and limits. It creates no qualification receipt and does not enable retrieval. |

All tools emit JSON. Keep the complete result with the tested commit, effective
configuration, environment, fixture identity and command. A runner returning a
report does not mean every request succeeded or met its quality target.
The embedding candidate reports the operator's held-out claim without verifying
it. Its time limits are cooperative: a synchronous model call can exceed them.
The runner also requires `EmbeddingModel.encode` to return the same digest as the
snapshot tree hash; runtimes without that exact identity fail closed.
The same tool can review an existing candidate report against an explicit
reviewer policy and the exact dataset; see `--help` for the policy format.
Review recomputes ranking metrics, but reviewer identity and label provenance
remain unauthenticated claims. Passing review does not qualify or enable a model.

## Synthetic engine and service checks

Run from the repository root:

```bash
python tools/benchmark_search_quality.py --suite development --repeats 5 --noise-files 100
python tools/benchmark_search_quality.py --suite holdout --repeats 5 --noise-files 100
python tools/benchmark_search_quality.py --mode engine --suite holdout --repeats 5 --noise-files 100
```

The fixtures include exact symbols, natural-language queries, distractors and
negative cases. `--mode service` is the default; `--mode engine` selects lexical
repository search with exact counting. Both use temporary files and retain
ordinary OS filesystem caching. Repetition alone does not create a cold-cache
experiment, and the fixture is not a real Git repository or complete polyglot
retrieval evaluation.

**Isolated HTTP runner is currently blocked:** its temporary configuration lacks the
required `local_ai_hub.config_schema_version = 1` marker and puts `allowed_roots`
under `server` instead of `security`; its startup wait also probes liveness at
`/health`. Those setup issues must be repaired and readiness checked before this
runner can establish a current HTTP benchmark. Its parser exposes `--suite`,
`--repeats`, `--noise-files` and `--search-mode default|lexical|rag|hybrid`, but those
options do not repair startup. Older successful runs do not validate the current
fixture setup. The wider runtime blockers recorded in the
[documentation baseline](history/2026-12-01-documentation-baseline.md) are separate.

## Live repository comparison

[search_benchmark_cases.json](../tests/fixtures/search_benchmark_cases.json)
contains the manually labeled cases used by the live runner. It validates
expected paths and exact source anchors before sending requests. When a source
document changes, review the query's relevance labels and anchors together;
removing the validation would hide a changed benchmark rather than repair it.
The CLI's `--root` must name a repository matching those labels. Use repeated
`--case CASE_ID` arguments for a bounded subset.

```bash
python tools/benchmark_live_search.py --root /absolute/local-ai-hub --modes lexical rag hybrid --repeats 3 --timeout-seconds 30
```

The runner reads normal Hub configuration; use `LOCAL_AI_CONFIG` to select an
existing configuration when needed. It does not change configuration, start the
service, rebuild the index or release GPU reservations. Semantic requests can
still load models or fetch missing weights according to the running service's
policy. Confirm backend readiness and cache-only settings beforehand when the
comparison must not download models.

Inspect each request's HTTP status, success, actual search mode, coverage,
degradation, reranker availability and cache metadata. An unavailable semantic
backend or heuristic fallback is a distinct result, not evidence that healthy
RAG or model reranking was measured. Exact lexical counts and approximate
semantic candidate counts have different meanings; see [HTTP search](HTTP_API.md#repository-retrieval-and-context).

## Reranker and embedding comparison

The offline cross-encoder uses cached weights only and disables its result cache.
CPU work uses temporary local state; CUDA admission shares the configured Hub
state directory. The active Hub requests retain the running service's own model
and download policy. Optional `--embedding-model-dir` must be an absolute existing
local SentenceTransformers directory; `--embedding-device` is `cpu` or `cuda`.

```bash
python tools/benchmark_rag_reranker.py --root /absolute/local-ai-hub --config /absolute/config.toml --repeats 3 --offline-device cpu
```

Use `--cases /absolute/cases.json` for a reviewed alternate dataset, including the
source-bound subset produced by [existing-card export](MODEL_TRAINING.md#existing-cards-for-embeddings).
The script does not create exhaustive relevance labels. Its offline reranker
measures ranking over selected candidate excerpts, not independent retrieval
recall over the entire repository. The first successful inference and later warm
samples remain separate from model load time and live HTTP cache behavior.

## Report results without extending their scope

Report recall, rank, precision or negative-case behavior alongside latency and
the exact labels used. State candidate/index coverage, omitted cases, failures,
model identity, device, repetitions and observed cache state. A handful of
queries or repeated samples cannot establish broad semantic quality or stable
tail latency. Compare the same cases, source revision and backend conditions
before attributing a change to one optimization.

The [archived November search report](history/2026-12-01-search-benchmark.md)
preserves synthetic timings, live host observations and the T02 completion
verdict from its recorded revisions. Those records do not describe today's
installed models, GPU lease state or release readiness.
