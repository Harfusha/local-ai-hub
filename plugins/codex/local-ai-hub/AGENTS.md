<!-- BEGIN LOCAL AI HUB CODEX INSTRUCTIONS -->
## Codex Local AI Hub Integration

Load the bundled `local-ai-orchestrator` skill and prioritize connected `local-ai` MCP tools for repository exploration, AST code index, and coordination. The live schema determines available actions; a bundle does not prove a connected server:
- Reuse fresh evidence or call the exposed `local_ai_repo` `code_index`, `search` or `context` action before broad discovery. If no matching Hub action exists, use the authorized native tool directly; after a called action fails, follow the orchestrator's terminal/non-retryable fallback contract.
- Read bounded source with `local_ai_artifact(action="source", root=ABS_ROOT, path=REL_PATH, line_start=N, line_end=M)`; use `slice` with a returned `artifact_id` for stored output. Avoid full-file dumps over 80 lines.
- Use semantic assistance only when the live task/model envelope is qualified and its specific output is needed. Exact evidence that satisfies the requested output requires no model pass, including in quality mode. Prefer one suitable direct pass; do not add scouting, refinement or a critic from a profile label. Independent review requires its own assessment and cannot reuse a previous generation.
- Use action-specific fields from the live schema: `reason.problem`, `review.code`, `second_opinion.question`, `compress.text`, `explore.task`, `delegate.task`. Semantic output is advisory; it cannot replace exact evidence, deterministic validation, permission checks, approval, or quality gates.
- Use `local_ai_task(action="delegate")` only for bounded advisory suggestions; native subagent management remains Codex-owned and does not replace main-agent Hub calls.
- Record durable task progress through exposed coordinator actions. New tasks require a versioned `slo_profile.verified_execution` graph with explicit evidence types; checkpoints and summaries are not verification receipts.
- For task start, checkpoints, review, handoff, recovery, and commit preparation, inspect GCI through `local_ai_repo(action="split_changes")`; pass known `task_id`, refresh with delta revisions, and use exact artifact details.
- Task overlap and ownership declarations are advisory. For a Hub-managed Git sequence, follow Changes preview, exact per-tree verification, explicit publication approval, and journal recovery. Native Git work follows the user's authorization and repository publication gates; this plugin adds no separate approval gate. A passing check does not authorize a push.
- Use `changed_paths`; reject runtime aliases and old-contract fallback. One-time update migration is sole compatibility path.
<!-- END LOCAL AI HUB CODEX INSTRUCTIONS -->
