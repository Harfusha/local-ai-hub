# Search quality and performance benchmarks

Choose a benchmark that matches the question. Synthetic search, HTTP transport,
live retrieval and offline model reranking measure different paths. Prepare the
development environment in [Contributing](../CONTRIBUTING.md); model-based
comparisons also need the applicable local NLP runtime and cached weights.
Do not run benchmarks, load models or rebuild an installation just to edit this
guide.

## Project RAG freshness

For HTTP project searches on the `legacy` profile, the server compares the size,
modification time and SHA-1 content hash of project-owned hits with the published
index, including on cache hits. Changed, missing or unsafe paths are omitted.
Content verification is limited to 8 MiB per file and 32 MiB per search.
Hits outside that budget are omitted as unverified. The response sets
`degraded=true` and `fully_indexed=false`. A detected change sets
`reindex_required=true` with `source_metadata_changed` or
`source_content_changed`. An unreadable file or exhausted budget yields
`source_verification_unavailable` without requesting a reindex. An existing
stale reason takes precedence.
This check does not start reindexing or rerun the model.

A successful search cannot certify the entire checkout. Files outside the
returned candidates require separate source verification. Record the project inventory state and
compare source hashes when testing index freshness.

## Exact repository search counts

For `exact_count=true`, `total_matches` counts distinct snippet buckets before
per-file retention. `count_unit=snippet_bucket` identifies this unit.
`matching_lines` counts source lines containing at least one query term.
`retained_matches` counts buckets available for pagination. `has_more` refers
to those retained buckets. When the per-file limit discards buckets,
`truncated=true` and `truncation_reasons` contains `per_file_result_limit`.
`count_exact=true` describes the completed bucket count even when retention
is truncated. Multiple matching lines can share one bucket.

The opt-in local probe runs with
`python -m tools.exact_search_performance_probe --lines 100000 --files 10`.
Run it from the repository root in the project environment. The probe loads
`src/local_ai_hub` from that checkout and refuses a preloaded installed copy.
The JSON report includes `repo_tools_source` to verify its source identity.
It streams a temporary synthetic corpus, measures default exact search and
reports counts, status, latency and sampled RSS. Choose scale on an idle host.
This does not reproduce an unknown historical fixture or measure a live Hub.

## Benchmark surfaces

| Tool | Scope | Prerequisites and limits |
| --- | --- | --- |
| [benchmark_search_quality.py](../tools/benchmark_search_quality.py) | Temporary synthetic fixture through the service facade or repository engine. | No running Hub. Optional retrieval backends are absent; this is not an embedding, reranker or HTTP/MCP result. |
| [benchmark_http_search.py](../tools/benchmark_http_search.py) | Synthetic search through its own temporary loopback supervisor. | Starts and stops an isolated process; it does not test the operator's running installation. See the source-status limitation below. |
| [benchmark_live_search.py](../tools/benchmark_live_search.py) | Actual HTTP searches against an already-running configured Hub. | Valid source-anchored labels, authorized repository root, ready service and requested retrieval backends. It does not start the Hub or measure MCP projection. |
| [benchmark_rag_reranker.py](../tools/benchmark_rag_reranker.py) | Active Hub RAG with reranking off/on, plus an offline cross-encoder and optional local embedding comparison. | Cached `BAAI/bge-reranker-v2-m3`, configured Hub/root/workspace and explicit CPU/CUDA placement. The offline model is distinct from the Hub's configured trained reranker. |
| [qualify_embedding_retrieval.py](../tools/qualify_embedding_retrieval.py) | Candidate-only embedding ranking for a hashed local snapshot and a bounded labelled dataset. | Measurement requires Windows, CPU, and an existing local snapshot. Limits are 128 cases and 500 indexed texts. |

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

## Pinned embedding holdout

