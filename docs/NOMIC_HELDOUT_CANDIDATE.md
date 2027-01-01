# Nomic held-out candidate evaluation

## Paired runtime measurements

`tools.model_training.nomic_runtime_benchmark.benchmark_owned_nomic_runtime`
measures separate cold loads and first batches, then repeated warm document and
query batches for both artifacts on the same hardware and output dimension.
Supply exact artifact, runtime and hardware hashes, device and dimension for
each arm. The host owner implements `admitted`, `begin`, `load`, `encode`,
`resources` and `close`. It must admit the resource session, report peak RSS and
VRAM for that session, and confirm cleanup. No default runtime is started.

Pass the same held-out dataset bytes to `bind_nomic_runtime_benchmark` with
the paired retrieval quality report and runtime report. It checks artifact and
runtime identities, batch coverage and latency summaries. Retain the reports
and binding together. The local binding command is

```text
python -m tools.model_training.nomic_runtime_benchmark --dataset heldout.json --quality-report quality.json --runtime-report runtime.json
```

Owner-reported counters require independent native verification before
qualification. Synthetic reports cannot authorize activation.

## Hub candidate evaluation

`POST /api/models/manage` accepts `evaluate_nomic_holdout_candidate` as a
local, operator-only measurement action. It uses the registered embedding
owner through the internal candidate hook. With BGE registered, select the
same [private Nomic target](#preparing-a-separate-nomic-candidate-index)
for both held-out evaluation and index preparation. The operator must
enable `[nomic_shadow]` and request its exact device. The service takes the
model directory and dedicated loopback URL from that profile. Missing,
disabled or mismatched profiles block dispatch. A profile change during
evaluation invalidates the run. The separate synthetic CUDA diagnostic
keeps its existing settings.

The BGE owner must be `Harfusha/local-ai-hub-bge-small-en-v1-5-code`,
unloaded with no snapshot pin or in-flight work. CUDA measurement requires
backend `auto` or `sentence-transformers` and device `auto`, `cuda` or
`cuda:0`. It uses the owner's existing locks and exclusive GPU reservation.
Both synthetic and held-out CUDA measurements check the configured server
directory against the pinned manifest before requesting GPU capacity.
A different root, extra files or changed sizes stop the request with
`nomic_candidate_runtime_preflight_failed`. The owner still verifies the
complete file digest before startup and checks for drift during measurement.

A CPU profile can use an idle OpenVINO NPU registration. CPU inference
requires a scheduler lease and the installed CPU manifest. The service checks
the declared runtime and CPU capabilities, and the runner checks the lease
ID, generation and runtime files again after release. BGE supplies no
candidate vectors. An already registered Nomic CPU owner can still use its
own retrieval declaration without a staging profile.

The request uses the existing desktop, loopback, durable request ID, and
cancel-on-disconnect headers. Its JSON body has exactly these fields:

```json
{
  "action": "evaluate_nomic_holdout_candidate",
  "model": "nomic-ai/nomic-embed-text-v2-moe",
  "confirm": true,
  "device": "cuda:0",
  "dataset_path": "C:\\AI\\benchmarks\\nomic-heldout.json",
  "dataset_sha256": "<64 lowercase hex characters>",
  "approved_manifest_sha256": "edd94067afd63cc66a514c60c33b8d815b4f41f70e7eb96f7482d892bc966d96",
  "runtime_manifest_b64": "<canonical base64 of the exact approved 5149-byte roster>",
  "heldout_attestation": {
    "schema": "nomic_operator_heldout_attestation.v1",
    "operator_id": "<reviewing operator>",
    "dataset_sha256": "<same dataset SHA-256>",
    "held_out_confirmed": true,
    "label_provenance": "<source and review description>",
    "attested_at": "<UTC ISO-8601 timestamp>",
    "valid_until": "<same UTC expiry as the request>"
  },
  "run_id": "<32 lowercase hex characters>",
  "valid_until": "<UTC ISO-8601 timestamp, at most 15 minutes ahead>"
}
```

The path must resolve to a regular file beneath `C:\AI\benchmarks\`, without
a path alias or symlink. The handler reads it once, checks the supplied SHA-256,
and passes those exact bytes to the evaluator. Dataset contents do not enter
the HTTP request journal.

The dataset schema is `embedding_retrieval_dataset.v1`. It must set
`held_out: true`, a non-empty `operator_id`, `dataset_role: "holdout"`, and
`label_scope: "document"`. It accepts at most 80 documents and 80 queries.
Each query must classify every document as relevant or judged negative. Use Czech (`cs`) and English (`en`) with at least 20 distinct documents and
20 distinct queries each. The owner counts each normalized input once per
role across both languages. Changing a language label cannot turn the same
encoder input into a second observation. Supply plain text or one exact
matching task prefix with a nonempty body. Repeated, opposite and
noncanonical leading task markers are rejected. After Unicode NFKC
normalization, whitespace folding and case folding, `foo` and
`search_query: foo` count as a duplicate pair of queries.

For held-out evaluation on Windows, select `cuda:0` with the exact pinned
AdamPC CUDA roster or explicitly select `cpu` with the installed managed
`runtime/llama.cpp-nomic-cpu/runtime-manifest.json` (at most 256 KiB).
Supply canonical Base64 and the SHA-256 of the original bytes. The CPU owner
checks the configured route, installed manifest and runtime files before
execution. A standalone observer package cannot substitute for that manifest.
The dedicated CPU owner uses its declared loopback URL and a maximum of
eight inputs per ordinary embedding request. Held-out timing still uses
individual requests. The CPU route requires a current scheduler reservation
and does not change the foreground server backend. Synthetic measurement
remains CUDA-only.

Ordinary CPU and CUDA retrieval require distinct query and document receipt
IDs for the same reviewed dataset. Reused IDs, conflicting pair references
and disabled RAG or local models prevent dispatch to the native owner.

For ordinary CPU retrieval the owner rechecks qualification after cleanup,
including for document splits. A cancelled request, expired qualification,
changed runtime or mismatched CPU lease withholds the result. Unconfirmed
cleanup keeps the owner reserved until recovery can verify release.

For project and standalone indexing, Hub records the ordered nonblank
parts produced by each required-fit splitter call. It rejects missing,
reordered or modified groups before embedding or reusing their vectors.
This check reuses the owner session and requires no extra tokenizer calls.

Admission requires the local desktop operator, a matching durable request ID,
an exclusive resource-release token, idle scheduler and inference status, no
active background CPU lease, and no active delegate. The operation has a 600
second budget and at most 160 owner calls. Each document and query uses one
physical auxiliary call charged at 512 input tokens. A full 160-item run
therefore accounts for 81,920 tokens. An inherited request budget can be
smaller. The HTTP handler rejects mismatched call or token totals. The service
rejects partial results, reordered measurement plans and unconfirmed cleanup.
Failure responses omit private owner metadata and ranking vectors.
For a recorded CPU experiment, a confirmed refusal or unsuccessful terminal
run returns HTTP 409. An unresolved owner outcome returns HTTP 503 with
`outcome_unknown: true`, `terminal: false` and `retryable: false`. Only a
confirmed refusal before dispatch can report `operation_not_started`.
The original experiment claim stays in place for operator review. Do not
repeat the measurement on an ambiguous response.

Registered CPU and CUDA evaluations accept document holdouts in v1 or v2.
In `embedding_retrieval_dataset.v2`, each query declares `content_type` as
`code` or `text`. Both categories must occur in each language. The reviewer
recomputes `retrieval_metrics_by_query_content_type` from the complete rankings
and rejects missing or altered categories. Version 1 has no such labels.
The per-language quality thresholds still apply to both versions.

Successful output contains input digests, per-request latency, owner and
runtime fingerprints, one retained-owner peak, cold-load time, and terminal
cleanup digests, plus rankings and retrieval metrics. It contains no vectors
or source text. The service submits the entire request set through one
registered-owner workload and validates its observation and terminal receipt.
Scoring normalizes each document vector once per evaluation and reuses it
for every query in that evaluation. The normalized pool stays local to the
call. The service never shares it between candidate runs.
The HTTP handler checks both devices against the original operator ID,
attestation digest and ordered document and query inputs. It requires each
ranking to cover the full document pool and recomputes overall, language
and applicable content-type scores from those rankings. This checks score
consistency without rerunning the model. CPU responses
also require the original terminal digest with exact JSON types. For CUDA,
the HTTP handler and offline reviewer replay the same owner evidence.
Unexpected fields in the result, measurement, producer or public request
records, including input text, cause the handler to withhold
the measurement and report an unconfirmed outcome. Failure responses allow
only the error code, dataset digest, lifecycle flags and call accounting.
Conflicting cleanup or terminal states and claims of production authority
on a failure produce an unconfirmed outcome.
It remains candidate-only: the operator
declarations are not independent provenance proof, and the action does not
issue qualification, change model configuration, publish an embedding space,
activate a route, or modify an index. Independent held-out review, paired
quality evidence, cold-start measurements, retained-Job peak memory, and
per-device runtime qualification remain required. This action is not evidence
that the currently installed Hub has registered or can run the exact Nomic
candidate owner.

## Checking the frozen V3 token budget

Run `python -m tools.nomic_vocab_preflight --recipe <recipe.json> --archive <handoff.zip>`
to validate the pinned recipe, archive and ordered wire inputs offline. The
command returns a plan with status `HOLD`. It never starts the native helper.
The bundled helper lacks the required device and allocation restrictions.
The planner uses the managed owner's `NomicHoldoutInputs` for role prefixes,
line endings and duplicate detection. The same normalized body cannot count
twice for one role by changing its language tag. Normalization affects only
the duplicate check. The tokenizer still receives the original spelling
with normalized CRLF and one role prefix. Manifest booleans and byte counts
must have their exact JSON types.

The separate `tools/nomic_vocab_only_safe.cpp` source requests vocabulary only,
an empty device list and no tensor allocation. Before execution, verify the
compiler, ABI, model, full runtime manifest and DLL identities, and confirm
resource admission. In `tools.nomic_vocab_runtime_identity`, the function
`verify_runtime_identity` provides a snapshot. On Windows, use
`retain_runtime_identity` as a context manager to keep the verified model,
manifest and runtime files open for shared reads only. Accept results only
after successful exit. The exit check detects extra files still present in
the directory. It cannot prevent temporary additions. Use an isolated DLL
search path for the carrier.

For the pinned runtime, both identity checks use the optional Python package
`pefile` to inspect the authenticated bytes of `llama.dll` without loading it.
They require a 64-bit AMD64 DLL with all 14 carrier functions exported directly
from executable sections. Missing parser support or a forwarded, duplicate or
missing required export stops verification. A successful export check cannot
establish the parameter layout, loaded dependency set or available resources.

The static import check covers four pinned AMD64 images. The expected
import counts are 15 for `llama.dll`, 9 for `ggml.dll`, 13 for
`ggml-base.dll` and 2 for `libomp.dll`. The checker compares names as well
as counts and rejects duplicate or delayed imports. The result field
`static_import_images_verified` counts images checked. Even four matching
images cannot prove how Windows resolves DLLs at execution time.

Counts from the helper are positional. `project_count_output` accepts exactly
80 counts against the pinned row order, including each input's ID, role,
language and wire digest. The limit includes the role prefix and special
tokens. A count of 512 fits. A count of 513 exceeds the limit. The resulting
`UNAUTHENTICATED_COUNTS` projection cannot establish execution provenance,
held-out independence, retrieval quality or permission to activate a model.

## Preparing a separate Nomic candidate index

`POST /api/models/manage` accepts
`prepare_nomic_shadow_index_candidate` as a local desktop operation. The
request must come from the loopback local operator, include no `Origin` or
`Sec-Fetch-*` headers, set `X-LocalAI-Client: desktop` and
`X-LocalAI-Cancel-On-Disconnect: 1`, and carry a durable request ID matching
`run_id`. The JSON body has exactly six keys:

```json
{
  "action": "prepare_nomic_shadow_index_candidate",
  "confirm": true,
  "workspace": "project-0123456789ab",
  "device": "cpu",
  "run_id": "<32 lowercase hex characters>",
  "valid_until": "<UTC ISO-8601 timestamp, at most 15 minutes ahead>"
}
```

Use the exact registered workspace ID. A hidden checkout such as
`.local-ai-hub` retains its leading dot and the 12-character lowercase
hexadecimal suffix derived from its root. The service verifies the ID
against both the registration and the root. The selector identifies the
requesting workspace. Coverage still requires the complete registered set.

The service and the registered owner must share their configuration.
For a retained BGE index, the operator can declare one private target in
`[nomic_shadow]` before using this action. The table requires all of these
settings when enabled:

| Setting | Required value |
| --- | --- |
| `enabled` | Boolean `true` |
| `device` | `cpu` or `cuda:0`, matching the request |
| `model_dir` | Absolute local Windows directory containing the pinned Nomic Q5 GGUF |
| `url` | Dedicated `http://127.0.0.1:<port>` endpoint |
| `runtime_fingerprint` | Exact approved runtime fingerprint for the selected device |
| `cpu_capabilities_sha256` | Required for CPU only, matching the observed CPU capabilities |

The request cannot set paths, endpoints or runtime identities. Leave both
production Nomic retrieval declarations disabled. The registered BGE owner
must be enabled, unloaded and idle. The staging operation uses its locks
and either a scheduler CPU lease or an exclusive CUDA reservation. The
private Nomic settings go only to the admitted model owner. The producer
and verifier keep the retained configuration and source stores. The table
alone neither loads a model nor changes query routing. Without this table
the action uses the existing registered Nomic device and cannot repurpose
BGE. An explicit `enabled = false` blocks the staging action.

A change of owner, model, backend, device, store or build settings during
the operation prevents a successful result. The requested workspace must
be registered. The service builds one
private candidate for the entire registered workspace roster. It rebuilds
project documents from each canonical root and replays standalone submissions
from verified originals. `source_count` counts standalone receipts across the
roster. A verified zero skips standalone replay and creates the empty source
table only in the private stage. A missing retained source table leaves the
inventory unknown and blocks the build.

The producer reserves a fresh staging file and rejects a store selecting the
retained database before opening it. Every nonblank chunk must fit the
512-token budget and the split must reconstruct the input. Each embedding
batch must match the captured owner session and contain one finite,
unit-length 256-dimensional vector per input. Partial results, device drift
and fallback responses invalidate the candidate. Both token splits and vector
batches must carry the same lowercase SHA-256 candidate ID, runtime fingerprint
and device-specific vector space. A production qualification on a private result
or a candidate ID on an ordinary result invalidates the response.

The owner captures the startup digest before exposing the session. Replacing
the active receipt or changing its contents during use or cleanup prevents
issuance of a terminal receipt. Failed admission clears any previous receipt.

The native CUDA startup receipt uses `CUDA0`. The owner records `cuda:0` in
the terminal receipt and the candidate identity. CPU uses `cpu` throughout.
Both the finalizer and the offline verifier require the exact terminal device,
process identity, positive terminal timestamp and confirmed cleanup.
The producer records the closed staging file's identity, size and modification
time before leaving the owner session. It refuses to attach evidence if the
file changed, a SQLite sidecar remains or the stored session, vector space,
source roster or build fingerprint differs. The first binding is transactional.
Only an identical replay succeeds. Partial or conflicting evidence requires
review. Keep the staging directory exclusive to the Hub throughout this step.
On build failure, cleanup only removes a closed database matching the file
reserved at creation. Replaced files and databases with outstanding journals
remain for review. The direct producer removes its temporary inputs by file
identity. Unexpected files prevent directory removal and publication, with
`source_cleanup_unconfirmed` set in the failed producer result.

Each `hub-rag-original-document-source/1` receipt carries the document key
in `path` (for example, `doc:release notes`). This is the key used in the
workspace, independent of the checkout path. The reader requires an exact
workspace, path, source ID and generation match. Missing paths, ambiguous
rows and non-integer sizes or timestamps cannot authorize a replay. Request
fresh receipt metadata from the retained store for older replies without
`path`. If no original exists, leave the document pending.

The finalizer checks the complete inventory before indexing and again under
all workspace locks after indexing, including workspaces with zero standalone
sources. It matches each receipt once by source ID and compares every field
and type. A change in enumeration order is harmless. Missing, duplicate or
changed receipts invalidate the stage. The service rechecks the inventory
after owner cleanup, then compares the verified workspace and standalone
counts with the finalizer result. An unreadable inventory or expired request
prevents owner admission. Inventory, retained-index checks and route
queueing share the original timeout.

After owner cleanup the service checks for cancellation and expiry between
workspaces. If the owner already confirmed completion, a stopped recheck can
retain the private candidate reference for inspection. The HTTP response
exposes only the artifact digest for that reference. This includes cancellation
between completion of the private stage and release of its CPU or GPU capacity.
Releasing capacity does not confirm the outcome of the stage itself. If cleanup
is uncertain, cancellation preserves `outcome_unknown: true` and `terminal: false`.
Do not retry or use the candidate until the owner reconciles the outcome.

The shadow producer checks the owner's stop signal between source reads,
before replaying each submission, while waiting for workspace locks and
during SQLite integrity and roster checks. A yielded RAG scan can report
success with `preempted=true`. That result stops the build before the next
workspace. Skipped scans, uncertain reads, deferred paths and unfinished
reindexing also invalidate the stage. An empty project can still receive
its standalone submissions when the scan reports zero files inspected,
zero files indexed and zero chunks.

Before opening project roots or reading submission receipts, the service
compares registered workspace IDs with the distinct IDs in the retained
`files` table. A mismatch stops the request without dispatching a model.
After collecting receipts and again after owner cleanup, the service checks
all retained tables and publication markers in a short SQLite read transaction.
`nomic_shadow_retained_roster_mismatch` means a registered workspace has
no file entry, or a retained table contains rows outside the registered set.
`nomic_shadow_retained_publication_incomplete` indicates unresolved reads
or a pending reindex, even for an otherwise empty workspace.
`nomic_shadow_retained_store_mismatch` means a routed store differs from
the retained database that the final verifier will read. Reconcile ownership
and missing checkouts before retrying. Keep unregistered data for review.
Never use a subset of workspaces to certify the whole index.
The comparison includes each project's registration timestamp. Removing and
registering the same root again invalidates the earlier snapshot, even when
the workspace ID is identical. The service rechecks registration before
queueing, before and after the owner waits for admission, and on both sides
of post-cleanup inventory checks. Each read uses a read-only snapshot bounded
by one second and the remaining request time. A changed or unreadable roster
after confirmed cleanup leaves the stage unverified and retains its artifact
reference for inspection.

The HTTP reply preserves `operation_not_started: true` and
`request_not_sent: true` for explicit refusals before dispatch. An occupied
embedding route returns `embedding_route_busy` with `retryable: true`.
Conflicting dispatch flags or a retained artifact alongside a claim that
nothing was sent leave the outcome unknown. A post-dispatch failure can
share the same error code as a refusal. Check the flags before retrying.

The whole-index action accepts at most 300 seconds on
CPU or CUDA. Earlier request, execution and parent deadlines still apply.
Ordinary candidate requests retain their 30-second limit.

The admin handler uses the existing RAG indexing limits for auxiliary calls
and input tokens, subject to stricter operator overrides. Its own budget
allows no generation. Each physical shadow embedding request reserves one
call and a conservative 512 tokens per document input before dispatch. The
reservation remains charged on failure. CPU batches contain at most 8 inputs
and CUDA batches at most 64. Tokenizer checks run under the same owner,
cancellation and deadline controls and do not count as embedding calls.

A fresh replay creates its own first generation and timestamp. The finalizer
checks the returned receipt, the number of embedded chunks, and the staged
body, title and metadata against the original. It preserves the original
generation and timestamp only after rechecking the retained source under its
workspace lock. Partial or degraded replay prevents publication.

The finalizer checks the complete staging database in one transaction
before recording the roster digest. Each standalone item must keep its
original workspace and path. An extra source row, a changed payload, or a
chunk outside the declared file range rejects the stage. These checks do
not replace the independent coverage scan after the owner has closed.

A successful response is an allowlisted metadata summary with status
`candidate_index_prepared_unqualified`. It requires an integer standalone
`source_count` (including verified zero) and candidate, owner and artifact
digests. On failure, `staging_retained: true` signals an unbound staging file
or unresolved journal requiring review. This flag survives late cancellation
and grants no artifact reference. A successful result with this flag or
unconfirmed source cleanup is rejected. The response omits database paths,
source text, raw receipts, vectors and other owner internals. The action always
returns candidate-only state: `qualified: false`, `production_authorized:
false` and `activation_allowed: false`. It does not claim full coverage or
run a production cutover. The HTTP summary alone cannot verify the artifact.

### Focused regression checks

| Revision | Scope | Observed result |
| --- | --- | --- |
| `669ad2b54` | Legacy document migration | 16 passed |
| `8263eed6b` | Candidate preparation and cancellation | 102 passed, 82 subtests passed |
| `68163a3f6` | Vocabulary input and runtime checks | 67 passed |

The first two runs used the committed RAG workspace, storage and indexing
modules to exclude unrelated local edits. To reproduce from a clean checkout
with the test dependencies installed, run the matching command in a POSIX
shell.

```sh
python -B -m pytest -n 0 -q \
  tests/test_desktop_document_migration.py \
  tests/test_rag_document_migration_route.py \
  tests/test_rag_document_migration_fences.py

python -B -m pytest -n 0 -q \
  tests/test_nomic_shadow_post_cleanup_stop.py \
  tests/test_nomic_shadow_api.py \
  tests/test_nomic_retained_roster.py \
  tests/test_nomic_shadow_runner_callback.py \
  tests/test_nomic_shadow_projection.py \
  tests/test_nomic_project_only_stage.py

python -B -m pytest -n 0 -q \
  tests/test_nomic_vocab_core_exports.py \
  tests/test_nomic_vocab_core_imports.py \
  tests/test_nomic_vocab_pe_identity.py \
  tests/test_nomic_vocab_preflight.py \
  tests/test_nomic_vocab_runtime_identity.py \
  tests/test_nomic_vocab_runtime_retention.py \
  tests/test_nomic_vocab_safe_contract.py
```

These checks do not run the native tokenizer, embed the held-out set or
verify a production index.

### Verifying a closed staging database

Save the unmodified successful admin response independently of the stage.
For new stages, call `verify_recorded_nomic_shadow_coverage` from
`tools.nomic_staged_shadow_coverage` with the original build configuration,
that response as `operator_summary`, the requested `device` (`cpu` or `cuda:0`)
and the local `stage_name` basename (`final-<32 lowercase hex digits>.sqlite3`).
Select the file under `state_dir/rag-nomic-shadow/{cpu|cuda0}/.staging` by
matching the returned `artifact_sha256`. Never substitute a newly computed
digest into the response. The verifier checks the file hash before reading
the private terminal receipt and inventory inside it. The optional HTTP
request ID carries no verification authority.

A build with an explicit `[nomic_shadow]` profile binds the complete validated
profile, including the device, runtime fingerprint, CPU capability digest
when applicable, model directory and loopback URL. Use the original build
configuration when verifying. A changed, disabled or omitted profile cannot
stand in for the one used to build the stage. Rebuild any older profiled
stage that lacks this binding before relying on its coverage.

For older stages without this evidence, use `verify_staged_nomic_shadow_coverage`
with the original private producer result as `staged_result`. If it was lost,
the stage cannot be verified from its metadata alone. Both functions require
all registered `workspace_roots` in build order and the original standalone
payloads keyed by `(workspace, path)` as `source_snapshot`.
Keep the source directories and both databases quiescent throughout. This
check requires the retained `rag.sqlite3` and the closed private staging file
without SQLite sidecars. It compares all original payload fields across all
workspaces, checks the owner and artifact binding, scans the project roots,
and replays the standalone chunk partitions. It cannot certify retrieval
quality or authorize replacing BGE. Keep the staging file separate from the
qualified namespace described below.

## Checking the separate Nomic index

Enable only one of `[nomic_cpu_retrieval]` and `[nomic_retrieval]`.
CPU indexes use `rag-nomic-q5-d256-cpu-<fingerprint>.sqlite3`. CUDA indexes
use `rag-nomic-q5-d256-<fingerprint>.sqlite3`. CPU capabilities and the
runtime fingerprint affect the CPU namespace. The audit host ID does not.
Keep `rag.sqlite3` for rollback. For an existing installation with a selected
Nomic route, use setup with `--preserve-current-state` after verifying both
databases. Automatic updates and full reinstalls refuse this configuration.

With both databases quiescent, call
`tools.nomic_shadow_coverage.verify_nomic_shadow_coverage(legacy_config, candidate_config)`
for the proposed CPU or CUDA namespace. This read-only check compares persisted
sources and ownership across the two indexes. An unresolved read or pending
reindex in either database blocks coverage verification, even when the first
scan of a workspace has yet to store a file. Different chunk counts are
allowed because the tokenizers can split the same source differently. For
nonempty candidate files it recomputes the file identity from the source
digest, language and route. It checks each stored chunk against the canonical
fragment digest and, for project chunks, its language and route. It also checks
the embedding space, vector dimension and normalization. If the retained
index has full-text search, the candidate must preserve it. Candidate FTS5
rows must match every candidate chunk and its scoped path mapping exactly.
The verifier also runs read-only FTS5 `MATCH` queries for up to three
eligible chunks per workspace. It samples the first 32 chunks in path and
ordinal order. Each hit must return the expected workspace, path and chunk
number through the path mapping. An empty or stale inverted index can fail
this check even when all stored text is present.

`lexical_match_workspaces` and `lexical_match_chunks` count successful
probes. `lexical_match_unprobed_workspaces` counts workspaces without a
sample. When both databases omit optional full-text search,
`lexical_rows_verified` is false and no probes run. These counts do not
establish exhaustive search accuracy or relevance.

Each populated workspace must have the same valid root digest in both
databases. Pass `workspace_roots=` with a trusted mapping from every indexed
workspace ID to its absolute canonical directory string. The check applies
the Hub's runtime binding rules against the open read-only snapshot. Missing
or extra entries, unavailable directories and mismatched roots fail the
check. Without this independent inventory, `workspace_roots_verified` stays
false even when the stored digests agree. Never derive this mapping from
paths in the databases. Each project file must have exactly one owner matching
the resolved root. Standalone documents must have no project file owner.

The standalone inventory recomputes each source ID from the root digest,
workspace and original path. A repeated but inconsistent ID leaves the
inventory unknown even when the candidate map and payload agree. For a
direct, isolated standalone candidate, every mapped path must have exactly
the declared number of chunks with consecutive integer ordinals from zero.
Residual chunks in any workspace also invalidate an empty candidate.
The direct producer checks the destination before indexing and again
before publication. An existing database or any remaining SQLite WAL,
shared-memory or rollback-journal file blocks publication. The producer
leaves those files intact. Exclusive ownership of the state directory
is still required.

For frozen projects indexed by the full RAG scanner, explicitly pass
`scan_full_projects=True` with `workspace_roots=` and the complete candidate
configuration. This reads the authorized directories using the full indexer's
extensions, exclusions and project policy. It compares eligible paths, bounded
source bytes and candidate chunk partitions. A new file missing from both
indexes, a failed directory read, a policy change or a policy-eligible file
above the RAG byte limit prevents verification. Keep the roots and databases
quiescent for the entire check. No models or index writers are started.

`full_scan_project_files` counts verified project files and is null when
the scan is omitted. Zero means no eligible project files were found.
Standalone documents still need their original ingest inputs. For incremental
workspaces with deterministic exclusions, use the authorized preprocessing
inventory and source snapshot below. The full scanner can reject a different
set of paths and cannot certify registry completion or retrieval quality.

For independent source comparison, pass `source_snapshot=` to
`verify_nomic_shadow_coverage`. Supply a complete mapping keyed by
`(workspace, path)` from an authorized, frozen inventory. Use original bytes
for project files and the exact indexed string (title, metadata and content)
from the ingest caller for standalone documents. Never resolve arbitrary
database paths against the host. A lazy mapping can supply one file at a time.
The check compares source digests, regenerates overlapping seeds with the
candidate configuration and replays deterministic splitting against stored
chunks in order. Missing, changed or extra sources and incompatible chunks
fail the check. Without the mapping, `source_chunks_verified` remains false.
A match establishes a possible partition, without measuring tokenizer fit.

For standalone receipt verification also pass `standalone_snapshot=`. This
second mapping contains **only** standalone keys and preserves the exact
original UTF-8 bytes or string, including leading and trailing whitespace.
For example, the original body `" note "` can produce the indexed string
`"Title: example\nContent:\nnote"`. Keep both representations. The verifier
reconstructs the indexed input from the title, metadata JSON and trimmed
body even when both snapshots are supplied. These fields must be SQLite
text. Generation, byte count and nanosecond timestamp must be stored as
integers in both the receipt and candidate map. Supply `workspace_roots=`
to bind those receipts to
trusted directories. With only the indexed strings, chunk replay can succeed
while the original submissions remain unverified.

When using `scan_full_projects=True` with trusted roots, you can supply
`standalone_snapshot` without `source_snapshot`. The directory scan checks
project sources. The verifier then rebuilds standalone inputs from the raw
bodies and matching titles and metadata, and replays their chunk partitions.
The closed-stage verifier uses this same check. Inspect
`full_scan_project_files` and `standalone_candidate_coverage` for this mode.
`source_chunks_verified` refers only to the explicit indexed snapshot.

Matching database records cannot establish that the source files are current
or that a particular vector came from the stored text. Verify the live source
inventory and independently reviewed retrieval results before cutover. Keep
the retained index separate for rollback.

## Screen historical identities before independent review

Run `python tools/check_nomic_exclusions.py --dataset draft.json --identities inputs.json --history history.json --history-sha256 <trusted-export-digest>`
offline. A draft needs only the document and case IDs in the usual arrays.
Keep the separate identity file outside Git and outside the operator request.

For the frozen V3 handoff, run
`python -m tools.check_nomic_exclusions --v3-archive <handoff.zip> --history <history.json> --history-sha256 <trusted-export-digest>`.
The archive supplies the draft and projection. The tool checks its pinned
digest before opening it in memory. It verifies the source roster, Git blob
IDs, exact excerpt bytes including line endings, query text and references
to document IDs. It does not open recorded local paths, extract members or
run bundled scripts. Optional text-history arguments work in both modes.

The tool compares the archive's declared Git revisions with the revisions
in train, validation, holdout and challenge512. `revision_screen` lists
shared commits and scopes with missing history. Without candidate revisions
in a standalone projection this field is null. A shared revision flags
snapshot reuse for review even when no individual file matches.

The `archived_anchors` result lists affected IDs separately for shared
revisions, whole-source matches and query-group matches, plus IDs with
no authored query group. These
checks bind the submitted bytes to the archive. They cannot establish
independent authorship, completeness of training history or a pre-score
freeze. An archived Git blob ID alone does not establish commit membership.

For `nomic_disjoint_identity_projection.v1`, pass the entire projection JSON
as the identity file, including its dataset digest, counts and `identity_sets`.
The report compares source hashes against the union of the three historical
splits and `challenge512`, counting each source once. It checks query-group
hashes against the three splits and reports missing metadata counts.
In `projection_historical_overlaps` and `projection_historical_overlap_digests`,
`null` means the comparison was unavailable. The historical export contains
no matching authored group or repository ID namespace. It supports exact
`query_group_id` comparisons only for supplied query groups. An empty
candidate set also returns `null`. Zero means the supplied identities were
compared and none matched. Check missing counts separately.

An older projection history without `challenge512` reports
`challenge512_checked: false`. An empty or malformed challenge entry is
invalid. With `--text-history`
and `--text-history-sha256`, it also screens normalized document and query
text. This projection-only report never verifies independence or permits
activation. It cannot check training rows because the projection has no
per-row identity mapping. A source overlap is reported as `overlap`; no
observed overlap remains `inconclusive` because the projection alone cannot
establish independence.

```json
{
  "schema": "nomic_exclusion_inputs.v1",
  "dataset_sha256": "<digest of exact draft bytes>",
  "source_sha256_by_document": {"doc1": "<original source digest>"},
  "query_group_sha256_by_case": {"case1": "<SHA256 of exact UTF-8 query_group_id>"}
}
```

Include every ID exactly once. Use the original corpus source and query group
identities. Newly assigned IDs or hashes of rewritten snippets cannot establish
independence. The historical export pinned at
`c8d7bbd927552c889b60ee9c1c946b58211ca8ca62c5268166f4a16d2f26f0be`
covers 444 source digests including challenge512 and 860 query groups across
training, validation and prior holdout. Exit 1 flags overlap, 2 rejects invalid
input and 3 reports inconclusive even with no matches. Reports omit raw text
and local paths. Independent review must still verify source provenance,
normalized text, calibration and prior qualification coverage, and labels.
No exit code grants admission or authorizes activation.

To also check the draft text, supply `text` for every document and case.
Run the same command in the Hub Python environment with Unicode 15.1.0,
adding `--text-history nomic-exclusion-text-identities-5fab8e1f8d62.json`
and `--text-history-sha256 5fab8e1f8d6289ad67cd97ac042324e8e9d1d9685286810107b941bcdee00433`.
Keep both exports outside Git. This supplement covers 1,784 queries and
1,137 documents across the three splits and challenge512. It binds the
original export and compares both source text and Nomic-prefixed input
after NFKC, whitespace consolidation and case folding. A matching row
counts once in `query_text_hits` or `document_text_hits`, even when both
forms match. The comparison spans roles and languages. A miss does not
rule out paraphrases or reuse of other evaluation sets. Without the
supplement, `normalized_text_checked` stays false. If the requested text
check cannot import the Hub package, the command returns `hub_unavailable`
with exit code 2. Run it in the installed Hub environment.

For the frozen V3 archive, add `--historical-triplets <train.jsonl>` to
compare against one of the two training exports pinned in the historical
inventory. Repeat for the other export. The checker reports matching V3 IDs
for exact input text, normalized text and a Jaccard similarity of at least
0.8 between sets of four-character substrings. It compares all roles after
NFKC normalization, case folding, whitespace consolidation and role prefix
removal. Short inputs without four-character substrings still participate
in exact matching. The input limit is 10 MB per export. Exit 3 remains
inconclusive. These historical files cannot establish which training runs
consumed the data or whether the inventory covers every run.

### Screen a sealed pipeline export

From the checkout, run the same check as `python -m tools.check_nomic_exclusions`
and add all three options for one pipeline export. Repeat for each run.

```text
--training-manifest <run-manifest.json> --training-manifest-sha256 <trusted-file-sha256> --training-triplets <triplets.jsonl>
```

Use the file digest from the export receipt. The internal manifest seal is
checked separately. Supply draft text plus `repository_sha256_by_document`
and `repository_sha256_by_case` in the identity file. Each map must cover
its respective IDs exactly, using the original repository digests from
capture. If the draft contains explicit query groups, source digests or
repository digests, keep them consistent with the separate mappings.
The per-file input bound is 3,000,000 bytes.

The check validates the sealed export, exact JSONL bytes, row counts and
split separation before comparing repository, query group, positive and
negative source identities and normalized text across all three splits.
It checks both validated inputs and the trainer's rendered inputs.
`training_hits` reports counts by kind. A row can match multiple kinds.
`training_synthetic` identifies fixture runs. Keep the existing historical
checks and verify source revisions separately. The model revision in the
manifest identifies model weights. It cannot establish source provenance.
The tool does not run training, load weights or authorize a cutover.

## Evidence readiness

No eligible independently reviewed Nomic holdout dataset is present. The
existing semantic calibration fixture is calibration data, the relevance
corpus is not a complete per-query document judgment set, and the frozen MTEB
benchmark has no reviewer attestation or train/calibration disjointness proof.
The requested `C:\AI\benchmarks\nomic-heldout.json` is absent. Do not relabel
any of those inputs as held out.

The transferred NTB package
`NTB-HP08-native-profile-20261231-r2.zip` has a verified archive SHA-256 of
`5bff63a3ecf1f2da51fa9d76e5ddac2e4930356b56ee1a34301b0fad17a5ca40`; its 16
payload manifest entries also verify. Its Nomic CPU manifest and launcher
smoke establish an isolated 768D request only. The long12 report establishes
paired rank identity for its tested arms, but is not independent judged
relevance. Its embedded CPU runtime roster does not match the current CUDA
owner pin `edd94067afd63cc66a514c60c33b8d815b4f41f70e7eb96f7482d892bc966d96`.
The verified `nomic-runtime-manifest.json` entry has SHA-256
`c4cde442cdfc34527d104007a7c495774a9ab8ea810a895483eb02b1f1b4b35c`, records
host `NTB-HP08`, and embeds CPU runtime roster SHA
`15c4a82d3a06d061d77de3d47bceaf0c038cfc7c090cfb83635122431be18cc6`. It has
no precomputed host fingerprint. Record a measured host fingerprint for audit,
but determine profile applicability from CPU architecture, ISA/features, RAM,
and exact runtime evidence rather than a hostname or serial match. No launcher
or model was run from that package.

The missing request input is a separately reviewed, source-anchored dataset
with at least 20 queries and 20 documents for each of `cs` and `en`, complete
per-query judgments over the same document pool, stable source references,
and explicit disjointness from training, calibration, and prior qualification
sets. The operator must supply the dataset SHA-256 and a time-bounded
`nomic_operator_heldout_attestation.v1` assertion; this assertion remains
unverified provenance and cannot qualify a route by itself.

The retained-owner workload accepts 80-160 distinct role/language requests
and records one request latency per item inside a single owner job. Its
terminal contract requires owner cleanup receipts and a pre-close retained-job
observation. A registered-owner CPU candidate runner and service method now exist
in source, with isolated candidate-only evidence. They have not been exercised
against a real held-out dataset or installed Hub. The NTB standalone observer
remains observer-only and cannot substitute for managed-owner receipts.

## CPU observer contract status

The source defines a portable capability fingerprint under
`nomic_cpu_profile_capabilities.v1`, computed from measured `arch`, sorted
`isa_features`, `logical_cores`, installed physical RAM, the pinned CPU runtime
roster SHA-256, and the Nomic Q5 model SHA-256. The raw installed manifest SHA
is separately bound in the runtime fingerprint and owner receipt. Host
fingerprint remains an audit identity and is excluded from portable capability
matching. Terminal contract `nomic_cpu_heldout_terminal.v2` carries the
capability snapshot and digest, raw manifest and roster identities, runtime and
owner receipts, process creation identity, timing, 80-160 ordered request rows,
pre-close retained process and Job peaks, and positive cleanup receipt. It
contains no request text or vectors.

The HTTP handler dispatches CPU evaluation through the registered owner.
Focused fake-owner tests cover admission, receipt construction and rejection.
This is source evidence only: no NTB managed-owner receipt, independent
held-out dataset evaluation, complete shadow-index coverage, or production
switch is claimed. The standalone NTB observer receipt has grouped HTTP timing
and no managed lease/cleanup IDs, so it cannot qualify the Hub candidate.

## Offline timing review of CUDA service output

Save the successful operator response locally. Treat it as restricted evidence
because it includes the managed process and reservation identities. Preserve
the exact report digest and independently bind the dataset, operator,
`candidate_measurement.producer`, observation and terminal digests before
relying on the result. A self-consistent response alone cannot establish
independent provenance.

Pass `[result["candidate_measurement"]["cuda_session"]]` to
`local_ai_hub.nomic_candidate_measurements.aggregate_candidate_measurements`
with `languages=["cs", "en"]`, the current timezone-aware ISO timestamp as
`now`, and explicit `budgets` keyed first by `query` or `document`, then
by language. Each budget needs `latency_budget_ms` and `memory_budget_bytes`.
Review before the attested expiry. The collector rechecks the owner, request
digests, timings and terminal cleanup. Its four groups describe timing and
memory only. A draft cannot authorize a route or replace relevance review.

## Offline relevance review of registered CPU and CUDA results

Pass the saved successful `nomic_embedding_retrieval_candidate.v1` service
result directly to `tools/qualify_embedding_retrieval.py --candidate-report`
with `--dataset`, `--review-policy` and `--output`. Bind the exact saved bytes.
Use all three hashes in `candidate_measurement.producer` as policy bindings
alongside the run, host, dataset, model and report hashes. These identify
the execution, ranking and service files on disk around the measurement.
Managed installations also compare the package fingerprint captured at
startup with disk before admitting the owner and before accepting results.
Missing or changed sources block measurement or invalidate the result.
Unmanaged development runs have no startup binding. These disk comparisons
cannot attest the code loaded in memory.

For both devices, independently check and bind `terminal_sha256`,
`operator_attestation_sha256` and `runtime_manifest_sha256` from
`candidate_measurement`. CUDA also requires `observation_sha256`. CPU requires
`runtime_roster_sha256` and `cpu_capabilities_sha256`. Both CPU qualification
records and their matching host measurements must carry the same capability
digest. The audit host can differ from the deployment host.

For both devices use a reviewer distinct from the dataset operator.
The tool checks the claimed IDs but cannot authenticate people or establish
that a review was blind. For CUDA it replays the
unexpired CUDA session, reconstructs the ordered request IDs and input hashes
from the supplied dataset, checks public latencies and cleanup against that
session, then recomputes relevance from the reported rankings. It cannot
reproduce the ranking from vectors because the service discards them.
Older CUDA reports containing only digests cannot pass this review.

The reviewer rejects reports that also claim the operation was unsent,
unfinished, retryable or synthetic. Any additional run, model, source or
dataset identity must match the identity reconstructed from the supplied
evidence. CPU and CUDA receipts cannot be mixed. A direct service report
may omit HTTP accounting. If `measurement_budget_usage` is present, it
must show exactly one physical and one auxiliary call per input, each
charged 512 tokens. Counts and byte sizes must be integers. A conflicting
report cannot produce a host measurement draft.

Set `max_query_embedding_p95_ms` and `max_retained_job_peak_bytes` in
`candidate_measurement_limits`. The query timing excludes ranking. The Job
peak includes the managed job, distinct from process working set. Offline
review never grants activation. Synthetic integration coverage lives in
`tests/test_nomic_holdout_adapter.py`.

### Per-language timing and memory limits

For registered reports, optionally add `by_role_and_language` to
`candidate_measurement_limits` alongside the existing aggregate limits.
Provide both `query` and `document`, each with `cs` and `en`. Every group
needs positive `latency_budget_ms` and `memory_budget_bytes` values.

Inspect `observations.measurement_groups`. Each group needs at least 20
distinct inputs. The conservative p95 includes measured startup for warm
requests. CPU requests begin after readiness. CUDA keeps the measured
cold and warm subsets separate. A group with one cold and 19 warm requests
can pass the budget check but lacks 20 samples in either state, so it has
no host measurement draft. Zero timings also cannot establish a positive
latency for the host record. Peak memory covers the entire retained Job.

A failed review withholds all drafts. A passing draft still lacks
`qualification_receipt_id` and cannot activate retrieval. Without group
limits the review reports only aggregate timing.
