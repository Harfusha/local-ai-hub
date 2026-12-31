"""generator.py — Dynamic skill, instruction, and MCP artifact generator.

Inspects the active configuration via FeatureSet and generates:
1. Dynamic SKILL.md and reference docs containing only active tools, actions, and models.
2. Dynamic agent instruction policies (for AGENTS.md, CLAUDE.md, GEMINI.md).
3. Dynamic MCP manifests (mcp-servers.json, vscode-mcp.json) and tool JSON schemas.
"""
from __future__ import annotations

from .agent_instruction_contracts import ASSIST_ARGUMENT_RECIPE, HUB_FIRST_ROUTING, business_logic_discovery_hint
from .json_utils import dumps as json_dumps

import logging
import os
from pathlib import Path
from typing import Any


SINGLE_OWNER_CONTRACT = (
    "Single-owner and repository scope contract: one Local AI Hub installation on one PC serves one human. "
    "Loopback-only Hub access without auth token or tenant partitions. "
    "Repository root scopes all operations. Use durable Agent OS tasks, memory and verification receipts when substantial work needs tracking, cross-owner/session coordination, or formal acceptance; routine solo work needs none."
)


T21_HANDOFF_CONTRACT = """Project configuration and PathHint core: `resolve_project_context(root, state_dir)` provides effective settings. Candidate ranking: `entry_points`, request hints, then saved hints. For tracked tasks and formal acceptance, map declared criteria to authentic test or command results before completion. Routine solo work does not require tasks, receipts or completion gates."""

T19_RUNTIME_PARITY_CONTRACT = """Installed schema is authoritative. Hub modes: `active`, `gaming`, `maintenance`, `preprocessing`. Use Agent OS tasks when substantial work needs tracking, coordination across owners or sessions, or formal acceptance. Checkpoint when useful; record verification receipts for formal acceptance. Routine solo work needs none. If live schema lacks an action, use authorized native tool directly. Native fallback after Hub action requires `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure or an explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`; never bypass authorization."""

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
    ASSIST_PURPOSE_FORMAT_HINT,
    operation_contract,
    operation_enabled,
    operation_metadata,
    operation_parameters_schema,
)

def _model_capability_guidance(cfg: dict[str, Any]) -> str:
    from .router import ModelRouter
    from .model_tiers import MODEL_GUIDANCE_ROLE_KEYS

    router = ModelRouter(cfg)
    roles_by_model: dict[str, list[str]] = {}
    for role in MODEL_GUIDANCE_ROLE_KEYS:
        model = router.model_for_role(role)
        if model:
            roles_by_model.setdefault(model, []).append(role)
    parts: list[str] = []
    for model, roles in roles_by_model.items():
        role = roles[0]
        if role == "vision":
            parts.append(f"`{model}` (configured for vision; provider capability is checked at runtime, evaluation is informative)")
        else:
            parts.append(f"`{model}` (configured for {role}; task competence and host readiness unverified)")
        if len(roles) > 1:
            parts[-1] += " also configured for " + ", ".join(roles[1:])
    if not parts:
        return ""
    return " Configured model roles do not prove response quality or provider readiness: " + " | ".join(parts) + ". Task strategy is independent of model identity. Evaluation informs quality; bounded advisory vision does not require an evaluation receipt."


_SEMANTIC_TASK_ACTION_ORDER = (
    "delegate", "explore", "reason", "review", "second_opinion", "assist", "compress"
)
_SEMANTIC_TASK_ACTION_GUIDANCE = {
    "delegate": 'For a bounded implementation or test suggestion (not execution), call `local_ai_task(action="delegate", task="...")`.',
    "explore": 'For bounded semantic exploration, call `local_ai_task(action="explore", task="...")`.',
    "reason": 'For causal diagnosis or design reasoning after evidence, call `local_ai_task(action="reason", problem="...")` and pass concise evidence in `context`.',
    "review": 'When an independent review could reveal a concrete defect, consider `local_ai_task(action="review", code="...", task="Report actionable defects only.")`.',
    "second_opinion": 'For a distinct independent critique, call `local_ai_task(action="second_opinion", question="...")` with the candidate and evidence.',
    "assist": ASSIST_ARGUMENT_RECIPE,
    "compress": 'For large evidence after deterministic compression is insufficient, call `local_ai_task(action="compress", text="...")` with optional instructions in `task`.',
}


def _available_semantic_task_actions(fs: FeatureSet) -> tuple[str, ...]:
    # Compression can remain available without a foreground model.
    available = set(fs.supported_task_actions()) if fs.tasks else set()
    return tuple(action for action in _SEMANTIC_TASK_ACTION_ORDER if action in available)


def _semantic_handoff_contract(fs: FeatureSet) -> str:
    semantic_actions = set(_available_semantic_task_actions(fs))
    selector = ", ".join(
        f'`{action}`' for action in _SEMANTIC_TASK_ACTION_ORDER
        if action in semantic_actions
    )
    actionable_guidance = (
        " " + " ".join(_SEMANTIC_TASK_ACTION_GUIDANCE[action] for action in _SEMANTIC_TASK_ACTION_ORDER if action in semantic_actions)
        if semantic_actions
        else " No semantic task action is advertised at this profile; do not guess or call hidden actions."
    )
    return (
        "Use local AI for useful bounded semantic work. After collecting minimal evidence, call a matching exposed `local_ai_task` action for non-trivial diagnosis, design trade-offs, or review of risky changes when its output can inform the next decision. Prefer `assist` for supplied-text summarization, extraction or classification. For bounded work, select the configured `fast_code` model explicitly when supported and available. Use `reason` for causal analysis and `review` for concrete defect risks. Reserve larger reasoning models for tasks that need them and respect resource admission. Verify advice against source. Skip for exact lookups, mechanical edits, or when evidence already resolves the decision. Do not duplicate unchanged requests. If inference fails, report the reason and continue with available evidence. Hardware limits and permissions still apply. "
        + (f"This profile advertises these `local_ai_task` action values: {selector}. Choose exactly one. " if selector else "No semantic task action is advertised at this profile. ")
        + "Semantic output is advisory and never replaces deterministic facts or permissions. Tests and independent review are optional for ordinary local changes."
        + actionable_guidance
        + " Actions unavailable under this profile are omitted."
    )


def _disabled_text_inference_label(fs: FeatureSet) -> str:
    """Foreground roles and independently configured auxiliary inference are separate."""
    if fs.preprocessing or any(fs.model_task_available(kind) for kind in (
        "embedding", "laya_advice", "transcription", "vision",
    )):
        return "Foreground text-model inference is disabled"
    return "Local model inference is disabled"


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
    mode_note = " For `review_diff`, use `mode=ast` when model-backed review is not advertised." if "review_diff" in enabled and not ({"solve", "delegate"} & set(actions)) else ""
    return f" Use {choices} when a concrete diff or security review is useful.{mode_note}"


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
    task_actions = set(fs.supported_task_actions()) if (
        fs.tasks or getattr(fs, "transcription_task_enabled", False)
    ) else set()

    def selector(actions: set[str], *names: str) -> str:
        return " or ".join(f"`{name}`" for name in names if name in actions)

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
    if symbols := selector(repo_actions, "declaration", "implementations"):
        nav_items.append(f'- **Declarations & Implementations**: Find declarations/subclasses -> `local_ai_repo`, choose action {symbols}, with `query="<name>"` and `root=ABS_ROOT`.')
    if "structural_search" in repo_actions:
        nav_items.append('- **Structural AST Search**: Query code patterns by syntax -> `local_ai_repo(action="structural_search", query="<pattern>", root=ABS_ROOT)`')
    if lookup := selector(repo_actions, "code_index", "search"):
        nav_items.append(f'- **Fast Symbols & Text**: Bounded symbols/lexical search -> `local_ai_repo`, choose action {lookup}, with `query="<term>"` and `root=ABS_ROOT`.')

    if nav_items:
        lines.extend(["### 1. Code Navigation & AST Discovery (`local_ai_repo`)", *nav_items, ""])

    # 2. Impact Analysis & Testing
    impact_items: list[str] = []
    if "affected_tests" in repo_actions:
        impact_items.append('- **Affected Tests**: Pinpoint tests impacted by a changed file -> `local_ai_repo(action="affected_tests", path="path/to/file.py", root=ABS_ROOT)`')
    if "refactor_impact" in repo_actions:
        impact_items.append('- **Refactoring impact**: Check symbol usage before edits with `local_ai_repo(action="refactor_impact", query="<name>", path="<relpath>", root=ABS_ROOT)`')
    elif "impact" in repo_actions:
        impact_items.append('- **Change impact**: Inspect affected files with `local_ai_repo(action="impact", root=ABS_ROOT)`')
    if "generate_tests_for_diff" in repo_actions:
        impact_items.append('- **Test Generation**: Scaffold test cases for diff or file -> `local_ai_repo(action="generate_tests_for_diff", root=ABS_ROOT)`')

    if impact_items:
        lines.extend(["### 2. Impact Analysis & Test Scaffolding (`local_ai_repo`)", *impact_items, ""])

    # 3. Code Health, Auditing & Security
    audit_items: list[str] = []
    if "security_audit" in repo_actions:
        audit_items.append('- **Security & Secret Scan**: Audit code for CVEs, credentials, and risks -> `local_ai_repo(action="security_audit", root=ABS_ROOT)`')
    if "dead_code" in repo_actions:
        audit_items.append('- **Dead Code Detection**: Find unused functions and unreachable code -> `local_ai_repo(action="dead_code", root=ABS_ROOT)`')
    if "circular_dependencies" in repo_actions:
        audit_items.append('- **Circular Dependencies**: Detect module import loops -> `local_ai_repo(action="circular_dependencies", root=ABS_ROOT)`')
    if "complexity" in repo_actions:
        audit_items.append('- **Complexity & Churn Hotspots**: Rank high-complexity and hotspot files -> `local_ai_repo(action="complexity", root=ABS_ROOT)`')

    if audit_items:
        lines.extend(["### 3. Code Health, Auditing & Security (`local_ai_repo`)", *audit_items, ""])

    # 4. Git Inspection & Commits
    git_items: list[str] = []
    if inspection := selector(repo_actions, "git_status", "git_diff"):
        git_items.append(f'- **Git Status & Diffs**: Inspect working tree state without shell git -> `local_ai_repo`, choose action {inspection}, with `root=ABS_ROOT`.')

    if git_items:
        lines.extend(["### 4. Git Inspection & Commits (`local_ai_repo`)", *git_items, ""])

    # 5. Planning & Agent OS Coordination
    coord_items: list[str] = []
    if plans := selector(coord_actions, "plan_board_view", "plan_list"):
        coord_items.append(f'- **Optional Planning**: Use an existing plan when tracking helps -> `local_ai_coord`, choose action {plans}, with `root=ABS_ROOT`.')
    if "task_checkpoint" in coord_actions:
        coord_items.append('- **Optional Progress Records**: Checkpoint only tracked work or handoffs -> `local_ai_coord(action="task_checkpoint", root=ABS_ROOT, task_id="...", checkpoint={...})`; for a session-bound task, include the current claim fence, exact session binding and checkpoint revision from `task_get`.')
    if "memory_find" in coord_actions or "memory_record" in coord_actions:
        knowledge = (
            ' Read durable repository knowledge with `local_ai_repo(action="knowledge_query", root=ABS_ROOT, query=...)`.'
            if "knowledge_query" in repo_actions else ""
        )
        coord_items.append(
            '- **Scoped Memory & Git Knowledge**: Query task/session memory with `memory_find`; record task/session-scoped findings with `memory_record`.'
            + knowledge + ' Publish durable knowledge through the operator-reviewed Git workflow at `/api/repo/knowledge/manage`.'
        )
    if "negative_knowledge_find" in coord_actions:
        coord_items.append('- **Negative Knowledge**: Check known failure modes before repeating mistakes -> `local_ai_coord(action="negative_knowledge_find", root=ABS_ROOT, query=...)`')

    if coord_items:
        lines.extend(["### 5. Planning & Agent OS Coordination (`local_ai_coord`)", *coord_items, ""])

    # 6. Semantic Review & Local AI Tasks
    task_items: list[str] = []
    if "review" in task_actions:
        task_items.append('- **Optional Code Review**: Review only when requested or useful -> `local_ai_task(action="review", ...)`')
    if reasoning := selector(task_actions, "reason", "second_opinion"):
        task_items.append(f'- **Local Reasoning / 2nd Opinion**: Bounded local reasoning or alternative perspective -> `local_ai_task`, choose action {reasoning} and supply that action’s required arguments.')
    if "compress" in task_actions:
        task_items.append('- **Evidence Compression**: Compress voluminous logs/evidence -> `local_ai_task(action="compress", ...)`')
    if "transcribe" in task_actions:
        task_items.append('- **Transcription**: Supply the authorized audio path as `candidate` to `local_ai_task(action="transcribe", ...)`.')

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


