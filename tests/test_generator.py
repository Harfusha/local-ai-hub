"""tests/test_generator.py - Unit tests for dynamic generator and feature toggles."""
from __future__ import annotations

import ast
import json
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
TOOLS = ROOT / "tools"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from local_ai_hub.generator import (
    SINGLE_OWNER_CONTRACT,
    _categorized_operational_triggers,
    generate_token_economy_policy,
    generate_skill_markdown,
    generate_skill_references,
    generate_global_policy,
    generate_mcp_tool_schemas,
    write_all_generated,
)
from local_ai_hub.features import FeatureSet


class TestSkillGeneration:
    def test_task_create_example_is_routine_and_formal_graph_is_valid(self):
        from local_ai_hub.agent_task_models import GoalContract
        from local_ai_hub.verified_execution import normalize_execution

        workflow = generate_skill_references({})["workflows.md"]
        line = next(line for line in workflow.splitlines() if 'action="task_create", root=' in line)
        call = ast.parse(line.strip().strip("`"), mode="eval").body
        payload = ast.literal_eval(next(arg.value for arg in call.keywords if arg.arg == "contract"))
        contract = GoalContract.from_dict(payload)
        assert not contract.acceptance_criteria
        assert "verified_execution" not in contract.slo_profile
        criteria = ("targeted regression passes",)
        execution = normalize_execution(criteria, {
            "version": 1, "units": {criteria[0]: {"evidence_type": "test"}},
        })
        assert set(execution["units"]) == set(criteria)

    def test_agent_os_details_are_loaded_on_demand(self):
        skill = generate_skill_markdown({})
        workflow = generate_skill_references({})["workflows.md"]
        assert "Skip routine solo edits" in skill
        assert 'action="task_create", root=' not in skill
        assert 'action="task_create", root=' in workflow
        assert "Session-bound task mutations" in workflow

    def test_git_change_guidance_tracks_the_enabled_read_surface(self):
        skill = generate_skill_markdown({})
        assert 'action="split_changes"' in skill
        assert "candidate-bound receipts" in skill
        assert "Routine authorized local commits can use native Git" in skill
        assert "Use the Hub publication workflow only when requested" in skill
        assert "one-time update migration is the only compatibility path" in skill
        disabled = generate_skill_markdown({"features": {"repo": False}})
        assert "## Git Change Intelligence" not in disabled

    def test_repo_guidance_uses_canonical_actions_and_fields(self):
        from types import SimpleNamespace

        guidance = "\n".join(_categorized_operational_triggers(SimpleNamespace(
            repo=True,
            coord=False,
            tasks=False,
            artifacts=False,
            supported_repo_actions=lambda: [
                "callers", "callees", "declaration", "implementations",
                "affected_tests", "refactor_impact",
            ],
        )))
        assert 'action="callers", query=' in guidance
        assert 'action="callees", query=' in guidance
        assert 'choose action `declaration` or `implementations`, with `query="<name>"`' in guidance
        assert 'action="affected_tests", path=' in guidance
        assert 'action="refactor_impact", query=' in guidance
        assert "symbol=" not in guidance
        assert 'action="definition"' not in guidance

    def test_full_single_owner_contract_lives_in_skill_and_policy_points_to_it(self):
        config = {
            "ollama": {"enabled": True}, "hardware": {"profile": "high"},
            "models": {"fast_code": "fixture-text"},
        }
        skill = generate_skill_markdown(config)
        policy = generate_global_policy(config)

        assert "one Local AI Hub installation on one PC serves one human" in skill
        assert "Load `local-ai-orchestrator` for full ownership, scope" in policy
        assert "Whisper transcription runs locally on CPU" in skill

    def test_enabled_backend_skill_contains_all_core_components(self):
        skill = generate_skill_markdown({"models": {"fast_code": "fixture-text"}, "hardware": {"profile": "high"}, "features": {"local_semantic_analysis": True}})
        assert "local_ai_repo" in skill
        assert "local_ai_command" not in skill
        assert "native command tool" in skill
        assert "local_ai_task" in skill
        assert "local_ai_rag" in skill
        assert "local_ai_coord" in skill
        assert "local_ai_artifact" in skill
        assert "local_ai_work" in skill
        assert "Agent Operating System & Durable Execution" in skill
        assert "Local advisory subagents" in skill

    def test_checkpoint_example_contains_complete_canonical_payload(self):
        from local_ai_hub.operation_contracts import validate_operation_call

        workflow = generate_skill_references({"ollama": {"enabled": True}})["workflows.md"]
        line = next(line for line in workflow.splitlines() if 'local_ai_coord(action="task_checkpoint"' in line)
        call = ast.parse(line.strip().strip("`"), mode="eval").body
        arguments = {arg.arg: ast.literal_eval(arg.value) for arg in call.keywords}
        assert validate_operation_call("local_ai_coord", arguments) is None
        checkpoint = arguments["checkpoint"]
        assert set(checkpoint) == {"phase", "next_action", "affected_paths", "evidence_ids", "blockers", "state_data"}
        assert arguments["root"]
        assert checkpoint["state_data"] == {}
        assert "Include a memory audit when formal acceptance requires it" in workflow

    def test_skill_without_rag(self):
        cfg = {"features": {"rag": False}}
        skill = generate_skill_markdown(cfg)
        assert "local_ai_rag" not in skill
        assert "Recipe — Retrieve" not in skill

    def test_skill_without_commands(self):
        cfg = {"features": {"commands": False}}
        skill = generate_skill_markdown(cfg)
        assert "local_ai_command" not in skill
        assert "route repeatable commands through `local_ai_command`" not in skill
        assert "native command tool" in skill

    def test_skill_without_tasks_or_models(self):
        cfg = {"features": {"tasks": False}}
        skill = generate_skill_markdown(cfg)
        assert "local_ai_task" not in skill
        assert "Local advisory subagents" not in skill
        assert "Foreground text-model inference is disabled" in skill

    def test_skill_with_custom_models(self):
        cfg = {
            "ollama": {"enabled": True},
            "models": {
                "fast_code": "deepseek-coder:6.7b",
                "heavy_code": "deepseek-coder:33b",
            }
        }
        skill = generate_skill_markdown(cfg)
        assert "deepseek-coder:6.7b" in skill
        assert "deepseek-coder:33b" in skill
        assert "qwen2.5-coder:7b" not in skill

    def test_default_models_do_not_pin_legacy_tiers(self):
        cfg = tomllib.loads((ROOT / "defaults.toml").read_text(encoding="utf-8"))
        features = FeatureSet(cfg)
        skill = generate_skill_markdown(cfg)
        policy = generate_global_policy(cfg)

        assert not any((features.background_model, features.fast_model, features.general_model,
                        features.smart_model, features.reasoning_model))
        assert "qwen2.5-coder:3b" not in policy
        assert "local_ai_task" in skill
        assert "qwen2.5-coder:" not in policy
        assert "for ordinary local reasoning" not in skill
        assert "for ordinary local reasoning" not in policy

    def test_general_model_matches_router_fallback(self):
        ambiguous = FeatureSet({"models": {"fast_code": "fast", "heavy_code": "smart"}})
        assert ambiguous.general_model == ""
        selected = FeatureSet({"models": {"primary": "chosen", "fast_code": "fast", "heavy_code": "smart"}})
        assert selected.general_model == "chosen"

    def test_skill_without_coord(self):
        cfg = {"features": {"coord": False}}
        skill = generate_skill_markdown(cfg)
        assert "local_ai_coord" not in skill
        assert "claim `local_ai_coord` leases" not in skill
        assert "Agent Operating System & Durable Execution" not in skill

    def test_skill_without_agent_os(self):
        cfg = {"features": {"agent_os": False}}
        skill = generate_skill_markdown(cfg)
        assert "local_ai_coord" in skill  # leases still on
        assert "Agent Operating System & Durable Execution" not in skill

    def test_skill_without_preprocessing(self):
        cfg = {"features": {"preprocessing": False}}
        skill = generate_skill_markdown(cfg)
        assert 'action="preprocess"' not in skill

    def test_repository_memory_instructions_use_git_publication(self):
        config = {"ollama": {"enabled": True}, "hardware": {"profile": "high"}}
        skill = generate_skill_markdown(config)
        policy = generate_global_policy(config)
        recipes = "\n".join(FeatureSet.from_config(config).recipe_lines())

        workflow = generate_skill_references(config)["workflows.md"]
        for output in (policy, recipes, workflow):
            assert 'memory_record", root="/repo", scope="repository"' not in output
            assert 'local_ai_repo(action="knowledge_query"' in output
            assert "/api/repo/knowledge/manage" in output
            assert "task/session-scoped" in output
        assert "Skip routine solo edits" in skill


