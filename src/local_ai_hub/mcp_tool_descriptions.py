from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from .agent_instruction_contracts import HUB_POST_CALL_FALLBACK, business_logic_discovery_hint
from .operation_contracts import ASSIST_PURPOSE_FORMAT_HINT


def describe_status(specialized_note: Callable[[str], str]) -> str:
    return (
        "Compact Hub and local-model readiness: online state, active model, and VRAM pressure. detail supports only brief."
        " Use once when Hub or local inference availability affects the next action; skip routine checks."
        f"{specialized_note('local_ai_status')}"
    )


def describe_rag(
    features: Any,
    lean_schemas: bool,
    actions_note: Callable[[tuple[str, ...]], str],
    specialized_note: Callable[[str], str],
) -> str:
    if lean_schemas:
        return (
            "Semantic RAG and documentation search with aggregate-bounded responses; response controls: max_response_tokens, response_profile (minimal, compact, delta), reuse_key, extra_fields for additional safe response fields. Actions: search, index, list, docset_index, docset_search, ingest_document, ingest_diagram."
            " Project search/index and ingestion require an explicit absolute authorized root and root-bound workspace. Search ingested documents with action=search in that workspace; docset_index and docset_search require the exact non-empty docset name in workspace, with no default. docset_index also requires root. Document ingestion requires non-empty content; diagram files stay inside that root."
            " Use when: cheaper indexed repository paths cannot answer a bounded semantic retrieval question."
            " Skip when: deterministic/indexed evidence is sufficient or RAG is disabled."
        )
    if not features.rag:
        return (
            "Semantic retrieval — RAG backend is disabled on this installation (`features.rag=false`)."
            " All actions return unsupported=true. Enable RAG in config.toml to activate."
            " Skip when: always (RAG disabled). Use when: never."
        )
    return (
        "Fallback semantic retrieval for the main agent only after deterministic, code_index, search"
        " and preprocessed evidence are insufficient."
        " Keep queries bounded and use it only for bounded semantic retrieval, not open-ended agent orchestration."
        f"{actions_note(features.supported_rag_actions())}"
        f"{specialized_note('local_ai_rag')}"
        " Response controls: max_response_tokens; response_profile minimal|compact|delta; reuse_key; extra_fields selects additional safe response fields retained by the compact projector."
        " Index is file-incremental and query-cached."
        " Do not trigger index repeatedly for a fresh stable workspace."
        " Use when: cheaper indexed repository paths cannot answer a bounded semantic retrieval question."
        " Skip when: deterministic/indexed evidence is sufficient. Native subagent ownership does not affect direct retrieval endpoint use."
        " Project search/index and ingestion require an explicit absolute authorized root and root-bound workspace. Search ingested documents with action=search in that workspace; docset_index and docset_search require the exact non-empty docset name in workspace, with no default. docset_index also requires root. Document ingestion requires non-empty content; diagram files stay inside that root."
    )


def _task_routing_cues(actions: set[str], semantic_enabled: bool) -> str:
    """Describe only work actually advertised; text inference is not a job/audio gate."""
    if not actions:
        return " Use when: never; no matching task action is enabled. Skip when: always while disabled."
    triggers = []
    semantic = actions & {"delegate", "explore", "reason", "review", "second_opinion", "compress", "assist"}
    if semantic_enabled and semantic:
        triggers.append("bounded semantic work after exact evidence leaves a genuine reasoning gap")
    if "transcribe" in actions:
        triggers.append("authorized audio transcription")
    jobs = actions & {"status", "wait", "result", "cancel", "retry"}
    if jobs:
        triggers.append("the matching lifecycle control for an existing job ID")
    if actions - semantic - jobs - {"transcribe"}:
        triggers.append("other matching specialized work listed in the active schema")
    trigger_note = "; ".join(triggers)
    return (
        " Use when: the requested operation matches an enabled Hub action; use the matching exposed action first"
        + (f" for {trigger_note}." if trigger_note else ".")
        + " Skip when: no matching action is exposed, the input or operation is unauthorized, privacy/resource/request bounds fail, the actual route is unavailable, or a fresh result already satisfies the request."
        + (" Skip a model call when exact evidence already answers the semantic question; do not add compulsory scouting or review."
           if semantic_enabled and semantic else "")
        + " Never duplicate work or poll an unresolved operation."
    )