The operator confirmed that the 117 cases in
[relevance_quality_corpus.json](../tests/fixtures/relevance_quality_corpus.json)
were held out of training and tuning. The fixture has 102 queries with one or
more expected file paths and 15 queries with no expected match. Export the
fixture and its source text from the same complete Git commit SHA. Use the
operator's actual attestation ID. The export needs neither a model nor a clean
working tree. Keep generated datasets and reports outside the checkout.

```powershell
python tools/qualify_embedding_retrieval.py --prepare-holdout-from $repoRoot --source-revision $sourceCommit --operator-id $operatorId --output $dataset
```

For a separately reviewed holdout, add `--label-fixture $labelFixture`. This
fixture must use `relevance_corpus.v1` and name the same full Git commit in
`source_revision`. The export records the external filename and SHA-256, while
the text still comes from the pinned Git blobs. Keep the fixture and its label
review with the dataset. Fix the new holdout's rules before running inference.

The export records the source commit, label fixture SHA-256, source blob
SHA-256 for each included file, and the original case IDs, categories, languages,
and labels. It evaluates a closed pool containing the union of the labelled files
(16 at the initial revision). All queries see the same pool. Each committed file
is split into consecutive UTF-8 chunks of at most 2,048 bytes with blank chunks
omitted. A chunk ID encodes its original file path and byte start. Missing
labelled files, invalid labels, and excess dataset size stop the export. This
pool measures ranking within those files. Repository-wide recall, production
chunking, and hybrid retrieval require separate measurements. The original
expected-path-only fixture is a known-positive diagnostic: other pool files
are unjudged, not automatically irrelevant. For full file relevance metrics,
each scored positive query needs explicit `judged_negative_paths` disjoint
from its `expected_paths` and together covering the entire declared file pool.
An optional nonempty `unjudged_paths` denotes incomplete relevance judgments.
The exporter preserves these fields only when explicitly supplied; it never
creates negative labels from the complement of expected paths. The equivalent
full document-scope contract uses `relevant_document_ids` and
`judged_negative_document_ids` covering the declared ranked document pool.

## Separate calibration corpus and lexical reference

`embedding_retrieval_calibration_v1.json` is a source-anchored mechanical
fixture. It declares an 11-file `metadata.source_pool`, one literal source
anchor for each positive case, and exact negative tokens absent from every
pinned pool file. Those token probes do not establish semantic no-match or a
transferable cutoff; they are protocol checks only.

`embedding_retrieval_semantic_calibration_v1.json` contains candidate semantic
no-match labels for the same pinned pool. Export requires an independent
reviewer to confirm each query has no relevant answer in the exact 11 files,
then record reviewer identity, rationale, and the matching `reviewed_pool_sha256`
on each case and in `metadata.semantic_label_review`. The exporter recomputes
`reviewed_fixture_sha256` from the canonical JSON payload after removing only
those global and per-case review records (UTF-8, sorted keys, two-space indent,
final newline); this binds review to the labels and provenance being exported.
The review record also binds source revision, pool fingerprint, case count, and
scenario count. The current 20 queries form 10 translated topic pairs, not 20
independent scenarios; they do not establish a statistical no-match cutoff.
The exporter checks the source revision, every declared Git blob OID and
raw-byte SHA-256, each positive anchor, and the exact pool fingerprint. The
reviewer ID is a recorded claim, not a cryptographic identity receipt. Literal
term absence does not replace semantic review.

Export it without model inference. This writes `held_out: false` and
`dataset_role: calibration`; it cannot produce qualification or activation
evidence.

```powershell
python tools/qualify_embedding_retrieval.py --prepare-calibration-from $repoRoot --source-revision $sourceCommit --operator-id $operatorId --label-fixture tests/fixtures/embedding_retrieval_semantic_calibration_v1.json --output $calibrationDataset
```

After the scoring path and use of calibration data are independently reviewed,
the CLI can emit a lexical reference report over the same pinned file pool:

```powershell
python tools/qualify_embedding_retrieval.py --dataset $calibrationDataset --lexical-reference --source-root $repoRoot --output $lexicalReference
```