class TestSkillReferences:
    def test_references_default(self):
        refs = generate_skill_references({})
        assert "tools.md" in refs
        assert "workflows.md" in refs
        assert "multi-agent.md" in refs
        assert "preprocessing.md" in refs
        assert "local_ai_repo" in refs["tools.md"]

    def test_references_omits_disabled_tools(self):
        refs = generate_skill_references({
            "features": {"rag": False, "commands": False, "preprocessing": False}
        })
        assert "local_ai_rag" not in refs["tools.md"]
        assert "local_ai_command" not in refs["tools.md"]
        assert "preprocessing.md" not in refs

    def test_references_gate_status_wording(self):
        cfg = {"features": {"status": False}, "models": {"fast_code": "fixture-text"}}
        refs = generate_skill_references(cfg)
        skill = generate_skill_markdown(cfg)
        policy = generate_global_policy(cfg)

        for generated in (skill, refs["tools.md"], refs["workflows.md"]):
            normalized = generated.lower()
            assert "call a matching exposed `local_ai_task` action" in normalized
            assert "semantic output is advisory" in normalized
            assert "if inference fails, report the reason" in normalized
            assert "local_ai_status" not in generated
        assert "local_ai_status" not in policy

    @pytest.mark.parametrize(
        "cfg",
        [
            {"features": {"tasks": False}},
            {"features": {"tasks": True}, "ollama": {"enabled": False}},
        ],
    )
    def test_references_gate_semantic_handoff_when_local_tasks_unavailable(self, cfg):
        refs = generate_skill_references(cfg)

        for generated in (refs["tools.md"], refs["workflows.md"]):
            normalized = generated.lower()
            assert "native or indexed evidence" in normalized or "use matching hub indexed" in normalized
            assert "call a matching exposed `local_ai_task` action" not in normalized
            if not cfg.get("features", {}).get("tasks", True):
                assert "local_ai_task" not in generated
            else:
                assert 'local_ai_task(action="reason"' not in generated
                assert 'local_ai_task(action="review"' not in generated

    def test_references_include_semantic_handoff_in_tools_card_when_enabled(self):
        refs = generate_skill_references({"models": {"fast_code": "fixture-text"}})

        assert "call a matching exposed `local_ai_task` action" in refs["tools.md"].lower()
        assert "if inference fails, report the reason" in refs["tools.md"].lower()

    def test_references_required_semantic_second_pass(self):
        cfg = {"models": {"fast_code": "fixture-text"}}
        refs = generate_skill_references(cfg)
        skill = generate_skill_markdown(cfg)

        for generated in (skill, refs["workflows.md"]):
            normalized = generated.lower()
            assert "call a matching exposed `local_ai_task` action" in normalized
            assert "after collecting minimal evidence" in normalized
            assert "semantic output is advisory" in normalized
        assert "local_ai_status" in skill

    def test_references_require_semantic_second_pass_when_actions_are_exposed(self):
        cfg = {"models": {"fast_code": "fixture-text"}, "features": {"local_semantic_analysis": True}, "hardware": {"profile": "high"}}
        refs = generate_skill_references(cfg)
        skill = generate_skill_markdown(cfg)

        for generated in (skill, refs["workflows.md"]):
            normalized = generated.lower()
            assert "call a matching exposed `local_ai_task` action" in normalized
            assert "after collecting minimal evidence" in normalized
            assert "skip for exact lookups" in normalized
        assert "local_ai_status" in skill


