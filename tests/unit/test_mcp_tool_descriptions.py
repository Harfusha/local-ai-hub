from __future__ import annotations

from local_ai_hub.mcp_tool_descriptions import (
    describe_artifact,
    describe_coord,
    describe_rag,
    describe_repo,
    describe_status,
    describe_task,
    describe_work,
)


def test_work_description_keeps_enabled_submission_contract() -> None:
    def actions(tool: str, _features=None) -> tuple[str, ...]:
        assert tool == "local_ai_work"
        return ("submit", "status")

    description = describe_work(object(), True, actions, lambda tool: f" [trigger:{tool}]")

    assert description.startswith("Run bounded repository implementation")
    assert "Actions: submit, status." in description
    assert "Task text is the default acceptance criterion" in description
    assert "high is active" not in description
    assert "[trigger:local_ai_work]" in description


def test_work_description_keeps_disabled_submission_contract() -> None:
    def actions(tool: str, _features=None) -> tuple[str, ...]:
        assert tool == "local_ai_work"
        return ("status",)

    description = describe_work(object(), True, actions, lambda _tool: "")

    assert description.startswith("Manage existing Local AI Hub work")
    assert "submitting a qualified" not in description
    assert "Actions: status." in description


def test_artifact_description_preserves_lean_and_full_contracts() -> None:
    def actions(tool: str) -> tuple[str, ...]:
        assert tool == "local_ai_artifact"
        return ("get", "slice", "source")

    lean = describe_artifact(True, actions, lambda tool: f" [trigger:{tool}]")
    full = describe_artifact(False, actions, lambda tool: f" [trigger:{tool}]")

    assert "Actions: get, slice, source." in lean
    assert "root-confined" in lean
    assert "returned `next_offset`" in lean and "`expected_file_sha256`" in lean
    assert "[trigger:local_ai_artifact]" in lean
    assert "Evidence IDs start with E." in full
    assert "source or evidence text is required" in full


def test_task_description_keeps_feature_routing_contracts() -> None:
    class Features:
        tasks = True
        status = True
        subagents = False
        subagent_profiles = ()
        background_model = "prep-model"
        fast_model = "fast-model"
        smart_model = "smart-model"
        reasoning_model = "reasoning-model"

        @staticmethod
        def has_any_model() -> bool:
            return True

        @staticmethod
        def supported_task_actions() -> tuple[str, ...]:
            return ("review", "second_opinion", "compress")

    def actions_note(actions: tuple[str, ...]) -> str:
        return f" Actions: {', '.join(actions)}."

    def semantic_contract(enabled: bool, status_enabled: bool) -> str:
        return f" Semantic contract enabled={enabled}; status={status_enabled}."

    lean = describe_task(Features(), True, actions_note, semantic_contract, lambda _tool: " trigger")
    full = describe_task(Features(), False, actions_note, semantic_contract, lambda _tool: " trigger")

    assert "review, independent second opinions, semantic compression" in lean
    assert "Semantic contract enabled=True; status=True." in lean
    assert "Actions: review, second_opinion, compress." in lean
    assert "call `result` only after the job is terminal" not in lean
    assert "Use configured local model routes" in full
    assert "Explicit model overrides must match a configured model" in full
    assert "qualified task envelope" not in full
    assert "quality gate" not in full
    assert "prep-model" not in full and "reasoning-model" not in full
    assert "call `result` only after the job is terminal" not in full
    assert "trigger" in full


def test_benchmark_description_matches_configured_suite_dispatch() -> None:
    class Features:
        tasks = True
        status = True
        subagents = False
        subagent_profiles = ()
        background_model = "prep-model"
        fast_model = "fast-model"
        smart_model = "smart-model"
        reasoning_model = "reasoning-model"

        @staticmethod
        def has_any_model() -> bool:
            return True

        @staticmethod
        def supported_task_actions() -> tuple[str, ...]:
            return ("benchmark",)

    description = describe_task(
        Features(), False, lambda actions: f" Actions: {', '.join(actions)}.",
        lambda _enabled, _status: "", lambda _tool: "",
    )

    assert "`benchmark` runs the configured model suite with a fixed prompt" in description
    assert "does not accept per-input `model`, `prompt`, `timeout_seconds`, or `execution_budget`" in description
    assert "stored results only" not in description


