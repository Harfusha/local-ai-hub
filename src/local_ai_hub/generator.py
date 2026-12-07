"""generator.py — Dynamic skill, instruction, and MCP artifact generator.

Inspects the active configuration via FeatureSet and generates:
1. Dynamic SKILL.md and reference docs containing only active tools, actions, and models.
2. Dynamic agent instruction policies (for AGENTS.md, CLAUDE.md, GEMINI.md).
3. Dynamic MCP manifests (mcp-servers.json, vscode-mcp.json) and tool JSON schemas.
"""
from __future__ import annotations

from .json_utils import dumps as json_dumps

import logging
import os
from pathlib import Path
from typing import Any


SINGLE_OWNER_CONTRACT = (
    "Single-owner and repository scope contract: one Local AI Hub installation on one PC serves one human. "
    "Loopback-only Hub access without auth token or tenant partitions. "
    "Repository root scopes all operations. Durable Agent OS tasks, memory and verification receipts."
)


T21_HANDOFF_CONTRACT = """Project configuration and PathHint core: `resolve_project_context(root, state_dir)` provides effective settings. Candidate ranking: `entry_points`, request hints, then saved hints. Verification rules map task criteria to required command receipts before completion."""

T19_RUNTIME_PARITY_CONTRACT = """Installed schema is authoritative. Hub modes: `active`, `gaming`, `maintenance`, `preprocessing`. For durable work, create and checkpoint an Agent OS task before edits. If live schema lacks an action, use authorized native tool directly. Native fallback after Hub action requires `terminal=true` and `retryable=false`."""

TASK_SESSION_FENCING_CONTRACT = (
    "For an existing session-bound task, generic MCP clients call `task_claim` with the exact stored "
    "`session_id` and a stable process `client_instance_id`, then retain the returned `attempt_fence`. "
    "Fetch `task_get` for the current `binding_revision` and `checkpoint_revision`. Task mutations carry "
    "the same session and exact latest fence; replace it with each returned renewed fence. Checkpoint, "
    "resume, completion and cancellation carry a stable `idempotency_key` and "
    "`expected_binding_revision` from `binding_revision`; "
    "checkpoints also require `expected_revision` from `checkpoint_revision`. The server derives the "
    "persisted task binding only after that revision, session and fence match. Never invent these values "
    "or reuse an expired fence. Generic MCP `task_create` does not accept `session_id`, `client_instance_id` "
    "or `attempt_fence`; use the returned task context. The OpenCode metadata channel binds its session and "
    "retains its fence internally, so do not extract private checkpoint credentials."
)

AUTOSETUP_POLICY_BEGIN = "<!-- BEGIN TOKEN ECONOMIZER AUTOSETUP -->"
AUTOSETUP_POLICY_END = "<!-- END TOKEN ECONOMIZER AUTOSETUP -->"
GLOBAL_POLICY_BEGIN = "<!-- BEGIN LOCAL AI HUB TOOL POLICY -->"
GLOBAL_POLICY_END = "<!-- END LOCAL AI HUB TOOL POLICY -->"
TOKEN_ECONOMY_POLICY_BEGIN = "<!-- BEGIN TOKEN ECONOMY POLICY -->"
TOKEN_ECONOMY_POLICY_END = "<!-- END TOKEN ECONOMY POLICY -->"
ANTIGRAVITY_POLICY_BEGIN = "<!-- BEGIN LOCAL AI HUB ANTIGRAVITY SKILLS -->"
ANTIGRAVITY_POLICY_END = "<!-- END LOCAL AI HUB ANTIGRAVITY SKILLS -->"

from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import (
    operation_contract,
    operation_enabled,
    operation_metadata,
    operation_parameters_schema,
)

def _reasoning_tier_label(cfg: dict[str, Any], fs: FeatureSet) -> str:
    models = cfg.get("models", {})
    if isinstance(models, dict) and "reasoning" in models:
        return f"`{fs.reasoning_model}`"
    return "the configured hardest-reasoning tier"


def _model_capability_guidance(cfg: dict[str, Any]) -> str:
    models = cfg.get("models", {})
    if not isinstance(models, dict):
        return ""
    seen: set[str] = set()
    parts: list[str] = []
    for role in ("background_code", "fast_code", "heavy_code", "reasoning", "general", "opencode", "vision"):
        model = str(models.get(role, "") or "")
        if not model or model in seen:
            continue
        seen.add(model)
        parts.append(f"`{model}` (configured for {role}; task competence and host readiness unverified)")
    if not parts:
        return ""
    return " Configured model roles, not task qualifications: " + " | ".join(parts) + ". Do not promote an operation without applicable evaluation and installed-backend evidence."


_SEMANTIC_TASK_ACTION_ORDER = (
    "delegate", "explore", "reason", "review", "second_opinion", "assist", "compress"
)
_SEMANTIC_TASK_ACTION_GUIDANCE = {
    "delegate": 'For a bounded implementation or test suggestion (not execution), call `local_ai_task(action="delegate", task="...")`.',
    "explore": 'For bounded semantic exploration, call `local_ai_task(action="explore", task="...")`.',
    "reason": 'For causal diagnosis or design reasoning after evidence, call `local_ai_task(action="reason", problem="...")` and pass concise evidence in `context`.',
    "review": 'After material edits or an audit, call `local_ai_task(action="review", code="...", task="Report actionable defects only.")`.',
    "second_opinion": 'For a distinct independent critique, call `local_ai_task(action="second_opinion", question="...")` with the candidate and evidence.',
    "assist": 'For a qualified bounded purpose, use `local_ai_task(action="assist")` with the published task kind, purpose, language and bounded input; unsupported purposes abstain.',
    "compress": 'For large evidence after deterministic compression is insufficient, call `local_ai_task(action="compress", text="...")` with optional instructions in `task`.',
}


def _available_semantic_task_actions(fs: FeatureSet) -> tuple[str, ...]:
    available = set(fs.supported_task_actions())
    return tuple(action for action in _SEMANTIC_TASK_ACTION_ORDER if action in available)


def _semantic_handoff_contract(fs: FeatureSet) -> str:
    semantic_actions = set(_available_semantic_task_actions(fs))
    selector = "|".join(
        f'"{action}"' for action in _SEMANTIC_TASK_ACTION_ORDER
        if action in semantic_actions
    )
    actionable_guidance = (
        " " + " ".join(_SEMANTIC_TASK_ACTION_GUIDANCE[action] for action in _SEMANTIC_TASK_ACTION_ORDER if action in semantic_actions)
        if semantic_actions
        else " No semantic task action is advertised at this profile; do not guess or call hidden actions."
    )
    return (
        "Qualified semantic assistance is optional: first obtain the smallest sufficient deterministic/indexed evidence. Call an exposed `local_ai_task` action only when its specific output is needed, qualified for the task and worth the measured cost. Choose a suitable direct strong route for connected reasoning instead of mandatory small-model scouting; do not repeat unchanged input or add a critic merely because the profile is high. "
        + (f"This profile advertises `local_ai_task(action={selector})`. " if selector else "No semantic task action is advertised at this profile. ")
        + "Skip when exact evidence already satisfies the requested output, when model qualification or capacity is unknown, or when the cost outweighs expected benefit. State the concrete gate when an otherwise suitable call is unavailable. Semantic output is advisory and never replaces deterministic facts, tests, permissions, user approval, or model capability limits."
        + actionable_guidance
        + " Actions unavailable under this profile are omitted."
    )


def _trigger_map_lines(fs: FeatureSet) -> list[str]:
    lines = fs.trigger_map_lines()
    if not fs.status:
        lines = [line for line in lines if "local_ai_status" not in line]
    return lines


def _actions_note(actions: list[str]) -> str:
    """Keep generated tool descriptions aligned with each active action enum."""
    return f" Supported actions: {', '.join(actions)}." if actions else " No actions are enabled."


def _repo_review_guidance(actions: list[str]) -> str:
    """Mention only review actions enabled in the generated repository schema."""
    enabled = [action for action in ("review_diff", "security_audit") if action in actions]
    if not enabled:
        return ""
    choices = " or ".join(f"`{action}`" for action in enabled)
    return f" Before model inference, use {choices} when relevant."


def _supported_repo_action_names(actions: list[str], candidates: tuple[str, ...]) -> str:
    """Return enabled repository action names in stable display order."""
    return ", ".join(action for action in candidates if action in actions)


def _repo_analysis_guidance(actions: list[str]) -> str:
    """Return only enabled context and solve action names for generated guidance."""
    return "/".join(action for action in ("context", "solve") if action in actions)


def _repo_context_note(actions: list[str]) -> str:
    """Describe adaptive context retrieval only when the action is enabled."""
    if "context" in actions:
        return " For substantial work without fresh evidence, use adaptive `context` once with a stable root."
    return " For substantial work without fresh evidence, use available deterministic/indexed retrieval."


def _active_tool_action_lines(fs: FeatureSet) -> list[str]:
    """Render the exact profile-enabled MCP tool/action surface from its schema registry."""
    from .operation_contracts import OPERATION_CONTRACTS, operation_actions, operation_enabled

    lines: list[str] = []
    for tool_name in OPERATION_CONTRACTS:
        if not operation_enabled(fs, tool_name):
            continue
        actions = list(operation_actions(tool_name, fs))
        action_text = ", ".join(f"`{action}`" for action in actions) if actions else "no action selector"
        lines.append(f"- `{tool_name}`: {action_text}")
    return lines


def _categorized_operational_triggers(fs: FeatureSet) -> list[str]:
    """Generate structured operational triggers categorized by developer intent."""
    repo_actions = set(fs.supported_repo_actions()) if fs.repo else set()
    coord_actions = set(fs.supported_coord_actions()) if fs.coord else set()
    task_actions = set(fs.supported_task_actions()) if fs.tasks else set()
    lines: list[str] = [
        "## Categorized Operational Triggers (Prioritize over shell / raw reads)",
        "",
    ]

    # 1. Code Navigation & Structural Search
    nav_items: list[str] = []
    if "callers" in repo_actions:
        nav_items.append('- **Callers & Inbound References**: Trace callers across codebase -> `local_ai_repo(action="callers", query="<name>", root=ABS_ROOT)`')
    if "callees" in repo_actions:
        nav_items.append('- **Callees & Outbound Calls**: Trace function dependencies -> `local_ai_repo(action="callees", query="<name>", root=ABS_ROOT)`')
    if "ast_outline" in repo_actions:
        nav_items.append('- **AST Outline**: Class/function signature summary without dumping source -> `local_ai_repo(action="ast_outline", path="<relpath>", root=ABS_ROOT)`')
    if "declaration" in repo_actions or "implementations" in repo_actions:
        nav_items.append('- **Declarations & Implementations**: Find declarations/subclasses -> `local_ai_repo(action="declaration"|"implementations", query="<name>", root=ABS_ROOT)`')
    if "structural_search" in repo_actions:
        nav_items.append('- **Structural AST Search**: Query code patterns by syntax -> `local_ai_repo(action="structural_search", query="<pattern>", root=ABS_ROOT)`')
    if "code_index" in repo_actions or "search" in repo_actions:
        nav_items.append('- **Fast Symbols & Text**: Bounded symbols/lexical search -> `local_ai_repo(action="code_index"|"search", query="<term>", root=ABS_ROOT)`')

    if nav_items:
        lines.extend(["### 1. Code Navigation & AST Discovery (`local_ai_repo`)", *nav_items, ""])

    # 2. Impact Analysis & Testing
    impact_items: list[str] = []
    if "affected_tests" in repo_actions:
        impact_items.append('- **Affected Tests**: Pinpoint tests impacted by a changed file -> `local_ai_repo(action="affected_tests", path="path/to/file.py", root=ABS_ROOT)`')
    if "refactor_impact" in repo_actions or "impact" in repo_actions:
        impact_items.append('- **Refactoring Blast Radius**: Evaluate symbol usage before edits -> `local_ai_repo(action="refactor_impact", query="<name>", root=ABS_ROOT)`')
    if "generate_tests_for_diff" in repo_actions or "generate_tests" in repo_actions:
        impact_items.append('- **Test Generation**: Scaffold test cases for diff or file -> `local_ai_repo(action="generate_tests_for_diff", root=ABS_ROOT)`')

    if impact_items:
        lines.extend(["### 2. Impact Analysis & Test Scaffolding (`local_ai_repo`)", *impact_items, ""])

    # 3. Code Health, Auditing & Security
    audit_items: list[str] = []
    if "security_audit" in repo_actions or "secret_scan" in repo_actions:
        audit_items.append('- **Security & Secret Scan**: Audit code for CVEs, credentials, and risks -> `local_ai_repo(action="security_audit", root=ABS_ROOT)`')
    if "dead_code" in repo_actions or "reachability_dead_code" in repo_actions:
        audit_items.append('- **Dead Code Detection**: Find unused functions and unreachable code -> `local_ai_repo(action="dead_code", root=ABS_ROOT)`')
    if "circular_dependencies" in repo_actions:
        audit_items.append('- **Circular Dependencies**: Detect module import loops -> `local_ai_repo(action="circular_dependencies", root=ABS_ROOT)`')
    if "complexity" in repo_actions or "hotspots" in repo_actions:
        audit_items.append('- **Complexity & Churn Hotspots**: Rank high-complexity and hotspot files -> `local_ai_repo(action="complexity", root=ABS_ROOT)`')

    if audit_items:
        lines.extend(["### 3. Code Health, Auditing & Security (`local_ai_repo`)", *audit_items, ""])

    # 4. Git Inspection & Commits
    git_items: list[str] = []
    if "git_status" in repo_actions or "git_diff" in repo_actions:
        git_items.append('- **Git Status & Diffs**: Inspect working tree state without shell git -> `local_ai_repo(action="git_status"|"git_diff", root=ABS_ROOT)`')

    if git_items:
        lines.extend(["### 4. Git Inspection & Commits (`local_ai_repo`)", *git_items, ""])

    # 5. Planning & Agent OS Coordination
    coord_items: list[str] = []
    if "plan_board_view" in coord_actions or "plan_list" in coord_actions:
        coord_items.append('- **Mandatory First Entrypoint**: Inspect active plan, status and `spec_refs` -> `local_ai_coord(action="plan_board_view"|"plan_list", root=ABS_ROOT)`')
    if "task_checkpoint" in coord_actions:
        coord_items.append('- **Milestone Progress**: Record checkpoint with affected paths -> `local_ai_coord(action="task_checkpoint", root=ABS_ROOT, task_id="...", checkpoint={...})`; for a session-bound task, include the current claim fence, exact session binding and checkpoint revision from `task_get`.')
    if "memory_find" in coord_actions or "memory_record" in coord_actions:
        coord_items.append('- **Scoped Memory & Git Knowledge**: Query task/session memory with `memory_find`; record task/session-scoped findings with `memory_record`. Read durable repository knowledge with `local_ai_repo(action="knowledge_query", root=ABS_ROOT, query=...)`; publish it through the operator-reviewed Git workflow at `/api/repo/knowledge/manage`.')
    if "negative_knowledge_find" in coord_actions:
        coord_items.append('- **Negative Knowledge**: Check known failure modes before repeating mistakes -> `local_ai_coord(action="negative_knowledge_find", root=ABS_ROOT, query=...)`')

    if coord_items:
        lines.extend(["### 5. Planning & Agent OS Coordination (`local_ai_coord`)", *coord_items, ""])

    # 6. Semantic Review & Local AI Tasks
    task_items: list[str] = []
    if "review" in task_actions:
        task_items.append('- **Adversarial Code Review**: Skeptical review of changes before commit -> `local_ai_task(action="review", ...)`')
    if "reason" in task_actions or "second_opinion" in task_actions:
        task_items.append('- **Local Reasoning / 2nd Opinion**: Bounded local reasoning or alternative perspective -> `local_ai_task(action="reason"|"second_opinion", ...)`')
    if "compress" in task_actions:
        task_items.append('- **Evidence Compression**: Compress voluminous logs/evidence -> `local_ai_task(action="compress", ...)`')

    if task_items:
        lines.extend(["### 6. Semantic Tasks & Review (`local_ai_task`)", *task_items, ""])

    # 7. Exact Slices
    if fs.artifacts:
        lines.extend([
            "### 7. Exact Slices & Artifacts (`local_ai_artifact`)",
            '- **Bounded File Slice**: Read source line ranges -> `local_ai_artifact(action="source", path="<relpath>", line_start=N, line_end=M, root=ABS_ROOT)`; source roots are never inferred.',
            '- **Artifact Slices**: Use `action="slice"` with the returned `artifact_id`, `offset` and `max_chars`; repository paths are read through `action="source"`.',
            "",
        ])

    return lines