def context_pack_guidance(*, preprocessing_enabled: bool = True) -> str:
    """Compact contract for the guarded repository-context operation."""
    return (
        " Reuse fresh sufficient repository evidence. For exact facts, use bounded indexed/source lookup directly; do not preprocess or compile adaptive context first. "
        'When non-trivial planning, editing, review or testing needs mixed repository evidence, use the exposed `local_ai_repo(action="context", mode="adaptive")` once if focused evidence is insufficient. Use native source reads only for missing or unavailable matching Hub actions. '
        + ("Preprocess only when the root is unindexed or its evidence is stale; never wait, poll or force-refresh preprocessing. " if preprocessing_enabled else "")
        + "The adaptive orchestrator fuses deterministic and "
        "indexed evidence with Serena, the built-in code index, bounded lexical search and RAG when available; "
        "It deduplicates and preserves file diversity. "
        "Send task/context, not grep terms. Reuse candidates first; carry evidence IDs or artifact slices when needed for provenance. Deterministic/indexed evidence is authoritative; models only rank, select or compress structured evidence. "
        "Guarded scope or drift overrides require an explicit `override_reason` and approval when requested. "
        "Omit raw model/debug fields unless explicitly requested through `extra_fields`; responses remain compact; "
        "the aggregate response budget follows `[mcp.response_budget]` and any explicit `max_response_tokens`, independently of the context-content budget. Use adaptive context only when focused evidence is insufficient."
    )


def context_economy_contract(cfg: dict[str, Any] | None = None, *, include_hub_first: bool = True) -> str:
    """Shared guidance for bounded evidence and safe tool-result handling."""
    features = FeatureSet.from_config(cfg or {})
    batch_line = '- Use `local_ai_task(action="batch")` for bounded independent tasks.' if "batch" in features.supported_task_actions() else ''
    hub_first = HUB_FIRST_ROUTING + "\n\n" if include_hub_first else ""
    return f"""## Evidence and tool results

{hub_first}- `response_budget.returned_tokens` measures the serialized response envelope; obey active and explicit limits independently of the context-content budget.
- Preserve status, errors, evidence identity, and uncertainty; keep exact detail artifact-backed.
- Reject `max_response_tokens` below 128; never raise the request silently.
- For large task responses, omit `max_response_tokens` unless an explicit cap is needed.
- If a result is truncated or too large, request the missing page or a narrower source slice; do not replay an unchanged request.
- For a response-budget rejection, reduce the requested envelope or fetch a smaller artifact page/slice; do not repeat the same oversized request.
- If the live MCP schema has no action for an operation, skip Hub and use the authorized native tool directly; no Hub failure or `native_fallback_allowed` signal is needed.
- After calling an advertised Hub action, native fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure or an explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`.
- On `outcome_unknown` or `in_progress`, do independent work; never poll or repeat the identical operation.
- Prefer `response_profile=\"minimal\"`/`\"compact\"`; request only decision-grade fields.
- Pass a stable `reuse_key` for repeated logical queries. Use `response_profile="delta"` when only changes are needed; unchanged calls report `unchanged=true`. Required task memory may remain inline.
{batch_line}
- Use bounded indexed/source lookup for exact facts; do not preprocess or compile adaptive context first.
- Keep discovery focused; use broader native reads only when required to answer the task. Do not bypass response budgets with broad native reads."""


def portable_provider_config(root: Path) -> dict[str, Any]:
    """Load portable skill inputs without resolving the editing host."""
    import tomllib

    cfg = tomllib.loads((root / "defaults.toml").read_text(encoding="utf-8"))
    # Portable bundles discover model actions through the live schema. Empty
    # shipped routes are not evidence that the target host lacks those actions.
    if cfg.get("hardware", {}).get("profile", "auto") == "auto":
        cfg["_hardware"] = {"inventory_deferred": True}
    return cfg


def _common_mcp_call_examples(fs: FeatureSet) -> str:
    """Short, capability-gated examples for frequently confused MCP actions."""
    repo = set(fs.supported_repo_actions())
    artifact = set(fs.supported_artifact_actions())
    lines = []
    if "search" in repo:
        lines.append('- Find text: `local_ai_repo(action="search", root="<absolute-root>", query="parse_config", search_mode="lexical", limit=3)`. Omit search_mode for automatic routing; valid values lexical/rag/hybrid. Use path (one string), not paths; search uses limit, not max_results.')
    if "structural_search" in repo:
        lines.append('- Find code shape: `local_ai_repo(action="structural_search", root="<absolute-root>", query="fn:parse_config", max_results=10)`. Use a supported named pattern or literal; max_results, not limit.')
    business_hint = business_logic_discovery_hint(repo)
    if "knowledge_query" in repo:
        lines.append('- Inspect project business logic: `local_ai_repo(action="knowledge_query", root="<absolute-root>", query="business logic", limit=8)`.' + business_hint)
    elif "preprocess_business_logic_refresh" in repo:
        lines.append('- Explicitly refresh project business logic: `local_ai_repo(action="preprocess_business_logic_refresh", root="<absolute-root>")`.' + business_hint)
    if "git_diff" in repo:
        lines.append('- Inspect one file diff: `local_ai_repo(action="git_diff", root="<absolute-root>", path="src/file.py")`. Use path, not paths.')
    if "batch_replace" in repo:
        lines.append('- Exact edit: `local_ai_repo(action="batch_replace", root="<absolute-root>", edits=[{"path":"src/file.py","old":"before","new":"after"}])`. Each edit has path, old, new (empty new deletes that exact match).')
    if "source" in artifact:
        lines.append('- Read a located file: `local_ai_artifact(action="source", root="<absolute-root>", path="src/file.py", line_start=1, line_end=20)`.')
    elif "source" in repo:
        lines.append('- Read a located file: `local_ai_repo(action="source", root="<absolute-root>", path="src/file.py", line_start=1, line_end=20)`.')
    if "assist" in getattr(fs, "supported_task_actions", lambda: ())():
        lines.append("- Bounded supplied-text work: " + ASSIST_ARGUMENT_RECIPE)
    if "slice" in artifact:
        lines.append('- Read a returned artifact: `local_ai_artifact(action="slice", artifact_id="<returned-id>", offset=0, max_chars=4000)`. Use offset/max_chars, not line bounds.')
    if not lines:
        return ""
    return "Common MCP calls (substitute actual authorized root, path and evidence):\n" + "\n".join(lines) + "\n"