This calls `RepositoryTools.search` with the explicit fingerprinted file pool
and records raw ranked file paths. Its bounded `candidate_paths` mode marks
repository-wide coverage incomplete; the reference is interpreted only within
the complete declared pool. It does not compute quality metrics, choose a
threshold, qualify a candidate, or enable activation. Do not use the 48-case
holdout to set any score cutoff. Calibration reports must distinguish file-level
labels from their source text chunks: chunks are retrieval documents, not
independently judged relevant units. A raw chunk ranking is not a file ranking;
ranking metrics require an explicit file-pooling rule and a frozen independent
policy. Any no-match cutoff requires its own approved, independently reviewed
calibration procedure and separate evidence of semantic negative labels.

| Report evidence | Unit and interpretation |
| --- | --- |
| `ranked_document_ids` | Raw cosine ranking of indexed texts, which are chunks for this holdout. The fixture supplies no chunk relevance labels. |
| `retrieval_metrics` and language breakdown | Recall@5, Recall@10, MRR, and nDCG@10 over the 102 positive queries. Rank each file by its highest-scoring chunk and count each path once. The judgments are binary path labels. |
| `negative_no_match` | The 15 no-match queries have no positive-rank metric. The report retains the strongest candidate and its cosine for each query. A forced ranking supplies candidates for every query. Abstention and false-positive rates require a decision rule fixed from separate data before the holdout run. |

After the operator assigns a CPU slot, confirm at least 4 GiB of free RAM for
this holdout run. Give the runner the approved local snapshot directory, its
expected tree SHA-256, and the agreed query latency and process working-set
budgets. The tree SHA-256 covers all snapshot files and their paths. The
`model.safetensors` SHA-256 identifies the weights file. The runner reports
budget overruns from measured values and checks the time limit between calls.
Document encoding uses batches of up to 16 texts within the qualified runtime's
per-call deadline. Each batch must return the same snapshot and embedding space.

```powershell
python tools/qualify_embedding_retrieval.py --dataset $dataset --snapshot $snapshot --snapshot-sha256 $snapshotTreeSha256 --latency-budget-ms $latencyBudgetMs --memory-budget-bytes $memoryBudgetBytes --output $candidateReport
```

The candidate report binds the exact dataset bytes, model tree, evaluator,
embedding source, and runtime identity. An independent reviewer can regenerate
the dataset from the pinned commit, compare the export SHA-256, and recompute
file ranking metrics with an independently supplied reviewer policy. Use only a
policy with `retrieval_scope` set to `file`. Fix quality thresholds, language
case floors, and resource limits before seeing holdout scores. Then bind the
policy to the completed report's SHA-256. An unavailable policy leaves
acceptance unreviewed.

```powershell
python tools/qualify_embedding_retrieval.py --dataset $dataset --candidate-report $candidateReport --review-policy $reviewerPolicy --output $reviewReport
```

The report distinguishes `retrieval_judgment_scope=full_relevance` from
`known_positive_only`. The latter reports `known_recall_at_5`,
`known_recall_at_10`, and `known_mrr`, not nDCG or full relevance metrics.
Known-positive diagnostics still retain runtime measurements and raw rankings,
including separate no-match observations when applicable, but cannot pass
full candidate quality review (`full_relevance_judgments_required`). Only
with exhaustive explicit positive/negative judgments does the reviewer apply
full relevance thresholds. No-match calibration remains its own evidence
contract; it does not fill unjudged positive-query candidates.

The candidate and review outputs leave qualification and activation disabled.
For the trained BGE pin, reviewed retrieval evidence must bind
`artifact_attestation.source_revision` and `artifact_attestation.source_weight_sha256`
to the configured revision and weight hash. Both query and document routes
require an immutable tree digest and a matching host measurement for the
specific runtime. The loader verifies the tree and the weights together.
Runtime acceptance also needs evidence from the running Hub for query and
document embedding and retrieval behavior.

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