def context_pack_guidance() -> str:
    """Compact contract for the guarded repository-context operation."""
    return (
        " Reuse fresh sufficient repository evidence. For exact facts, use bounded indexed/source lookup directly; do not preprocess or compile adaptive context first. "
        'When non-trivial planning, editing, review or testing lacks sufficient fresh evidence, call `local_ai_repo(action="context", mode="adaptive")` once before native broad discovery. '
        "Preprocess only when the root is unindexed or its evidence is stale; never wait, poll or force-refresh preprocessing. Its adaptive orchestrator fuses deterministic and "
        "indexed evidence with Serena, the built-in code index, bounded lexical search and RAG when available; "
        "It deduplicates and preserves file diversity. "
        "Send task/context, not grep terms. Reuse candidates first, then carry forward evidence IDs and artifact slices; cite every factual claim. Deterministic/indexed evidence is authoritative; models only rank, select or compress structured evidence. "
        "Guarded scope or drift overrides require an explicit `override_reason` and approval when requested. "
        "Omit raw model/debug fields unless explicitly requested through `extra_fields`; responses remain compact; "
        "the aggregate response budget follows `[mcp.response_budget]` and any explicit `max_response_tokens`, independently of the context-content budget. The canonical adaptive context pack is the default."
    )


def context_economy_contract(cfg: dict[str, Any] | None = None) -> str:
    """Single short contract shared by skills, policies, and routing references."""
    features = FeatureSet.from_config(cfg or {})
    batch_line = '- Use `local_ai_task(action="batch")` for bounded independent tasks.' if "batch" in features.supported_task_actions() else ''
    return f"""## Context economy contract

- `response_budget.returned_tokens` measures the final serialized response envelope in `estimated_tokens` and stays at or below the requested budget.
- Preserve protected status, error, evidence, and context-identity fields; keep exact detail artifact-backed.
- Claim savings only with a current `baseline_evidence_id`; report signed `token_savings_delta_est`, including negative values; keep `protocol_tokens_est`, `schema_tokens_est`, and `local_compute_reused_tokens_est` separate.
- Reject `max_response_tokens` below 128; never raise the request silently.
- Large task responses: omit `max_response_tokens` unless a cap is needed.
- If a requested response is too large, fetch a smaller artifact page/slice; do not repeat the same oversized request.
- For Hub outages, native fallback requires explicit `terminal=true` and `retryable=false`.
- If the live MCP schema has no action for an operation, skip Hub and use the authorized native tool directly; no Hub failure or `native_fallback_allowed` signal is needed.
- After calling an advertised Hub action, native fallback requires explicit `terminal=true` and `retryable=false`.
- On `outcome_unknown` or `in_progress`, do independent work; never poll or repeat the identical operation.
- Prefer `response_profile=\"minimal\"`/`\"compact\"`; request only decision-grade fields.
- Pass a stable `reuse_key` for repeated logical queries. Use `response_profile="delta"` when only changes are needed; unchanged calls report `unchanged=true`. Required task memory may remain inline.
{batch_line}
- The Hub keeps a bounded metadata-only context ledger; inspect it only with an explicit cache/status request, never by replaying the whole session.
- Broad native shell reads are guarded by the optional host hook; use bounded limits or Hub repository tools for discovery.
- Commands return status, summary, changed paths, and failures; full stdout/stderr is retrievable only when `output_artifact_id` is returned.
- Reuse fresh sufficient repository evidence; use bounded indexed/source lookup for exact facts. Do not preprocess or compile adaptive context first.
- Do not bypass the budget with native broad reads; apply the same schema-availability and explicit terminal/non-retryable fallback rules."""