def test_rag_description_keeps_root_and_feature_contracts() -> None:
    class Features:
        rag = True

        @staticmethod
        def supported_rag_actions() -> tuple[str, ...]:
            return ("search", "index", "ingest_document")

    lean = describe_rag(Features(), True, lambda actions: f" Actions: {', '.join(actions)}.", lambda _tool: " trigger")
    full = describe_rag(Features(), False, lambda actions: f" Actions: {', '.join(actions)}.", lambda _tool: " trigger")
    disabled = describe_rag(FeaturesDisabled(), False, lambda _actions: "", lambda _tool: "")

    assert "root-bound workspace" in lean
    assert "RAG backend is disabled" in disabled
    assert "file-incremental and query-cached" in full
    assert "Actions: search, index, ingest_document." in full
    assert "trigger" in full


class FeaturesDisabled:
    rag = False

    @staticmethod
    def supported_rag_actions() -> tuple[str, ...]:
        return ()


def test_coord_description_keeps_agent_os_and_reservation_contracts() -> None:
    class Features:
        agent_os = True

        @staticmethod
        def supported_coord_actions() -> tuple[str, ...]:
            return (
                "gpu_reservation_status",
                "gpu_reservation_release",
                "gpu_reservation_release_authorized",
                "gpu_capacity_lease_release",
                "laya_decision",
                "plan_list",
                "curate_dataset",
            )

    def actions_note(actions) -> str:
        return f" Actions: {', '.join(actions)}."

    description = describe_coord(
        Features(),
        True,
        actions_note,
        lambda: " Plan notes.",
        lambda tool: f" Trigger {tool}.",
    )

    assert description.startswith("Agent OS coordination for task contracts")
    assert "gpu_reservation_release_authorized requires explicit consent=true" in description
    assert "gpu_capacity_lease_release requires exact lease_id" in description
    assert "state_data.memory_audit.used_ids" in description
    assert "Root-scoped plan/task operations require the absolute repository `root`, even when plan or task IDs are supplied" in description
    assert "For large plans, use `plan_board_view` with `root`, `plan_id`, and the exact task ID in `query`" in description
    assert "evaluate_context_source" in description
    assert "subagent_budget" in description
    assert "single_agent" in description
    assert "never launches agents" in description
    assert "gap_code:'unresolved_evidence_gap'" in description
    assert "taskless memory choices require matching repository-scoped source_record_ids" in description
    assert "advisory only" in description
    assert "not_used_reason" in description
    assert "persisted real `session_id`" in description
    assert "`plan_reconcile_steering` requires a matching persisted task session" in description
    assert "never a title or slug" in description
    assert "Malformed metadata and symlinks remain fail-closed." in description
    assert "Plan notes." in description
    assert "Trigger local_ai_coord." in description