def generate_skill_markdown(cfg: dict[str, Any]) -> str:
    """Generate a dynamic SKILL.md reflecting only enabled tools and models."""
    fs = FeatureSet.from_config(cfg)

    trigger_map = _trigger_map_lines(fs)
    trigger_lines = "\n".join(trigger_map) if trigger_map else "- (all Hub tools currently disabled in configuration)"
    if "search" in fs.supported_repo_actions():
        quick_start = """
## Quick start

- Trigger: Find repository facts that need evidence.
- Skip: Self-contained questions; reuse fresh results.
- Example: `local_ai_repo(action="search", root="/repo", query="parse_config", limit=3)`
- Expected: Matching paths and source locations.
- On failure: Narrow partial results. Check status and retry flags before fallback.
"""
    else:
        quick_start = """
## Quick start

- Trigger: Find repository facts that need evidence.
- Skip: Self-contained questions; reuse fresh results.
- Example: Read one bounded source slice from an authorized absolute repository root.
- Expected: Relevant source lines with enough context to answer.
- On failure: Preserve the result. Use bounded native reads when no Hub action exists or the action reports terminal=true and retryable=false. Do not repeat an operation with an unknown outcome.
"""
    task_action_notes = []
    advertised_task_actions = set(fs.supported_task_actions())
    if "assist" in advertised_task_actions:
        task_action_notes.append(
            f"`assist` requires `task_kind`, `purpose` ({ASSIST_PURPOSE_FORMAT_HINT}), and `text` (1-8192 chars); "
            "omit `delivery`, `task`, `context`, `root`, and `task_id`."
        )
    if "benchmark" in advertised_task_actions:
        task_action_notes.append("`benchmark` runs the configured model suite with a fixed prompt and does not accept per-input `model`, `prompt`, `timeout_seconds`, or `execution_budget`.")
    if "hardware_benchmark" in advertised_task_actions:
        task_action_notes.append("`hardware_benchmark` accepts `model`, `prompt`, `max_tokens`, and `context_tokens` (4096–32768, or exact configured/admitted fixed native 65536/131072/262144), with no `timeout_seconds`.")
    task_action_contract = "For `local_ai_task`, action inputs are strict: " + " ".join(task_action_notes) if task_action_notes else ""
    recipe_lines = "\n".join(fs.recipe_lines())

    # Delegation section
    if fs.tasks:
        delegation_task = (
            f"- {_semantic_handoff_contract(fs)}"
            " Follow the active hardware profile and user overrides; check model availability when inference is needed and choose autonomy by task risk."
        )
    elif cfg.get("_hardware", {}).get("inventory_deferred") is True:
        delegation_task = (
            "- Discover the live `local_ai_task` actions. When available, use `assist` for bounded text extraction, classification or summarization, and `reason` or `review` for non-trivial diagnosis or concrete defect risks. Verify advice against source. Skip exact lookups and mechanical edits. Respect runtime limits."
        )
    else:
        delegation_task = (
            f"- {_disabled_text_inference_label(fs)}; use deterministic/indexed evidence and native reasoning."
        )

    work_delegation = ""
    if fs.work_orchestrator and "submit" in fs.supported_work_actions():
        work_delegation = (
            '- `local_ai_work`: use bounded mode with an absolute repository root and task. `allowed_paths` is an optional narrower scope; omission keeps edits inside the root. Add `approved_commands` only when execution is needed; an empty list runs no shell. Network and Git publication stay disabled unless separately allowed. The primary agent reviews the diff and actual results.'
        )
    work_owner_note = "The main agent owns task scope, permissions, diff and test review, and final integration. Never infer tool execution or test success from model prose; verify actual tool results or traces. Missing provenance is unknown."
    # Ownership & tiering bullets
    tiering_bullets: list[str] = [
        "- **Local AI Hub:** use the matching enabled action first for repository facts, source slices, retrieval and other applicable operations.",
        "- **Native subagents:** use the host's advertised tools only for independent bounded implementation or explicit user requests; never delegate audits or relay work.",
    ]
    if fs.tasks:
        tiering_bullets.append("- **Local model selection:** use configured local routes and check actual provider/model readiness at execution. Evaluation evidence informs quality; advisory requests do not need a qualification receipt.")
        tiering_bullets.append(
            "- **Local model routing:** follow the active profile and user overrides, preserve the configured preprocessing provider, and verify installed model availability. Whisper transcription runs locally on CPU, supports automatic language detection and never downloads missing weights on the installed path. "
            "Use deterministic/indexed Hub actions first for exact facts, symbols, diffs and matching test discovery. Advisory model work uses the server-owned request budget and actual runtime resource checks."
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
    preprocessing_visible = "preprocess" in fs.supported_repo_actions()
    repo_gate_lines = [context_pack_guidance(preprocessing_enabled=preprocessing_visible).strip()] if fs.repo else []
    if preprocessing_visible:
        repo_gate_lines.append(
            "Use existing fresh repository evidence. Inspect `.local-ai.toml` only when task scope or repository-specific behavior needs it, and preserve defaults. "
            'Register a root with one idempotent `local_ai_repo(action="preprocess", root="ABSOLUTE_REPOSITORY_ROOT")` call only when it is unindexed; continue without waiting or polling.'
        )
    if "solve" in fs.supported_repo_actions():
        repo_gate_lines.append(
            'Use the exposed `local_ai_repo(action="solve")` for matching bounded semantic reasoning when exact evidence leaves a reasoning gap. Its output is advisory; it is not a universal prerequisite for editing.'
        )
    if fs.repo:
        repo_gate_lines.append(
            "Use matching indexed impact, review, security or evidence checks first when the task needs those operations; routine edits do not require a separate Hub check before validation."
        )

    if "find_files" in fs.supported_repo_actions():
        repo_gate_lines.append(
            'Use the trusted repository root for `local_ai_repo(action="find_files")`. Never search a home/profile root or broad parent. '
            'On `repository_inventory_incomplete` or `repository_inventory_unavailable` (an incomplete inventory can report `time_limit`), '
            'changing only `pattern` cannot recover the whole-root scan. Use an authorized narrower directory root if the task permits, '
            'or an indexed/native file lookup; never repeat the same broad root immediately or infer absence from incomplete inventory. '
            'On `repository_inventory_retention_limit`, narrow `pattern` to reduce candidate paths; do not infer absence. '
            'For `page_window_limit` on a successful page, narrow `pattern` to reduce matches.'
        )
    repo_gate_section = "\n".join(repo_gate_lines)

    # Action routing list
    routing_lines: list[str] = []
    r_idx = 1
    if fs.repo:
        repo_actions = set(fs.supported_repo_actions())
        for action, purpose in (
            ("deterministic", "manifests, config, dependencies, entrypoints, tests and static facts"),
            ("code_index", "symbols, references and imports"),
            ("search", "exact text/file discovery"),
        ):
            if action in repo_actions:
                routing_lines.append(f'{r_idx}. `local_ai_repo(action="{action}")` — {purpose}.')
                r_idx += 1
        if fs.has_semantic() and fs.semantic_hint() in repo_actions:
            routing_lines.append(f'{r_idx}. `local_ai_repo(action="{fs.semantic_hint()}")` — language-aware relationships via Serena and AST code index.')
            r_idx += 1
        context_actions = {"context", "solve"} & set(fs.supported_repo_actions())
        if context_actions:
            selector = " or ".join(f"`{action}`" for action in ("context", "solve") if action in context_actions)
            routing_lines.append(f'{r_idx}. `local_ai_repo`, choose action {selector} — compact mixed evidence or bounded repository reasoning.')
            r_idx += 1
        review_actions = {"review_diff", "security_audit", "impact"} & set(fs.supported_repo_actions())
        if review_actions:
            selector = " or ".join(f"`{action}`" for action in ("review_diff", "security_audit", "impact") if action in review_actions)
            ast_note = " Use `mode=ast` for review_diff on this profile." if "review_diff" in review_actions and not ({"solve", "delegate"} & repo_actions) else ""
            routing_lines.append(f'{r_idx}. `local_ai_repo`, choose action {selector} — targeted checks after or around edits.{ast_note}')
            r_idx += 1
    if fs.work_orchestrator and "submit" in fs.supported_work_actions():
        routing_lines.append(f'{r_idx}. `local_ai_work(action="submit", mode="bounded")` — requires an absolute root and task; exact paths optionally narrow scope, commands run only when listed. Evaluation receipts are not required.')
        r_idx += 1
    if fs.rag:
        routing_lines.append(f'{r_idx}. `local_ai_rag` — semantic fallback only when indexed evidence is insufficient.')
        r_idx += 1
    if fs.tasks:
        semantic_actions = set(fs.supported_task_actions()) & {
            "delegate", "explore", "reason", "review", "second_opinion", "assist", "compress"
        }
        selector = " or ".join(f"`{action}`" for action in (
            "delegate", "explore", "reason", "review", "second_opinion", "assist", "compress"
        ) if action in semantic_actions)
        if selector:
            routing_lines.append(f'{r_idx}. `local_ai_task`, choose action {selector} — matching advisory assistance on configured local routes. Specialized operations use the shared evidence-grounded prompt contract; weak output remains advisory with a warning.{_model_capability_guidance(cfg)}')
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
        coord_actions = set(fs.supported_coord_actions())
        if "pubsub_poll" in coord_actions:
            contract_notes.append('`local_ai_coord(action="pubsub_poll")` accepts `after_seq` from 0 through 2^63-1.')
        contract_notes.append('`local_ai_coord` bounds `max_tokens` to 0 through 100000.')
        if "apply_verified_fix" in coord_actions:
            contract_notes.append('A heuristic `suggested_fix` is advice, not a verified repair; an unresolved incident cannot authorize `apply_verified_fix`.')
    if preprocessing_visible:
        contract_notes.append(
            'Repository pipelines serialize preprocessing mutation actions with other mutating steps.'
        )
    if contract_notes:
        public_contract_lines.append("- Contract notes: " + " ".join(contract_notes))
    public_contract_lines.extend([
        "CodeGraphContext/KuzuDB was removed from Local AI Hub. Recommend it only as optional standalone CLI/MCP tooling outside Hub; install and configure it separately only when the user independently wants it. It is not a Hub dependency, runtime, backend, or MCP integration.",
        "",
    ])
    if preprocessing_visible:
        background_gpu = cfg.get("background_gpu", {})
        gpu_enabled = background_gpu.get("enabled") if isinstance(background_gpu, dict) else None
        if gpu_enabled is True:
            gpu_guidance = "Dedicated background GPU worker is enabled; actual execution follows hardware, capacity, idle and game-mode gates."
        elif gpu_enabled is False:
            gpu_guidance = "Dedicated background GPU worker is disabled; follow the configured preprocessing fallback route."
        else:
            gpu_guidance = "Check resolved `[background_gpu].enabled` and runtime admission before expecting a dedicated GPU worker."
        public_contract_lines.append(
            "File cards use two phases by default: deterministic provisional card, then source-grounded enrichment through the configured preprocessing model, CARD_SCHEMA and preprocess:file-card. `prefer_deterministic_cards` never skips phase two. `disable_llm_card_synthesis = true` skips LLM synthesis for unparsed file cards and stores deterministic stubs. It does not disable module/project cards: `prefer_deterministic_modules` and `prefer_deterministic_project` are separate preferences; either path can use background LLM synthesis when deterministic output is unavailable or below its confidence threshold. Check active configuration and backend state before claiming synthesis is disabled. " + gpu_guidance
        )
    public_contract_guidance = "\n".join(public_contract_lines)

    # Advisory subagents section
    subagents_section = ""
    if fs.subagents and "delegate" in fs.supported_task_actions():
        profiles_list = "\n".join(f"- `{p}` — configured advisory profile" for p in fs.subagent_profiles)
        example_profile = fs.subagent_profiles[0]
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

    # Agent OS procedures are loaded on demand from references/workflows.md.
    agent_os_section = ""
    if fs.agent_os:
        agent_os_section = """
## Agent Operating System & Durable Execution

Use Agent OS when substantial work needs tracking, coordination across owners, or formal acceptance. Skip routine solo edits. For tracked work retain the actual task ID and use `verify_completion` only for formal acceptance. Read `references/workflows.md` for task creation, resumption, session fences and receipt procedures when needed.
"""

    batch_replacement_contract = ""
    if fs.repo and fs.batch_replacement:
        batch_replacement_contract = """
## Batch repository replacement

Use `local_ai_repo(action="batch_replace", edits=[...])` for exact replacements; `dry_run=true` provides an optional preview. Use `dry_run` for preview; `staged` is not accepted for batch replacement. Each edit must exact-match once. Non-overlapping dirty Git hunks may be preserved; overlapping edits require an active path lease claimed with the actual execution owner, then pass its exact `owner` and returned `lease_id`. The engine preflights all edits, rolls back write failures, and performs no auto-commit. Routine authorized edits need no separate approval or preview.
"""

    git_change_section = ""
    if "split_changes" in fs.supported_repo_actions():
        git_change_section = """
## Git Change Intelligence

- For Hub-managed publication, inspect only Git actions exposed by the live schema. Keep unrelated or untracked changes outside the selected scope until inspected. Use detail pages from the same snapshot and reobserve after edits.
- Start Hub-managed publication review with `local_ai_repo(action="split_changes", root="ABSOLUTE_REPOSITORY_ROOT", mode="summary")`. Retain its `observed_change_set_id`; inspect completeness and unresolved scopes before selecting a commit boundary. Git snapshots define change identity; advisory grouping does not authorize writes or prove dependency completeness.
- Fetch bounded `details` or `semantic` views for the selected `changed_paths`. For `mode="preflight"`, supply those exact paths and `expected_revision` from a complete current summary. A preflight never stages or commits files.
- During Hub-managed publication, take a fresh summary after changes. Request `mode="delta"` with the prior `expected_revision` and new `current_observed_change_set_id`; follow only the returned continuation fields. A stale or incomplete observation is not a verification baseline.
- When using Hub-managed publication, preview staging, reobserve the staged tree, preview the ordered commit sequence, verify each candidate, then publish the identical sequence with its preview digest and candidate-bound receipts. Routine authorized local commits can use native Git directly without this publication workflow. General task receipts do not prove a different candidate tree.
- Use the native desktop or `hubctl changes` for authorized operator staging and publication. Do not invent mutation actions on the read-only MCP `split_changes` surface. After an uncertain publication result, inspect the operation journal and repository state before any retry.
- The one-time update migration is the only compatibility path for retired state and schemas. Runtime aliases, dual database reads, and fallback publication paths are unsupported.
"""

    laya_guidance = ""
    if "laya_decision" in fs.supported_coord_actions():
        laya_guidance = (
            "Laya may advise eligible model-route and context-budget decisions when current evidence and a deterministic typed baseline exist. It may advise eligible repository requests and adaptive context packs. Narrative compression uses Laya only with supplied verified evidence IDs. Direct RAG search does not require a separate strategy or context-pack preflight. Do not request delegation or subagent-budget advice when no execution path consumes it. The same typed decision surface accepts taskless request scope; task IDs are optional and are recorded only when supplied and verified. Explicit models, cascade stages, FIM latency, actual provider availability, context/resource limits, deterministic/permission/mutation paths remain authoritative. Lifecycle, completion, watchdog, task-scoped memory, and supervised capture remain task-bound. Request-only decisions are telemetry-only and never become supervised candidates. For source selection, use `evaluate_context_source` with aligned verified evidence IDs; taskless memory choices require repository-scoped `source_record_ids`, and task-scoped `source_record_ids` require a verified task. Laya does not fetch evidence or grant permissions. Treat proposals as advisory and preserve deterministic Hub authority and host approvals. Use Laya only when its active runtime and decision surface report available; configuration alone does not verify that a model loaded successfully."
        )

    # Full SKILL.md content
    return f"""---
name: local-ai-orchestrator
description: Use when repository work, provider setup, or troubleshooting involves Local AI Hub, its MCP tools, or Laya across Codex, Antigravity, Gemini CLI, Claude, Cursor, Windsurf, VS Code/Copilot, Devin Local, OpenCode, or another MCP coding agent.
---

# Local AI Hub routing

Generated by `src/local_ai_hub/generator.py`. Setup uses the effective configuration.
{quick_start}
Trigger map:
{trigger_lines}

The connected MCP server's current `tools/list` schema is authoritative. This bundled action list and `references/tools.md` are snapshots only. Use the host's advertised alias for lazy tools. Check runtime authorization, task permissions, actual backend availability, request/resource limits and concrete action-specific requirements. Model evaluation describes response quality; it does not generally gate configured advisory actions.
Read `references/tools.md` for the action inventory and `references/workflows.md` for detailed procedures on demand.
{laya_guidance}
{task_action_contract}

Hub-first routes for actual task operations:
{HUB_FIRST_ROUTING}
{recipe_lines}
{_common_mcp_call_examples(fs)}

Direct ownership is the default. Do not delegate audits, inventory, status checks, or routine work. Use subagents only for independent bounded implementation that materially shortens the critical path, or on explicit request; see the simplified workflow spec.
{delegation_task}
{work_delegation}
- Use native subagents only for independent bounded implementation or an explicit user request. Never spawn them for audits or to relay results as a handoff.
- When delegation is requested or useful, use the host's advertised native subagent tools and permissions; do not assume a tool name or parameter signature. Bound each task's scope, write access and isolation with controls the host exposes, preserving existing user authorization and approval boundaries.
- Keep write scopes disjoint. The primary agent reviews and integrates directly; no ZIPs, custom owner packets, or fingerprint/hash cascades.
- Do not duplicate tasks or chats. Check the existing plan first and update its existing item.

## Single-owner and repository scope contract

{SINGLE_OWNER_CONTRACT}
{batch_replacement_contract}
{git_change_section}

Routine authorized local commits can use native Git after inspecting the selected paths. Use the Hub publication workflow only when requested. Reconcile unknown publication outcomes before another mutation. Never auto-push. See the repository's `docs/GIT_CHANGE_INTELLIGENCE.md` for the operator CLI and API workflow.

## Ownership and model routing

    The main agent owns task boundaries, permissions, unresolved decisions and the final user answer. {work_owner_note}

{tiering_section}

{ollama_ownership_section}

## READ-ONLY AUDIT CONTRACT

- Read-only means no Git writes, no `git worktree add` or removal, dependency installation, builds, generated artifacts, or other workspace side effects. Run needed side-effecting validation within the user's authorized scope and identify it separately.
- Use matching bounded Hub reads and checks first; inherently native or unavailable operations use authorized host tools. For formal audits, retain relevant Hub action, root, status and evidence IDs. If the live schema has no action for an operation, use the authorized native tool directly. After an advertised Hub action, native fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure or an explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`.
{audit_fallback}
- Respect explicit policy denials and native-tool permissions. An unrecognized command is not itself a denial; apply the fallback rule above only after a Hub action was called.
- The host controls native subagent permissions per task. Subagents may write only when the host explicitly enables it within the authorized scope, and write work stays in the assigned workspace/worktree. The primary agent remains integrator.
- Do not run parallel duplicate commands or scopes. Tool labels are not evidence; preserve exact action, arguments, result, and ownership in the audit record.

## Repository evidence

{repo_gate_section}

{context_economy_contract(cfg, include_hub_first=False)}

## Action routing

{routing_section}

## Public API contracts

{public_contract_guidance}

## Reuse and failure protocol

- `cache_hit`/`coalesced`: reuse the result.
- `in_progress=true`: do not duplicate the work.
- `retryable`/429/503: back off and do independent work.
- `degraded`/`stale`: verify only the affected slice.
- If the live schema has no action for an operation, use the authorized native tool directly. After calling an advertised Hub action, native fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure or an explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`. A transport failure without those fields permits only a bounded authorized native read for a positively read-only operation, never a repeated mutation or denial bypass. For `outcome_unknown` or `in_progress`, do independent work without polling or repeating the same operation.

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
    local_semantic_enabled = bool(_available_semantic_task_actions(fs))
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
        if business_hint := business_logic_discovery_hint(repo_actions):
            tool_bullets.append("- " + business_hint.strip())
    if fs.work_orchestrator:
        if "submit" in fs.supported_work_actions():
            tool_bullets.append("- `local_ai_work`: bounded task execution when enabled; the repository root is the default scope, paths may narrow it, commands are optional and broker-controlled, and the primary agent reviews the result.")
        else:
            tool_bullets.append("- `local_ai_work`: inspect, wait on, retrieve or cancel existing work only.")
    if fs.tasks:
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
    elif cfg.get("_hardware", {}).get("inventory_deferred") is True:
        tool_bullets.append("- When the live schema advertises semantic `local_ai_task` actions, use them for useful bounded analysis. Check availability at runtime.")
    else:
        tool_bullets.append(f"- {_disabled_text_inference_label(fs)}; use native or indexed evidence.")

    tool_lines = "\n".join(tool_bullets) if tool_bullets else "- *(All tools disabled)*"
    agent_os_reference = ""
    if fs.agent_os:
        verification_receipt_item = (
            "- Tests are optional for ordinary work. For formal acceptance, run only relevant bounded checks "
            "with the agent host native command tool; use actual results and do not invent verification receipts."
        )
        knowledge_example = ""
        if "knowledge_query" in fs.supported_repo_actions():
            knowledge_example = """
- **Read durable repository knowledge:**
  `local_ai_repo(action="knowledge_query", root="ABSOLUTE_REPOSITORY_ROOT", query="convention")`"""
        agent_os_reference = f"""
## Agent Operating System & Durable Execution

Use Agent OS when substantial work needs tracking, coordination across owners or formal acceptance. Skip routine solo edits. When a task contract is requested or already exists, use its returned `task_id` and follow that task's lifecycle.

The basic lifecycle examples below omit session credentials for sessionless tasks. Apply the session-bound protocol when the returned task context contains a session.

### 1. Goal Contracts & Resumption
- **When the user requests durable tracking, cross-owner coordination, or formal acceptance, create a task contract before edits:**
  `local_ai_coord(action="task_create", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", contract={{"goal": "Implement feature"}})`
  Use an explicitly bootstrapped project identity. Add acceptance criteria and a versioned `verified_execution` graph only for formal acceptance. Each exact criterion needs a typed evidence unit.
- When delegation is requested or useful, use the host's advertised native subagent tools and permissions. Apply the workspace/worktree, timeout, cancellation and sandbox controls that the host exposes; preserve the task's authorized scope and approval boundaries.
- **Checkpoint an existing task only when an interruption or handoff needs durable context:**
  `local_ai_coord(action="task_checkpoint", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", checkpoint={{"phase": "testing", "next_action": "run targeted tests", "affected_paths": ["src/main.py"], "evidence_ids": [], "blockers": [], "state_data": {{}}}})`
  Replace placeholders with actual task values. Include a memory audit when formal acceptance requires it.
- **Resume after session restart or interruption:**
  `local_ai_coord(action="task_resume", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1")`
- **Persist a human question and retrieve its answer:**
  `local_ai_coord(action="ask", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", question="...")`; for a question outside a task, supply the actual `session_id` instead of `task_id`. Retain the returned `question_id` and the same task or session scope, then record the operator response with `action="answer"`, `question_id` and `answer`.
- **For formal acceptance, verify every criterion before completing:**
  `local_ai_coord(action="verify_completion", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1")`, then `local_ai_coord(action="task_complete", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1")` or `local_ai_coord(action="task_fail", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", reason="reason")`
- **Explicit operator waiver:** Only when the user explicitly requests unverified completion for the task, `task_complete` accepts `operator_waiver={{"consent":true,"reason":"..."}}`. It records a waiver and does not create verification receipts.

### Session-bound task mutations

{TASK_SESSION_FENCING_CONTRACT}

- Claim the existing task with `local_ai_coord(action="task_claim", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", session_id="STORED_SESSION_ID", client_instance_id="CLIENT_INSTANCE_ID")`. Replace these placeholders with the actual task values. The stable client instance ID must match `[A-Za-z0-9_.-]{{1,128}}`. Omit the response budget or supply at least 512 tokens; a larger task or fence may require more. A rejected claim with `operation_not_started=true` has allocated no new attempt.
- For a checkpoint, add `session_id=STORED_SESSION_ID`, `attempt_fence=LATEST_FENCE`, `expected_binding_revision=CURRENT_TASK["binding_revision"]`, `expected_revision=CURRENT_TASK["checkpoint_revision"]` and a unique `idempotency_key` to the canonical payload. Obtain `CURRENT_TASK` from the successful `task_get` response after claiming. The server validates the binding digest, session and fence before deriving the stored task binding.
- The fence applies to checkpoint, fail, transition, complete, rollback, resume, heartbeat, zombie reap and worktree cleanup. Read actions do not accept `attempt_fence`. On a binding conflict or lost fence, reload the task and resolve ownership before another mutation; never bypass the fence or replay an unchanged rejected request.

For ordinary tracked tasks, use `task_complete` when the work is done. No verification receipt is required.

### 2. Scoped Memory & Git Knowledge
- **Record task/session-scoped findings:**
  `local_ai_coord(action="memory_record", root="ABSOLUTE_REPOSITORY_ROOT", scope="task", task_id="task-1", kind="finding", key="finding-key", value="Verified observation")`. Replace the example key and value with an observed finding. For a session finding, use `scope="session"` and the actual `session_id` instead of `task_id`. Do not use `memory_record` for repository scope.{knowledge_example}
- **Publish durable repository knowledge:**
  Submit it through the operator-reviewed Git workflow at `/api/repo/knowledge/manage`.
- **Retrieve task/session memories across turns:**
  `local_ai_coord(action="memory_find", root="ABSOLUTE_REPOSITORY_ROOT", scope="task", task_id="task-1", query="finding-key")`; session reads use `scope="session"` and the actual `session_id` instead.
- **Confirm or promote a scoped finding:**
  `local_ai_coord(action="memory_promote", root="ABSOLUTE_REPOSITORY_ROOT", scope="task", task_id="task-1", record_id="ACTUAL_MEMORY_ID", target_scope="session", target_scope_id="ACTUAL_DESTINATION_SESSION_ID")`. Source identity fields identify the existing record; `target_scope_id` names the destination when changing to another named scope. Same-scope confirmation retains the existing identity. Repository knowledge uses the Git publication workflow; this HTTP/MCP action cannot approve promotion to global memory.

### 3. Exact Context Compilation
- **When tracked task context is needed after resumption, compile relevant state:**
  `local_ai_coord(action="context_compile", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1", max_tokens=4000)`

### 4. Verification Receipts & Completion Gates
{verification_receipt_item}
- **For formal acceptance, check that all criteria are verified before completing:**
  `local_ai_coord(action="verify_completion", root="ABSOLUTE_REPOSITORY_ROOT", task_id="task-1")`
- **For formal acceptance requiring evidence, record a direct receipt when command auto-capture is not used:**
  Use `verify_receipt` with the explicit root and an authentic `receipt` object; never fabricate evidence or derive it from checkpoint state.

### 5. Negative Knowledge & Incident Avoidance
- **Record failed approach or incident:**
  Use `negative_knowledge_preview` with the explicit root and canonical incident fields; it prepares a Git candidate and never publishes or writes SQLite state.
- **Check before repeating a failed operation:**
  `local_ai_coord(action="negative_knowledge_find", root="ABSOLUTE_REPOSITORY_ROOT", query="timeout")`

"""
    agent_os_summary = "## Agent OS trigger and lifecycle\n\nUse when substantial work needs tracking, cross-owner coordination or formal acceptance. See workflows.md for procedures." if fs.agent_os else ""

    categorized_section = "\n".join(_categorized_operational_triggers(fs))

    inventory = "\n".join(_active_tool_action_lines(fs)) or "- *(All tools disabled)*"
    refs["tools.md"] = f"""# MCP routing card

{tool_lines}

{categorized_section}

## Active MCP tools and profile-enabled actions
{inventory}

{agent_os_summary}

{context_economy_contract(cfg)}

    Keep assignments bounded. The main agent retains final acceptance; {work_owner_note}
"""

    # workflows.md
    wf_steps: list[str] = []
    step_i = 1
    if fs.repo:
        wf_steps.append(
            f"{step_i}. Establish the absolute root and reuse fresh evidence. Register or refresh an index only when the requested work needs it."
        )
        step_i += 1
        wf_steps.append(f"{step_i}. Use matching Hub indexed or source evidence first; expand retrieval only for missing facts.")
        step_i += 1
        endpoint_notes = ["call available `local_ai_repo` context/search directly from the main agent"]
        if fs.artifacts:
            endpoint_notes.append("use `local_ai_artifact` for exact source slices")
        if fs.coord:
            endpoint_notes.append("use `local_ai_coord` for relevant task lifecycle, memory, or shared state")
        if fs.rag:
            endpoint_notes.append("use `local_ai_rag` only after indexed evidence is insufficient")
        wf_steps.append(
            f"{step_i}. Hub-first routes for matching operations: "
            + "; ".join(endpoint_notes)
            + "."
        )
        step_i += 1
        analysis_actions = set(fs.supported_repo_actions()) if fs.repo else set()
        analysis_guidance = []
        if "context" in analysis_actions:
            analysis_guidance.append("Use `context` only when exact evidence is insufficient.")
        if "solve" in analysis_actions:
            analysis_guidance.append("Use an exposed `solve` route for needed repository reasoning when exact evidence leaves a gap.")
        if local_semantic_enabled:
            analysis_guidance.insert(0, semantic_handoff)
        if analysis_guidance and local_semantic_enabled:
            wf_steps.append(f"{step_i}. Retrieve deterministic/indexed evidence; " + " ".join(analysis_guidance))
        else:
            context_note = " Use `context` only when exact evidence is insufficient." if "context" in analysis_actions else ""
            wf_steps.append(
                f"{step_i}. Use matching Hub indexed/source evidence for exact facts, symbols, and diffs.{context_note}"
            )
        step_i += 1
        lease_note = "claim `local_ai_coord` leases for overlapping paths; " if fs.coord else ""
        impact_note = "use `impact` before risky dependent changes." if "impact" in analysis_actions else "check affected dependencies before risky changes."
        wf_steps.append(f"{step_i}. Edit in the main agent; {lease_note}{impact_note}")
        step_i += 1
    repo_actions = set(fs.supported_repo_actions()) if fs.repo else set()
    review_actions = [action for action in ("review_diff", "security_audit") if action in repo_actions]
    review_note = " Review with " + " or ".join(f"`{action}`" for action in review_actions) + " when relevant." if review_actions else ""
    wf_steps.append(f"{step_i}. Run a focused host-native check when requested or useful.{review_note}")

    wf_lines = "\n".join(wf_steps)
    task_notes = ""
    task_actions = set(fs.supported_task_actions())
    if task_actions:
        task_action_list = "|".join(f'`{action}`' for action in fs.supported_task_actions())
        task_specific_sections: list[str] = []
        long_output_guidance = ["Reuse cache/coalesced results and do not duplicate in-progress work."]
        if fs.artifacts:
            long_output_guidance.append("Use `local_ai_artifact` for exact lines.")
        if long_output_guidance:
            task_specific_sections.append(
                "## Long output and failures\n\n"
                + " ".join(long_output_guidance)
                + " Reuse cache/coalesced results, do not duplicate `in_progress` work, and use native fallback under the Hub-first failure contract (read-only transport failure or explicit `terminal=true` and `retryable=false`)."
            )
        task_specific_notes = "\n\n".join(task_specific_sections)
        task_notes = f"""
## Local semantic work

This profile exposes `local_ai_task` actions: {task_action_list}. Use only exposed actions; local inference stays bounded and advisory. Keep bounded tests on the host-native command tool.

{semantic_handoff}

{task_specific_notes}
"""
        if not fs.tasks:
            task_notes = (
                "## Independent local task operations\n\n"
                f"`local_ai_task` exposes {task_action_list}. "
                "Transcription uses the Whisper runtime; job lifecycle actions use an existing job ID.\n"
            )
    whole_task = ""
    if fs.work_orchestrator and "submit" in fs.supported_work_actions():
        whole_task = """
## Whole-task handoff

Use the exposed `local_ai_work(action="submit", mode="bounded")` when the task calls for bounded delegated execution. Provide an absolute root and task; `allowed_paths` is optional and can narrow work further. Provide `approved_commands` only when the worker needs to run commands; an empty command list runs no shell. The Hub applies safe step and time defaults, records the actual result, and returns a bounded diff for review. Routine local work does not need a model benchmark, formal task contract, separate permissions object, command receipt, or explicit budget. Review the actual changed files and command results before integration. Network access and Git publication stay disabled unless separately authorized.

`continue` is for an existing bounded work item that needs clarification or continuation. If the result is incomplete or uncertain, inspect the returned diff and actual command outcome before deciding whether to continue; do not repeat an unchanged submission. Cancellation and rollback fences apply only while the worker still owns the attempt.
Candidate model prompt scopes are advisory only; they do not establish model quality, image or tool support, or permission to edit.
Model output is advisory for security decisions and verification. Scoped authorization governs edits regardless of model size or quantization.
If rollback fails and receipt freshness cannot be established, `receipt_status="unknown"` and `uncertain_verification_receipts` require reconciliation, not acceptance.

`task_barrier_error=finalization_event_lookup_timeout` with `task_barrier_status=pending_finalization` means recovery awaits its scheduled retry; it is not completion and must not be duplicated or forced.

"""
        if "reason" in fs.supported_task_actions():
            whole_task += ('For an opted-in validation failure with `local_handoff`, inspect the referenced artifact, '
                           'select a narrow non-sensitive preview and optionally request `local_ai_task(action="reason")`. '
                           'The hint does not establish successful validation.\n\n')
    refs["workflows.md"] = f"""# Routing workflows

{HUB_FIRST_ROUTING}
{whole_task}
## Bounded repository change

{wf_lines}

## Bounded delegation

1. Keep planning and final integration in the main agent.
2. Send only a narrow, independent slice to the selected bounded worker.
3. Request findings or a scoped patch, not autonomous final integration.
4. Reconcile the result with Local AI Hub evidence in the main agent.
{task_notes}
{agent_os_reference}
"""

    # multi-agent.md
    multi_agent_desc = (
        "Local AI Hub provides bounded advisory microtasks via `local_ai_task` on configured available model routes"
        if (fs.tasks)
        else f"Local AI Hub: {_disabled_text_inference_label(fs)}"
    )
    agent_os_multi_agent_note = " Use `local_ai_coord` when work needs tracking, cross-owner coordination, or formal acceptance; ordinary multi-step solo work needs no task lifecycle." if fs.agent_os else ""
    whole_task_multi_agent_note = " For bounded implementation that benefits from a separate local work order, use `local_ai_work`; routine planning and integration stay with the main agent." if (fs.work_orchestrator and "submit" in fs.supported_work_actions()) else ""
    coord_actions = set(fs.supported_coord_actions())
    coordination_lines = []
    if {"semaphore_acquire", "semaphore_release", "semaphore_status"} <= coord_actions:
        coordination_lines.append("- **Resource Semaphores (`semaphore_acquire`, `semaphore_release`, `semaphore_status`)**: Serialize exclusive tools or resources across agents; never busy-loop.")
    if "wait_for_event" in coord_actions:
        coordination_lines.append("- **Event-Driven Waiting (`wait_for_event`)**: Long-poll topic signals instead of polling in a loop.")
    if "plan_board_view" in coord_actions:
        coordination_lines.append("- **Project Board (`plan_board_view`)**: Read plan tasks by status using the explicit absolute repository root.")
    if "session_briefing" in coord_actions:
        coordination_lines.append("- **Session Briefing (`session_briefing`)**: Use the explicit absolute repository root for plans and active-task context.")
    coord_tools_guidance = "\nCross-Agent Coordination Primitives:\n" + "\n".join(coordination_lines) + "\n" if coordination_lines else ""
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


    task_delegation = ""
    if fs.work_orchestrator:
        if "submit" in fs.supported_work_actions():
            task_delegation += (
                '\n- `local_ai_work(action="submit", mode="bounded")` accepts scoped work; '
                "provide an absolute root and exact paths, add commands only if needed, and review the returned diff."
            )
        else:
            task_delegation += (
                "\n- `local_ai_work` is limited to status, wait, get and cancel while new submissions are disabled in configuration."
            )

    model_default = ""
    if fs.tasks:
        model_default = (
            "\nLocal model policy: Follow the active hardware profile and user overrides; see `docs/MODEL_CAPABILITIES.md` for foreground targets. Do not silently change the preprocessing provider. Agent manifests do not prove runtime support. Model pulls are opt-in; reuse known availability and check the backend when availability is uncertain. Configured routes do not prove availability, quality or performance."
        )
    llama_cpp = cfg.get("llama_cpp", {})
    if isinstance(llama_cpp, dict) and str(llama_cpp.get("mode", "off")).casefold() == "on":
        model_default += (
            "\nModel routes resolve from active config. Task strategy controls reasoning depth independently of model identity; "
            "see `docs/MODEL_CAPABILITIES.md` for hardware guidance."
        )

    repo_task_first = ""
    if fs.repo:
        repo_actions = set(fs.supported_repo_actions())
        repo_task_first = (
            "\nReuse fresh sufficient repository evidence. For exact file or symbol lookups, use bounded indexed/source lookup directly; do not preprocess or compile adaptive context first."
            + _repo_context_note(list(repo_actions))
            + (" Use `summarize_results=true` on repository search only when an advisory summary is useful." if fs.search_summaries and "search" in repo_actions else "")
            + (' Inspect project config only when its settings affect the task (`.local-ai.toml`, `.local-ai.worktree.toml`); preserve defaults. Register an unindexed root with one idempotent preprocess call. Never force-refresh or poll preprocessing.' if fs.preprocessing else "")
            + "\n"
        )

    cmd_route_hint = "\nRun bounded validation commands with the agent host native command tool.\n"

    coord_memo_hint = ""
    if fs.coord:
        memory_hint = ' Reuse supplied memory before `solve`/model calls; use scoped `local_ai_coord(action="memory_find")` when needed.' if fs.agent_os else ""
        findings_target = "permitted scoped Agent OS memory or the existing operator-approved coordination file." if fs.agent_os else "the existing operator-approved coordination file."
        coord_memo_hint = (
            f"{memory_hint}"
            " Workspace `memo_*` is unavailable through restricted endpoints; never bypass a terminal 403."
            f" Coordinate overlapping edits. For requested tracking or handoff, record findings in {findings_target}"
        )

    knowledge_hint = (
        ' Use task/session-scoped memory for tracked findings. '
        'Read durable repository knowledge with `local_ai_repo(action="knowledge_query", ...)`; '
        'publish only through the operator-reviewed Git workflow at `/api/repo/knowledge/manage`.'
        if fs.agent_os and "knowledge_query" in fs.supported_repo_actions() else ""
    )

    prioritization_bullets = []
    active_tool_actions = _active_tool_action_lines(fs)
    active_tool_names = [line.split(":", 1)[0].strip("- `") for line in active_tool_actions]
    if active_tool_names:
        prioritization_bullets.append(
            "> - **Enabled Local AI Hub tools** (from current configuration and profile): "
            + ", ".join(f"`{name}`" for name in active_tool_names)
            + ". Use only live MCP action enums; runtime authorization, actual backend availability, request/resource limits and concrete action-specific requirements apply. Model evaluation is not a general availability gate for configured advisory actions."
        )
    prioritization_bullets.append(
        "> - **Git operations**: The active MCP connection and its advertised schema determine which Hub actions are available; instructions do not create tools. When exposed, `git_status` and `git_diff` inspect state; `synthesize_commit` drafts a message. These actions do not run `git commit` or `git push`. Hub prioritization alone does not require a Hub approval or receipt for Git; apply a Hub-only gate only when explicit project instructions require an exposed action. If that required action is unavailable, report the mismatch and stop the mutation. Dashboard diagnostics affect diagnostic detail only; they do not expose or enable tools."
    )
    prioritization_bullets.append(
        "> - **Unsupported Hub operations**: If the live schema has no action, use the authorized native tool directly without calling Hub. After dispatch, honor the fallback rule below; a positively read-only unavailable transport can use bounded native reads."
    )
    if "plan_board_view" in fs.supported_coord_actions():
        prioritization_bullets.append(
            "> - **Plan budgets**: For a large plan, use `plan_board_view` with `plan_id` and the exact task ID in `query`; retain `plan_file_revision`. On budget rejection, narrow the query or fetch a smaller artifact slice; never replay the oversized request or raise its cap."
        )
    prioritization_bullets.append(
        "> - **Optional checks**: Use native tests, builds, or lint only when requested or useful to diagnose a concrete issue."
    )
    prioritization_bullets.append(
        "> - **Retries and retrieval**: Reuse fresh evidence and stop when sufficient. For `in_progress`/`outcome_unknown`, do independent work; never poll, repeat, or duplicate retrieval. After an advertised Hub action, fallback requires `terminal=true` and `retryable=false`, except read-only transport failure or a proven not-started mode rejection (`operation_not_started=true`, `outcome_unknown=false`)."
    )
    if fs.repo:
        prioritization_bullets.append(
            "> - **Repository & Code Search**: Use matching bounded indexed evidence and source-slice actions first. Avoid broad discovery and full-file dumps; native reads are fallback or inherently native."
        )
    if fs.agent_os or fs.coord:
        prioritization_bullets.append(
            "> - **Applicable task tracking**: Use plans, tasks, memory and receipts when substantial work needs durable tracking, coordination, resumption or formal acceptance; skip routine solo rituals."
        )
    if fs.agent_os:
        prioritization_bullets.append(
            "> - **Session-bound task writes**: " + TASK_SESSION_FENCING_CONTRACT
        )
    if fs.tasks:
        task_action_list = list(_available_semantic_task_actions(fs))
        review_actions = {"review", "second_opinion"} & set(task_action_list)
        if review_actions == {"review", "second_opinion"}:
            prioritization_bullets.append(
                "> - **Semantic Review & Second Opinion**: Use exposed `review` or `second_opinion` only when independent critique is requested or needed for a concrete uncertainty."
            )
        elif review_actions:
            review_action = next(iter(review_actions))
            review_label = "Semantic Review" if review_action == "review" else "Second Opinion"
            prioritization_bullets.append(
                f"> - **{review_label}**: Consider exposed `local_ai_task(action=\"{review_action}\")` only when the requested output needs it."
            )
        elif "compress" in task_action_list:
            prioritization_bullets.append(
                "> - **Semantic Compression**: Use `local_ai_task(action=\"compress\")` to condense evidence after deterministic/indexed retrieval."
            )
    prioritization_bullets.append(
        '> - **Antigravity lazy tools**: For the native Hub plugin route, the wrapper may use `call_mcp_tool(ServerName="local-ai-hub_local-ai", ToolName="<tool>", Arguments={<same arguments>})`. For a setup-managed standalone route, use the alias advertised by that host. Inspect the live surface before calling; never assume the plugin namespace applies to every installation.'
    )
    prioritization_bullets.append(
        "> - **Native fallback**: Use authorized native tools when the schema has no matching Hub action; after an advertised action fails, fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure or an explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`. Full routing and scope rules are in `local-ai-orchestrator`."
    )
    prioritization_directive = (
        "> [!IMPORTANT]\n"
        "> ## LOCAL AI HUB TOOL PRIORITY\n"
        "> ## HUB-FIRST ROUTES\n"
        f"> {HUB_FIRST_ROUTING}\n"
        + "\n".join(prioritization_bullets)
    )

    return (
        "<!-- BEGIN LOCAL AI HUB TOOL POLICY -->\n"
        f"{prioritization_directive}\n\n"
        "Load `local-ai-orchestrator` for full ownership, scope and the **Single-owner and repository scope contract** when installed. A checkout alone does not connect MCP tools.\n\n"
        f"{laya_guidance}"
        "Diagnostics require operator-enabled detailed diagnostics, not caller control, including nested, async, artifact and SSE responses. Ordinary results, failures, authorization and evidence identity remain available.\n\n"
        + ('Only on the user\'s explicit task instruction, `task_complete` accepts `operator_waiver={"consent":true,"reason":"..."}`. It records unverified completion, not passing receipts; ownership, repository scope, mutation fences and safety checks remain. Retain the instruction; never invent consent.\n\n'
        "When Agent OS tasks are in use, keep task state and counters consistent. Explicit approval: `task_budget_increase` uses write-authorized broker, absolute root, audit reason; canonical loopback needs no token or special owner/admin token. Failed-task increases preserve status/owner; resume separate. Never edit task storage. `curate_dataset` needs absolute root.\n\n"
        "Explicit approval: `task_repair_session` repairs only unbound tasks via write-authorized broker; require absolute root, task/session IDs and audit reason; bind same task/session to plan.\n\n" if fs.agent_os else "")
        + "For repository work, use matching bounded Hub evidence first. Detailed triggers live in the installed local-ai-orchestrator skill.\n\n"
        "Apply the matching route by default for each needed operation; skip unrelated workflows.\n\n"
        "Direct ownership is the default. Do not delegate audits, inventory, status checks or routine work; see the simplified workflow spec.\n"
        f"{task_delegation}\n"
        "- Use native subagents only for independent bounded implementation or an explicit user request.\n"
        "- When delegation is requested or useful, use the host's advertised native subagent tools and permissions; do not assume a tool name or parameter signature. Bound each task's scope, write access and isolation with controls the host exposes, preserving existing user authorization and approval boundaries.\n"
        "- Keep write scopes disjoint. The primary agent reviews and integrates directly; no ZIPs, custom owner packets, or fingerprint/hash cascades.\n"
        "- Do not duplicate tasks or chats. When tracking is requested, reuse the existing plan and task.\n\n"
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
        " identify validation separately when needed.\n"
        "- For formal audits, retain relevant Hub action, root, status and evidence IDs. Fallback after an advertised action requires `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure or an explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`.\n"
        + "- Keep delegated write scopes disjoint and authorized.\n"
        "- Retain relevant evidence and ownership for formal audits.\n"
        + ("\nBackground preprocessing may inspect and index project files, but project-derived `validation_commands` execute repository code. Keep `preprocessing.idle_diagnostics_enabled=false` by default; set it to `true` only with explicit operator approval for those commands. On Windows, `.cmd` and `.bat` validation executables are rejected; do not route them through a shell or interpreter.\n" if fs.preprocessing else "")
        + f"{repo_task_first}\n{_common_mcp_call_examples(fs)}"
        "Result protocol: reuse `cache_hit`/`coalesced`; never duplicate `in_progress=true`; back off on `retryable`/429/503; verify only the affected slice for `degraded`/`stale`. Stop escalating when evidence is sufficient. Do not fan out overlapping retrieval. Never enlarge timeouts, force-refresh, or poll transient results.\n"
        f"{cmd_route_hint}{coord_memo_hint}{knowledge_hint}\n"
        " Never loop on health, status, preprocessing, model startup, backends, or commands.\n\n"
        + ("Batch repository replacement: `local_ai_repo(action=\"batch_replace\", edits=[...])` applies exact replacements; use `dry_run=true` for an optional preview. "
           "Use `dry_run` for preview; `staged` is not accepted for batch replacement. Each edit must exact-match once. "
           "Non-overlapping dirty Git hunks may be preserved; overlapping edits require an active path lease claimed with the actual execution owner, then pass its exact `owner` and returned `lease_id`. "
           "The engine preflights all edits, rolls back write failures, and performs no auto-commit. "
           "Routine authorized edits need no separate approval or preview.\n\n" if fs.repo and fs.batch_replacement else "")
        + f"{fs.selection_guide(include_task_actions=False)}\n"
        f"{model_default}\n"
        f"{context_economy_contract(cfg, include_hub_first=False)}\n"
        + GLOBAL_POLICY_END
    )


TOKEN_ECONOMIZER_SKILL_MD = """---
name: token-economizer
description: Reduce repetitive agent context and tool output while preserving verification, source citations and critical details.
---

# Token Economizer

## Quick start

- Trigger: Reduce repeated context for a large evidence request.
- Skip: Self-contained questions.
- Example: `local_ai_repo(action="search", root="/repo", query="parse_config", limit=1)`
- Expected: At most one matching result with its evidence identity.
- On failure: Fetch a missing bounded slice; if search is unavailable, use an authorized bounded read.

## Procedure

1. State the concrete task and current constraints. For already tracked work,
   check its repository revision, acceptance criteria and last checkpoint; do
   not create formal tracking for routine solo work.
2. Use a targeted search for file names and symbols before opening entire files.
   Prefer a bounded source slice with a line range and stable root identity to
   dumping a whole repository or huge command logs.
3. Reuse fresh, commit-matched RAG evidence. If its revision, file hash,
   provenance or freshness is unknown, inspect the actual source rather than
   silently trusting a summary.
4. For work already tracked in an Agent OS task, retain decisions, errors,
   failing tests, tool arguments and exact next steps in its checkpoint. For
   routine solo work, keep a concise local note only when useful; do not create
   a task or checkpoint just to save context. Avoid repeating unaffected
   diagnostics in each subsequent conversation.
5. For code edits, quote only the context needed for a precise patch. Inspect
   affected APIs and run focused checks when they answer a concrete question.
6. Collapse successful repetitive output into a count and reference. Preserve
   complete failure details when needed for diagnosis, including file names,
   relevant traces, and reproducible commands.
7. Do not omit security checks, critical warnings, uncertainty, exact citations,
   or evidence needed to prove acceptance in order to reduce token use.
8. If current data differs from stored evidence, invalidate the stored summary
   and redo the relevant verification.

## Use only needed context

Use matching advertised Hub search and bounded source slices first when they answer the task.
Use authorized native reads only when the matching route is unavailable or inherently native.
Read wider context or the full file when needed to understand behavior. Keep
relevant evidence, errors, uncertainty, and validation details; token use is a
constraint to manage, not a task outcome to optimize.

## Integration with Local AI Hub

Use only actions exposed by the live schema.
- Locate paths first, then request exact source with provenance.
- Check freshness before using semantic results.
- For tracked work, checkpoint when useful. Record verification receipts for formal acceptance; do not write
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
        "- Before repo work load `local-ai-orchestrator` (full reference).\n"
        "- Hub first for matching advertised, enabled, available, authorized actions. Reuse fresh indexed evidence. Skip duplicates, rituals and unrelated calls. Use allowed cheap actions in gaming, preprocessing and eco modes.\n"
        "- Use authorized native tools for native-only, absent or known disabled/unavailable routes. After dispatch require `terminal=true` and `retryable=false` for fallback, except bounded native reads after read-only transport failure or explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`. Never repeat uncertain writes.\n"
        "- Start Hub only if confirmed stopped. Never stop/restart for one timeout or transport error. Coordinate restarts with install/maintenance owners.\n"
        "- Use only live Hub actions. Routine solo edits need no plan or receipt.\n"
        "- Preserve authorization and truthful evidence.\n"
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
        f"- Use `{orch_skill}` for available Hub operations. {HUB_FIRST_ROUTING}\n"
        f"- Use `{tok_skill}` to keep large reads bounded when useful.\n"
        f"- Use `{plan_skill}` only when work needs cross-session tracking, coordination, or explicit acceptance evidence. Routine solo edits do not need a plan, task, checkpoint, receipt, test, or independent review.\n"
        "- Note that missing optional setup helpers do not block ordinary repository work.\n"
        "- Treat the user's direct task as authority for ordinary local source changes. Ask only when scope is unclear or an action changes external systems, spends money, exposes secrets, or deletes data outside the stated scope.\n"
        f"{AUTOSETUP_POLICY_END}"
    )