def generate_skill_markdown(cfg: dict[str, Any]) -> str:
    """Generate a dynamic SKILL.md reflecting only enabled tools and models."""
    fs = FeatureSet.from_config(cfg)

    trigger_map = _trigger_map_lines(fs)
    trigger_lines = "\n".join(trigger_map) if trigger_map else "- (all Hub tools currently disabled in configuration)"
    active_tool_actions = _active_tool_action_lines(fs)
    active_tool_surface = "\n".join(active_tool_actions) if active_tool_actions else "- (all Hub tools currently disabled in configuration)"
    task_action_contract = (
        "For `local_ai_task`, action inputs are strict: `benchmark` reads stored results only; `hardware_benchmark` accepts `model`, `prompt`, `max_tokens`, and `context_tokens` (4096–32768), with no `timeout_seconds`."
        if fs.supported_task_actions()
        else ""
    )
    recipe_lines = "\n".join(fs.recipe_lines())

    # Delegation section
    if fs.tasks and fs.has_any_model():
        delegation_task = (
            f"- {_semantic_handoff_contract(fs)}"
            " Follow the active hardware profile and user overrides; verify model availability and select autonomy by task risk and measured quality."
            " Deterministic/indexed tools remain for exact facts, symbols, diff and tests; they do not replace these semantic tasks."
        )
    else:
        delegation_task = (
            "- Local model inference is disabled; use deterministic/indexed evidence and native reasoning."
        )

    work_delegation = ""
    if fs.work_orchestrator and "submit" in fs.supported_work_actions():
        work_delegation = (
            '- `local_ai_work`: available only on a high/max profile with `features.bounded_local_work=true` and a current qualified bounded-work route; use only for explicitly requested closed delegation. Exact files, approved commands, explicit permissions, time budget and acceptance criteria remain required. Use `mode="bounded"` for suitable small tasks. On Windows, bounded patch parent directories must already exist. A patch targeting mixed LF and CRLF within a single file fails visibly. The primary agent reviews the diff, test results and integration. For an order owned by the responding process, timed_out=true with in_progress=true is not a terminal result or permission to retry; cancellation is cooperative and another process may not observe the deadline. Treat output_truncated=true as an incomplete failure, not a usable patch. For `local_ai_coord` claim or release, omit the budget or use max_response_tokens >= 512; a smaller explicit budget rejects before mutation.'
        )
    work_owner_note = "The main agent owns task scope, permissions, diff and test review, and final integration. Never infer tool execution or test success from model prose; verify actual tool results or traces. Missing provenance is unknown."
    # Ownership & tiering bullets
    tiering_bullets: list[str] = [
        "- **Local AI Hub first:** its own precise bounded microtasks, repository facts, indexed search,"
        + (" preprocess," if fs.preprocessing else "")
        + " impact, diff/security review"
        + (", safe commands" if fs.commands else "")
        + (", compression, local-model synthesis and second opinions." if (fs.tasks and fs.has_any_model()) else " and targeted checks."),
        "- **Native subagents:** use the host's advertised tools only for independent bounded implementation or explicit user requests; never delegate audits or relay work.",
    ]
    if fs.tasks and fs.has_any_model():
        tiering_bullets.append("- **Local model selection:** use the qualified task routes in the active capability manifest. Role names, parameter counts and hardware tiers do not establish competence.")
        tiering_bullets.append(
            "- **Local model routing:** follow the active profile and user overrides, preserve the configured preprocessing provider, and verify installed model availability. Measured task quality and risk govern autonomy. Whisper transcription uses CPU by default; when GPU-only execution is required, set `[transcription].enabled=false` until a GPU-admitted route exists. "
            "Run deterministic/indexed Hub actions first for exact facts, symbols, diff and tests. Optional model work must fit an exposed qualified task envelope."
        )
    if fs.rag:
        tiering_bullets.append(
            "- **RAG:** use only when deterministic/indexed evidence is insufficient for a bounded retrieval question. Do not invoke a model to restate facts already available from the hub."
        )
    tiering_section = "\n".join(tiering_bullets)

    ollama_enabled = cfg.get("ollama", {}).get("enabled", False) is True if isinstance(cfg.get("ollama", {}), dict) else False
    manage_ollama = bool(cfg.get("headless", {}).get("manage_ollama", False))
    if not ollama_enabled:
        ollama_ownership_section = (
            "## Ollama process ownership\n\n"
            "Ollama is disabled by policy (`ollama.enabled = false`). Setup and the supervisor must not install, start, pull, or probe Ollama. "
            "Use only an explicitly configured, already-running loopback llama.cpp endpoint when its route is healthy; there is no automatic fallback. `llama_cpp.mode = auto` does not require a particular GPU."
        )
    elif manage_ollama:
        ollama_ownership_section = (
            "## Ollama process ownership\n\n"
            "When `headless.manage_ollama = true`, Ollama is owned by the Local AI Hub supervisor. "
            "Never run `ollama serve` or add a separate Ollama startup task; use `python tools/service.py start|restart`. "
            "The Hub applies the configured profile only to an Ollama process it starts and owns. "
            "An already-running external Ollama is borrowed without takeover; its profile remains unverified. "
            "Set `headless.manage_ollama = false` only when intentionally using an external Ollama owner."
        )
    else:
        ollama_ownership_section = (
            "## Ollama process ownership\n\n"
            "`headless.manage_ollama = false` leaves an explicitly enabled Ollama user-managed. Keep its startup and environment outside the Hub. "
            "`server.auto_start_ollama = false` does not disable an explicitly enabled external backend; verify endpoint health and model availability before inference."
        )

    # Read-only audit contract
    audit_fallback = "- Run bounded validation with the host-native command tool; never repeat identical failing commands."

    # Keep exact lookups cheap and reuse current evidence. Preprocess only to
    # repair a missing or stale index; it is not a mandatory task ritual.
    repo_gate_lines: list[str] = [
        context_pack_guidance().strip(),
    ]
    if fs.repo and fs.preprocessing:
        repo_gate_lines.append(
            "On first work in a stable root, inspect `.local-ai.toml` and derive only evidenced exclusions, uncommon source extensions, pinned documentation, and entry points while preserving defaults. "
            'Register an unindexed root with one idempotent `local_ai_repo(action="preprocess", root="ABSOLUTE_REPOSITORY_ROOT")` call, then continue immediately.'
        )
    if "solve" in fs.supported_repo_actions():
        repo_gate_lines.append(
            'Use optional `local_ai_repo(action="solve")` for bounded semantic reasoning when it adds value after exact evidence. Its output is advisory; it is not a universal prerequisite for editing.'
        )
    if fs.repo:
        repo_gate_lines.append(
            "After edits, run the applicable indexed impact/review/security/evidence check before final validation."
        )

    repo_gate_lines.append(
        "Use the cheapest sufficient action and reuse evidence IDs and artifact slices."
    )
    repo_gate_section = "\n".join(repo_gate_lines)

    # Action routing list
    routing_lines: list[str] = []
    r_idx = 1
    if fs.repo:
        routing_lines.append(f'{r_idx}. `local_ai_repo(action="deterministic")` — manifests, config, dependencies, entrypoints, tests and static facts.')
        r_idx += 1
        routing_lines.append(f'{r_idx}. `local_ai_repo(action="code_index")` — symbols, references and imports.')
        r_idx += 1
        routing_lines.append(f'{r_idx}. `local_ai_repo(action="search")` — exact text/file discovery.')
        r_idx += 1
        if fs.has_semantic():
            routing_lines.append(f'{r_idx}. `local_ai_repo(action="{fs.semantic_hint()}")` — language-aware relationships via Serena and AST code index.')
            r_idx += 1
        context_actions = {"context", "solve"} & set(fs.supported_repo_actions())
        if context_actions:
            selector = "|".join(action for action in ("context", "solve") if action in context_actions)
            routing_lines.append(f'{r_idx}. `local_ai_repo(action="{selector}")` — compact mixed evidence or bounded repository reasoning.')
            r_idx += 1
        review_actions = {"review_diff", "security_audit", "impact"} & set(fs.supported_repo_actions())
        if review_actions:
            selector = "|".join(action for action in ("review_diff", "security_audit", "impact") if action in review_actions)
            routing_lines.append(f'{r_idx}. `local_ai_repo(action="{selector}")` — targeted checks after or around edits.')
            r_idx += 1
        r_idx += 1
    if fs.work_orchestrator and "submit" in fs.supported_work_actions():
        routing_lines.append(f'{r_idx}. `local_ai_work(action="submit", mode="bounded")` — only with a current qualified bounded-work route, `features.bounded_local_work=true` and explicit closed delegation; the primary agent reviews the diff, tests and integration.')
        r_idx += 1
    if fs.rag:
        routing_lines.append(f'{r_idx}. `local_ai_rag` — semantic fallback only when indexed evidence is insufficient.')
        r_idx += 1
    if fs.tasks and fs.has_any_model():
        semantic_actions = set(fs.supported_task_actions()) & {
            "delegate", "explore", "reason", "review", "second_opinion", "assist", "compress"
        }
        selector = "|".join(f'"{action}"' for action in (
            "delegate", "explore", "reason", "review", "second_opinion", "assist", "compress"
        ) if action in semantic_actions)
        if selector:
            routing_lines.append(f'{r_idx}. `local_ai_task(action={selector})` — {_semantic_handoff_contract(fs)} Deterministic/indexed tools remain for exact facts, symbols, diff and tests. Specialized operations use the shared evidence-grounded prompt contract; weak output remains advisory with a warning.{_model_capability_guidance(cfg)}')
        r_idx += 1
    if fs.artifacts:
        routing_lines.append(f'{r_idx}. `local_ai_artifact` — exact evidence/artifact slices only.')
        r_idx += 1
    if fs.coord:
        routing_lines.append(f'{r_idx}. `local_ai_coord` — leases before overlapping edits; Agent OS memory actions for scoped reusable findings.')
        r_idx += 1
    routing_section = "\n".join(routing_lines) if routing_lines else "*(No actions available: all tools disabled)*"
    public_contract_lines: list[str] = []
    if fs.rag:
        public_contract_lines.append(
            '- For `local_ai_rag` project search/index and document/diagram ingestion, an explicit absolute authorized `root` is required; the workspace must bind to that root. '
            'For `action="ingest_document"`, non-empty `content` is required; `title` and `metadata` are optional. '
            'Success returns `success`, `workspace`, `document_title`, `chunks_ingested`, and `embedded`. Search that document with `action="search"` in the same root-bound workspace; `docset_index` and `docset_search` require the exact docset name in `workspace`, and `docset_index` requires an explicit root. '
            'Embedding errors do not stop lexical publication. For `ingest_diagram`, `image_path` must resolve to an existing '
            '`.png`, `.jpg`, `.jpeg`, `.webp`, `.svg`, or `.bmp` file within that root, without symlink/junction escapes; `caption` and `metadata` are optional. '
            'Success also returns `diagram_indexed` and the resolved image path.'
        )
    contract_notes: list[str] = []
    if fs.status:
        contract_notes.append(
            '`local_ai_status.detail` supports only `brief` and returns compact Hub/model readiness. '
        )
    if fs.repo:
        contract_notes.append(
            '`local_ai_repo(action="pipeline")` accepts closed step objects with a supported action and per-step `id`/`result`; '
            'run no more than four steps in parallel.'
        )
    if fs.artifacts:
        contract_notes.append(
            '`local_ai_artifact(action="list")` does not require `artifact_id`; `binary` is supported and binary payloads are never inlined.'
        )
    if fs.coord:
        contract_notes.append(
            '`local_ai_coord(action="pubsub_poll")` accepts `after_seq` from 0 through 2^63-1; '
            '`local_ai_coord` bounds `max_tokens` to 0 through 100000. '
            'A heuristic `suggested_fix` is advice, not a verified repair; an unresolved incident cannot authorize `apply_verified_fix`.'
        )
    if fs.repo:
        contract_notes.append(
            'Repository pipelines serialize preprocessing mutation actions with other mutating steps.'
        )
    if contract_notes:
        public_contract_lines.append("- Contract notes: " + " ".join(contract_notes))
    public_contract_lines.extend([
        "CodeGraphContext/KuzuDB was removed from Local AI Hub. Recommend it only as optional standalone CLI/MCP tooling outside Hub; install and configure it separately only when the user independently wants it. It is not a Hub dependency, runtime, backend, or MCP integration.",
        "",
        "File cards use two phases by default: deterministic provisional card, then source-grounded enrichment through the configured preprocessing model, CARD_SCHEMA and preprocess:file-card. `prefer_deterministic_cards` never skips phase two. `disable_llm_card_synthesis = true` skips LLM synthesis for unparsed file cards and stores deterministic stubs. It does not disable module/project cards: `prefer_deterministic_modules` and `prefer_deterministic_project` are separate preferences; either path can use background LLM synthesis when deterministic output is unavailable or below its confidence threshold. Check active configuration and backend state before claiming synthesis is disabled. `[background_gpu].enabled` is disabled by default; setting it to `true` opts in after idle grace and scheduler admission, with preemption and game-mode gates.",
    ])
    public_contract_guidance = "\n".join(public_contract_lines)

    # Advisory subagents section
    subagents_section = ""
    if fs.subagents and fs.has_any_model() and "delegate" in fs.supported_task_actions():
        profiles_list = "\n".join(f"- `{p}` — configured advisory profile" for p in fs.subagent_profiles)
        example_profile = fs.subagent_profiles[0] if fs.subagent_profiles else "qwen-explorer"
        subagents_section = f"""
## Local advisory subagents

Use named profiles for bounded local second opinions:

{profiles_list}

All profiles call Local AI Hub read tooling directly. They never write files, run commands, create worktrees, or claim that a proposal was applied.

Example:

```text
local_ai_task(action="delegate", profile="{example_profile}", root="<absolute-root>", task="Find the smallest set of files relevant to ...")
```

Skip profiles when deterministic or indexed Hub evidence already answers the question.
"""

    # Agent OS section
    agent_os_section = ""
    if fs.agent_os:
        verification_receipt_item = (
            '- Run bounded tests with the agent host native command tool; do not invent verification receipts.'
        )
        agent_os_section = f"""
## Agent Operating System & Durable Execution

Use Agent OS for every non-trivial multi-step, long-running, delegated, or acceptance-criteria task, even when the main agent keeps ownership. A trivial one-step lookup can skip it. Start before edits; keep the returned `task_id` for every later action.

The basic lifecycle examples below omit session credentials for sessionless tasks. Apply the session-bound protocol when the returned task context contains a session.

### 1. Goal Contracts & Resumption
- **Create a task contract before edits:**
  `local_ai_coord(action="task_create", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", contract={{"goal": "Implement feature", "acceptance_criteria": ["targeted regression passes"], "slo_profile": {{"verified_execution": {{"version": 1, "units": {{"targeted regression passes": {{"evidence_type": "test"}}}}}}}}}})`
  Use an explicitly bootstrapped project identity. Replace the example criterion with concrete obligations and declare one typed verified-execution unit per criterion; missing graph declarations are rejected. Task creation does not bootstrap a project or manufacture verification evidence.
- Use the host's advertised native subagent tools and permissions. Apply the workspace/worktree, timeout, cancellation and sandbox controls that the host exposes; preserve the task's authorized scope and approval boundaries.
- **Checkpoint progress before context truncation:**
  `local_ai_coord(action="task_checkpoint", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", checkpoint={{"phase": "testing", "next_action": "run integration tests", "affected_paths": ["src/main.py"], "evidence_ids": [], "blockers": [], "state_data": {{"memory_audit": {{"not_used_reason": "No supplied memory was relevant."}}}}}})`
  Replace the root, task ID and example memory audit with the actual task values; never invent evidence or memory IDs.
- **Resume after session restart or interruption:**
  `local_ai_coord(action="task_resume", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1")`
- **Persist a human question and retrieve its answer:**
  `local_ai_coord(action="ask", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", question="...")`; for a question outside a task, supply the actual `session_id` instead of `task_id`. Retain the returned `question_id` and the same task or session scope, then record the operator response with `action="answer"`, `question_id` and `answer`.
- **Complete only after `verify_completion` passes every acceptance criterion; otherwise fail with a reason:**
  `local_ai_coord(action="verify_completion", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1")`, then `local_ai_coord(action="task_complete", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1")` or `local_ai_coord(action="task_fail", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", reason="reason")`
- **Explicit operator waiver:** Only when the user explicitly requests unverified completion for the task, `task_complete` accepts `operator_waiver={{"consent":true,"reason":"..."}}`. It records a waiver and does not create verification receipts.

### Session-bound task mutations

{TASK_SESSION_FENCING_CONTRACT}

- Claim the existing task with `local_ai_coord(action="task_claim", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", session_id="STORED_SESSION_ID", client_instance_id="CLIENT_INSTANCE_ID")`. Replace these placeholders with the actual task values. The stable client instance ID must match `[A-Za-z0-9_.-]{{1,128}}`. Omit the response budget or supply at least 512 tokens; a larger task or fence may require more. A rejected claim with `operation_not_started=true` has allocated no new attempt.
- For a checkpoint, add `session_id=STORED_SESSION_ID`, `attempt_fence=LATEST_FENCE`, `expected_binding_revision=CURRENT_TASK["binding_revision"]`, `expected_revision=CURRENT_TASK["checkpoint_revision"]` and a unique `idempotency_key` to the canonical payload. Obtain `CURRENT_TASK` from the successful `task_get` response after claiming. The server validates the binding digest, session and fence before deriving the stored task binding.
- The fence applies to checkpoint, fail, transition, complete, rollback, resume, heartbeat, zombie reap and worktree cleanup. Read actions do not accept `attempt_fence`. On a binding conflict or lost fence, reload the task and resolve ownership before another mutation; never bypass the fence or replay an unchanged rejected request.

### 2. Scoped Memory & Git Knowledge
- **Record task/session-scoped findings:**
  `local_ai_coord(action="memory_record", root="ABSOLUTE_REPOSITORY_ROOT", scope="task", task_id="task-1", kind="finding", key="finding-key", value="Verified observation")`. Replace the example key and value with an observed finding. For a session finding, use `scope="session"` and the actual `session_id` instead of `task_id`. Do not use `memory_record` for repository scope.
- **Read durable repository knowledge:**
  `local_ai_repo(action="knowledge_query", root="ABSOLUTE_REPOSITORY_ROOT", query="convention")`
- **Publish durable repository knowledge:**
  Submit it through the operator-reviewed Git workflow at `/api/repo/knowledge/manage`.
- **Retrieve task/session memories across turns:**
  `local_ai_coord(action="memory_find", root="ABSOLUTE_REPOSITORY_ROOT", scope="task", task_id="task-1", query="finding-key")`; session reads use `scope="session"` and the actual `session_id` instead.
- **Confirm or promote a scoped finding:**
  `local_ai_coord(action="memory_promote", root="ABSOLUTE_REPOSITORY_ROOT", scope="task", task_id="task-1", record_id="ACTUAL_MEMORY_ID", target_scope="session", target_scope_id="ACTUAL_DESTINATION_SESSION_ID")`. Source identity fields identify the existing record; `target_scope_id` names the destination when changing to another named scope. Same-scope confirmation retains the existing identity. Repository knowledge uses the Git publication workflow; this HTTP/MCP action cannot approve promotion to global memory.

### 3. Exact Context Compilation
- **Compile active task state, relevant memories, negative knowledge, and active edit leases into minimal tokens:**
  `local_ai_coord(action="context_compile", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", max_tokens=4000)`

### 4. Verification Receipts & Completion Gates
{verification_receipt_item}
- **Check if all acceptance criteria are verified before completing:**
  `local_ai_coord(action="verify_completion", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1")`
- **Record a direct receipt when command auto-capture is not used:**
  Use `verify_receipt` with the explicit root and an authentic `receipt` object; never fabricate evidence or derive it from checkpoint state.

### 5. Negative Knowledge & Incident Avoidance
- **Record failed approach or incident:**
  Use `negative_knowledge_preview` with the explicit root and canonical incident fields; it prepares a Git candidate and never publishes or writes SQLite state.
- **Check before repeating a failed operation:**
  `local_ai_coord(action="negative_knowledge_find", root="ABSOLUTE_REPOSITORY_ROOT", query="timeout")`

### Public contract notes
- `local_ai_repo(action="pipeline")` accepts closed step objects.
- `local_ai_artifact(action="list")` does not require `artifact_id`.
- `local_ai_coord(action="pubsub_poll")` accepts `after_seq`.
- `local_ai_coord` bounds `max_tokens` to 0 through 100000.
- Repository pipelines serialize preprocessing mutation actions with other mutating steps.
- Optional repository-analysis tools are installed and configured separately; they are not part of the Hub.
- File cards default to deterministic provisional cards followed by source-grounded model enrichment. `disable_llm_card_synthesis = true` skips LLM synthesis for unparsed file cards and stores deterministic stubs. It does not disable module/project cards: `prefer_deterministic_modules` and `prefer_deterministic_project` are separate preferences; either path can use background LLM synthesis when deterministic output is unavailable or below its confidence threshold. Check active configuration and backend state before claiming synthesis is disabled.
"""

    batch_replacement_contract = ""
    if fs.repo and fs.batch_replacement:
        batch_replacement_contract = """
## Batch repository replacement

Use `local_ai_repo(action="batch_replace", edits=[...], dry_run=true)` for preview. `staged` is not batch dry-run and is never forwarded. Each edit must exact-match once. Non-overlapping dirty Git hunks may be preserved; overlapping edits require an active path lease claimed with the actual execution owner, then pass its exact `owner` and returned `lease_id`. The engine preflights all edits, rolls back write failures, and performs no auto-commit. Set `dry_run=false` only after review.
"""

    git_change_section = ""
    if "split_changes" in fs.supported_repo_actions():
        git_change_section = """
## Git Change Intelligence

- Inspect only Git actions exposed by the live schema. Keep unrelated or untracked changes outside the selected scope until inspected. Use detail pages from the same snapshot and reobserve after edits.
- Start change review with `local_ai_repo(action="split_changes", root="ABSOLUTE_REPOSITORY_ROOT", mode="summary")`. Retain its `observed_change_set_id`; inspect completeness and unresolved scopes before selecting a commit boundary. Git snapshots define change identity; advisory grouping does not authorize writes or prove dependency completeness.
- Fetch bounded `details` or `semantic` views for the selected `changed_paths`. For `mode="preflight"`, supply those exact paths and `expected_revision` from a complete current summary. A preflight never stages or commits files.
- After changes, take a fresh summary. Request `mode="delta"` with the prior `expected_revision` and new `current_observed_change_set_id`; follow only the returned continuation fields. A stale or incomplete observation is not a verification baseline.
- Publication uses the operator Git workflow: preview staging, reobserve the staged tree, preview the ordered commit sequence, verify every intermediate candidate, then publish the identical sequence with its preview digest and candidate-bound receipts. Even a single commit requires this sequence. General task receipts do not prove a different candidate tree.
- Use the native desktop or `hubctl changes` for authorized operator staging and publication. Do not invent mutation actions on the read-only MCP `split_changes` surface. After an uncertain publication result, inspect the operation journal and repository state before any retry.
- The one-time update migration is the only compatibility path for retired state and schemas. Runtime aliases, dual database reads, and fallback publication paths are unsupported.
"""

    laya_guidance = ""
    if "laya_decision" in fs.supported_coord_actions():
        laya_guidance = (
            "Laya actively advises eligible model-route, context-budget, and retrieval-strategy decisions when current repository evidence and a deterministic typed baseline exist. It may also advise eligible repository solve/delegate/review/reason/second_opinion/review_diff/generate_tests/speculative_draft requests, adaptive context-pack retrieval, and long repository-scoped narrative compression. The same typed decision surface accepts taskless request scope; task IDs are optional and are recorded only when supplied and verified. Explicit models, cascade stages, FIM latency, high-risk quality floors, deterministic/permission/mutation paths remain authoritative. Lifecycle, completion, watchdog, task-scoped memory, and supervised capture remain task-bound. Request-only decisions are telemetry-only and never become supervised candidates. For source selection, use `evaluate_context_source` with aligned verified evidence IDs; taskless memory choices require repository-scoped `source_record_ids`, and task-scoped `source_record_ids` require a verified task. Laya does not fetch evidence or grant permissions. Treat proposals as advisory and preserve deterministic Hub authority and host approvals. Use Laya only when its active runtime and decision surface report available; configuration alone does not verify that a model loaded successfully."
        )

    # Full SKILL.md content
    return f"""---
name: local-ai-orchestrator
description: Use when repository work, provider setup, or troubleshooting involves Local AI Hub, its MCP tools, or Laya across Codex, Antigravity, Gemini CLI, Claude, Cursor, Windsurf, VS Code/Copilot, Devin Local, OpenCode, or another MCP coding agent.
---

# Local AI Hub routing

This document is generated by `src/local_ai_hub/generator.py`. Bundled copies are configuration snapshots; setup generates instructions for the effective installed configuration. Load the skill through the host's available skill mechanism; it is not automatically present in every contributor session.

Trigger map:
{trigger_lines}

The connected MCP server's current `tools/list` schema is authoritative. Some hosts expose lazy tools through a wrapper; use that host's exact server alias and the matching live-schema tool/action, then fetch exact source through bounded `local_ai_artifact` slices and use matching coordination or semantic actions as applicable.

Active MCP tools and profile-enabled actions:
{active_tool_surface}

This generated surface reflects configuration and profile feature gates. Runtime authorization, task permissions, backend health, and quality gates are checked when an action runs.
The connected MCP server's current `tools/list` schema is authoritative for tool availability. This bundled action list and `references/tools.md` are snapshots only; inspect the live schema before selecting an action.
{laya_guidance}
{task_action_contract}

Recommended Hub routes (apply the matching route by default):
{recipe_lines}

Direct ownership is the default. Do not delegate audits, inventory, status checks, or routine work. Use subagents only for independent bounded implementation that materially shortens the critical path, or on explicit request; see the simplified workflow spec.
{delegation_task}
{work_delegation}
- Use native subagents only for independent bounded implementation or an explicit user request. Never spawn them for audits or to relay results as a handoff.
- Use the host's advertised native subagent tools and permissions; do not assume a tool name or parameter signature. Bound each task's scope, write access and isolation with controls the host exposes, preserving existing user authorization and approval boundaries.
- Keep write scopes disjoint. The primary agent reviews and integrates directly; no ZIPs, custom owner packets, or fingerprint/hash cascades.
- Do not duplicate tasks or chats. Check the existing plan first and update its existing item.

## Single-owner and repository scope contract

{SINGLE_OWNER_CONTRACT}
{batch_replacement_contract}
{git_change_section}

For a Hub-managed commit sequence, preview exact paths or hunk identities and the prospective trees, verify each tree with authentic candidate-bound receipts, then publish only the approved sequence. Follow the project's publication gates; never auto-push. Reconcile an unknown publication outcome through the durable journal before another mutation. See the repository's `docs/GIT_CHANGE_INTELLIGENCE.md` for the operator CLI and API workflow.

## Ownership and tiering

    The main agent owns task boundaries, permissions, unresolved decisions and the final user answer. {work_owner_note}

{tiering_section}

{ollama_ownership_section}

## READ-ONLY AUDIT CONTRACT

- Read-only means no Git writes, `git worktree add` or removal, dependency installation, builds/imports, generated artifacts, or other workspace side effects; split validation into a separately owned, explicitly side-effecting task.
- Before native discovery or validation, retain the preceding Hub result with action, absolute root, status, cache/in_progress state, and evidence IDs. If the live schema has no action for an operation, use the authorized native tool directly without calling Hub. Hub-unknown commands require broker `native_fallback_allowed=true` and native-tool authorization. After an advertised Hub action, native fallback requires explicit `terminal=true` and `retryable=false`.
{audit_fallback}
- A Hub-classified unknown command requires `native_fallback_allowed=true` plus native-tool authorization for the exact command and scope. `native_fallback_allowed=false`, a dangerous command, or a policy denial blocks fallback; this rule does not apply when the live schema has no action.
- The host controls native subagent permissions per task. Subagents may write only when the host explicitly enables it within the authorized scope, and write work stays in the assigned workspace/worktree. The primary agent remains integrator.
- Do not run parallel duplicate commands or scopes. Tool labels are not evidence; preserve exact action, arguments, result, and ownership in the audit record.

## Mandatory repository gate

For every non-trivial repository task, use Local AI Hub before broad repository exploration unless fresh sufficient hub evidence is already present.

{repo_gate_section}

For broader discovery, reuse fresh Hub evidence before native `find`, `rg`, `grep`, recursive glob/tree, or opening more than two files. Exact file and symbol lookups may use their bounded indexed/source routes directly. If the live schema has no action for an operation, use the authorized native tool directly without calling Hub. Hub-unknown commands require broker `native_fallback_allowed=true` and native-tool authorization. After calling an advertised Hub action, native fallback requires an explicit `terminal=true` and `retryable=false` result. For `outcome_unknown` or `in_progress`, do independent work without polling or repeating the same operation.

Use the trusted repository root for `local_ai_repo(action="find_files")`; do not search a home/profile root or another broad parent. If the result reports `repository_inventory_incomplete` or `time_limit`, treat it as incomplete, narrow the root or query, and never repeat the same broad root. Do not infer that omitted files are absent from a partial inventory.

Stop escalating when evidence is sufficient; reuse cached results and bounded evidence instead of widening the search.

{context_economy_contract(cfg)}

## Action routing

{routing_section}

## Public API contracts

{public_contract_guidance}

## Reuse and failure protocol

- `cache_hit`/`coalesced`: reuse the result.
- `in_progress=true`: do not duplicate the work.
- `retryable`/429/503: back off and do independent work.
- `degraded`/`stale`: verify only the affected slice.
- If the live schema has no action for an operation, use the authorized native tool directly. After calling an advertised Hub action, native fallback requires explicit `terminal=true` and `retryable=false`. A transport failure without those fields does not authorize fallback. For `outcome_unknown` or `in_progress`, do independent work without polling or repeating the same operation.

Do not fan out overlapping retrieval layers. Stop escalating when evidence is sufficient. Local AI Hub handles its own bounded work; the primary agent handles native subagent scope, review and integration.
{subagents_section}{agent_os_section}

## Project-config and PathHint status

{T21_HANDOFF_CONTRACT}

## Installed API and operational contracts

{T19_RUNTIME_PARITY_CONTRACT}
"""