def test_repo_description_keeps_disabled_and_lean_contracts() -> None:
    class DisabledFeatures:
        tasks = False
        status = False

        @staticmethod
        def has_any_model() -> bool:
            return False

    class LeanFeatures:
        tasks = True
        status = True
        fast_model = "fast-model"
        smart_model = "smart-model"
        reasoning_model = "reasoning-model"

        @staticmethod
        def has_any_model() -> bool:
            return True

        @staticmethod
        def has_semantic() -> bool:
            return True

        @staticmethod
        def semantic_hint() -> str:
            return "semantic-search"

        @staticmethod
        def supported_repo_actions() -> tuple[str, ...]:
            return ("code_index", "search", "solve", "find_files")

        @staticmethod
        def supported_task_actions() -> tuple[str, ...]:
            return ("reason", "review", "compress")

    tier = lambda description: f"TIER[{description}]"
    actions = lambda values: f" Actions: {', '.join(values)}."
    semantic = lambda enabled, status: f" semantic={enabled},status={status}."
    specialized = lambda tool: f" trigger={tool}."

    disabled = describe_repo(DisabledFeatures(), False, tier, actions, semantic, specialized)
    lean = describe_repo(LeanFeatures(), True, tier, actions, semantic, specialized)

    assert "Local inference is disabled" in disabled
    assert "TIER[" in disabled
    assert "aggregate-bounded responses" in lean
    assert "adaptive context fuses deterministic/indexed evidence" in lean
    assert "fragment exceeds the 512-token review budget" in lean
    assert "exclude generated/minified files" in lean
    assert "`solve` accepts `root`, `task`, `workspace`, `mode`, `max_tokens`, `base`, `staged`, optional real Agent OS `task_id`/`session_id`, and execution_budget" in lean
    assert "Do not pass `phase`, `focus`, `evidence`, or `context` to `solve`" in lean
    assert "For `search`, `path` is an advisory ranking hint and may return other files. Use `local_ai_artifact` with `action=source` for an exact file slice. Optional `search_mode` accepts `lexical`, `rag`, or `hybrid`; `mode` is not valid for that action. When omitted, it selects lexical for code symbols/API endpoints and hybrid for natural-language queries." in lean
    assert "`search` paging uses optional `limit` and `offset`; `top_k` is not a valid argument. Lower `limit` if a response-budget rejection occurs." in lean
    assert "For `review_diff`, pass a bounded `diff` when the working-tree review exceeds the context budget; do not retry the same oversized input." in lean
    assert "actual provider availability, context/resource limits" in lean
    assert "Prior quality evaluation does not gate advisory dispatch" in lean
    assert "quality floors" not in lean
    assert "`find_files` takes `pattern` (plus optional `limit` and `offset`); `query` is not a valid argument" in lean
    assert "Actions: search, code_index, context, solve, review_diff" in lean


def test_status_description_keeps_readiness_and_trigger_contract() -> None:
    description = describe_status(lambda tool: f" trigger={tool}.")

    assert description.startswith("Compact Hub and local-model readiness")
    assert "Use once when Hub or local inference availability affects the next action" in description
    assert "trigger=local_ai_status" in description


import pytest


@pytest.mark.parametrize("lean", [False, True])
@pytest.mark.parametrize("actions", [("transcribe",), ("status", "wait", "result", "cancel"), ("transcribe", "status"), ()])
def test_independent_task_description_has_matching_cues_without_text_model(lean, actions):
    class Features:
        tasks = False
        status = True
        @staticmethod
        def has_any_model():
            return False
        @staticmethod
        def supported_task_actions():
            return actions
    description = describe_task(Features(), lean, lambda values: f" Actions: {', '.join(values)}.",
                                lambda *_a: "", lambda _tool: "")
    assert "Use when:" in description and "Skip when:" in description
    if actions:
        assert "matching exposed action first" in description
        assert "Text-model backends are unnecessary" in description
    else:
        assert "no matching task action is enabled" in description
    if "transcribe" in actions:
        assert "authorized audio" in description
    else:
        assert "Transcribe authorized" not in description
    if set(actions) & {"status", "wait", "result", "cancel"}:
        assert "existing job ID" in description
    else:
        assert "existing job ID" not in description
    assert "optional semantic" not in description.lower()
    assert "backend is unavailable" not in description
    assert "Use when: a bounded semantic task" not in description


@pytest.mark.parametrize("lean", [False, True])
def test_enabled_mixed_task_cues_do_not_hide_independent_reads_or_audio(lean):
    class Features:
        tasks = True
        status = True
        subagents = False
        subagent_profiles = ()
        @staticmethod
        def has_any_model():
            return True
        @staticmethod
        def supported_task_actions():
            return ("reason", "transcribe", "status")
    description = describe_task(Features(), lean, lambda values: f" Actions: {', '.join(values)}.",
                                lambda *_a: "", lambda _tool: "")
    assert "matching exposed action first" in description
    assert "authorized audio" in description and "existing job ID" in description
    assert "exact evidence already answers the semantic question" in description
    assert "For compress, pass" not in description
    assert "call `result` only after" not in description
    assert "Use `retry`" not in description
    assert "Start a short-lived conversation" not in description