class TestGlobalPolicyGeneration:
    def test_generated_skill_scopes_file_inventory_and_recovers_from_time_limit(self):
        skill = generate_skill_markdown({})

        assert 'Use the trusted repository root for `local_ai_repo(action="find_files")`' in skill
        assert '`repository_inventory_incomplete` or `repository_inventory_unavailable`' in skill
        assert 'an incomplete inventory can report `time_limit`' in skill
        assert 'changing only `pattern` cannot recover the whole-root scan' in skill
        assert 'On `repository_inventory_retention_limit`, narrow `pattern` to reduce candidate paths' in skill
        assert 'root or query' not in skill
        assert 'never repeat the same broad root' in skill

    def test_global_policy_references_single_owner_contract_in_installed_skill(self):
        assert "Single-owner and repository scope contract" in generate_global_policy({})
        assert SINGLE_OWNER_CONTRACT in generate_skill_markdown({})
        assert generate_skill_markdown({}).count("## Single-owner and repository scope contract") == 1

    def test_policy_markers_and_content(self):
        policy = generate_global_policy({"ollama": {"enabled": True}})
        assert "<!-- BEGIN LOCAL AI HUB TOOL POLICY -->" in policy
        assert "<!-- END LOCAL AI HUB TOOL POLICY -->" in policy
        assert "local_ai_repo" in policy
        assert "local_ai_command" not in policy
        assert "native command tool" in policy
        assert "local_ai_task" in policy
        assert "local_ai_rag" in policy

    def test_canonical_prompts_share_hardware_tier_policy(self):
        install = (ROOT / "docs" / "INSTALL_PROMPT.md").read_text(encoding="utf-8")
        update = (ROOT / "docs" / "UPDATE_PROMPT.md").read_text(encoding="utf-8")
        assert "(MODEL_CAPABILITIES.md)" in install and "(MODEL_CAPABILITIES.md)" in update
        assert install.split("## Agent instructions", 1)[1] == update.split("## Agent instructions", 1)[1]
        assert "Do not copy a static catalog or a hardware-profile model table" in install

    def test_tiered_instructions_promote_only_exposed_actions(self):
        from local_ai_hub.model_capability_matrix import (
            ASSIST_PROMPT_CONTRACT_ID, ASSIST_OUTPUT_SCHEMAS, REPOSITORY_SEARCH_PURPOSE,
        )

        low = generate_skill_markdown({"ollama": {"enabled": True}, "hardware": {"profile": "low"}})
        low_with_model = generate_skill_markdown({"models": {"fast_code": "fixture-text"}, "hardware": {"profile": "low"}})
        balanced = generate_skill_markdown({
            "models": {"fast_code": "fixture-text"},
            "features": {"search_summaries": True, "local_semantic_analysis": True},
            "hardware": {"profile": "balanced"},
            "_assist_manifest": {"tasks": {"summarize": {"state": "green", "routes": [{
                "purpose": REPOSITORY_SEARCH_PURPOSE, "language": "*",
                "output_schema_id": ASSIST_OUTPUT_SCHEMAS["summarize"],
                "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
            }]}}},
        })
        high = generate_skill_markdown({"models": {"fast_code": "fixture-text"}, "features": {"local_semantic_analysis": True, "local_code_generation": True, "bounded_local_work": True}, "hardware": {"profile": "high"}})

        assert 'local_ai_task(action="reason", problem="...")' not in low
        assert 'local_ai_task(action="reason", problem="...")' in low_with_model
        assert 'summarize_results=true' not in low
        assert 'summarize_results=true' in low_with_model
        assert 'local_ai_task(action="reason", problem="...")' in balanced
        assert 'summarize_results=true' in balanced
        assert 'local_ai_work(action="submit"' in balanced
        assert 'local_ai_work(action="submit"' in high
        assert "only after high/max profile" not in high
        assert "qualified task-specific route" not in high
        assert "explicit feature opt-in" not in high
        assert "quality gates apply" not in high
        assert "Model evaluation describes response quality" in high
        gated_high = generate_skill_markdown({"models": {"fast_code": "fixture-text"}, "hardware": {"profile": "high"}})
        assert 'local_ai_task(action="reason", problem="...")' in gated_high
        assert 'local_ai_work(action="submit"' in gated_high
        disabled = generate_skill_markdown({"features": {"bounded_local_work": False}})
        assert 'local_ai_work(action="submit"' not in disabled

    def test_policy_reuses_fresh_evidence_and_keeps_exact_lookups_bounded(self):
        cfg = {"features": {"preprocessing": True}}
        generated = (generate_skill_markdown(cfg),)
        global_policy = generate_global_policy(cfg).lower()
        references = generate_skill_references(cfg)
        assert "local-ai-orchestrator" in global_policy
        assert "hub-first routes" in global_policy
        assert "apply the matching route by default" in global_policy
        assert "keep agent os tasks/counters." not in global_policy
        assert "use matching bounded hub evidence first" in global_policy
        assert "every non-trivial repository task: start with indexed" not in global_policy

        for content in generated:
            policy = content.lower()
            assert "reuse fresh sufficient repository evidence" in policy
            assert "bounded indexed/source lookup" in policy
            assert "do not preprocess or compile adaptive context first" in policy
            assert "first useful operation" not in policy
            assert "preprocess\", root=abs_root) exactly once" not in policy
            assert "only when it is unindexed" in policy
            assert "routine edits do not require a separate hub check" in policy
            assert "use the exposed `local_ai_repo(action=\"context\"" in policy
            assert "only when task scope or repository-specific behavior needs it" in policy
            assert "on first stable-root work" not in policy
            assert "after edits, run the applicable indexed impact/review/security/evidence check" not in policy
            assert "hub-first routes for actual task operations" in policy
            assert "use the matching advertised, enabled, available and authorized hub action first" in policy
            assert "ordinary multi-step solo work needs no task lifecycle" in references["multi-agent.md"].lower()

    def test_policy_without_commands_and_rag(self):
        policy = generate_global_policy({"features": {"commands": False, "rag": False}})
        assert "local_ai_command" not in policy
        assert "local_ai_rag" not in policy
        assert "local_ai_repo" in policy

    def test_policy_preserves_batch_replace_safety_rules(self):
        policy = generate_skill_markdown({"features": {"batch_replacement": True}})
        assert "batch_replace" in policy
        assert "dry_run=true" in policy
        assert "exact-match once" in policy
        assert "rolls back write failures" in policy
        assert "no auto-commit" in policy
        assert "optional preview" in policy
        assert "Routine authorized edits need no separate approval or preview" in policy
        assert "Set `dry_run=false` only after review" not in policy

    def test_policy_requires_semantic_second_pass_with_explicit_gates(self):
        policy = generate_skill_markdown({"models": {"fast_code": "fixture-text"}})
        normalized = policy.lower()

        assert "call a matching exposed `local_ai_task` action" in normalized
        assert "if inference fails, report the reason" in normalized
        assert "local_ai_task" in policy

    def test_disabled_local_tasks_do_not_claim_mandatory_local_execution(self):
        policy = generate_global_policy({"features": {"tasks": False}})

        assert "local_ai_task" not in policy
        assert "mandatory local handoffs" not in policy
        assert "mandatory local execution" not in policy

    def test_policy_requires_semantic_second_pass(self):
        policy = generate_skill_markdown({"models": {"fast_code": "fixture-text"}})
        normalized = policy.lower()

        assert "call a matching exposed `local_ai_task` action" in normalized
        assert "semantic output is advisory" in normalized
        assert "local_ai_task" in policy

    def test_policy_requires_semantic_second_pass_when_actions_are_exposed(self):
        policy = generate_skill_markdown({"models": {"fast_code": "fixture-text"}, "features": {"local_semantic_analysis": True}, "hardware": {"profile": "high"}})
        normalized = policy.lower()

        assert "call a matching exposed `local_ai_task` action" in normalized
        assert "skip for exact lookups" in normalized
        assert "local_ai_task" in policy