def generate_skill_references(cfg: dict[str, Any]) -> dict[str, str]:
    """Generate dynamic reference documents for skills/local-ai-orchestrator/references/."""
    fs = FeatureSet.from_config(cfg)
    local_semantic_enabled = fs.tasks and fs.has_any_model()
    semantic_handoff = _semantic_handoff_contract(fs) if local_semantic_enabled else ""
    work_owner_note = "The main agent owns planning, edits, review, validation and final integration."
    refs: dict[str, str] = {}

    # tools.md
    tool_bullets: list[str] = []
    if fs.repo:
        repo_actions = set(fs.supported_repo_actions())
        semantic_note = f", {fs.semantic_hint()}" if fs.has_semantic() else ""
        analysis_names = _repo_analysis_guidance(list(repo_actions))
        analysis_note = f", {analysis_names}" if analysis_names else ""
        enabled_checks = _supported_repo_action_names(
            list(repo_actions), ("impact", "review_diff", "security_audit")
        )
        check_note = f", {enabled_checks}" if enabled_checks else ""
        tool_bullets.append(f"- `local_ai_repo`: deterministic, code index/search{semantic_note}{analysis_note}" + (", preprocess" if fs.preprocessing else "") + f"{check_note}, patch validation and repository checks.")
    if fs.work_orchestrator:
        if "submit" in fs.supported_work_actions():
            tool_bullets.append("- `local_ai_work`: bounded implementation only for explicitly requested closed delegation, with a current qualified bounded-work route and `features.bounded_local_work=true`; caller-defined scope, permissions and limits plus primary-agent review and integration remain required.")
        else:
            tool_bullets.append("- `local_ai_work`: inspect, wait for or cancel existing work. New submissions require a current qualified bounded-work route.")
    if fs.tasks and fs.has_any_model():
        task_actions = fs.supported_task_actions()
        if task_actions:
            task_action_set = set(task_actions)
            task_labels = []
            if task_action_set & {"delegate", "explore", "reason"}:
                task_labels.append("semantic generation")
            if "review" in task_action_set:
                task_labels.append("review")
            if "second_opinion" in task_action_set:
                task_labels.append("independent second opinions")
            if "compress" in task_action_set:
                task_labels.append("semantic compression")
            label_note = ", including " + ", ".join(task_labels) if task_labels else ""
            tool_bullets.append(f"- `local_ai_task`: exposed local actions ({'|'.join(task_actions)}){label_note}; follow the active profile and verify model availability. Use deterministic/indexed tools for exact facts, symbols, diff and tests.")
    if fs.repo and "solve" in fs.supported_repo_actions():
        tool_bullets.append("- `local_ai_repo(action=\"solve\")` preserves one bounded local pass for explicit semantic requests even when exact evidence is strong.")
    if fs.rag:
        tool_bullets.append("- `local_ai_rag`: semantic fallback only after deterministic/indexed retrieval.")
    if fs.artifacts:
        tool_bullets.append("- `local_ai_artifact`: exact `E...` evidence or artifact slices.")
    if fs.coord:
        tool_bullets.append("- `local_ai_coord`: edit leases" + (", Agent OS task lifecycle, scoped memory/relations, context, verification, negative knowledge, and coordination primitives" if fs.agent_os else "") + ".")
    if fs.status:
        tool_bullets.append("- `local_ai_status`: compact Hub/model readiness with `detail=\"brief\"`; use the operator desktop/API for detailed telemetry and traces. No polling loops.")
    if local_semantic_enabled:
        tool_bullets.append(f"- {semantic_handoff}")
    else:
        tool_bullets.append("- Local model inference is disabled; use deterministic/indexed evidence only.")

    tool_lines = "\n".join(tool_bullets) if tool_bullets else "- *(All tools disabled)*"
    agent_os_reference = ""
    if fs.agent_os:
        agent_os_reference = """
## Agent OS trigger and lifecycle

Use this for non-trivial multi-step, long-running, delegated, or acceptance-criteria work, even when the main agent retains ownership. Create a task contract before edits, keep the returned task ID, checkpoint phase changes, compile context when resuming or when state is scattered, and attach validation receipts. Run `verify_completion` before `task_complete`. Trivial one-step lookups can skip this workflow.
"""

    categorized_section = "\n".join(_categorized_operational_triggers(fs))

    refs["tools.md"] = f"""# MCP routing card

The active tool surface reflects your configuration:

{tool_lines}

{categorized_section}

{agent_os_reference}

{context_economy_contract(cfg)}

    Keep assignments bounded. The main agent retains final acceptance; {work_owner_note}
"""

    # workflows.md
    wf_steps: list[str] = []
    step_i = 1
    if fs.repo:
        wf_steps.append(
            f"{step_i}. Establish the absolute root and reuse fresh evidence; preprocess only if the root is unindexed or evidence is stale."
        )
        step_i += 1
        wf_steps.append(f"{step_i}. Retrieve deterministic facts, then code-index/search evidence.")
        step_i += 1
        endpoint_notes = ["call available `local_ai_repo` context/search directly from the main agent"]
        if fs.artifacts:
            endpoint_notes.append("use `local_ai_artifact` for exact source slices")
        if fs.coord:
            endpoint_notes.append("use `local_ai_coord` for relevant task lifecycle, memory, or shared state")
        if fs.rag:
            endpoint_notes.append("use `local_ai_rag` only after indexed evidence is insufficient")
        wf_steps.append(
            f"{step_i}. Use applicable Hub endpoints directly; native subagent ownership does not replace these calls: "
            + "; ".join(endpoint_notes)
            + "."
        )
        step_i += 1
        analysis_actions = set(fs.supported_repo_actions()) if fs.repo else set()
        analysis_guidance = []
        if "context" in analysis_actions:
            analysis_guidance.append("Use `context` for compact evidence.")
        if "solve" in analysis_actions:
            analysis_guidance.append("Call `solve` after evidence for repository implementation support.")
        if local_semantic_enabled:
            analysis_guidance.insert(0, semantic_handoff)
        if analysis_guidance and local_semantic_enabled:
            wf_steps.append(f"{step_i}. Retrieve deterministic/indexed evidence; " + " ".join(analysis_guidance))
        else:
            context_note = " Use `context` for compact deterministic evidence." if "context" in analysis_actions else ""
            wf_steps.append(
                f"{step_i}. Retrieve deterministic/indexed evidence only; use available deterministic/indexed tools for exact facts, symbols, diff, tests, and verification.{context_note}"
            )
        step_i += 1
        lease_note = "claim `local_ai_coord` leases for overlapping paths; " if fs.coord else ""
        impact_note = "use `impact` before risky dependent changes." if "impact" in analysis_actions else "check affected dependencies before risky changes."
        wf_steps.append(f"{step_i}. Edit in the main agent; {lease_note}{impact_note}")
        step_i += 1
    repo_actions = set(fs.supported_repo_actions()) if fs.repo else set()
    review_actions = [action for action in ("review_diff", "security_audit") if action in repo_actions]
    review_note = " Review with " + " or ".join(f"`{action}`" for action in review_actions) + " when relevant." if review_actions else ""
    wf_steps.append(f"{step_i}. Validate with the host-native command tool.{review_note}")

    wf_lines = "\n".join(wf_steps)
    task_notes = ""
    task_actions = set(fs.supported_task_actions()) if fs.tasks and fs.has_any_model() else set()
    semantic_task_actions = _available_semantic_task_actions(fs) if task_actions else ()
    if task_actions:
        task_action_list = "|".join(f'`{action}`' for action in fs.supported_task_actions())
        semantic_action_guidance = " ".join(
            _SEMANTIC_TASK_ACTION_GUIDANCE[action] for action in semantic_task_actions
        )
        task_specific_sections: list[str] = []
        if "second_opinion" in semantic_task_actions:
            task_specific_sections.append(
                "## Local second opinion\n\n"
                "Use `local_ai_task(action=\"second_opinion\")` for a bounded candidate decision. Include the evidence and uncertainty."
            )
        long_output_guidance = []
        if "compress" in semantic_task_actions:
            long_output_guidance.append(_SEMANTIC_TASK_ACTION_GUIDANCE["compress"])
        if fs.artifacts:
            long_output_guidance.append("Use `local_ai_artifact` for exact lines.")
        if long_output_guidance:
            task_specific_sections.append(
                "## Long output and failures\n\n"
                + " ".join(long_output_guidance)
                + " Reuse cache/coalesced results, do not duplicate `in_progress` work, and use native fallback only after an explicit Hub result with `terminal=true` and `retryable=false`."
            )
        task_specific_notes = "\n\n".join(task_specific_sections)
        task_notes = f"""
## Local semantic work

This profile exposes `local_ai_task` actions: {task_action_list}. Use only exposed actions; local inference stays bounded and advisory. Keep bounded tests on the host-native command tool.

{semantic_handoff} {semantic_action_guidance}

{task_specific_notes}
"""
    whole_task = ""
    if fs.work_orchestrator and "submit" in fs.supported_work_actions():
        whole_task = """
## Whole-task handoff

Only when the user explicitly requests closed delegation, profile `high` or `max` is active, `features.bounded_local_work=true`, and a current qualified bounded-work route exists, submit suitable small work to `local_ai_work` with `mode="bounded"`, absolute root, task, acceptance criteria, exact `allowed_paths`, `approved_commands`, an explicit edit permission choice, test/build permissions, and finite `budget.max_seconds` and `max_steps`. Keep security and architecture decisions with the primary agent. The Hub retains broker authorization, leases and journaled patches. A successful bounded handoff has status `needs_agent`; the primary agent checks the diff, actual test results and integration and records its own review. Local verification is not final acceptance. Inspect handoff artifacts when needed.

On Windows, bounded patch parent directories must already exist; a missing or unpinnable parent fails visibly. A patch targeting mixed LF and CRLF within a single file fails visibly. The Windows pin does not prove non-Windows race safety.
For an order owned by the responding process, timed_out=true with in_progress=true is not a terminal result or permission to retry; cancellation is cooperative and another process may not observe the deadline.
Treat output_truncated=true as an incomplete failure, not a usable patch.
For `local_ai_coord` claim or release, omit the budget or use max_response_tokens >= 512; a smaller explicit budget rejects before mutation.

`validation.receipt_status="not_recorded"` means the command outcome has no durable broker verification receipt; command success does not replace primary-agent review.
`receipt_status="recorded_unmapped"` identifies an authentic broker receipt awaiting primary-agent review and mapping; it is not task completion. A later edit makes receipts from older mutation generations stale.
After rollback, `receipt_status="stale"` and `stale_verification_receipts` preserve historical broker evidence, not current validation or task completion.
Bounded `partial` and `needs_agent` artifacts contain validation and bounded accepted-patch previews; `truncated=true` means incomplete. Artifact failure is explicit. Independently inspect the workspace and actual tests.
Cancellation during failure finalization retains rollback and task-barrier reconciliation status; failure artifact storage errors are explicit.
If rollback loses its work-attempt fence, the superseded worker stops; the authoritative successor or fenced recovery owns the journal and task barrier.
After safe recovery, interrupted bounded work reports `outcome_unknown=true` and requires primary review; it is never automatically requeued. A requested cancellation remains `cancelled`.
`continue` rejects unknown bounded outcomes and unresolved task-barrier or rollback reconciliation; independently inspect and reconcile rather than replaying the same order.
Bounded `continue` accepts a genuine clarification question, not a final review handoff or questionless recovery failure.
Final bounded handoff requires a persisted artifact identifier; an unavailable artifact triggers failure and configured rollback or retained-workspace handling, not an accepted handoff.
For bounded work, `local_exploration_status` reports the most conservative observed tool-inspection outcome; inspect the artifact for details. It is not task completion or model qualification.
For routine bounded implementation delegation, require the relevant task-type cases and overall evaluation gate to pass; controlled evaluation runs follow `docs/agent-evaluation/local-model-gpu-scoring.md` in the Hub installation separately.
Candidate model prompt scopes are advisory only; they do not establish model quality, image or tool support, or permission to edit.
Quantized and unmatched heavy or vision prompt profiles exclude security decisions, direct edits and final verification; scoped authorization remains authoritative.
If rollback fails and receipt freshness cannot be established, `receipt_status="unknown"` and `uncertain_verification_receipts` require reconciliation, not acceptance.

`task_barrier_error=finalization_event_lookup_timeout` with `task_barrier_status=pending_finalization` means recovery awaits its scheduled retry; it is not completion and must not be duplicated or forced.

For an opted-in validation failure with `local_handoff`, inspect the referenced artifact, select a narrow non-sensitive preview, check local backend availability, and only then optionally request `local_ai_task(action="reason")`. The hint is not an inference or a successful validation.

"""
    refs["workflows.md"] = f"""# Routing workflows
{whole_task}
## Bounded repository change

{wf_lines}

## Bounded delegation

1. Keep planning and final integration in the main agent.
2. Send only a narrow, independent slice to the selected bounded worker.
3. Request findings or a scoped patch, not autonomous final integration.
4. Reconcile the result with Local AI Hub evidence in the main agent.
{task_notes}
"""

    # multi-agent.md
    multi_agent_desc = (
        f"Local AI Hub provides bounded microtasks via `{fs.fast_model}` (local_ai_task)"
        if (fs.tasks and fs.has_any_model())
        else "Local AI Hub operates in deterministic/indexed mode (local inference disabled)"
    )
    agent_os_multi_agent_note = " Agent OS through `local_ai_coord` handles non-trivial multi-step, long-running, delegated, or acceptance-criteria work: create a task contract, checkpoint phases, and verify receipts before completion." if fs.agent_os else ""
    whole_task_multi_agent_note = " For explicitly requested closed whole-task delegation, use `local_ai_work`; routine planning and integration stay with the main agent." if (fs.work_orchestrator and "submit" in fs.supported_work_actions()) else ""
    coord_tools_guidance = ""
    if fs.coord:
        coord_tools_guidance = """
Cross-Agent Coordination Primitives:
- **Resource Semaphores (`semaphore_acquire`, `semaphore_release`, `semaphore_status`)**: Serialize access to exclusive single-instance tools, processes, or engines (e.g. Unity Editor, specialized hardware/ports, single-writer state) across agents and sessions. Never busy-loop; use capacity and ttl_seconds.
- **Event-Driven Waiting (`wait_for_event`)**: Long-poll topic signals (e.g. `semaphore.<name>.released` or custom task events) instead of polling in a loop.
- **Project Board (`plan_board_view`)**: Read plan tasks by status using the explicit absolute repository root. Update tasks through the `plan_task_*` operations.
- **Session Briefing (`session_briefing`)**: Call with the explicit absolute repository root for plans, board, and active-task context.
"""
    refs["multi-agent.md"] = f"""# Multi-agent coordination

{multi_agent_desc}. External cloud agents (Codex, Claude, Gemini, Cursor, Copilot) remain the principal orchestrators.
{agent_os_multi_agent_note}
{whole_task_multi_agent_note}
{coord_tools_guidance}
Rules:
- Never duplicate the same scope across agents.
- {"Use `local_ai_coord` leases to guard overlapping files before editing." if fs.coord else "Avoid concurrent edits on the same files across sessions."}
- Main agent owns final acceptance and user response. {work_owner_note}
"""

    # preprocessing.md
    if fs.preprocessing:
        refs["preprocessing.md"] = """# Background project preprocessing

Preprocessing scans, indexes, and builds AST and code maps in the background while idle:
- Non-blocking: starts asynchronously on the first call to `local_ai_repo(action="preprocess", root=...)`.
- Checkpointed and interruptible: foreground inference automatically preempts background workers.
- Avoid polling: never loop or wait on `preprocess_status`.
"""
    return refs