def describe_task(
    features: Any,
    lean_schemas: bool,
    actions_note: Callable[[tuple[str, ...]], str],
    semantic_handoff_contract: Callable[[bool, bool], str],
    specialized_note: Callable[[str], str],
) -> str:
    local_enabled = features.tasks and features.has_any_model()
    supported_actions = features.supported_task_actions()
    semantic_actions = set(supported_actions) & {
        "delegate", "explore", "reason", "review", "second_opinion", "compress"
    }
    action_note = actions_note(tuple(supported_actions))
    action_set = set(supported_actions)
    routing_cues = _task_routing_cues(action_set, local_enabled)
    semantic_labels = []
    if "delegate" in semantic_actions:
        semantic_labels.append("semantic generation")
    if "explore" in semantic_actions:
        semantic_labels.append("exploration")
    if "reason" in semantic_actions:
        semantic_labels.append("reasoning")
    if "review" in semantic_actions:
        semantic_labels.append("review")
    if "second_opinion" in semantic_actions:
        semantic_labels.append("independent second opinions")
    if "compress" in semantic_actions:
        semantic_labels.append("semantic compression")
    assist_note = (
        " For assist, pass task_kind (classify|extract|summarize), "
        f"purpose ({ASSIST_PURPOSE_FORMAT_HINT}), text (1..8192 chars), "
        "optional language (auto|*|2-8 letter code), max_tokens (64..512), model; "
        "classify needs labels (2..12), extract needs fields (1..8), summarize omits both; "
        "omit delivery, task, context, root, and task_id. "
        'Example: local_ai_task(action="assist", task_kind="summarize", purpose="summary", text="...").'
        if "assist" in supported_actions else ""
    )
    semantic_summary = ", ".join(semantic_labels)
    semantic_inputs = {
        "delegate": '`delegate`: `task`',
        "explore": '`explore`: `task`',
        "reason": '`reason`: `problem` and concise `context`',
        "review": '`review`: `code` and optional review instruction in `task`',
        "second_opinion": '`second_opinion`: `question`, optional `candidate`, and supporting evidence in `context`',
        "compress": '`compress`: source in `text`, optional instruction in `task`',
    }
    semantic_input_note = (
        " Action-specific inputs: "
        + "; ".join(semantic_inputs[action] for action in ("delegate", "explore", "reason", "review", "second_opinion", "compress") if action in semantic_actions)
        + "."
        if semantic_actions else ""
    )
    benchmark_hints = []
    if "benchmark" in supported_actions:
        benchmark_hints.append(
            "`benchmark` runs the configured model suite with a fixed prompt; it does not accept per-input `model`, `prompt`, `timeout_seconds`, or `execution_budget`"
        )
    if "hardware_benchmark" in supported_actions:
        benchmark_hints.append(
            "`hardware_benchmark` accepts `model`, `prompt`, `max_tokens`, and `context_tokens` (4096–32768, or exact configured/admitted fixed native 65536/131072/262144), but no `timeout_seconds`"
        )
    benchmark_note = f"Action inputs are strict: {'; '.join(benchmark_hints)}. " if benchmark_hints else ""
    compress_note = (
        " For compress, pass source in `text` and optional instructions in `task`."
        if "compress" in action_set else ""
    )
    job_controls = [f"`{action}`" for action in ("wait", "status") if action in action_set]
    job_note = (
        " For async jobs, call `result` only after the job is terminal."
        if "result" in action_set else ""
    )
    if job_controls:
        job_note += (" While a job is in progress, use one bounded " + " or ".join(job_controls)
                     + " if needed and do independent work instead of polling.")
    retry_note = (
        " Use `retry` with the job ID and absolute root only for a stored job marked safe_to_retry; the server rechecks eligibility and preserves its budget. Never retry an unknown outcome."
        if "retry" in action_set else ""
    )
    conversation_actions = [f"`{action}`" for action in ("delegate", "reason") if action in action_set]
    conversation_note = (
        " Start a short-lived conversation with `conversation=true` on " + " or ".join(conversation_actions)
        + ", then use `continue` with its opaque `conversation_id`; conversations are sync-only and process-memory only."
        if "continue" in action_set and conversation_actions else ""
    )
    if not local_enabled:
        independent_notes = []
        if "transcribe" in supported_actions:
            independent_notes.append(
                "Transcribe authorized local audio with Whisper using `candidate` for the path; "
                "`model` and `language` are optional."
            )
        if set(supported_actions) & {"status", "wait", "result", "cancel"}:
            independent_notes.append("Use the exposed job lifecycle actions with an existing job ID.")
        if independent_notes:
            return (" ".join(independent_notes) + " Text-model backends are unnecessary for those operations. "
                    "Other exposed actions follow their own prerequisites. Runtime availability and resource limits are checked at execution."
                    + job_note + retry_note + action_note + routing_cues)
    if not local_enabled:
        return (
            "Local text inference is disabled on this installation for this tool."
            " Local-model actions return unsupported=true; use exact indexed evidence or authorized native tools for unavailable operations."
            " Other exposed actions keep their independent runtime requirements."
            f"{job_note}{retry_note}{action_note}{routing_cues}"
        )
    if lean_schemas:
        return (
            "Bounded local-model worker. The current schema action enum is authoritative; disabled actions are unavailable. "
            f"{'Exposed work includes ' + semantic_summary + '. ' if semantic_summary else ''}"
            f"{benchmark_note}"
            f"{compress_note} `max_tokens` targets generated output, `max_response_tokens` bounds the response envelope. "
            "Optional execution_budget bounds the whole server request, including retries, fallbacks and auxiliary calls; async delivery preserves it. Status and recovery controls do not accept a new allowance. "
            "On token/context limits or `output_truncated`, trim optional context or output, narrow the diff/artifact, continue from deterministic evidence; never replay an unchanged request or use partial output. "
            f"{job_note}{retry_note}{conversation_note} "
            "An empty active_model does not establish that no models are installed. "
            "Use deterministic/indexed tools for exact facts, symbols, diff and tests. "
            "For host commands or operations without an exposed Hub action (for example `git worktree list`), skip Hub and use the authorized native tool directly. "
            f"{semantic_handoff_contract(bool(semantic_actions) or bool(assist_note), features.status)}"
            f"{assist_note}"
            f"{semantic_input_note}"
            "Command failure diagnosis remains disabled by default; never pass raw logs or open-ended coding. "
            "Codex retains ownership of native subagent orchestration; that does not replace direct Hub endpoint use by the main agent. "
            "Do not wait for a model-quality receipt for ordinary advisory work. Semantic output stays advisory and cannot grant permission or execute changes."
            f"{action_note}{routing_cues}"
        )
    profile_note = ""
    if "delegate" in action_set and features.subagents and features.subagent_profiles:
        profile_names = ", ".join(f"`{profile}`" for profile in features.subagent_profiles)
        profile_note = (
            f" Named advisory profiles ({profile_names}) use Local AI Hub read-only tooling"
            " directly when `root` is supplied."
        )
    return (
        "Bounded local-model worker for the main agent."
        f" {benchmark_note}"
        f" {'Exposed work includes ' + semantic_summary + '.' if semantic_summary else 'No semantic actions are currently exposed by the active schema.'}"
        f"{compress_note} `max_tokens` targets generated output, `max_response_tokens` bounds the response envelope."
        " Optional execution_budget bounds the whole server request, including retries, fallbacks and auxiliary calls; async delivery preserves it. Status and recovery controls do not accept a new allowance."
        " On token/context limits or `output_truncated`, trim optional context or output, narrow the diff/artifact, continue from deterministic evidence; never replay an unchanged request or use partial output."
        f"{job_note}{retry_note}"
        " An empty active_model does not establish that no models are installed."
        " Use configured local model routes and check actual provider/model availability at execution; a configured name or model size does not establish response quality."
        " Explicit model overrides must match a configured model; the runtime checks provider availability, request budget, and resource feasibility."
        f"{profile_note}"
        " Use deterministic/indexed tools for exact facts, symbols, diff and tests; use only actions exposed by the current schema."
        " For host commands or operations without an exposed Hub action (for example `git worktree list`), skip Hub and use the authorized native tool directly; no Hub error or fallback flag is needed."
        f"{semantic_handoff_contract(bool(semantic_actions) or bool(assist_note), features.status)}"
        f"{assist_note}"
        f"{semantic_input_note}"
        " Command failure diagnosis is disabled by default; enable `features.local_diagnostic_dispatch=true` only for one local diagnostic after low-confidence deterministic command parsing with an artifact reference and narrow preview, never raw logs."
        " Local semantic reasoning/review is allowed for bounded architecture or security questions when inputs are sanitized and the matching action is exposed; it remains advisory. Never let the model execute mutations, bypass approval, perform host commands, or replace deterministic validation. Open-ended coding stays with the primary agent unless a separately authorized bounded code action is exposed."
        " Codex manages native subagents directly; the main agent still calls Hub endpoints when applicable, and a Hub call does not imply delegation."
        f"{action_note}"
        f"{specialized_note('local_ai_task')}"
        " `delivery=sync` preserves the foreground contract; `async` returns a durable job now;"
        " `auto` requires a positive `latency_budget_ms` and only defers after sufficient endpoint history shows p95 above it."
        " Evaluation stores only opaque ids, booleans, and numeric metadata; it never stores prompts or source text."
        + (" Async wait is bounded to 90 seconds; never poll loops." if "wait" in action_set else "")
        + conversation_note + routing_cues
    )


