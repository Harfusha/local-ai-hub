---
name: ollama-quality-routing
description: Routes bounded local model work through Local AI Hub between fast and smart model tiers.
---

# Local Model Quality Routing

## Quick start

- Trigger: Choose a model route for bounded local inference or review.
- Skip: Deterministic facts, unavailable local-model actions, or no model decision.
- Example: `local_ai_status(detail="brief")` when exposed.
- Expected: Current readiness; this does not prove a model is installed or qualified.
- On failure: Keep inference off; report the missing route and use deterministic evidence.

1. Inspect the live MCP schema and check model/runtime state with `local_ai_status(detail="brief")` when exposed. Never assume availability from stale skills/schemas.
2. Semantic generation/review: choose an exposed `local_ai_task` action after required evidence exists. Use its action-specific input: `delegate.task`, `explore.task`, `reason.problem`, `review.code`, `second_opinion.question`, or `compress.text`. Profile and feature gates can omit these actions.
3. Tiering: background model = preprocessing; fast tier = quick/simple; general tier = ordinary; heavy tier = involved; reasoning tier = hardest cases. Deterministic/indexed Hub actions = exact facts/symbols/diffs/tests (authoritative).
4. Config authority: read effective model roles, hardware overrides and the selected provider from the installation. The configured loopback backend must be healthy and the selected model installed. Ollama is disabled by default; this skill name does not enable it or authorize a provider switch, model download or startup.
5. Embeddings & deterministic hybrid retrieval: Hub-managed via `local_ai_repo` / `local_ai_rag` (Nomic Embed Text v2 MoE 256d + BM25/FTS5). No direct `ollama_embed`.
6. Output advisory: verify with repo authority, diagnostics, real tests.

Forbidden (not in MCP surface): direct `ollama_status`, `ollama_reason`, `ollama_review`, `ollama_generate`, `ollama_embed`.