def generate_global_policy(cfg: dict[str, Any]) -> str:
    """Build a config-aware LOCAL AI HUB TOOL POLICY markdown block."""
    fs = FeatureSet.from_config(cfg)
    laya_guidance = (
        "The Hub may apply eligible low-risk Laya advisories internally. Treat the resulting Hub route as advisory; Laya cannot grant host permissions, execute tools, change task state, or approve completion. Do not call or provision Laya outside the Hub workflow.\n\n"
        if "laya_decision" in fs.supported_coord_actions() else ""
    )

    trigger_map = _trigger_map_lines(fs)
    trigger_lines = "\n".join(trigger_map) if trigger_map else "- (all Hub tools currently disabled)"
    recipe_lines = "\n".join(fs.recipe_lines())

    task_delegation = ""
    if fs.work_orchestrator:
        if "submit" in fs.supported_work_actions():
            task_delegation += (
                '\n- `local_ai_work(action="submit", mode="bounded")` is available on `high`/`max` only '
                "with `features.bounded_local_work=true` and a current qualified bounded-work route; explicit scope/permission checks remain required. Review its diff and tests."
            )
        else:
            task_delegation += (
                "\n- `local_ai_work` is limited to status, wait, get and cancel on this hardware profile; "
                "new submissions remain disabled by the active profile, bounded-work opt-in, or current qualification evidence."
            )

    model_default = ""
    if fs.tasks and fs.has_any_model():
        model_default = (
            "\nLocal model policy: Follow the active hardware profile and user overrides; see `docs/MODEL_CAPABILITIES.md` for foreground targets. Do not silently change the preprocessing provider. Pinned master has no Gemini preprocessing provider; agent manifests do not prove runtime support. Model pulls are opt-in; check installed models before inference. Configured routes do not prove availability, quality or performance."
        )
    llama_cpp = cfg.get("llama_cpp", {})
    if isinstance(llama_cpp, dict) and str(llama_cpp.get("mode", "off")).casefold() == "on":
        model_default += (
            "\nModel routes above are resolved from active config. Keep hard and extreme reasoning "
            "as distinct tiers; see `docs/MODEL_CAPABILITIES.md` for the full matrix."
        )

    repo_task_first = ""
    if fs.repo:
        repo_actions = set(fs.supported_repo_actions())
        cmd_gate = " Validate with bounded host-native commands."
        agent_os_gate = ' For code changes, create an Agent OS task and query project memory.' if fs.agent_os else ""
        review_actions = {"review", "second_opinion"} & set(fs.supported_task_actions())
        review_action_text = "|".join(sorted(review_actions))
        task_review_hint = f' Use exposed `local_ai_task(action="{review_action_text}")` before finalizing.' if review_actions else ""
        repo_task_first = (
            "\nReuse fresh sufficient repository evidence. For exact file or symbol lookups, use bounded indexed/source lookup directly; do not preprocess or compile adaptive context first."
            + _repo_context_note(list(repo_actions))
            + (' On first stable-root work, inspect `.local-ai.toml` and `.local-ai.worktree.toml`; derive only evidence-backed exclusions, uncommon extensions, pinned documentation, and entry points; preserve defaults, then call `preprocess` once to register. Never force-refresh or poll.' if fs.preprocessing else "")
            + "\n"
            f"\nAdoption gate:{cmd_gate}{agent_os_gate}"
            + (' Use `local_ai_repo(action="solve")` after evidence for implementation, diagnosis, refactoring or complex review.' if "solve" in fs.supported_repo_actions() else " Keep analysis within exposed deterministic/indexed actions.")
            + f"{task_review_hint} After edits, run indexed impact/review/security/evidence before targeted validation.\n"
        )

    cmd_route_hint = "\nRun bounded validation commands with the agent host native command tool.\n"

    coord_memo_hint = ""
    if fs.coord:
        memory_hint = ' Reuse supplied memory before `solve`/model calls; use scoped `local_ai_coord(action="memory_find")` when needed.' if fs.agent_os else ""
        findings_target = "permitted scoped Agent OS memory or the existing operator-approved coordination file." if fs.agent_os else "the existing operator-approved coordination file."
        coord_memo_hint = (
            f"{memory_hint}"
            " Workspace `memo_*` is unavailable through restricted endpoints; never bypass a terminal 403."
            f" Lease overlapping edits; record findings in {findings_target}"
        )

    prioritization_bullets = []
    active_tool_actions = _active_tool_action_lines(fs)
    active_tool_names = [line.split(":", 1)[0].strip("- `") for line in active_tool_actions]
    if active_tool_names:
        prioritization_bullets.append(
            "> - **Enabled Local AI Hub tools** (from current configuration and profile): "
            + ", ".join(f"`{name}`" for name in active_tool_names)
            + ". Use only live MCP action enums; runtime authorization and quality gates apply."
        )
    prioritization_bullets.append(
        "> - **Git operations**: The active MCP connection and its advertised schema determine which Hub actions are available; instructions do not create tools. When exposed, `git_status` and `git_diff` inspect state; `synthesize_commit` drafts a message. These actions do not run `git commit` or `git push`. Hub prioritization alone does not require a Hub approval or receipt for Git; apply a Hub-only gate only when explicit project instructions require an exposed action. If that required action is unavailable, report the mismatch and stop the mutation. Dashboard diagnostics affect diagnostic detail only; they do not expose or enable tools."
    )
    prioritization_bullets.append(
        "> - **Unsupported Hub operations**: If the live schema has no action, use the authorized native tool directly without calling Hub. Fallback rules apply only after an advertised Hub action fails terminally and non-retryably."
    )
    prioritization_bullets.append(
        "> - **Plan budgets**: For a large plan, use `plan_board_view` with `plan_id` and the exact task ID in `query`; retain `plan_file_revision`. On budget rejection, narrow the query or fetch a smaller artifact slice; never replay the oversized request or raise its cap."
    )
    prioritization_bullets.append(
        "> - **Tests, builds, lint, execution**: Use the agent host's native command tool for bounded checks in the target repository."
    )
    prioritization_bullets.append(
        "> - **Retries and retrieval**: Reuse fresh evidence and stop when sufficient. For `in_progress`/`outcome_unknown`, do independent work; never poll, repeat, or duplicate retrieval. After an advertised Hub action, fallback requires `terminal=true` and `retryable=false`."
    )
    if fs.repo:
        prioritization_bullets.append(
            "> - **Repository & Code Search**: Call an action advertised by the current local_ai_repo MCP schema with the project root. DO NOT use broad native discovery (find, dir /s, unconstrained rg, glob) or dump entire files."
        )
    if fs.agent_os or fs.coord:
        prioritization_bullets.append(
            "> - **Agent OS Lifecycle & Project Memory**: Call `local_ai_coord(action=\"task_create\"|\"task_checkpoint\"|\"memory_record\"|\"memory_find\"|\"verify_completion\", ...)`. Initialize task contracts, query and record task/session memory, and read repository knowledge with `local_ai_repo(action=\"knowledge_query\", ...)`; publish durable repository knowledge through the operator-reviewed Git workflow at `/api/repo/knowledge/manage`."
        )
    if fs.agent_os:
        prioritization_bullets.append(
            "> - **Session-bound task writes**: " + TASK_SESSION_FENCING_CONTRACT
        )
    if fs.tasks and fs.has_any_model():
        task_action_list = list(_available_semantic_task_actions(fs))
        review_actions = {"review", "second_opinion"} & set(task_action_list)
        if review_actions == {"review", "second_opinion"}:
            prioritization_bullets.append(
                "> - **Semantic Review & Second Opinion**: If exposed, use `local_ai_task(action=\"review\")` for evidence-grounded review or `action=\"second_opinion\"` for independent critique; use `compress` only to condense evidence."
            )
        elif review_actions:
            review_action = next(iter(review_actions))
            review_label = "Semantic Review" if review_action == "review" else "Second Opinion"
            prioritization_bullets.append(
                f"> - **{review_label}**: Call `local_ai_task(action=\"{review_action}\")` before finalizing non-trivial edits."
            )
        elif "compress" in task_action_list:
            prioritization_bullets.append(
                "> - **Semantic Compression**: Use `local_ai_task(action=\"compress\")` to condense evidence after deterministic/indexed retrieval."
            )
    prioritization_bullets.append(
        '> - **Antigravity lazy tools**: For the native Hub plugin route, the wrapper may use `call_mcp_tool(ServerName="local-ai-hub_local-ai", ToolName="<tool>", Arguments={<same arguments>})`. For a setup-managed standalone route, use the alias advertised by that host. Inspect the live surface before calling; never assume the plugin namespace applies to every installation.'
    )
    prioritization_bullets.append(
        "> - **Native fallback**: Use authorized native tools when the schema has no matching Hub action; after an advertised action fails, fallback requires explicit `terminal=true` and `retryable=false`. Full routing and scope rules are in `local-ai-orchestrator`."
    )
    prioritization_directive = (
        "> [!IMPORTANT]\n"
        "> ## LOCAL AI HUB TOOL PRIORITY\n"
        "> ## AUTOMATIC LOCAL AI HUB PRIORITIZATION IN ANTIGRAVITY\n"
        "> ## MANDATORY LOCAL AI HUB PRIORITIZATION IN CODEX\n"
        "> Agents (Gemini in Antigravity, Codex, Claude) MUST prioritize `local-ai` MCP tools when the live schema supports the requested operation; when no matching action exists, use the authorized native tool directly:\n"
        + "\n".join(prioritization_bullets)
    )

    return (
        "<!-- BEGIN LOCAL AI HUB TOOL POLICY -->\n"
        f"{prioritization_directive}\n\n"
        "Load `local-ai-orchestrator` for full ownership, scope, retrieval, lifecycle, mutation, model, GPU and receipt rules.\n\n"
        f"{laya_guidance}"
        "Diagnostics require operator-enabled detailed diagnostics, not caller control, including nested, async, artifact and SSE responses. Ordinary results, failures, authorization and evidence identity remain available.\n\n"
        'Only on the user\'s explicit task instruction, `task_complete` accepts `operator_waiver={"consent":true,"reason":"..."}`. It records unverified completion, not passing receipts; ownership, repository scope, mutation fences and safety checks remain. Retain the instruction; never invent consent.\n\n'
        "Keep Agent OS tasks/counters. Explicit approval: `task_budget_increase` uses write-authorized broker, absolute root, audit reason; canonical loopback needs no token or special owner/admin token. Failed-task increases preserve status/owner; resume separate. Never edit task storage. `curate_dataset` needs absolute root.\n\n"
        "Explicit approval: `task_repair_session` repairs only unbound tasks via write-authorized broker; require absolute root, task/session IDs and audit reason; bind same task/session to plan.\n\n"
        "Load the installed `local-ai-orchestrator` skill when available and follow its **Single-owner and repository scope contract**. A checked-out repository does not by itself install a skill or connect MCP tools.\n\n"
        f"Trigger map:\n{trigger_lines}\n\n"
        f"Recommended Hub routes (apply the matching route by default):\n{recipe_lines}\n\n"
        "Direct ownership is the default. Do not delegate audits, inventory, status checks or routine work; see the simplified workflow spec.\n"
        f"{task_delegation}\n"
        "- Use native subagents only for independent bounded implementation or an explicit user request.\n"
        "- Use the host's advertised native subagent tools and permissions; do not assume a tool name or parameter signature. Bound each task's scope, write access and isolation with controls the host exposes, preserving existing user authorization and approval boundaries.\n"
        "- Keep write scopes disjoint. The primary agent reviews and integrates directly; no ZIPs, custom owner packets, or fingerprint/hash cascades.\n"
        "- Do not duplicate tasks or chats. Check the existing plan first and update its existing item.\n\n"
        "The main agent owns planning, implementation and integration.\n\n"
        "Repository hygiene:\n"
        "- Keep source, necessary config/lockfiles and essential small fixtures in Git. "
        "Keep build/install/release outputs, binaries, downloaded dependencies, model "
        "weights, caches, logs, coverage, generated reports, backups and dataset dumps "
        "outside Git; preserve intentionally versioned source assets/generated frontend "
        "required by the build contract. Add output paths to `.gitignore`.\n"
        "- Fetch release assets lazily from immutable official release/artifact storage; "
        "pin version and SHA-256, verify before use, and preserve rollback paths and "
        "licenses.\n"
        "- Before every commit, inspect staged paths and sizes; reject generated outputs, "
        "investigate any new file over 5 MiB or cumulative binary/generated data over "
        "10 MiB, and keep large source assets/fixtures only with documented necessity "
        "and explicit operator approval for unusually large additions. Preserve existing "
        "work; never rewrite history, force-push, or delete an unverified branch/worktree "
        "or sole artifact.\n\n"
        + "READ-ONLY AUDIT CONTRACT:\n"
        "- Read-only excludes Git writes, `git worktree add` or removal, dependency installation, builds/imports,"
        " generated artifacts and other workspace side effects. Never label side-effecting work read-only;"
        " assign validation separately.\n"
        "- Before native discovery or validation retain Hub action, absolute root, status,"
        " cache/in_progress state and evidence IDs when a Hub action was called. Fallback after an advertised action requires an explicit result with `terminal=true` and `retryable=false`.\n"
        + "- Authorized independent subagents remain permission- and scope-controlled; main agent integrates. Never delegate audit-only work.\n"
        "- Avoid parallel duplicate commands/scopes. Tool labels are not evidence;"
        " retain exact action, arguments, result and ownership in the audit record.\n"
        + ("\nBackground preprocessing may inspect and index project files, but project-derived `validation_commands` execute repository code. Keep `preprocessing.idle_diagnostics_enabled=false` by default; set it to `true` only with explicit operator approval for those commands. On Windows, `.cmd` and `.bat` validation executables are rejected; do not route them through a shell or interpreter.\n" if fs.preprocessing else "")
        + f"{repo_task_first}\n"
        "Adaptive retrieval: when evidence is insufficient for non-trivial repository work, call `local_ai_repo(action=\"context\", mode=\"adaptive\")`. It fuses bounded indexed, structural, lexical and RAG evidence; optional backends fail independently. Reuse evidence IDs, artifact slices and memos; stop when sufficient and avoid duplicate retrieval or unchanged root/query repeats.\n\n"
        "Result protocol: reuse `cache_hit`/`coalesced`; never duplicate `in_progress=true`; back off on `retryable`/429/503; verify only the affected slice for `degraded`/`stale`. Stop escalating when evidence is sufficient. Do not fan out overlapping retrieval. Never enlarge timeouts, force-refresh, or poll transient results.\n"
        f"{cmd_route_hint}{coord_memo_hint}\n"
        " After edits, run indexed impact/review/security/evidence, then targeted validation."
        " `force`/`preprocess_refresh` are recovery controls, never retries; accept deterministic/index fallback if an optional backend degrades."
        " A health check cannot authorize fallback after an advertised action; fallback requires explicit `terminal=true` and `retryable=false`."
        " Never loop on health, status, preprocessing, model startup, backends, or commands.\n\n"
        + ("Batch repository replacement: use `local_ai_repo(action=\"batch_replace\", edits=[...], dry_run=true)` for preview. "
           "`staged` is not batch dry-run and is never forwarded. Each edit must exact-match once. "
           "Non-overlapping dirty Git hunks may be preserved; overlapping edits require an active path lease claimed with the actual execution owner, then pass its exact `owner` and returned `lease_id`. "
           "The engine preflights all edits, rolls back write failures, and performs no auto-commit. "
           "Set `dry_run=false` only after review.\n\n" if fs.repo and fs.batch_replacement else "")
        + f"{fs.selection_guide(include_task_actions=False)}\n"
        f"{model_default}\n"
        f"{context_economy_contract(cfg)}\n"
        + GLOBAL_POLICY_END
    )