def describe_work(
    features: Any,
    lean_schemas: bool,
    action_lookup: Callable[..., Sequence[str]],
    specialized_note: Callable[[str], str],
) -> str:
    actions = action_lookup("local_ai_work", features)
    submit_enabled = "submit" in actions
    bounded = ""
    if submit_enabled:
        bounded = (
            " Use for scoped implementation when useful; model benchmark and task qualification are not required."
            " Task text is the default acceptance criterion unless the user supplies explicit criteria."
            " Supply the repository root and task; exact allowed files are optional and approved commands are needed only to execute commands."
            " Network and Git publication remain disabled unless separately permitted."
            " The primary agent must review the diff, actual tests and integration; a handoff is not task completion."
            " For work owned by the responding process, timed_out=true with in_progress=true is not a terminal result or permission to retry; cancellation is cooperative."
        )
    action_note = f" Actions: {', '.join(actions)}." if actions else " No actions are enabled."
    intro = (
        "Run bounded repository implementation and return a compact handoff."
        if submit_enabled
        else "Manage existing Local AI Hub work only."
    )
    use_when = (
        " Use when: bounded implementation is useful or checking its existing handoff."
        if submit_enabled
        else " Use when: checking, waiting on, retrieving, or cancelling existing work."
    )
    skip_when = (
        " Skip when: the feature is disabled, task needs an unresolved design decision, required credentials or network access are unavailable, or exact repository evidence answers it."
        if submit_enabled else
        " Skip when: no existing work order is relevant."
    )
    if lean_schemas:
        suitability = " Use scoped paths when needed; skip tasks that require unavailable credentials or network access." if submit_enabled else ""
        return intro + bounded + suitability + use_when + skip_when + f"{specialized_note('local_ai_work')}" + " Common controls: max_response_tokens, response_profile (minimal, compact, delta), reuse_key, extra_fields for additional safe response fields. Work projection controls: return_fields selects top-level fields; max_output_tokens bounds handoff text; work profiles are minimal, compact, standard, debug." + action_note
    return (
        intro
        + bounded
        + action_note
        + " Common response controls: max_response_tokens, response_profile=minimal|compact|delta, reuse_key, extra_fields; work projection profile=minimal|compact|standard|debug; return_fields selects only needed top-level fields; "
        + "max_output_tokens bounds the handoff while full details remain artifact-backed."
        + use_when + skip_when
        + specialized_note("local_ai_work")
    )