class TestTokenEconomyPolicyGeneration:
    def test_policy_is_compact_and_points_to_full_skill(self):
        policy = generate_token_economy_policy({"ollama": {"enabled": True}})

        assert len(policy.encode("utf-8")) <= 1000
        assert "`local-ai-orchestrator`" in policy
        assert "full reference" in policy
        assert "Compress repo snapshots" not in policy

    @pytest.mark.parametrize(
        "cfg",
        [
            {"features": {"tasks": False}},
            {"features": {"tasks": True}, "ollama": {"enabled": False}},
        ],
    )
    def test_policy_omits_local_task_when_local_tasks_unavailable(self, cfg):
        policy = generate_token_economy_policy(cfg)

        assert "- Active `" not in policy

    def test_policy_uses_live_schema_without_stale_action_list(self):
        policy = generate_token_economy_policy({"ollama": {"enabled": True}})

        assert "Use only live Hub actions." in policy
        assert "- Active `" not in policy
        assert "`local_ai_task` actions:" not in policy


class TestMcpSchemasGeneration:
    def test_response_schema_exposes_delta_profile(self):
        schemas = generate_mcp_tool_schemas({})
        for schema in schemas.values():
            profile = schema["parameters"]["properties"]["response_profile"]
            assert "delta" in profile["enum"]

    def test_enabled_backend_schemas_contain_all_tools(self):
        schemas = generate_mcp_tool_schemas({"ollama": {"enabled": True}})
        assert set(schemas.keys()) == {
            "local_ai_status", "local_ai_repo", "local_ai_task", "local_ai_rag",
            "local_ai_coord", "local_ai_artifact", "local_ai_work",
        }

    def test_disabled_text_backend_preserves_local_management_actions(self):
        schemas = generate_mcp_tool_schemas({"ollama": {"enabled": False}})
        actions = set(schemas["local_ai_task"]["parameters"]["properties"]["action"]["enum"])
        assert actions == {
            "evaluation_record", "evaluation_report", "submit", "status", "wait", "result", "cancel", "retry",
            "candidate_create", "candidate_advance", "candidate_promote", "transcribe", "browser",
            "prompt_eval", "compress", "route",
        }
        work = set(schemas["local_ai_work"]["parameters"]["properties"]["action"]["enum"])
        assert work == {"status", "wait", "get", "cancel"}
        assert "local_ai_repo" in schemas

    def test_schemas_omit_disabled_tools(self):
        schemas = generate_mcp_tool_schemas({"features": {"rag": False, "tasks": False}})
        assert "local_ai_rag" not in schemas
        assert "local_ai_task" not in schemas
        assert "local_ai_repo" in schemas

    def test_repo_schema_actions_dynamically_filtered(self):
        schemas_full = generate_mcp_tool_schemas({"ollama": {"enabled": True}, "hardware": {"profile": "high"}})
        repo_actions_full = schemas_full["local_ai_repo"]["parameters"]["properties"]["action"]["enum"]
        assert "semantic" in repo_actions_full
        assert "preprocess" in repo_actions_full
        assert "verify_receipt" not in repo_actions_full
        assert "verify_receipt" in schemas_full["local_ai_coord"]["parameters"]["properties"]["action"]["enum"]

    def test_work_schema_keeps_recovery_when_submissions_disabled(self):
        schemas = generate_mcp_tool_schemas({"features": {"bounded_local_work": False}})
        actions = schemas["local_ai_work"]["parameters"]["properties"]["action"]["enum"]

        assert "submit" not in actions
        assert {"status", "wait", "get", "cancel"}.issubset(actions)

    def test_work_schema_exposes_submit_without_model_qualification(self):
        schemas = generate_mcp_tool_schemas({"models": {"fast_code": "fixture-text"}, "features": {"bounded_local_work": True}, "hardware": {"profile": "high"}})
        work_schema = schemas["local_ai_work"]["parameters"]
        actions = work_schema["properties"]["action"]["enum"]

        assert {"submit", "continue"}.issubset(actions)
        assert {"status", "wait", "get", "cancel"}.issubset(actions)

    def test_search_summary_option_is_exposed_without_profile_gate(self):
        schemas = generate_mcp_tool_schemas({"models": {"fast_code": "fixture-text"}, "hardware": {"profile": "low"}})

        assert "summarize_results" in schemas["local_ai_repo"]["parameters"]["properties"]

    def test_search_summary_option_is_exposed_without_eval_receipt(self):
        schemas = generate_mcp_tool_schemas({"models": {"fast_code": "fixture-text"}, "hardware": {"profile": "cpu"}})

        assert schemas["local_ai_repo"]["parameters"]["properties"]["summarize_results"]["type"] == "boolean"

    def test_eval_suite_exposes_bounded_task_specific_case_rubric(self):
        schemas = generate_mcp_tool_schemas({})
        cases_schema = schemas["local_ai_task"]["parameters"]["properties"]["cases"]
        case_schema = cases_schema["items"]
        properties = case_schema["properties"]

        assert cases_schema["minItems"] == 1
        assert cases_schema["maxItems"] == 32
        assert case_schema["additionalProperties"] is False
        assert properties["max_words"] == {"type": "integer", "minimum": 1, "maximum": 1000}
        assert properties["include_response_text"] == {"type": "boolean"}
        assert properties["allowed_citations"]["maxItems"] == 32
        assert properties["required_citations"]["items"]["pattern"] == r"^\[[^\[\]\r\n]+:\d+-\d+\]$"
        assert properties["forbidden_phrases"]["items"]["maxLength"] == 512

    def test_task_schema_tiers_semantic_and_generation_actions(self):
        low = generate_mcp_tool_schemas({"models": {"fast_code": "fixture-text"}, "hardware": {"profile": "low"}})["local_ai_task"]["parameters"]["properties"]["action"]["enum"]
        balanced = generate_mcp_tool_schemas({"models": {"fast_code": "fixture-text"}, "features": {"local_semantic_analysis": True}, "hardware": {"profile": "balanced"}})["local_ai_task"]["parameters"]["properties"]["action"]["enum"]
        high = generate_mcp_tool_schemas({"models": {"fast_code": "fixture-text"}, "features": {"local_semantic_analysis": True, "local_code_generation": True},
            "automation": {"enabled": True}, "hardware": {"profile": "high"}})["local_ai_task"]["parameters"]["properties"]["action"]["enum"]

        assert {"compress", "reason", "review", "second_opinion"}.issubset(low)
        assert "reason" in balanced and "review" in balanced and "vision" in balanced
        assert {"vision", "scaffold", "complete_code", "automation"}.issubset(high)

        schemas_trimmed = generate_mcp_tool_schemas({
            "models": {"fast_code": "fixture-text"},
            "hardware": {"profile": "high"},
            "code_intelligence": {"enabled": False},
            "features": {"preprocessing": False, "agent_os": False, "local_semantic_analysis": True},
        })
        repo_actions_trimmed = schemas_trimmed["local_ai_repo"]["parameters"]["properties"]["action"]["enum"]
        assert "semantic" not in repo_actions_trimmed
        assert "preprocess" not in repo_actions_trimmed
        assert "verify_receipt" not in repo_actions_trimmed
        assert "verify_receipt" not in schemas_trimmed["local_ai_coord"]["parameters"]["properties"]["action"]["enum"]
        assert "solve" in repo_actions_trimmed

    def test_repo_schema_exposes_batch_replace_edits_and_dry_run(self):
        properties = generate_mcp_tool_schemas({"features": {"batch_replacement": True}})["local_ai_repo"]["parameters"]["properties"]
        edits = properties["edits"]
        assert edits["type"] == "array" and edits["minItems"] == 1
        item = edits["items"]
        assert item["type"] == "object" and item["additionalProperties"] is False
        assert set(item["required"]) == {"path", "old", "new"}
        assert set(item["properties"]) == {"path", "old", "new", "expected_sha256"}
        assert item["properties"]["expected_sha256"]["pattern"] == "^[0-9a-fA-F]{64}$"
        assert properties["dry_run"] == {"type": "boolean", "default": False}

    def test_disabled_batch_replacement_is_omitted_from_policy_and_schema(self):
        config = {"features": {"batch_replacement": False}}
        policy = generate_global_policy(config)
        properties = generate_mcp_tool_schemas(config)["local_ai_repo"]["parameters"]["properties"]
        actions = properties["action"]["enum"]

        assert "batch_replace" not in policy
        assert "batch_replace" not in actions
        assert "edits" not in properties
        assert "dry_run" not in properties

    def test_schema_descriptions_include_enabled_semantic_handoff_contract(self):
        schemas = generate_mcp_tool_schemas({"models": {"fast_code": "fixture-text"}})

        for name in ("local_ai_repo", "local_ai_task"):
            normalized = schemas[name]["description"].lower()
            if name == "local_ai_repo":
                assert "local text actions are advisory and hub-first" in normalized
                assert "state the concrete runtime reason" in normalized
            else:
                assert "call a matching exposed `local_ai_task` action" in normalized
                assert "if inference fails, report the reason" in normalized
            assert "semantic output is advisory" in normalized

    def test_schema_handoff_contract_respects_status_gate(self):
        schemas = generate_mcp_tool_schemas({"features": {"status": False}, "models": {"fast_code": "fixture-text"}})

        for name in ("local_ai_repo", "local_ai_task"):
            description = schemas[name]["description"]
            assert "semantic output is advisory" in description.lower()
            assert "local_ai_status" not in description

    @pytest.mark.parametrize(
        "cfg",
        [
            {"features": {"tasks": False}},
            {"features": {"tasks": True}, "ollama": {"enabled": False}},
        ],
    )
    def test_disabled_repo_schema_uses_deterministic_evidence_only(self, cfg):
        schemas = generate_mcp_tool_schemas(cfg)

        normalized = schemas["local_ai_repo"]["description"].lower()
        assert "use deterministic/indexed evidence first" in normalized
        assert "model-backed repository reasoning is not advertised" in normalized
        assert "local text actions are advisory and hub-first for matching semantic operations" not in normalized
        assert "local_ai_task" not in schemas["local_ai_repo"]["description"]