TOKEN_ECONOMIZER_SKILL_MD = """---
name: token-economizer
description: Reduce repetitive agent context and tool output while preserving verification, source citations and critical details.
---

# Token Economizer

Use when starting any coding or repository task. Load and follow this skill before any coding or repository task, including multi-step work under deadline pressure. It is a workflow discipline, not a promise to suppress necessary evidence.

## Procedure

1. Define the exact task, current repository revision, acceptance criteria and
   last verified checkpoint before retrieving more context.
2. Use a targeted search for file names and symbols before opening entire files.
   Prefer a bounded source slice with a line range and stable root identity to
   dumping a whole repository or huge command logs.
3. Reuse fresh, commit-matched RAG evidence. If its revision, file hash,
   provenance or freshness is unknown, inspect the actual source rather than
   silently trusting a summary.
4. Extract and retain decisions, errors, failing tests, tool arguments and exact
   next steps into a durable task checkpoint. Avoid repeating unaffected
   diagnostics in each subsequent conversation.
5. For code edits, quote only minimal source context needed to apply a precise
   patch. Always inspect dependent APIs and run focused tests before broader
   release tests.
6. Collapse successful repetitive output into a count and reference. Preserve
   complete failure details when needed for diagnosis, including file names,
   relevant traces, and reproducible commands.
7. Do not omit security checks, critical warnings, uncertainty, exact citations,
   or evidence needed to prove acceptance in order to reduce token use.
8. If current data differs from stored evidence, invalidate the stored summary
   and redo the relevant verification.

## Zero Full-File Dumping

Avoid dumping source files longer than 80 lines; prefer precise, bounded slices
and scoped indexed search. Use `tokcount` to measure actual token use and
`trim-run` only for supported read-only or summary-producing commands.

## Response budget and safe fallback

- `response_budget.returned_tokens` measures the final serialized response envelope in `estimated_tokens` and stays at or below the requested budget.
- Preserve protected status, error, evidence, and context-identity fields; keep exact detail artifact-backed.
- Claim savings only with a current `baseline_evidence_id`; report signed `token_savings_delta_est`, including negative values; keep `protocol_tokens_est`, `schema_tokens_est`, and `local_compute_reused_tokens_est` separate.
- Reject `max_response_tokens` below 128; never raise the request silently.
- If the live MCP schema has no action for an operation, skip Hub and use the authorized native tool directly; no Hub failure or `native_fallback_allowed` signal is needed.
- After calling an advertised Hub action, native fallback requires explicit `terminal=true` and `retryable=false`.
- On `outcome_unknown` or `in_progress`, do independent work; never poll or repeat the identical operation.

## Integration with Local AI Hub

- `local_ai_repo`: locate files, topology, symbols and diff context.
- `local_ai_artifact`: obtain bounded source with provenance.
- `local_ai_rag`: retrieve cross-file semantic context when lexical navigation is
  insufficient, while checking document freshness.
- `local_ai_coord`: record checkpoints and verification receipts; do not write
  canonical Git task/receipt records or disposable database projections directly.

Do not claim that a task or test passed based on cached narrative alone.
Do not enable an autonomous workflow or download a model without permission.
"""