def describe_artifact(
    lean_schemas: bool,
    action_lookup: Callable[[str], Sequence[str]],
    specialized_note: Callable[[str], str],
) -> str:
    if lean_schemas:
        actions = ", ".join(action_lookup("local_ai_artifact"))
        return (
            f"Fetch an exact source or log slice or bounded binary artifact metadata; binary retrieval never inlines payloads; optional max_response_tokens, response_profile, reuse_key. Actions: {actions}."
            " Source: action=source requires explicit absolute root and path plus optional line_start/line_end; root-confined, file/range/output bounded with SHA-256 provenance."
            " For a partial source slice, continue at returned `next_offset` and pass returned `file_sha256` as `expected_file_sha256`, keeping the same root, path, and range; if the hash changes, start a fresh slice."
            " Use when: exact source or evidence text is required after indexed discovery."
            " Skip when: no source slice is needed or the existing compact result is sufficient."
            f"{specialized_note('local_ai_artifact')}"
        )
    return (
        "Fetch one exact source or log slice or bounded binary artifact metadata. Source reads require an explicit absolute root and path. Binary payloads are never inlined in MCP responses. Evidence IDs start with E."
        " For a partial source slice, continue at returned `next_offset` and pass returned `file_sha256` as `expected_file_sha256`, keeping the same root, path, and range; if the hash changes, start a fresh slice."
        " Use when: exact source or evidence text is required after indexed discovery."
        " Skip when: no source slice is needed or the existing compact result is sufficient."
        f"{specialized_note('local_ai_artifact')}"
    )