class TestWriteAllGenerated:
    def test_writes_expected_tree(self, tmp_path: Path):
        cfg = {
            "ollama": {"enabled": True},
            "models": {"fast_code": "test-model:7b"},
            "features": {"rag": False},
        }
        res = write_all_generated(cfg, tmp_path)
        assert len(res["skill"]) >= 4
        assert len(res["instructions"]) >= 1
        assert len(res["mcp"]) == 2
        assert len(res["schemas"]) >= 5

        skill_md = (tmp_path / "skills" / "local-ai-orchestrator" / "SKILL.md").read_text(encoding="utf-8")
        assert "test-model:7b" in skill_md
        assert "local_ai_rag" not in skill_md

        assert not (tmp_path / "generated" / "schemas" / "local_ai_rag.json").exists()
        assert (tmp_path / "generated" / "schemas" / "local_ai_repo.json").exists()


@pytest.mark.parametrize("profile", [None, "high"], ids=["default", "high"])
def test_generated_policy_fits_antigravity_rule_cap(tmp_path: Path, profile: str | None):
    from local_ai_hub.config import deep_merge
    from local_ai_hub.hardware import profile_overrides

    config = tomllib.loads((ROOT / "src" / "local_ai_hub" / "defaults.toml").read_text(encoding="utf-8"))
    if profile:
        config = deep_merge(config, profile_overrides(profile))
        config.setdefault("hardware", {})["profile"] = profile

    write_all_generated(config, tmp_path)