def generate_antigravity_skill_policy() -> str:
    """Generate the managed Antigravity activation block from one source."""
    return "\n".join((
        ANTIGRAVITY_POLICY_BEGIN,
        "## Antigravity automatic skill activation",
        "",
        "Installed skills: `~/.gemini/skills/using-superpowers/SKILL.md`, `~/.gemini/skills/caveman/SKILL.md`, and `~/.gemini/skills/local-ai-orchestrator/SKILL.md`. Caveman defaults to full mode; `normal mode` or `stop caveman` turns it off until re-enabled.",
        'For native Hub plugin tools, use `call_mcp_tool(ServerName="local-ai-hub_local-ai", ToolName="<tool>", Arguments={<same arguments>})`. For setup-managed standalone routes, use the alias advertised by that host.',
        HUB_FIRST_ROUTING,
        "Use plans, tasks and receipts for work that needs cross-session tracking or explicit acceptance evidence. Tests and independent review are optional for routine changes. Treat the user's direct task as authority for ordinary local source edits; ask only for unclear scope or external, paid, secret-exposing, privileged, or explicitly destructive actions. Keep release and security claims accurate. If the user says `normal mode` or `stop caveman`, stop Caveman style unless they explicitly re-enable it.",
        "Missing optional skills or Hub tools do not block ordinary local development. Do not claim a tool or skill is active unless it is available.",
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
        if serena is not None and FeatureSet(cfg).serena:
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
    local_semantic_enabled = bool(_available_semantic_task_actions(fs))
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
            " Local text actions are advisory and Hub-first for matching semantic operations. Use bounded deterministic evidence first. "
            "Semantic output is advisory; state the concrete runtime reason if unavailable. "
            "No quality receipt is required."
            if local_semantic_enabled
            else " Model-backed repository reasoning is not advertised; use indexed or authorized native evidence."
        )
        schemas["local_ai_repo"] = {
            "name": "local_ai_repo",
            "description": "Primary bounded repository worker; use deterministic/indexed evidence first, then semantic/graph as enabled." + _repo_review_guidance(repo_actions) + context_pack_guidance(preprocessing_enabled="preprocess" in repo_actions) + repo_semantic_contract + business_logic_discovery_hint(repo_actions) + _actions_note(repo_actions),
            "parameters": operation_parameters_schema("local_ai_repo", fs),
        }

    if operation_enabled(fs, "local_ai_task"):
        task_actions = fs.supported_task_actions()
        task_description = (
            "Independent local operations for Whisper transcription or existing job lifecycle actions."
            if not fs.tasks else
            f"Configured bounded local-model operations subject to actual backend availability, request/resource limits and action-specific rules; use deterministic/indexed tools for exact facts, symbols, diff and tests. {_semantic_handoff_contract(fs)}"
        )
        schemas["local_ai_task"] = {
            "name": "local_ai_task",
            "description": task_description + _actions_note(task_actions),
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
            coord_description += " Use task lifecycle to create an Agent OS task when substantial work needs durable tracking, coordination or formal acceptance. Plans and verification receipts follow the task contract. Routine solo changes do not require a task, checkpoint, or receipt. Enabled families include task lifecycle, scoped memory/relations, context, verification, negative knowledge/incidents, blackboard, swarm, worktree leases, pub/sub, merge simulation, and dataset curation."
        coord_description += _actions_note(coord_actions)
        schemas["local_ai_coord"] = {
            "name": "local_ai_coord",
            "description": coord_description,
            "parameters": operation_parameters_schema("local_ai_coord", fs),
        }

    if operation_enabled(fs, "local_ai_work"):
        work_actions = fs.supported_work_actions()
        schemas["local_ai_work"] = {
            "name": "local_ai_work",
            "description": (
                "Delegate, resume, inspect or cancel a bounded repository work order with compact handoff."
                if "submit" in work_actions else
                "Inspect, wait on, retrieve or cancel existing repository work orders."
            ) + _actions_note(work_actions),
            "parameters": operation_parameters_schema("local_ai_work", fs),
        }

    recipe_candidates_contract = operation_contract("local_ai_recipe_candidates")
    if operation_enabled(fs, "local_ai_recipe_candidates") and recipe_candidates_contract is not None:
        schemas["local_ai_recipe_candidates"] = {
            "name": "local_ai_recipe_candidates",
            "description": recipe_candidates_contract["description"],
            "parameters": operation_parameters_schema("local_ai_recipe_candidates", fs),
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
        HUB_FIRST_ROUTING,
        "- **Run commands and optional checks**: Use the agent host native command tool. Tests, lint, builds and independent review are optional for ordinary local changes; run them when requested or needed to diagnose a concrete issue.",
        "- **Unsupported operation**: If the live MCP schema has no action for the requested operation, skip Hub and use the authorized native tool directly (for example, `git worktree list`). Do not call Hub or wait for a Hub failure signal.",
        "- **Advertised action failure**: After calling a Hub action exposed by the live schema, use native fallback only when the result has `terminal=true` and `retryable=false` or the operation is positively read-only and the transport failed; never bypass a denial.",
    ]
    if repo_actions:
        lines.append(f"- **Search code & repository facts**: Call an advertised local_ai_repo action ({'|'.join(repo_actions)}) with the project root. Avoid unconstrained directory dumping.")
    if business_hint := business_logic_discovery_hint(fs.supported_repo_actions()):
        lines.append("- " + business_hint.strip())
    if task_actions:
        lines.append(f"- **Optional semantic review**: Use an exposed `local_ai_task` action when requested or useful for a concrete issue; available actions ({'|'.join(task_actions)}).")
    if categorized_triggers:
        lines.extend(["", *categorized_triggers])
    if active_tool_actions:
        lines.extend(["", "## Active MCP tools and profile-enabled actions", *active_tool_actions,
                      "", "This generated list reflects configuration and profile feature gates. Runtime permissions and backend availability still apply."])
    if fs.agent_os or fs.coord:
        lines.append("- **Applicable task tracking**: Use matching task, checkpoint and memory actions when work needs tracking or cross-session coordination.")
    if fs.artifacts:
        lines.append("- **Exact file slices & artifacts**: Call local_ai_artifact actions available in the current schema.")
    lines.extend([
        "",
        "If this host exposes lazy MCP tools through a wrapper, use the server alias and exact arguments shown by that host's live MCP surface.",
    ])
    return "\n".join(lines) + "\n"

def generate_codex_plugin_policy() -> str:
    """Portable integration hints; live installed capabilities remain controlling."""
    return f"""<!-- BEGIN LOCAL AI HUB CODEX INSTRUCTIONS -->
## Codex Local AI Hub Integration

{HUB_FIRST_ROUTING}
- Tests, lint, builds, plans, receipts, hashes, backups and independent review are optional for routine solo changes.
- Use semantic review when requested or useful for a concrete issue; its output remains advisory.
- Use plans, tasks and receipts when substantial work needs tracking, formal acceptance, or coordination across owners or sessions; skip routine solo rituals.
- Treat the user's direct task as authority for ordinary local source edits. Ask only for unclear scope or an external, paid, secret-exposing, privileged, or explicitly destructive action.
- Preserve truthful results and existing security boundaries. Ask before external publication unless the user already authorized it.
<!-- END LOCAL AI HUB CODEX INSTRUCTIONS -->
"""


# Runtime entrypoints are release files, not generated-file ownership. Bind
# their exact bytes in plugin cache markers once at generation/update time.
_PROVIDER_RUNTIME_ASSETS = {
    "antigravity": ("plugin.json", "hooks.json", "mcp_config.json", "scripts/run_hub.py"),
    "claude": (".claude-plugin/plugin.json", ".mcp.json", "hooks/hooks.json", "scripts/run_hub.py"),
    "codex": ("plugin.json", "hooks/hooks.json", "hooks/codex_hook.py", "scripts/run_hub.py"),
    "copilot": ("plugin.json", "mcp.json", "com.github.copilot/hooks/hooks.json", "scripts/run_hub.py"),
    "cursor": (".cursor-plugin/plugin.json", "mcp.json", "rules/local-ai-hub.mdc", "scripts/run_hub.py"),
    "devin": ("plugin.json", "mcp.json", "hooks.json", "scripts/run_hub.py"),
    "gemini": ("gemini-extension.json", "hooks/hooks.json", "policies/local-ai-hub.toml", "scripts/run_hub.py"),
}


def provider_runtime_asset_hashes(plugin_root: Path, provider: str, *, required: bool = False) -> dict[str, str]:
    """Return exact shipped runtime hashes; don't scan caches, tests or user files."""
    import hashlib
    from .generated_assets import _regular_target

    result: dict[str, str] = {}
    for name in _PROVIDER_RUNTIME_ASSETS[provider]:
        target = _regular_target(plugin_root, name)
        if not target.is_file():
            if required:
                raise ValueError(f"Missing provider runtime asset: {provider}/{name}")
            continue
        result[name] = hashlib.sha256(target.read_bytes()).hexdigest()
    return result


CODEX_PLUGIN_MCP_ASSET = "plugins/codex/local-ai-hub/mcp.json"


def codex_plugin_transport_bytes(http_url: str | None = None) -> bytes:
    """Canonical selected Codex transport manifest, generated once per update."""
    import json
    import re

    if http_url is None:
        route = {
            "type": "stdio", "command": "python",
            "args": ["${PLUGIN_ROOT}/scripts/run_hub.py", "mcp_server"],
            "env": {"LOCAL_AI_AGENT": "codex", "LOCAL_AI_AGENT_PROFILE": "codex"},
        }
    else:
        match = re.fullmatch(r"http://127\.0\.0\.1:(\d{1,5})/mcp", http_url) if isinstance(http_url, str) else None
        if match is None or not 1 <= int(match.group(1)) <= 65535:
            raise ValueError("Codex plugin transport must be a loopback MCP endpoint")
        route = {"type": "streamable-http", "url": http_url}
    return (json.dumps({
        "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
        "mcpServers": {"local-ai": route},
    }, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def codex_portable_transport_bytes() -> bytes:
    """Default portable route. Setup selects stdio or the configured port explicitly."""
    return codex_plugin_transport_bytes("http://127.0.0.1:11436/mcp")


def _canonical_codex_transport(content: bytes) -> bytes:
    """Reject noncanonical schemas; tolerate only serialization differences in portable files."""
    import json

    if not isinstance(content, bytes):
        raise TypeError("Codex plugin transport must be bytes")
    def unique_fields(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Codex plugin transport contains duplicate fields")
            value[key] = item
        return value

    value = json.loads(content, object_pairs_hook=unique_fields)
    if not isinstance(value, dict):
        raise ValueError("Codex plugin transport must be an object")
    servers = value.get("mcpServers")
    route = servers.get("local-ai") if isinstance(servers, dict) else None
    if not isinstance(route, dict):
        raise ValueError("Codex plugin transport lacks its canonical local-ai entry")
    canonical = codex_plugin_transport_bytes(route.get("url") if route.get("type") == "streamable-http" else None)
    if value != json.loads(canonical):
        raise ValueError("Codex plugin transport contains noncanonical fields")
    return canonical


def _select_codex_transport(root: Path, previous_files: dict, portable_assets: dict[str, bytes],
                            selected: bytes | None, *, installed: bool) -> bytes:
    """Resolve one owned generation input without adopting arbitrary local edits."""
    import hashlib
    from .generated_assets import _regular_target

    name = CODEX_PLUGIN_MCP_ASSET
    path = _regular_target(root, name)
    current = path.read_bytes() if path.exists() else None
    expected = previous_files.get(name)
    canonical_stdio = codex_plugin_transport_bytes()
    portable_default = codex_portable_transport_bytes()
    portable_routes = (canonical_stdio, portable_default)
    if expected is not None:
        if current is None:
            if selected is None:
                raise ValueError("Owned Codex MCP manifest missing; select the transport explicitly")
        elif hashlib.sha256(current).hexdigest() != expected:
            # A verified release swap can replace an owned HTTP manifest with the
            # incoming portable bytes before the explicit installed generation.
            if not (installed and selected is not None and portable_assets.get(name) == current
                    and _canonical_codex_transport(current) in portable_routes):
                raise ValueError("Managed generation conflict: Codex MCP manifest")
        elif not installed and _canonical_codex_transport(current) not in portable_routes:
            raise ValueError("Portable generation cannot overwrite an installed HTTP MCP route")
    elif current is not None:
        canonical_current = _canonical_codex_transport(current)
        if canonical_current in portable_routes:
            # Recognize the portable default and the legacy stdio source input.
            portable_assets.setdefault(name, current)
        elif not installed or selected is None or portable_assets.get(name) != current:
            raise ValueError("Unowned Codex MCP transport requires explicit one-time migration")
    if not installed:
        return portable_default
    if selected is not None:
        canonical = _canonical_codex_transport(selected)
        if selected != canonical:
            raise ValueError("Selected installed Codex MCP bytes are not canonical")
        return selected
    if expected is not None and current is not None:
        return _canonical_codex_transport(current)
    return portable_default


def write_all_generated(
    cfg: dict[str, Any],
    target_root: Path | str,
    hub_python: Path | None = None,
    serena: Path | None = None,
    *,
    portable_root: Path | str | None = None,
    portable_assets: dict[str, bytes] | None = None,
    recover_owned_generated_conflicts: bool = False,
    include_profiled_plugin_assets: bool = True,
    installed_codex_transport: bytes | None = None,
    portable_source_assets: dict[str, bytes] | None = None,
    portable_source_updates: dict[str, tuple[bytes | None, bytes]] | None = None,
) -> dict[str, list[str]]:
    """Render and validate a coherent generation before replacing managed files."""
    from .generated_assets import publish_generation, read_generation
    import hashlib

    target_root = Path(target_root).absolute()
    python_bin = hub_python or target_root / ".venv" / (
        "Scripts/python.exe" if (target_root / ".venv" / "Scripts").exists() else "bin/python"
    )
    fs = FeatureSet.from_config(cfg)
    if installed_codex_transport is not None and (not include_profiled_plugin_assets or fs.execution_manifest is None):
        raise ValueError("Selected Codex transport requires an installed profiled generation")
    if installed_codex_transport is not None and not (target_root / "plugins/codex/local-ai-hub").is_dir():
        raise ValueError("Selected Codex transport requires a Codex plugin installation")
    if portable_source_assets is not None or portable_source_updates is not None:
        if include_profiled_plugin_assets or installed_codex_transport is not None or portable_source_assets is None:
            raise ValueError("Portable source publication requires an unprofiled source generation")
    portable_assets = dict(portable_assets or {})
    results: dict[str, list[str]] = {"skill": [], "instructions": [], "mcp": [], "schemas": []}
    assets: dict[str, bytes] = {}

    def add(group: str, name: str, content: str) -> None:
        assets[name] = (content.rstrip() + "\n").encode("utf-8")
        results[group].append(str(target_root / name))

    # Source bundles and tracked skill snapshots stay independent of the
    # machine profile used for an install. Installed bundles keep effective
    # profile-specific instructions.
    skill_cfg = cfg
    if not include_profiled_plugin_assets:
        skill_cfg = portable_provider_config(target_root)
    orchestrator = generate_skill_markdown(skill_cfg)
    references = generate_skill_references(skill_cfg)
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
        for provider in ("antigravity", "claude", "codex", "copilot", "cursor", "devin", "gemini"):
            plugin = f"plugins/{provider}/local-ai-hub"
            if not (target_root / plugin).is_dir():
                continue
            if provider == "codex":
                assets[CODEX_PLUGIN_MCP_ASSET] = _select_codex_transport(
                    target_root, previous_files, portable_assets, installed_codex_transport,
                    installed=include_profiled_plugin_assets,
                )
                results["mcp"].append(str(target_root / CODEX_PLUGIN_MCP_ASSET))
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
            files = provider_runtime_asset_hashes(
                target_root / plugin, provider, required=(target_root / "pyproject.toml").is_file(),
            )
            files.update({name[len(plugin) + 1:]: hashlib.sha256(content).hexdigest()
                          for name, content in sorted(assets.items()) if name.startswith(plugin + "/")})
            marker_basis = {"schema_version": 1,
                            "capability_generation": fs.capability_generation if include_profiled_plugin_assets else "portable",
                            "generator_contract": 2, "files": files}
            marker = json_dumps({**marker_basis, "content_id": hashlib.sha256(
                json_dumps(marker_basis, sort_keys=True).encode("utf-8")).hexdigest()})
            add("instructions", f"{plugin}/capability-generation.json", marker)
        add("schemas", "generated/execution-capabilities.json", json_dumps(fs.execution_manifest))
    if portable_source_assets is not None:
        marker_names = {f"plugins/{provider}/local-ai-hub/capability-generation.json"
                        for provider in _PROVIDER_RUNTIME_ASSETS
                        if (target_root / f"plugins/{provider}/local-ai-hub").is_dir()}
        policy_names = {name for name in (
            "plugins/antigravity/local-ai-hub/rules/AGENTS.md",
            "plugins/codex/local-ai-hub/AGENTS.md",
        ) if (target_root / name).is_file()}
        if set(portable_source_assets) != marker_names | policy_names:
            raise ValueError("Portable source publication does not match the known provider markers and policies")
        for name, content in portable_source_assets.items():
            assets[name] = content
            path = str(target_root / name)
            if path not in results["instructions"]:
                results["instructions"].append(path)
    published = publish_generation(
        target_root, assets, capability_generation=fs.capability_generation,
        portable_root=Path(portable_root) if portable_root is not None else None,
        portable_assets=portable_assets,
        recover_owned_generated_conflicts=recover_owned_generated_conflicts,
        **({"portable_source_updates": portable_source_updates or {}} if portable_source_assets is not None else {}),
    )
    results["generation"] = [published["generation_id"]]
    if published.get("recovery_path"):
        results["recovery"] = [published["recovery_path"]]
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