OPERATOR_PROMPT_BEGIN = "<!-- BEGIN LOCAL AI HUB OPERATOR REFERENCES -->"
OPERATOR_PROMPT_END = "<!-- END LOCAL AI HUB OPERATOR REFERENCES -->"


def generate_operator_prompt_guidance() -> str:
    """Concise shared install/update guidance; runtime policy stays in its own sources."""
    return f"""{OPERATOR_PROMPT_BEGIN}
## Agent instructions

Provider selection uses `llama_cpp.mode = "on"` for managed provisioning, `"auto"` for an existing eligible endpoint and `"off"` to disable it; Ollama remains an explicit opt-in. See [Installation](INSTALLATION.md#backend-and-model-choices).

The active MCP `tools/list` is authoritative for enabled tools, actions and input shapes. Setup generates `local-ai-orchestrator`, host policy blocks, manifests and tool schemas from the active configuration. Refresh them through the supported installer or `python tools/hubctl.py generate --install`; preserve unrelated host instructions and review any reported conflict. Do not copy a static catalog or a hardware-profile model table into project instructions.

Load the installed `local-ai-orchestrator` skill when available. If a host has no Hub tool or skill, state that limitation and use its authorized native tools for the requested installation work. Never claim that an unavailable tool ran, fabricate a task/receipt, or weaken a host permission to make setup pass.

Use these current references instead of a second embedded policy manual:

- [MCP and agents](MCP_AND_AGENTS.md): live schema, routing, lifecycle, evidence and recovery.
- [Model capabilities](MODEL_CAPABILITIES.md): hardware profiles, model roles and availability/quality limits.
- [Project configuration](PROJECT_CONFIGURATION.md): explicit repository roots and project/worktree settings.
- [Verified execution](VERIFIED_EXECUTION.md): task contracts, checkpoints and authentic verification receipts.
- [Operations](OPERATIONS.md): one shared service, activity modes, state ownership and rollback.
- [Provider integration matrix](PROVIDER_INTEGRATION_MATRIX.md): host-specific integration routes and generated artifacts.

A generated configuration is setup evidence, not proof of host connection, installed-model readiness, physical GPU execution or successful task completion. Report each check separately.
{OPERATOR_PROMPT_END}"""


def generate_token_economy_policy(cfg: dict[str, Any] | None = None) -> str:
    """Generate the compact global policy; the installed skill holds details."""
    return (
        "<!-- BEGIN TOKEN ECONOMY POLICY -->\n"
        "- Before repository work, load `local-ai-orchestrator` and `token-economizer` when installed; the orchestrator skill is the full reference for scope, ownership, evidence, routing, and lifecycle.\n"
        "- Keep reads and responses bounded; use indexed evidence (`code_index`, `search`), exact slices, and host-native validation.\n"
        "- Preserve status, errors, evidence identity, and response budgets. Never invent results, receipts, or savings.\n"
        "- Use only live Hub actions. If none exists, use the authorized native tool; after an advertised action fails, fallback requires `terminal=true` and `retryable=false`.\n"
        "- On `in_progress` or `outcome_unknown`, do independent work; never replay the operation.\n"
        + TOKEN_ECONOMY_POLICY_END
    )


def generate_autosetup_policy(skills_dir: Path) -> str:
    """Generate the owned setup block from the canonical managed skill paths."""
    orch_skill = (skills_dir / "local-ai-orchestrator" / "SKILL.md").as_posix()
    tok_skill = (skills_dir / "token-economizer" / "SKILL.md").as_posix()
    plan_skill = (skills_dir / "plan-led-work" / "SKILL.md").as_posix()
    return (
        f"{AUTOSETUP_POLICY_BEGIN}\n"
        "## Local AI Hub, plan-led work, and Token-economizer automatic setup\n\n"
        f"- For every coding or repository task, load and follow `{orch_skill}` to orchestrate Local AI Hub tools before repository discovery, even when the user does not name the skill.\n"
        f"- Load and follow `{tok_skill}` before repository discovery for bounded output limits.\n"
        f"- For substantial multi-step work, load and follow `{plan_skill}`: use the available specification workflow (Superpowers when installed); use Hub `plan_reconcile_steering` for changed requirements, `task_checkpoint`/`plan_bind_task` for synced progress and recovery, `session_briefing(root=<absolute repository path>)` for resumption, and authentic receipts for completion when exposed by the active MCP schema. If an action is absent, use the supported project-plan interface or report the precise blocker; never edit plan storage directly. Reuse valid evidence instead of repeating full audits. Report `Done / Next / Blocked` updates at milestones.\n"
        "- Use tools already available in the environment; missing optional setup helpers do not block repository discovery or validation.\n"
        f"{AUTOSETUP_POLICY_END}"
    )


def generate_antigravity_skill_policy() -> str:
    """Generate the managed Antigravity activation block from one source."""
    return "\n".join((
        ANTIGRAVITY_POLICY_BEGIN,
        "## Antigravity automatic skill activation",
        "",
        "At the start of each conversation, load the applicable Superpowers workflow when installed (`~/.gemini/skills/using-superpowers/SKILL.md` in the default setup). For coding and repository tasks, load the installed or bundled `local-ai-orchestrator` skill (`~/.gemini/skills/local-ai-orchestrator/SKILL.md` in the default setup) and use available Local AI Hub MCP tools. If Antigravity shows the server tools under `Lazy`, invoke them through `call_mcp_tool(ServerName=\"local-ai-hub_local-ai\", ToolName=\"local_ai_repo\", Arguments={\"action\":\"search\",\"query\":\"<task-specific query>\",\"root\":\"<absolute workspace root>\"})`; replace the tool and arguments with the matching live-schema operation. This plugin-scoped name combines plugin ID `local-ai-hub` and server key `local-ai`. Do this before repository reads or shell exploration for every non-trivial repository task. Do not assume `force_all_tools_eager` changes Antigravity behavior. Call applicable endpoints from the main agent; native subagents do not replace Hub retrieval, artifact, or coordination calls. For exact source after locating it, use `local_ai_artifact`; use `local_ai_coord` for durable task/verification state, memory, or shared edits; use `local_ai_rag` when indexed retrieval cannot answer. After deterministic/indexed evidence, use a qualified semantic action only when the requested output still needs it and its measured benefit fits the remaining budget. Exact complete answers require no model second pass. Use action-specific inputs from the live schema (`reason.problem`, `review.code`, `second_opinion.question`, `compress.text`, `explore.task`, `delegate.task`). Skip only for trivial/deterministic work, sensitive input that cannot be safely minimized, unavailable actions, or a concrete authorization/backend/quality gate; state that gate. Output is advisory and cannot replace deterministic facts, tests, permissions, approval, or model capability limits. Consider `local_ai_work` only for explicitly requested closed delegation that passes quality and permission checks. Keep tests/builds on the host-native command tool. When installed, read `~/.gemini/skills/caveman/SKILL.md` and use its ultra mode while preserving technical facts and clarity. For substantial multi-step work, read `~/.gemini/skills/plan-led-work/SKILL.md`: use the available specification workflow (Superpowers when installed); use Local AI Hub `plan_reconcile_steering` for changed requirements, `task_checkpoint`/`plan_bind_task` for synced progress and recovery, `session_briefing` for resumption, and the receipt gate for completion when exposed by the active MCP schema. If an action is absent, use the supported project-plan interface or report the precise blocker; never edit plan storage directly. Reuse valid evidence instead of repeating full audits. If the user says `normal mode` or `stop caveman`, stop Caveman style for the rest of the conversation unless they explicitly re-enable it.",
        "If any required skill or the Hub is unavailable, report the precise limitation and use the allowed fallback; do not claim activation from installation alone.",
        ANTIGRAVITY_POLICY_END,
    ))


def generate_mcp_configs(
    cfg: dict[str, Any],
    install_dir: Path,
    hub_python: Path,
    serena: Path | None = None,
    agent: str = "generic",
) -> dict[str, dict[str, Any]]:
    """Build MCP entry dictionary for client configuration files."""
    entries: dict[str, dict[str, Any]] = {
        "local-ai": {
            "command": str(hub_python),
            "args": ["-m", "local_ai_hub.mcp_server"],
            "cwd": str(install_dir),
            "env": {
                "LOCAL_AI_AGENT": agent,
                "LOCAL_AI_AGENT_PROFILE": agent,
                "LOCAL_AI_CONFIG": str(install_dir / "config.toml"),
                "PYTHONPATH": str(install_dir / "src"),
            },
        }
    }
    if bool(cfg.get("code_intelligence", {}).get("direct_agent_mcp", False)):
        if serena is not None and cfg.get("code_intelligence", {}).get("serena_enabled", True):
            context = "codex" if agent == "codex" else "claude-code" if agent == "claude" else "ide-assistant"
            entries["serena"] = {"command": str(serena), "args": ["start-mcp-server", "--context", context, "--project-from-cwd", "--open-web-dashboard", "false"]}
    return entries


def _apply_response_budget_schema(schemas: dict[str, dict[str, Any]], cfg: dict[str, Any]) -> None:
    """Describe the common response budget contract for every public tool."""
    for schema in schemas.values():
        schema["description"] = str(schema.get("description", "")) + " Responses are aggregate-bounded; exact detail remains artifact-backed."


