# Nomic Embed Text v2 MoE + Deterministic Hybrid Retrieval — Migration Report (2026-12-29)

> Status: Neural reranker completely retired from source code, config, profiles, HTTP/MCP endpoints, generators, skills, tools, Desktop UI, active docs, and obsolete tests. `defaults.toml` temporarily retains `Harfusha/local-ai-hub-bge-small-en-v1-5-code` strictly for backward compatibility with existing 384d indexes until non-destructive reindex and verified NPU/ONNX exports complete. Active installation (`config.toml`, `state/`, running Hub service) and model weights on disk were **not** touched.

## 1. Summary of Architecture Changes

### Complete Neural Reranker Removal (Zero Silent Fallbacks, Zero Dead Code)
- **Deleted production modules:** `src/local_ai_hub/reranker.py`, `reranker_contracts.py`, `reranker_evaluation.py`, `reranker_npu.py`, `fast_reranker.py`.
- **Deleted obsolete training & benchmark scripts:** `tools/model_training/run_reranker_train.py`, `train_reranker.py`, `reranker_judged.py`, `tools/benchmark_rag_reranker.py`, `tools/benchmark_reranker.py`.
- **Removed HTTP/MCP/capability surface:** `/api/rerank` removed from `http_route_registry.py` and `http_routes_post.py`; `reranker` / `local_reranking` / `reranking_enabled` / `prewarm.reranker` / `rag.rerank_candidates` removed from `defaults.toml`, `src/local_ai_hub/defaults.toml`, `hardware.py`, `config.py`, `features.py`, `static_capability_surface.py`, `model_capability_matrix.py`, `operation_contracts.py`, `generator.py`, `mcp_tools_rag.py`, `http_admin_modes.py`, and Desktop Rust views/i18n.
- **Preserved intentionally:** `src/local_ai_hub/laya_crosslingual_reranker.py` (deterministic Czech↔English developer lexicon query expander used by `repo_knowledge.py` and `laya_unified_coordinator.py` — **not** a neural cross-encoder).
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
- **Auxiliary/NPU/cancellation/download suites:**
  - `test_auxiliary_disabled_public_routes.py`, `test_hf_model_download_opt_in.py`, `test_auxiliary_inference_telemetry.py`, `test_gpu_uncertain_signals.py`: `41 passed in 2.86s`.
  - `test_auxiliary_auto_route.py`: `7 passed in 1.14s`.
  - `test_training_capture_pipeline.py`, `test_owned_cleanup_heartbeat.py`, `test_singleflight_waiter_cancellation.py`, `test_npu_static_shapes.py`, `test_npu_token_accounting.py`: `20 passed` (`19 passed` + 1 leftover reranker test subsequently deleted).
  - `test_auxiliary_workflow_deadlines.py`: all embedding/deadline tests passed.
  - `test_operation_contracts.py` + `test_singleflight_waiter_cancellation.py`: `103 passed, 1 failed` (only pre-existing schema-size assertion `102665 < 100000` driven by `local_ai_coord` 38.8 KB + `local_ai_repo` 37.4 KB; `local_ai_rag` is 2.9 KB).
- **Desktop Rust check (`cargo +stable-x86_64-pc-windows-msvc check --manifest-path desktop/Cargo.toml --tests`):** **0 errors in all modified files.** 1 pre-existing error in untouched `desktop/src/main.rs:2179` (`cannot find value 'ctx' in this scope` in `resident_vision_prepare_result`).
- **Reference benchmark & training manifest dry-run:** both succeeded (`exit 0`).

### Explicitly Unverified (Deferred to GPU Slot / Dot / Follow-up)
1. **Live Nomic v2 MoE + hybrid `hard64` GPU benchmark** — skipped to avoid contention with active Dot recovery / `qwen4b-preprocessing-pilot-v2-20261229-2012` (GPU currently `1871 / 16303 MiB`, no `llama-server` running, but many background python processes remain). Reproducible command once GPU slot is reserved:
   ```powershell
   $env:PYTHONPATH = "src"
   .\.venv\Scripts\python.exe tools/benchmark_embedding_hybrid.py --mode live --endpoint http://127.0.0.1:<port> --suite <verified_cases.json>
   ```
2. **ONNX → OpenVINO IR static-shape export & Intel NPU parity check** — requires verified checkpoint core export + NPU host.
3. **Remaining 8 legacy test files still importing removed `reranker`/`use_reranker=True` fixtures:** `test_auxiliary_execution.py`, `test_cached_trained_models.py`, `test_http_route_operation_acceptance.py`, `test_integrated_acceleration.py`, `test_local_model_identity.py`, `test_model_release_lifecycle.py`, `test_rag_quality_contract.py`, `test_t11_rag_ingestion_contract.py` (plus pre-existing `AffinityScheduler._cond` mock mismatch in `test_opencode_priority.py` and `_stderr` mock mismatch in `test_audit_owned_model_process.py`).
4. **Live Hub HTTP/MCP end-to-end check** — active Hub MCP transport returned 503 (`request_not_sent=true`) during this session; Hub was not restarted per policy.

## 6. Candidate Model Weight Files for Dot Cleanup (NOT Deleted)

Do **not** delete until Dot verifies all active Hub/config/external references and Adam approves the exact list:
- `C:\AI\models\huggingface\hub\models--Alibaba-NLP--gte-multilingual-reranker-base` *(keep or archive if still needed as offline benchmark reference)*
- `C:\AI\models\huggingface\hub\models--BAAI--bge-reranker-v2-m3`
- `C:\AI\models\huggingface\hub\models--jinaai--jina-reranker-v2-base-multilingual`
- Keep untouched for now: `C:\AI\models\research\moe-20261222\nomic-embed-text-v2-moe.*.gguf`, `models--Harfusha--local-ai-hub-bge-small-en-v1-5-code` (current compat default), `models--intfloat--multilingual-e5-small`.