def describe_coord(
    features: Any,
    lean_schemas: bool,
    actions_note: Callable[[tuple[str, ...]], str],
    plan_coord_note: Callable[[], str],
    specialized_note: Callable[[str], str],
) -> str:
    supported = set(features.supported_coord_actions())
    argument_note = (
        " Root-scoped plan/task operations require the absolute repository `root`, even when plan or task IDs are supplied. For large plans, use `plan_board_view` with `root`, `plan_id`, and the exact task ID in `query`."
        " Action arguments are strict despite the shared schema: `plan_list` requires `root` and defaults to 50 results; use `offset` or its returned cursor to page and narrow with `query` for a bounded lookup; `plan_get` requires `root` and `plan_id`; oversized reads may return an incomplete error or useful partial content with `file_revision`; for large plans prefer `plan_board_view` with the exact task ID and fetch only needed omitted fields with bounded artifact slices; never replay an unchanged oversized request, repeat a rejected cap, or raise its cap;"
        " `task_checkpoint` requires `root`, `task_id`, and `checkpoint`; use the Agent OS `task_id` returned by `task_create` for the same root, never a plan task ID. Intermediate checkpoints may omit memory_audit. For verified_execution completion with supplied memory items or warnings, `checkpoint.state_data.memory_audit.used_ids` must list IDs actually used; if none were used, `checkpoint.state_data.memory_audit.not_used_reason` must be nonempty. A reason elsewhere fails validation. Omit `max_response_tokens` unless the complete memory receipt is known to fit. A budget rejection means persistence did not start; do not replay the same capped request."
        " For an existing session-bound task, call `task_claim` with its `root`, `task_id`, exact `session_id`, and stable `client_instance_id`. Forward the returned `attempt_fence` and `session_id` with each mutation, retain renewed fences, and use a stable `idempotency_key`. Read `task_get`: send its task's `binding_revision` as `expected_binding_revision` for checkpoint, resume, completion, or cancellation; `task_checkpoint` also requires its `checkpoint_revision` as `expected_revision`. The Hub derives the reviewed binding only after these digests match; explicit binding fields must agree. Do not invent session IDs. OpenCode metadata manages its credentials privately. Ordinary completion needs no verification receipts; explicit verified_execution contracts require their configured evidence."
        " `task_create` requires the canonical nested `contract.goal` and optional `contract.acceptance_criteria` for ordinary tasks; scope belongs inside `contract`. `contract.slo_profile.verified_execution` is optional when creating an ordinary task. If supplied, acceptance criteria are required. Use a version1 graph whose `units` map has one entry for every exact acceptance criterion; each entry needs `evidence_type` set to `test`, `benchmark`, or `source_review`. Invalid graphs are rejected. Keep completion evidence gates intact. `in_progress` is not a task status. `plan_task_edit.task_id` must be the exact ID from `plan_board_view`, never a title or slug. `plan_bind_task` requires an execution task with a persisted real `session_id`; do not invent one or bind before persistence."
        " `plan_task_edit` requires `root`, `plan_id`, `task_id`, `task_data`, and `expected_revision`;"
        " `task_data` accepts only title, description, kind, work_status, depends_on, clarifications, acceptance_criteria, verified_execution, next_action, blocker, order, accountable_role, work_phase, spec_refs, scope, results, and deliveries; it has no free-form `notes` field."
        " On a revision conflict, reload with `plan_get`, reapply the intended changes, and use its current revision; never resend the stale payload. If a `plan_task_edit` response has `mutation_applied=true` with `projection_incomplete` or a response-budget error, the edit already happened: do not retry it; read the current plan and verify its `file_revision` matches before another edit. Omit `blocker` when there is no blocker, and `clarifications` entries must be objects, not strings."
        " `plan_board_view` requires `root`, takes `plan_id`, and uses `query` for the exact task ID. It returns at most 50 cards by default; page with `offset` and `limit` (1-100), using `next_offset` while `has_more` is true. Counts are totals across all matching cards. Use each card's `plan_id`, `task_id`, and `plan_file_revision` as `plan_task_edit` inputs (`expected_revision`). Do not send generic `phase` or `summary`."
        " `plan_reconcile_steering` requires a matching persisted task session; pass `task_id`, `steering_id`, current `expected_revision` and `expected_spec_revision`, `spec_rel_path`, `spec_content`, and `acceptance_criteria` (`summary` is optional). Do not call it before the real task/session binding exists."
        " For plan data, `lifecycle` is draft|active|paused|completed|cancelled|archived; each `spec_refs` item needs `path` and a verified `revision` shaped as `{kind:'git_commit',commit:<40-or-64-lowercase-hex>}` or `{kind:'working',content_sha256:<64-lowercase-hex>}`; each `depends_on` item is `{plan_id,task_id}`. Do not invent revision hashes."
        " If no exposed coordination action covers the requested operation, skip Hub and use the authorized native tool directly; do not call a nearby Hub action to check support."
    )
    laya_note = (
        " Request-scoped typed Laya inference uses local_ai_coord(action='laya_decision', root, laya_operation={action:'evaluate_decision'|'evaluate_context_source'|'runtime_status', ...}) and POST /api/laya/decision. It does not require Agent OS or task_id; task_id is accepted only when a real task is supplied. Ordinary model-route, context-budget, retrieval-strategy, next-step, bounded-delegation, and subagent-budget advice requires current evidence verified for the authorized repository plus a server-derived deterministic baseline. Lifecycle, completion, and watchdog decisions still require a real task. Request-only decisions emit operational telemetry, not supervised candidates. Active routing accepts only validated low-risk advisory suggestions."
        " Repository solve and explicit decomposition requests may return subagent_budget advice: single_agent, parallel_split, or swarm, with single_agent deterministic baseline. The result is request-scoped metadata only and never launches agents or bypasses explicit delegation/profile gates."
        " For an unresolved context gap, evaluate_context_source uses laya_operation={action:'evaluate_context_source',evidence:{gap_code:'unresolved_evidence_gap',source_codes,freshness_codes,coverage_codes,evidence_ids,source_record_ids?,training_content?}}. Source/status/evidence arrays must align; taskless memory choices require matching repository-scoped source_record_ids, while task-scoped memory is available only with a verified task. Hub verifies repository, optional task/session, and evidence provenance. This result is advisory only: retrieve the selected source through its authorized path and keep host permission checks. Laya does not fetch sources or grant access."
        " curate_dataset remains for candidate capture and lifecycle; candidate creation requires an actual task and verified evidence."
        if "laya_decision" in supported else ""
    )
    if lean_schemas:
        actions = sorted(supported)
        reservation_note = (
            " GPU reservation status is owner-global and takes no root; gpu_reservation_release requires consent=true, generation and audit_reason, then expiry or confirmed owner death. gpu_reservation_release_authorized requires explicit consent=true and audit_reason, without a generation or owner-liveness preflight. It releases a valid reservation, including capacity leases for that exact generation, or records a durable operator-release marker when the reservation file is already missing, allowing the scheduler to clear only stale in-memory external admission. gpu_capacity_lease_release requires exact lease_id, owner, generation, consent=true and audit_reason; it releases only an unreserved Laya runtime lease after the owner PID is confirmed absent, with a durable audit entry. Other generations are preserved; release can interrupt GPU work using the released generation. Malformed metadata and symlinks remain fail-closed."
            if {"gpu_reservation_status", "gpu_reservation_release", "gpu_reservation_release_authorized", "gpu_capacity_lease_release"}.issubset(actions)
            else ""
        )
        scheduler_release_note = (
            " gpu_scheduler_capacity_lease_release requires exact scheduler-job lease identity, consent=true and audit_reason; it releases only a lease created before this Hub run when the matching job is absent and Ollama confirms no loaded runner. Probe failures, active jobs/runners, reservation-bound leases and changed generations fail closed; releases are audited."
            if "gpu_scheduler_capacity_lease_release" in actions else ""
        )
        purpose = (
            "Agent OS coordination for task contracts, ownership, checkpoints, and verification receipts; create an Agent OS task when durable tracking or verification is useful"
            if features.agent_os else "Coordination for leases"
        )
        return (
            f"{purpose} with aggregate-bounded responses; optional max_response_tokens, response_profile, reuse_key."
            f"{actions_note(actions)}"
            f"{argument_note}"
            f"{reservation_note}"
            f"{scheduler_release_note}"
            f"{plan_coord_note()}"
            f"{laya_note}"
            " Use when: any non-trivial task benefits from durable state/verification, or Hub workers share edit paths or reusable findings."
            " Skip when: task is a trivial one-step lookup with no shared state to preserve."
            f"{specialized_note('local_ai_coord')}"
        )
    if features.agent_os:
        agent_os_note = (
            " For non-trivial multi-step, long-running, delegated, or acceptance-criteria work, create an Agent OS task contract first;"
            " checkpoint meaningful phases, search/record durable memory as useful, compile context when resuming,"
            " and gate task completion on verification receipts."
        )
        usage_note = (
            " Use when: any non-trivial task benefits from durable state/verification, or Hub workers share edit paths or reusable findings."
            " Skip when: task is a trivial one-step lookup with no shared state to preserve."
        )
    else:
        agent_os_note = ""
        usage_note = (
            " Use when: Hub workers share edit paths, leases, or reusable findings."
            " Skip when: work is isolated and no shared Hub state or memo is involved."
        )
    return (
        "Cross-agent coordination for ownership, checkpoints, and verification receipts."
        f"{actions_note(features.supported_coord_actions())}"
        f"{argument_note}"
        f"{plan_coord_note()}"
        f"{laya_note}"
        f"{agent_os_note}"
        " Claim overlapping edit paths before concurrent Hub work."
        " Use scoped Agent OS memory_find/memory_record for reusable findings; workspace memo actions are operator-only and unavailable through this tool."
        " Native peer subagents are coordinated by Codex rather than by this Hub tool."
        f"{usage_note}"
        f"{specialized_note('local_ai_coord')}"
    )