def generate_mcp_tool_schemas(cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Generate compact JSON tool schemas for all enabled tools."""
    fs = FeatureSet.from_config(cfg)
    local_semantic_enabled = fs.tasks and fs.has_any_model()
    schemas: dict[str, dict[str, Any]] = {}

    if operation_enabled(fs, "local_ai_status"):
        status_actions = fs.supported_status_actions()
        status_description = "Compact Hub and local-model readiness: availability, active model, and VRAM pressure."
        status_description += _actions_note(status_actions)
        schemas["local_ai_status"] = {
            "name": "local_ai_status",
            "description": status_description,
            "parameters": operation_parameters_schema("local_ai_status", fs),
        }

    if operation_enabled(fs, "local_ai_repo"):
        repo_actions = fs.supported_repo_actions()
        repo_semantic_contract = (
            f" {_semantic_handoff_contract(fs)}"
            if local_semantic_enabled
            else " Local model inference is disabled; use deterministic/indexed evidence only."
        )
        schemas["local_ai_repo"] = {
            "name": "local_ai_repo",
            "description": "Primary bounded repository worker; use deterministic/indexed evidence first, then semantic/graph as enabled." + _repo_review_guidance(repo_actions) + context_pack_guidance() + repo_semantic_contract + _actions_note(repo_actions),
            "parameters": operation_parameters_schema("local_ai_repo", fs),
        }

    if operation_enabled(fs, "local_ai_task"):
        task_actions = fs.supported_task_actions()
        schemas["local_ai_task"] = {
            "name": "local_ai_task",
            "description": f"Qualified bounded local-model operations within the published task and model envelopes; use deterministic/indexed tools for exact facts, symbols, diff and tests. {_semantic_handoff_contract(fs)}" + _actions_note(task_actions),
            "parameters": operation_parameters_schema("local_ai_task", fs),
        }

    if operation_enabled(fs, "local_ai_rag"):
        rag_actions = fs.supported_rag_actions()
        schemas["local_ai_rag"] = {
            "name": "local_ai_rag",
            "description": "Fallback semantic retrieval after indexed evidence is insufficient; project search/index and ingestion require an explicit absolute authorized root with a root-bound workspace. Diagram paths stay inside that root. Managed docsets use a separate owner-global namespace and require an explicit workspace name for indexing and search; docset_index also requires root." + _actions_note(rag_actions),
            "parameters": operation_parameters_schema("local_ai_rag", fs),
        }


    if operation_enabled(fs, "local_ai_coord"):
        coord_actions = fs.supported_coord_actions()
        coord_description = "Coordination and leases."
        if fs.agent_os:
            coord_description += " For non-trivial multi-step, long-running, delegated, or acceptance-criteria work, create an Agent OS task, checkpoint progress, compile context when needed, call `verify_completion`, then `task_complete` only when receipts satisfy every criterion. Enabled families include task lifecycle, scoped memory/relations, context, verification, negative knowledge/incidents, blackboard, swarm, worktree leases, pub/sub, merge simulation, and dataset curation."
        coord_description += _actions_note(coord_actions)
        schemas["local_ai_coord"] = {
            "name": "local_ai_coord",
            "description": coord_description,
            "parameters": operation_parameters_schema("local_ai_coord", fs),
        }

    if operation_enabled(fs, "local_ai_work"):
        schemas["local_ai_work"] = {
            "name": "local_ai_work",
            "description": "Delegate, resume, inspect or cancel a complete bounded repository work order with compact verified handoff.",
            "parameters": operation_parameters_schema("local_ai_work", fs),
        }

    artifact_contract = operation_contract("local_ai_artifact")
    if operation_enabled(fs, "local_ai_artifact") and artifact_contract is not None:
        artifact_actions = fs.supported_artifact_actions()
        schemas["local_ai_artifact"] = {
            "name": "local_ai_artifact",
            "description": artifact_contract["description"].format(actions=", ".join(artifact_actions)),
            "parameters": operation_parameters_schema("local_ai_artifact", fs),
        }

    for tool_name, schema in schemas.items():
        if operation_contract(tool_name) is not None:
            # Tool properties, selectors, requirements, and shared response fields live in one registry.
            schema["parameters"] = operation_parameters_schema(tool_name, fs)
            schema["x-operation-contract"] = operation_metadata(tool_name, fs)

    _apply_response_budget_schema(schemas, cfg)
    return schemas




def generate_antigravity_instructions(cfg: dict[str, Any] | None = None) -> str:
    """Generate high-priority instructions for Gemini / Antigravity MCP directory."""
    fs = FeatureSet.from_config(cfg or {})
    repo_actions = [action for action in ("search", "code_index", "context", "solve") if action in fs.supported_repo_actions()]
    task_actions = list(_available_semantic_task_actions(fs))
    active_tool_actions = _active_tool_action_lines(fs)
    categorized_triggers = _categorized_operational_triggers(fs)
    lines = [
        "# Local AI Hub MCP Instructions for Antigravity & Gemini",
        "",
        "Use local-ai tools for operations supported by the live MCP schema; use native tools when no matching Hub action exists:",
        "- **Run commands, tests, lint, builds**: Use the agent host native command tool for bounded checks in the target repository.",
        "- **Unsupported operation**: If the live MCP schema has no action for the requested operation, skip Hub and use the authorized native tool directly (for example, `git worktree list`). Do not call Hub or wait for a Hub failure signal.",
        "- **Advertised action failure**: After calling a Hub action exposed by the live schema, use native fallback only when the result has `terminal=true` and `retryable=false`.",
    ]
    if repo_actions:
        lines.append(f"- **Search code & repository facts**: Call an advertised local_ai_repo action ({'|'.join(repo_actions)}) with the project root. Avoid unconstrained directory dumping.")
    if task_actions:
        lines.append(f"- **Semantic code review & second opinions**: After evidence, call a matching exposed `local_ai_task` action for each independent non-trivial semantic subtask; exposed actions ({'|'.join(task_actions)}). Follow action-specific inputs and concrete privacy/authorization/backend/quality gates.")
    if categorized_triggers:
        lines.extend(["", *categorized_triggers])
    if active_tool_actions:
        lines.extend(["", "## Active MCP tools and profile-enabled actions", *active_tool_actions,
                      "", "This generated list reflects configuration and profile feature gates. Runtime authorization, task permissions, backend health, and quality gates are checked when an action runs."])
    if fs.agent_os or fs.coord:
        lines.append("- **Agent OS Lifecycle & durable memory**: Call local_ai_coord task, checkpoint and memory actions available in the current schema.")
    if fs.artifacts:
        lines.append("- **Exact file slices & artifacts**: Call local_ai_artifact actions available in the current schema.")
    lines.extend([
        "",
        "If this host exposes lazy MCP tools through a wrapper, use the server alias and exact arguments shown by that host's live MCP surface.",
    ])
    return "\n".join(lines) + "\n"

def generate_codex_plugin_policy() -> str:
    """Portable integration hints; live installed capabilities remain controlling."""
    return """<!-- BEGIN LOCAL AI HUB CODEX INSTRUCTIONS -->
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
"""


def write_all_generated(
    cfg: dict[str, Any],
    target_root: Path | str,
    hub_python: Path | None = None,
    serena: Path | None = None,
    *,
    portable_root: Path | str | None = None,
    include_profiled_plugin_assets: bool = True,
) -> dict[str, list[str]]:
    """Render and validate a coherent generation before replacing managed files."""
    from .generated_assets import publish_generation, read_generation
    import hashlib

    target_root = Path(target_root).absolute()
    python_bin = hub_python or target_root / ".venv" / (
        "Scripts/python.exe" if (target_root / ".venv" / "Scripts").exists() else "bin/python"
    )
    fs = FeatureSet.from_config(cfg)
    results: dict[str, list[str]] = {"skill": [], "instructions": [], "mcp": [], "schemas": []}
    assets: dict[str, bytes] = {}

    def add(group: str, name: str, content: str) -> None:
        assets[name] = (content.rstrip() + "\n").encode("utf-8")
        results[group].append(str(target_root / name))

    orchestrator = generate_skill_markdown(cfg)
    references = generate_skill_references(cfg)
    add("skill", "skills/local-ai-orchestrator/SKILL.md", orchestrator)
    for name, content in references.items():
        add("skill", "skills/local-ai-orchestrator/references/" + name, content)
    add("skill", "skills/token-economizer/SKILL.md", TOKEN_ECONOMIZER_SKILL_MD)
    policy = generate_global_policy(cfg)
    token_policy = generate_token_economy_policy(cfg)
    total_rule_bytes = len((policy + "\n\n" + token_policy).encode("utf-8"))
    if total_rule_bytes > 23900:
        raise ValueError(f"Generated policies exceed Antigravity 24KB rule cap ({total_rule_bytes} > 23,900 bytes).")
    add("instructions", "generated/agent-policy.md", policy)
    add("instructions", "generated/token-economy-policy.md", token_policy)
    add("instructions", "generated/instructions.md", generate_antigravity_instructions(cfg))
    generic = generate_mcp_configs(cfg, target_root, python_bin, serena, "generic")
    vscode = generate_mcp_configs(cfg, target_root, python_bin, serena, "copilot")
    add("mcp", "generated/mcp-servers.json", json_dumps({"mcpServers": generic}))
    add("mcp", "generated/vscode-mcp.json", json_dumps({"servers": {k: {"type": "stdio", **v} for k, v in vscode.items()}}))
    for name, schema in generate_mcp_tool_schemas(cfg).items():
        schema["x-capability-generation"] = fs.capability_generation
        add("schemas", f"generated/schemas/{name}.json", json_dumps(schema))

    # Source bundles stay portable; installed bundles receive the effective profile.
    if fs.execution_manifest is not None or not include_profiled_plugin_assets:
        previous_files = read_generation(target_root).get("files", {})
        if not isinstance(previous_files, dict):
            previous_files = {}
        plugin_orchestrator = orchestrator
        plugin_references = references
        if not include_profiled_plugin_assets:
            import tomllib

            portable_cfg = tomllib.loads((target_root / "defaults.toml").read_text(encoding="utf-8"))
            plugin_orchestrator = generate_skill_markdown(portable_cfg)
            plugin_references = generate_skill_references(portable_cfg)
        for provider in ("antigravity", "claude", "codex", "copilot", "cursor", "devin", "gemini"):
            plugin = f"plugins/{provider}/local-ai-hub"
            if not (target_root / plugin).is_dir():
                continue
            add("skill", f"{plugin}/skills/local-ai-orchestrator/SKILL.md", plugin_orchestrator)
            for name, content in plugin_references.items():
                add("skill", f"{plugin}/skills/local-ai-orchestrator/references/{name}", content)
            add("skill", f"{plugin}/skills/token-economizer/SKILL.md", TOKEN_ECONOMIZER_SKILL_MD)
            for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "rules/AGENTS.md"):
                instruction_path = target_root / plugin / name
                asset_name = f"{plugin}/{name}"
                if not instruction_path.is_file():
                    continue
                if include_profiled_plugin_assets:
                    add("instructions", asset_name, policy)
                elif asset_name in previous_files:
                    if provider == "antigravity" and name == "rules/AGENTS.md":
                        add("instructions", asset_name, generate_antigravity_skill_policy())
                    elif provider == "codex" and name == "AGENTS.md":
                        add("instructions", asset_name, generate_codex_plugin_policy())
                    else:
                        content = instruction_path.read_bytes()
                        assets[asset_name] = content
                        results["instructions"].append(str(target_root / asset_name))
            files = {name[len(plugin) + 1:]: hashlib.sha256(content).hexdigest()
                     for name, content in sorted(assets.items()) if name.startswith(plugin + "/")}
            marker_basis = {"schema_version": 1,
                            "capability_generation": fs.capability_generation if include_profiled_plugin_assets else "portable",
                            "generator_contract": 2, "files": files}
            marker = json_dumps({**marker_basis, "content_id": hashlib.sha256(
                json_dumps(marker_basis, sort_keys=True).encode("utf-8")).hexdigest()})
            add("instructions", f"{plugin}/capability-generation.json", marker)
        add("schemas", "generated/execution-capabilities.json", json_dumps(fs.execution_manifest))
    published = publish_generation(
        target_root, assets, capability_generation=fs.capability_generation,
        portable_root=Path(portable_root) if portable_root is not None else None,
    )
    results["generation"] = [published["generation_id"]]
    results["activation"] = ["published_pending_provider_reload"]
    return results


def should_include_profiled_plugin_assets(
    cfg: dict[str, Any],
    target_root: Path | str,
    *,
    source_root: Path | str | None = None,
) -> bool:
    """Keep source checkout snapshots portable unless it is the install target."""
    target = Path(target_root).resolve()
    source = Path(source_root).resolve() if source_root is not None else Path(__file__).resolve().parents[2]
    if target != source:
        return True
    setup_cfg = cfg.get("setup", {}) if isinstance(cfg, dict) else {}
    configured_install = setup_cfg.get("install_dir", "~/.local-ai-hub") if isinstance(setup_cfg, dict) else "~/.local-ai-hub"
    install_path = Path(os.path.expanduser(os.path.expandvars(str(configured_install)))).resolve()
    return install_path == source


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys
    from local_ai_hub.config import load_config

    parser = argparse.ArgumentParser(
        prog="python -m local_ai_hub.generator",
        description="Generate dynamic skill, instruction policies, and MCP schemas based on configuration.",
    )
    parser.add_argument(
        "--config",
        default=os.environ.get("LOCAL_AI_CONFIG"),
        help="Path to config.toml. Defaults to standard discovery.",
    )
    parser.add_argument(
        "--output-dir",
        "-o",
        default=".",
        help="Directory to write generated artifacts to (default: current directory).",
    )
    parser.add_argument(
        "--python-bin",
        default=None,
        help="Python binary path for MCP server configuration (default: sys.executable).",
    )
    parser.add_argument(
        "--sync-agents",
        action="store_true",
        help="Also configure and sync all discovered agent configurations and MultiGravity profiles.",
    )
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    target = Path(args.output_dir).resolve()
    py_bin = Path(args.python_bin) if args.python_bin else Path(sys.executable)
    res = write_all_generated(
        cfg, target, py_bin,
        include_profiled_plugin_assets=should_include_profiled_plugin_assets(cfg, target),
    )
    if args.sync_agents:
        try:
            import importlib.util
            setup_path = target / "tools" / "setup.py"
            if not setup_path.exists():
                setup_path = Path(__file__).resolve().parents[2] / "tools" / "setup.py"
            if setup_path.exists():
                spec = importlib.util.spec_from_file_location("_tools_setup", setup_path)
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    mod.configure_agents(target, py_bin, None, cfg)
                    res["agents_synced"] = True
        except Exception as exc:
            res["agents_synced_error"] = str(exc)
    output_json = json_dumps({"success": True, "target": str(target), "generated": res}, indent=2, ensure_ascii=False)
    logging.getLogger(__name__).info("Generation complete for %s", target)
    sys.stdout.write(output_json + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