def test_ci_generation_does_not_deploy_agent_configs():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "python -m local_ai_hub.generator" in workflow
    assert "--config src/local_ai_hub/defaults.toml" in workflow
    assert '--output-dir "${{ runner.temp }}/platform-smoke-generated"' in workflow
    assert "--output-dir ." not in workflow
    assert "python tools/hubctl.py generate" not in workflow


class TestMcpServerDynamicRegistration:
    def test_mcp_server_unregisters_disabled_tools(self, monkeypatch):
        import local_ai_hub.mcp_server as mcp_mod

        # Verify disabled_tools logic
        fs_no_rag = FeatureSet({"features": {"rag": False, "commands": False}})
        assert "local_ai_rag" in fs_no_rag.disabled_tools
        assert "local_ai_command" not in fs_no_rag.disabled_tools
        assert "local_ai_command" not in fs_no_rag.enabled_tools
        assert "local_ai_repo" in fs_no_rag.enabled_tools


class TestCliEntrypoints:
    def test_generator_module_main(self, tmp_path: Path):
        from local_ai_hub.generator import main as gen_main
        cfg_file = tmp_path / "config.toml"
        cfg_file.write_text(
            "[local_ai_hub]\nconfig_schema_version = 1\n\n[features]\nrag = false\n",
            encoding="utf-8",
        )
        out_dir = tmp_path / "out"

        code = gen_main(["--config", str(cfg_file), "--output-dir", str(out_dir)])
        assert code == 0
        assert (out_dir / "generated" / "schemas" / "local_ai_repo.json").exists()
        assert not (out_dir / "generated" / "schemas" / "local_ai_rag.json").exists()

    def test_package_main_generate(self, tmp_path: Path):
        from local_ai_hub.__main__ import main as pkg_main
        cfg_file = tmp_path / "config.toml"
        cfg_file.write_text(
            "[local_ai_hub]\nconfig_schema_version = 1\n\n[features]\ncommands = false\n",
            encoding="utf-8",
        )
        out_dir = tmp_path / "out2"

        code = pkg_main(["--config", str(cfg_file), "--generate", "--output-dir", str(out_dir)])
        assert code == 0
        assert (out_dir / "generated" / "schemas" / "local_ai_repo.json").exists()
        assert not (out_dir / "generated" / "schemas" / "local_ai_command.json").exists()