def describe_repo(
    features: Any,
    lean_schemas: bool,
    tier_repo_description: Callable[[str], str],
    actions_note: Callable[[tuple[str, ...]], str],
    semantic_handoff_contract: Callable[[bool, bool], str],
    specialized_note: Callable[[str], str],
) -> str:
    local_enabled = features.tasks and features.has_any_model()
    semantic_enabled = local_enabled and bool(set(features.supported_task_actions()) & {
        "delegate", "explore", "reason", "review", "second_opinion", "compress",
    })
    semantic_note = (
        " Use an exposed `local_ai_task` action on a configured local route for semantic generation, reasoning, review, independent second opinions or compression when the requested output still needs it."
        if semantic_enabled else ""
    )
    solve_note = (
        " Use `solve` only when exact evidence does not satisfy the requested bounded semantic outcome and the request fits its context and response budgets."
        if local_enabled and "solve" in features.supported_repo_actions() else ""
    )
    repo_actions = getattr(features, "supported_repo_actions", None)
    supported = set(repo_actions()) if callable(repo_actions) else set()
    find_files_note = (
        " `find_files` takes `pattern` (plus optional `limit` and `offset`); `query` is not a valid argument."
        if "find_files" in supported else ""
    )
    replacement_note = (
        " `batch_replace` takes edits=[{path,old,new}] (empty new deletes), optionally expected_sha256 per edit;"
        " use dry_run=true to preview; staged and legacy edit aliases are rejected."
        if "batch_replace" in supported else ""
    )
    argument_note = (
        " Action arguments are strict despite the shared schema: `solve` takes `task`, `context` takes `query`,"
        " `declaration` takes a symbol `query` with an optional path; `git_diff` takes `path` or revision fields;"
        " For `search`, `path` is an advisory ranking hint and may return other files. Use `local_ai_artifact` with `action=source` for an exact file slice. Optional `search_mode` accepts `lexical`, `rag`, or `hybrid`; `mode` is not valid for that action. When omitted, it selects lexical for code symbols/API endpoints and hybrid for natural-language queries."
        " `search` paging uses optional `limit` and `offset`; `top_k` is not a valid argument. Lower `limit` if a response-budget rejection occurs."
        " For `review_diff`, pass a bounded `diff` when the working-tree review exceeds the context budget; do not retry the same oversized input."
        " `solve` accepts `root`, `task`, `workspace`, `mode`, `max_tokens`, `base`, `staged`, optional real Agent OS `task_id`/`session_id`, and execution_budget. Do not pass `phase`, `focus`, `evidence`, or `context` to `solve`; put the complete semantic request in `task`."
        " execution_budget bounds one cost-bearing server request. Client-side pipeline steps are independent requests with their own allowances; no aggregate pipeline execution_budget is accepted. Search plus summarize_results likewise uses separate requests and cannot claim one aggregate allowance."
        " do not pass `focus` or `changed_paths` unless that action allows them."
        " Optional Laya advice uses the current request scope, remaining auxiliary allowance, current repository evidence and a deterministic typed baseline. Request decisions need no Agent OS task_id; explicit models, actual provider availability, context/resource limits, and deterministic/permission/mutation paths remain authoritative. Prior quality evaluation does not gate advisory dispatch. Request-only decisions are telemetry-only and never become supervised task candidates."
        " Each `path_hints` item requires non-empty `path`, `purpose`, and `scope`; provide only verified values, otherwise omit hints."
        f"{find_files_note}{replacement_note}{business_logic_discovery_hint(supported)}"
    )
    if not local_enabled:
        return tier_repo_description(
            "Primary repository worker for repository navigation, symbols, and impact."
            " Local inference is disabled on this installation."
            f"{argument_note}"
            " Serena-backed retrieval or indexing may create .serena metadata in the repository; do not use it when workspace writes are prohibited."
            " Semantic generation, reasoning, review, independent second opinions, and compression are unavailable until a local model backend is enabled."
            " Use deterministic/indexed or authorized native evidence for exact facts, symbols, diffs, and checks when useful."
            " If no exposed Hub action covers an operation (for example `git worktree list`), skip Hub and use the authorized native tool directly; no Hub error or fallback flag is needed."
            f" {HUB_POST_CALL_FALLBACK}"
            " Use when: indexed repository evidence is needed."
            " Skip when: the task is not repository-scoped or fresh evidence already answers it."
        )
    if lean_schemas:
        return tier_repo_description(
            "Primary repository worker for repository navigation, symbols, and impact with aggregate-bounded responses; optional max_response_tokens, response_profile, reuse_key. Reuse fresh sufficient evidence; use bounded indexed/source lookup directly for exact facts. When non-trivial work lacks sufficient fresh evidence, adaptive context fuses deterministic/indexed evidence, Serena, bounded lexical search and RAG, then returns grounded diverse context. Send the task/context rather than handmade grep terms. It accepts guarded task/phase/focus fields, requires evidence IDs and reuse candidates first, treats deterministic/indexed evidence as authoritative, limits local models to ranking/compression of structured evidence, and requires `override_reason` plus approval when requested. Raw model/debug fields require detailed diagnostics enabled by the operator; extra_fields cannot enable them. Omitted mode selects adaptive; explicit fast selects deterministic retrieval. Use deterministic/indexed actions for exact facts, symbols, diff and tests; exact work uses zero model calls, including when complete exact evidence satisfies a quality-mode request."
            f" {HUB_POST_CALL_FALLBACK}"
            " For `review_diff`, prefer Hub-computed root/base/path scope; supplied diff and the final rendered prompt must fit the configured request/context budget. If a fragment exceeds the 512-token review budget and cannot be split safely, narrow by path/diff or exclude generated/minified files; never replay unchanged input. If review exceeds 32 segments, narrow by path or split files. Use `code_index` for indexed symbol lookup. Actions: search, code_index, context, solve, review_diff, callers, dead_code, preprocess (idempotent registration of a stable repository root; do not force-refresh or poll)."
            f"{semantic_note}{solve_note}{semantic_handoff_contract(semantic_enabled, features.status)}"
            " Serena-backed retrieval or indexing may create .serena metadata in the repository; do not use it when workspace writes are prohibited."
            " Use when: repository facts, indexed search or a bounded Hub operation would help."
            " Skip when: the task is not repository-scoped or fresh evidence already answers it and no independent Hub scope exists."
            f"{argument_note}"
        )

    description = (
        "Primary bounded repository worker for repository navigation, symbols, and impact."
        " Serena-backed retrieval or indexing may create .serena metadata in the repository; do not use it when workspace writes are prohibited."
        " Reuse fresh evidence and bounded indexed/source lookup for exact facts; use adaptive context when non-trivial work lacks sufficient fresh evidence."
        " Use the adaptive context orchestrator: deterministic, code_index, Serena, bounded lexical search, and RAG are fused when available;"
        " agreement is ranked, paths are deduplicated/diversified, and optional local models only rerank/compress grounded evidence."
        f" Use deterministic, code_index/search,{' ' + features.semantic_hint() + ',' if features.has_semantic() else ''}"
        " context and solve for bounded evidence and implementation support."
        " Reuse fresh sufficient evidence. For exact file or symbol lookups, use bounded indexed/source lookup directly. Use `context` in adaptive mode only when non-trivial planning, editing, review or testing lacks sufficient fresh evidence; send the task/context, not handmade grep terms. Reuse existing evidence and reuse candidates first, require evidence IDs, and treat deterministic/indexed evidence as authoritative. Guarded overrides require `override_reason` and approval when requested. Raw model/debug fields stay omitted unless requested through `extra_fields`. Omitted mode selects adaptive; explicit fast selects deterministic retrieval."
        f"{solve_note}"
        " Model roles are preferences; use configured routes, then let the runtime check provider availability and actual request/resource limits. Evaluation evidence describes response quality and does not generally gate advisory inference."
        " `review_diff` and `security_audit` are targeted local checks. MCP `review_diff` uses adaptive delivery with a 30-second latency budget; if deferred, follow the returned job ID through exposed `local_ai_task` status/wait/result actions and wait once without replaying the review. Prefer Hub-computed `root`/`base`/optional `path`; supplied diff and the final rendered prompt must fit the configured request/context budget. An unsplittable fragment above the 512-token budget requires narrower paths/diff or excluding generated/minified files. If review exceeds 32 segments, narrow by path or split files instead of replaying unchanged input."
        f"{semantic_note}"
        f"{semantic_handoff_contract(semantic_enabled, features.status)}"
        " Codex separately decides whether to use native Codex subagents;"
        " Local AI Hub does not route or manage those agents."
        " Preprocess only when a stable absolute root is unindexed or its evidence is stale; preprocessing is asynchronous, so never wait/poll/force-refresh it."
        f" Retrieval path: reuse fresh evidence; use bounded deterministic/indexed/source lookup for exact facts and adaptive context only when evidence is insufficient. Context fans out only bounded independent backends, fuses their ranked paths, and stops optional layers on timeout/degradation;"
        " never fan out duplicate native searches or manually translate a task into a long grep-term list."
        " Reuse fresh evidence/artifact slices and never repeat an identical root/query/action while repo state is unchanged."
        " `in_progress` means another owner is doing identical work; retryable/429/503 means back off;"
        " degraded/stale means verify only the affected slice."
        " If no exposed Hub action covers an operation (for example `git worktree list`), skip Hub and use the authorized native tool directly; no Hub error or fallback flag is needed."
        f" {HUB_POST_CALL_FALLBACK}"
        " Always pass the stable absolute project root; never rely on MCP cwd. Never loop or increase timeouts indefinitely."
        f"{argument_note}"
        " Use when: repository facts, indexed search or a bounded Hub operation would help."
        " Skip when: the task is not repository-scoped or fresh evidence already answers it and no independent Hub scope exists."
        f"{actions_note(features.supported_repo_actions())}"
        f"{specialized_note('local_ai_repo')}"
    )
    return tier_repo_description(description)
