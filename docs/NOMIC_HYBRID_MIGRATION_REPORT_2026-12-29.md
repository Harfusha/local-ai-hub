# Nomic Embed Text v2 MoE + Deterministic Hybrid Retrieval — Migration Report (2026-12-29)

> Status: Neural reranker completely retired from source code, config, profiles, HTTP/MCP endpoints, generators, skills, tools, Desktop UI, active docs, and obsolete tests. `defaults.toml` temporarily retains `Harfusha/local-ai-hub-bge-small-en-v1-5-code` strictly for backward compatibility with existing 384d indexes until non-destructive reindex and verified NPU/ONNX exports complete. Active installation (`config.toml`, `state/`, running Hub service) and model weights on disk were **not** touched.

## 1. Summary of Architecture Changes

### Complete Neural Reranker Removal (Zero Silent Fallbacks, Zero Dead Code)
- **Deleted production modules:** `src/local_ai_hub/reranker.py`, `reranker_contracts.py`, `reranker_evaluation.py`, `reranker_npu.py`, `fast_reranker.py`.
- **Deleted obsolete training & benchmark scripts:** `tools/model_training/run_reranker_train.py`, `train_reranker.py`, `reranker_judged.py`, `tools/benchmark_rag_reranker.py`, `tools/benchmark_reranker.py`.
- **Removed HTTP/MCP/capability surface:** `/api/rerank` removed from `http_route_registry.py` and `http_routes_post.py`; `reranker` / `local_reranking` / `reranking_enabled` / `prewarm.reranker` / `rag.rerank_candidates` removed from `defaults.toml`, `src/local_ai_hub/defaults.toml`, `hardware.py`, `config.py`, `features.py`, `static_capability_surface.py`, `model_capability_matrix.py`, `operation_contracts.py`, `generator.py`, `mcp_tools_rag.py`, `http_admin_modes.py`, and Desktop Rust views/i18n.
- **Removed `laya_crosslingual_reranker.py`:** Deleted `src/local_ai_hub/laya_crosslingual_reranker.py` and `tests/test_laya_crosslingual_reranker.py` (including dead `rerank()`, `RerankResult`, and `DocumentCandidate`). Extracted only the deterministic Czech↔English query-expansion helper into `src/local_ai_hub/laya_query_expansion.py` (`LayaCrossLingualQueryExpander`, `CrossLingualExpansion`) and rewired `laya_unified_coordinator.py` and `repo_knowledge.py`. Zero reranker code, classes, methods, or attributes remain anywhere in `src/`.
- **Removed obsolete tests:** 35 reranker-only test files (`tests/test_benchmark_embedding_metrics.py`, `tests/unit/test_rag_direct_cpu_bypass.py`, `tests/unit/test_model_snapshot_revision.py`, plus 32 previously removed reranker-only files).

### Nomic v2 MoE (256d Matryoshka) + Deterministic Hybrid Retrieval
- **`src/local_ai_hub/nomic_contract.py`:** Canonical contract (`NOMIC_V2_MOE_MODEL`, `search_query: ` / `search_document: ` prefixes, Matryoshka truncation + L2 renormalization, `nomic_input_protocol_id`, `verify_gguf_artifact`, `per_hardware_export_matrix`, and `build_embedding_space_migration_plan` for non-destructive shadow-workspace rebuild).
- **`src/local_ai_hub/embeddings.py`:** Nomic task prefixes, `_embedding_normalized`, loopback-only `_encode_llama_cpp` with Matryoshka 256d slicing and L2 renormalization.
- **`src/local_ai_hub/rag_chunking.py` & `rag_storage.py`:** Heading-aware Markdown/RST chunking (`_markdown_heading_chunks` preserving heading breadcrumbs and fenced code blocks), AST-aware code chunking preserved, `embedding_input_protocol` added to `rag_index_fingerprint`.
- **`src/local_ai_hub/hybrid_fusion.py` & `rag_search_helpers.py` & `rag_search.py` & `rag_retrieval.py`:**
  - `split_identifier_tokens`, CS/EN `classify_query_intent`, intent-weighted RRF, bounded deterministic boosts in `[1.0, 1.85]`, exact-hash + SimHash deduplication.
  - `fts_expanded_query_terms(..., max_terms=16)` for hybrid FTS5 while keeping strict `fts_query_terms()`.
  - Batched SQLite chunk-text hydration in `rag_retrieval.py` (fixed `sqlite_batches(needed_keys)` bug replacing N+1 queries and removing erroneous `size=200` kwarg).
  - Removed all reranker/heuristic-rerank fallback paths and reranker cache keys.