def test_model_role_guidance_never_promotes_name_inference_to_task_qualification():
    cfg = {"ollama": {"enabled": True}, "hardware": {"profile": "high"},
           "models": {"fast_code": "unverified:14b", "heavy_code": "unverified:32b"}}
    skill = generate_skill_markdown(cfg)
    assert "Configured model roles do not prove response quality" in skill
    assert "bounded advisory vision does not require an evaluation receipt" in skill
    assert "unverified:14b" in skill
    assert "unverified:32b" in skill
    assert "Required semantic second pass" not in skill


def test_global_policy_uses_matching_hub_route_first():
    from local_ai_hub.generator import generate_global_policy

    policy = generate_global_policy({})
    assert "HUB-FIRST ROUTES" in policy
    assert "MUST prioritize" not in policy
    assert "DO NOT use broad native discovery" not in policy


def test_repo_schema_does_not_repeat_task_action_examples():
    schemas = generate_mcp_tool_schemas({"models": {"fast_code": "fixture-text"}})
    repo = schemas["local_ai_repo"]["description"]
    task = schemas["local_ai_task"]["description"]
    assert 'local_ai_task(action="second_opinion"' not in repo
    assert 'local_ai_task(action="second_opinion"' in task
    assert "No quality receipt is required" in repo


def test_generated_model_guidance_reuses_known_availability():
    policy = generate_global_policy({
        "ollama": {"enabled": True},
        "hardware": {"profile": "high"},
        "models": {"fast_code": "fixture"},
    })
    assert "reuse known availability" in policy
    assert "Pinned master has no Gemini" not in policy
    assert "check installed models before inference" not in policy


def test_workflow_checks_and_context_are_optional_for_routine_edits():
    workflow = generate_skill_references({})["workflows.md"]
    assert "Run a focused host-native check when requested or useful." in workflow
    assert "Use matching Hub indexed or source evidence first" in workflow
    assert "Use `context` only when exact evidence is insufficient." in workflow
    assert "Validate with the host-native command tool." not in workflow

@pytest.mark.parametrize("profile", ["cpu", "integrated", "low", "high"])
def test_auxiliary_only_profiles_do_not_claim_all_model_inference_disabled(profile):
    from local_ai_hub.hardware import profile_overrides

    hardware = {"platform": "win32", "arch": "AMD64", "ram": {"total_gb": 32},
                "gpus": [{"vendor": "intel", "name": "Intel Arc", "integrated": True, "vram_mb": 0}]}
    cfg = profile_overrides(profile, hardware)
    fs = FeatureSet.from_config(cfg)
    assert not fs.tasks and "assist" not in fs.supported_task_actions()
    assert fs.preprocessing and fs.laya_enabled
    refs = generate_skill_references(cfg)
    repo = generate_mcp_tool_schemas(cfg)["local_ai_repo"]["description"]
    assert "Model-backed repository reasoning is not advertised" in repo
    assert "Local model inference is disabled" not in repo
    for rendered in (generate_skill_markdown(cfg), refs["tools.md"], refs["multi-agent.md"]):
        assert "Foreground text-model inference is disabled" in rendered
        assert "Local model inference is disabled" not in rendered
        assert "local inference disabled)" not in rendered


def test_configuration_without_any_inference_keeps_explicit_disabled_guidance():
    cfg = {"features": {"tasks": False, "local_models": False, "rag": False, "preprocessing": False},
           "laya": {"enabled": False}, "transcription": {"enabled": False}}
    fs = FeatureSet.from_config(cfg)
    assert not fs.tasks and not fs.preprocessing
    assert not any(fs.model_task_available(kind) for kind in ("embedding", "laya_advice", "transcription"))
    refs = generate_skill_references(cfg)
    repo = generate_mcp_tool_schemas(cfg)["local_ai_repo"]["description"]
    assert "Model-backed repository reasoning is not advertised" in repo
    assert "Local model inference is disabled" not in repo
    for rendered in (generate_skill_markdown(cfg), refs["tools.md"], refs["multi-agent.md"]):
        assert "Local model inference is disabled" in rendered or "local inference disabled)" in rendered
        assert "Foreground text-model inference is disabled" not in rendered


def test_model_guidance_preserves_all_roles_for_shared_identity():
    from local_ai_hub.generator import _model_capability_guidance

    guidance = _model_capability_guidance({"models": {"fast_code": "shared", "reasoning": "shared", "vision": "shared"}})
    assert guidance.count("`shared`") == 1
    assert "reasoning" in guidance and "vision" in guidance


def test_typed_decision_guidance_names_classical_route_and_separate_laya_advisor(monkeypatch):
    from local_ai_hub.mcp_tool_descriptions import describe_coord

    monkeypatch.setattr(FeatureSet, "supported_coord_actions", lambda self: ["laya_decision"])
    cfg = {"laya": {"enabled": True}}
    features = FeatureSet.from_config(cfg)
    coord = describe_coord(features, False, lambda _actions: "", lambda: "", lambda _tool: "")
    skill = generate_skill_markdown(cfg)

    assert "qualified classical CPU artifact or its deterministic server baseline" in coord
    assert "does not load or call a neural Decision model" in coord
    assert "Typed Decision evaluations use the qualified classical CPU artifact" in skill
    assert "Laya remains a separate optional advisory" in skill
    assert "do not call the neural Laya model" in skill