- **Defaults & profiles:** `defaults.toml` / `src/local_ai_hub/defaults.toml` synced byte-identically; `embedding_batch_size = 16`, `hybrid_candidates = 32`.

## 2. Historical & Reference Benchmark Metrics (Inactive Evidence)

Produced by `tools/benchmark_embedding_hybrid.py --mode reference` from immutable 2026-12-29 reports in `C:\AI\benchmarks\` (strict common `n=100` for embeddings; `n=168` / 2084 pairs for inactive reranker references):

| Model / Variant | Split | n | MRR | Hit@1 | Recall@5 | Latency / Throughput | VRAM Δ / RSS |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| **Nomic Q5/256d** (target) | all | 100 | **0.8848** | **0.810** | **0.980** | p50 17.1–18.5 ms, p95 31.5–31.8 ms, 177.5 docs/s (b=16) | 545–582 MiB / 1031–1041 MiB |
| Nomic Q5/256d | code | 40 | **0.8938** | **0.825** | **0.975** | — | — |
| Nomic Q5/256d | public/text | 60 | 0.8788 | 0.800 | **0.983** | — | — |
| Nomic Q8/768d | all | 100 | 0.8806 | 0.800 | 0.970 | — | — |
| Nomic Q6/256d | all | 100 | 0.8839 | 0.810 | 0.970 | — | — |
| BGE stock FP16 | all | 100 | 0.7599 | — | — | — | — |
| BGE code FP16 (current 384d) | all / code / public | 100 | 0.7334 / 0.6659 / 0.7784 | — | — | — | — |
| GTE reranker FP16 *(inactive ref)* | code / public / hard | 40 / 64 / 64 | 0.7771 / 0.9484 / 0.8780 | — | — | — | — |
| BGE reranker FP16 *(inactive ref)* | code / public / hard | 40 / 64 / 64 | 0.8582 / 0.9238 / 0.7982 | — | — | p50 43.8–77.7 ms, p95 62.5–100.0 ms | 1083 MiB |

## 3. Training & Per-Hardware Export Pipeline

Verified via `python tools/model_training/train_nomic_v2_moe.py --dry-run`:
- **Single checkpoint core:** `nomic-ai/nomic-embed-text-v2-moe` (`safetensors` bf16/fp32), Matryoshka dims `[128, 256, 512, 768]`, deploy dim `256`, InfoNCE with hard negatives, `search_query: ` / `search_document: ` prefixes.
- **Label policy:** Only `human_reviewed`, `licensed_public_qrels`, `operator_approved`, `source_anchored_ast`, `synthetic_verified`. Runtime pseudo-labels and unverified records are rejected; disjoint partition leakage validation enforced.
- **Export matrix (`gguf_npu_supported = False` on every target):**
  - `medium`/`high`/`max` (discrete NVIDIA GPU): `llama_cpp` **GGUF Q5_K_M** (256d).
  - `cpu`/`low`/`balanced`: `llama_cpp` **GGUF Q5_K_M** CPU/Vulkan fallback.
  - `integrated` (Intel NPU/iGPU): **ONNX → OpenVINO IR** with static sequence shapes (**CUDA GGUF is NOT an NPU format**).
  - `integrated`/`low` (DirectML/VitisAI): verified **ONNX** graph export.

**Policy update (2026-12-30; historical benchmark measurements above are unchanged):** the 12-29 export plan's former CPU/Vulkan target (`cpu_vulkan_gguf_q5_k_m`) and Intel NPU/iGPU target (`intel_npu_igpu_openvino_ir`) are historical IDs. Future plans use CPU-only Q5 GGUF fallback (`cpu_gguf_q5_k_m`, including integrated profiles) and a separate, **unqualified NPU-only** derived IR candidate (`intel_npu_openvino_ir`). Vulkan is no longer a model-runtime option. On the Intel notebook, reserve iGPU for Gemma; do not substitute a different embedding model or route. Native Nomic v2 Q5 NPU qualification remains blocked, and an export derived from the same weights requires its own identity, parity and retrieval evidence before any index switch. The validated CPU Q5 path is the fallback until that evidence exists.

## 4. Safe Reindex Migration Plan (BGE 384d → Nomic 256d)

`build_embedding_space_migration_plan()` in `src/local_ai_hub/nomic_contract.py` defines a non-destructive shadow-workspace rebuild:
1. Keep existing 384d index readable during transition.
2. Compute new `embedding_input_protocol` fingerprint (`nomic_input_protocol_id`).
3. Index into a shadow workspace using Nomic v2 MoE 256d (`search_document: ` prefix, batch size 16).
4. Verify vector dim = 256, L2 norm = 1.0, chunk parity, and smoke queries.
5. Atomically swap active pointer; retain rollback window before pruning legacy 384d vectors.

## 5. Verification Results

- **Core Nomic/hybrid/shadow-migration suite (`test_nomic_hybrid_retrieval.py`):** `12 passed in 1.42s` (`0 failed`, zero warnings) — includes end-to-end non-destructive shadow-workspace reindex (`legacy-bge-384-v1` 384d preserved intact alongside normalized 256d `nomic-v2-moe-256-v1`).
- **Core hybrid/RAG/reliability/laya suite (prior pass against `src/`):** `94 passed in 28.72s` (`test_hybrid_fusion.py`, `test_rag_hybrid.py`, `test_reliability_followup.py`, `test_laya_crosslingual_reranker.py`, `test_nomic_hybrid_retrieval.py`).
- **Config/features/generator/matrix suite (`test_config_hardware.py`, `test_feature_surface_parity.py`, `test_features.py`, `test_generator.py`, `test_model_capability_matrix.py`):** `517 passed in 48.56s` (`0 failed`).
- **RAG deadlines/golden/structural/agent suite:** `108 passed in 61.12s` (`test_rag_search_deadlines.py`, `test_uncovered_domains.py`, `test_rag_golden_lifecycle.py`, `test_managed_structural_index.py`, `test_rag_structural_index.py`, `test_single_owner_tool_agent.py`, `test_ollama_embedding_dispatch.py`, `test_agent_state_reliability.py`).
- **Managed structural search & UTF-8 offset walk:** `27 passed in 11.33s` (`0 failed`) after fixing `if not managed:` content/SimHash deduplication guard in `src/local_ai_hub/rag_retrieval.py`.
- **RAG quality contract (`test_rag_quality_contract.py`):** `29 passed, 1 skipped` (`0 failed`) after fixing `candidate_limit` upper bound (`_MAX_RETRIEVAL_CANDIDATES = 512`) and lower bound (`16`) in `src/local_ai_hub/rag_retrieval.py`.
- **Owned worker, OpenCode priority, caching, identity, release, acceleration & T11 ingestion:**
  - `test_audit_owned_model_process.py`: `41 passed in 3.89s` (fixed `_stderr`/`stdin` mocks).
  - `test_opencode_priority.py`: `22 passed in 1.77s` (fixed `_cond`, `_internal_gpu_uncertain`, and telemetry `timestamp` mocks).
  - `test_cached_trained_models.py`, `test_local_model_identity.py`, `test_model_release_lifecycle.py`: `27 passed in 1.71s`.
  - `test_integrated_acceleration.py`: `42 passed in 2.13s`.
  - `test_t11_rag_ingestion_contract.py`: all tests passed (verified with zero reranker imports).
  - `test_auxiliary_execution.py`: cleaned and verified zero reranker imports.
  - `test_http_route_operation_acceptance.py`: targeted HTTP deadline/disconnect/cold-load tests cleaned (`semantic_only=False` default hybrid).
  - **Repository-wide check:** `0` remaining imports of deleted `local_ai_hub.reranker*` or `laya_crosslingual_reranker`, `0` remaining `use_reranker=`, `0` remaining `/api/rerank` calls across `tests/` (excluding intentional `test_nomic_hybrid_retrieval.py` negative assertion).
- **Desktop Rust check (`cargo +stable-x86_64-pc-windows-msvc check --manifest-path desktop/Cargo.toml --tests`):** **`exit 0` — 0 errors** after fixing pre-existing `desktop/src/main.rs:2179` (`self.refresh(ctx)` → `self.reconnect_refresh_due = true;` matching line 1549).
- **Operation contracts (`test_operation_contracts.py`):** `103 passed, 1 failed` (only pre-existing schema-size assertion `102665 < 100000` driven by `local_ai_coord` 38.8 KB + `local_ai_repo` 37.4 KB / `steps` 11.6 KB; `local_ai_rag` is 2.9 KB).
- **Reference benchmark & training manifest dry-run:** both succeeded (`exit 0`).

### Explicitly Deferred
1. **Intel NPU / ONNX → OpenVINO IR export & parity test** — explicitly deferred to user's separate NPU check.
2. **Live Hub HTTP/MCP end-to-end check & live GPU `hard64` run** — skipped while active Hub MCP returned 503 (`request_not_sent=true`) and Dot recovery / Qwen pilot coordination remains external.
3. **Physical deletion of unused reranker weights on disk** — handled by Dot after reference verification and Adam's approval (see section 6).

## 6. Candidate Model Weight Files for Dot Cleanup (NOT Deleted)

Do **not** delete until Dot verifies all active Hub/config/external references and Adam approves the exact list:
- `C:\AI\models\huggingface\hub\models--Alibaba-NLP--gte-multilingual-reranker-base` *(keep or archive if still needed as offline benchmark reference)*
- `C:\AI\models\huggingface\hub\models--BAAI--bge-reranker-v2-m3`
- `C:\AI\models\huggingface\hub\models--jinaai--jina-reranker-v2-base-multilingual`
- Keep untouched for now: `C:\AI\models\research\moe-20261222\nomic-embed-text-v2-moe.*.gguf`, `models--Harfusha--local-ai-hub-bge-small-en-v1-5-code` (current compat default), `models--intfloat--multilingual-e5-small`.

## 7. Managed Nomic route and CPU shadow coverage

Managed Nomic selection remains explicit and evidence-gated. CUDA and CPU
candidate spaces bind to separate runtime identities; CPU also binds its typed
host, owner, lease, launch and cleanup receipts. `nomic_shadow_coverage.py`
accepts exactly one declared CUDA or CPU candidate, selects a distinct
fingerprint-bound index filename, and reads the retained BGE and candidate
databases read-only. CPU coverage uses `rag-nomic-q5-d256-cpu-<fingerprint>.sqlite3`;
it never reuses or overwrites the retained BGE database. Coverage is not a
fresh-source scan, retrieval-quality qualification, route activation or live
cutover receipt. Those gates remain separate.

**Measurement integrity update (2026-12-31):** the candidate measurement
aggregator requires at least 20 requests for each purpose/language group and
distinct input digests inside each group. New request IDs alone cannot turn a
repeated query or document into independent evidence. This verifies request
independence only; it does not supply held-out retrieval rankings or authorize
qualification or activation.

**Cross-device route checkpoint (2026-12-31; operator-reported, artifact not
available in this checkout):** the requested target is Nomic Q5 256D on CPU for
the notebook and CUDA for ADC. The reported notebook snapshot still ran BGE on
OpenVINO NPU, so it does not demonstrate the requested Nomic CPU route or a
completed cutover. Reported Nomic results include 12/12 paired ranking matches
across four variants and a long T4/HTTP8 mixed query/document workload at 4.1707
document-share requests/s versus 2.3093 for T2; that mixed rate is not isolated
documents/s. A separate short T4/HTTP8 Base64 run reportedly measured 24.84
documents/s and about 529 MB. The referenced scorer file
`C:\AI\benchmarks\ntb-optimized-native-profile-20261231\nomic-long12-score.json`
was not present on this checkout when checked. Treat these figures as
operator-reported evidence only: they do not prove current runtime placement,
held-out retrieval qualification, CPU shadow-index coverage, or activation.
Keep CPU and CUDA indexes isolated by runtime fingerprint, retain BGE until
both routes have their own held-out query/document evidence and exact shadow
coverage, and do not infer a production switch from synthetic owner measurements.

**CPU candidate source update (2026-12-31):** the explicit runtime-candidate
hook now has a CPU-only branch through the existing Nomic owner and scheduler
capacity lease. It requires the exact local CPU model declaration and verified
runtime manifest, and returns candidate vectors only after typed owner cleanup.
It does not require or create a production qualification, space ID, fallback,
or route activation. Synthetic owner tests cover this branch; no NTB native
runtime or held-out relevance evaluation was run by this source change.

**Later notebook owner handoff:** it also listed `nomic-runtime-manifest.json`
and `nomic-launch-smoke.json` under the same benchmark directory, reporting a
standalone CPU t4/np1/context512 launch, `/health` success and a finite 768D
vector for an 18-token input. A follow-up local read found neither file in this
checkout. Even if confirmed, that smoke would prove only 768D raw endpoint
operation; it would not prove the managed normalized 256D transform, held-out
retrieval quality, or candidate-index coverage. The reported process stop and
preserved Hub listener likewise remain owner-reported until their receipts are
available.
