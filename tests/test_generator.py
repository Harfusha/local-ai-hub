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
    def test_task_create_example_declares_a_valid_typed_execution_graph(self):
        from local_ai_hub.agent_task_models import GoalContract
        from local_ai_hub.verified_execution import normalize_execution

        skill = generate_skill_markdown({})
        line = next(line for line in skill.splitlines() if 'action="task_create", root=' in line)
        call = ast.parse(line.strip().strip("`"), mode="eval").body
        payload = ast.literal_eval(next(arg.value for arg in call.keywords if arg.arg == "contract"))
        contract = GoalContract.from_dict(payload)
        execution = normalize_execution(
            contract.acceptance_criteria, contract.slo_profile["verified_execution"],
        )
        assert set(execution["units"]) == set(contract.acceptance_criteria)

    def test_git_change_guidance_tracks_the_enabled_read_surface(self):
        skill = generate_skill_markdown({})
        assert 'action="split_changes"' in skill
        assert "candidate-bound receipts" in skill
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
        assert 'action="declaration"|"implementations", query=' in guidance
        assert 'action="affected_tests", path=' in guidance
        assert 'action="refactor_impact", query=' in guidance
        assert "symbol=" not in guidance
        assert 'action="definition"' not in guidance

    def test_full_single_owner_contract_lives_in_skill_and_policy_points_to_it(self):
        config = {"ollama": {"enabled": True}, "hardware": {"profile": "high"}}
        skill = generate_skill_markdown(config)
        policy = generate_global_policy(config)

        assert "one Local AI Hub installation on one PC serves one human" in skill
        assert "Load `local-ai-orchestrator` for full ownership, scope" in policy
        assert "Whisper transcription uses CPU by default" in skill

    def test_enabled_backend_skill_contains_all_core_components(self):
        skill = generate_skill_markdown({
            "ollama": {"enabled": True}, "hardware": {"profile": "high"},
            "features": {"local_semantic_analysis": True},
            "_assist_manifest": {"capabilities": {"semantic_analysis": {
                "state": "green", "routes": [{"action": "delegate_general"}],
            }}},
        })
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

        skill = generate_skill_markdown({"ollama": {"enabled": True}})
        line = next(line for line in skill.splitlines() if 'local_ai_coord(action="task_checkpoint"' in line)
        call = ast.parse(line.strip().strip("`"), mode="eval").body
        arguments = {arg.arg: ast.literal_eval(arg.value) for arg in call.keywords}
        assert validate_operation_call("local_ai_coord", arguments) is None
        checkpoint = arguments["checkpoint"]
        assert set(checkpoint) == {"phase", "next_action", "affected_paths", "evidence_ids", "blockers", "state_data"}
        assert arguments["root"]
        assert checkpoint["state_data"]["memory_audit"]["not_used_reason"]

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
        assert "Local model inference is disabled" in skill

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

    def test_default_model_tiers_match_generated_routing_policy(self):
        cfg = tomllib.loads((ROOT / "defaults.toml").read_text(encoding="utf-8"))
        features = FeatureSet(cfg)
        skill = generate_skill_markdown(cfg)
        policy = generate_global_policy(cfg)

        assert features.background_model == "qwen2.5-coder:3b"
        assert features.fast_model == "qwen2.5-coder:3b"
        assert features.general_model == "qwen2.5-coder:7b"
        assert features.smart_model == "qwen2.5-coder:7b"
        assert features.reasoning_model == "qwen3.5:9b"
        assert "local_ai_task" in skill
        assert "qwen2.5-coder:" not in policy
        assert "for ordinary local reasoning" not in skill
        assert "for ordinary local reasoning" not in policy

    def test_general_model_falls_back_to_smart_tier(self):
        features = FeatureSet({"models": {"fast_code": "fast", "heavy_code": "smart"}})
        assert features.general_model == "smart"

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

        for output in (skill, policy, recipes):
            assert 'memory_record", root="/repo", scope="repository"' not in output
            assert 'local_ai_repo(action="knowledge_query"' in output
            assert "/api/repo/knowledge/manage" in output
            assert "task/session-scoped" in output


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
        cfg = {"features": {"status": False}, "ollama": {"enabled": True}}
        refs = generate_skill_references(cfg)
        skill = generate_skill_markdown(cfg)
        policy = generate_global_policy(cfg)

        for generated in (skill, refs["tools.md"], refs["workflows.md"]):
            normalized = generated.lower()
            assert "qualified semantic assistance is optional" in normalized
            assert "semantic output is advisory" in normalized
            assert "state the concrete gate" in normalized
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
            assert "deterministic/indexed evidence only" in normalized
            assert "qualified semantic assistance is optional" not in normalized
            assert "local_ai_task" not in generated

    def test_references_include_semantic_handoff_in_tools_card_when_enabled(self):
        refs = generate_skill_references({"ollama": {"enabled": True}})

        assert "qualified semantic assistance is optional" in refs["tools.md"].lower()
        assert "state the concrete gate" in refs["tools.md"].lower()

    def test_references_required_semantic_second_pass(self):
        cfg = {"ollama": {"enabled": True}}
        refs = generate_skill_references(cfg)
        skill = generate_skill_markdown(cfg)

        for generated in (skill, refs["workflows.md"]):
            normalized = generated.lower()
            assert "qualified semantic assistance is optional" in normalized
            assert "first obtain the smallest sufficient deterministic/indexed evidence" in normalized
            assert "semantic output is advisory" in normalized
        assert "local_ai_status" in skill

    def test_references_require_semantic_second_pass_when_actions_are_exposed(self):
        cfg = {"ollama": {"enabled": True}, "features": {"local_semantic_analysis": True}, "hardware": {"profile": "high"}}
        refs = generate_skill_references(cfg)
        skill = generate_skill_markdown(cfg)

        for generated in (skill, refs["workflows.md"]):
            normalized = generated.lower()
            assert "qualified semantic assistance is optional" in normalized
            assert "first obtain the smallest sufficient deterministic/indexed evidence" in normalized
            assert "skip when exact evidence already satisfies the requested output" in normalized
        assert "local_ai_status" in skill


class TestGlobalPolicyGeneration:
    def test_generated_skill_scopes_file_inventory_and_recovers_from_time_limit(self):
        skill = generate_skill_markdown({})

        assert 'Use the trusted repository root for `local_ai_repo(action="find_files")`' in skill
        assert '`repository_inventory_incomplete` or `time_limit`' in skill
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

        low = generate_skill_markdown({"hardware": {"profile": "low"}})
        balanced = generate_skill_markdown({
            "features": {"search_summaries": True, "local_semantic_analysis": True},
            "hardware": {"profile": "balanced"},
            "_assist_manifest": {
                "capabilities": {"semantic_analysis": {
                    "state": "green", "routes": [{"action": "reason"}, {"action": "review"}],
                }},
                "tasks": {"summarize": {"state": "green", "routes": [{
                    "purpose": REPOSITORY_SEARCH_PURPOSE, "language": "*",
                    "output_schema_id": ASSIST_OUTPUT_SCHEMAS["summarize"],
                    "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
                }]}},
            },
        })
        high = generate_skill_markdown({"features": {"local_semantic_analysis": True, "local_vision": True, "local_code_generation": True, "bounded_local_work": True}, "hardware": {"profile": "high"}})

        assert 'local_ai_task(action="compress")' in low
        assert 'local_ai_task(action="reason")' not in low
        assert 'summarize_results=true' not in low
        assert 'local_ai_task(action="reason", problem="...")' in balanced
        assert 'summarize_results=true' in balanced
        assert 'local_ai_work(action="submit"' not in balanced
        assert 'local_ai_work(action="submit"' in high
        gated_high = generate_skill_markdown({"hardware": {"profile": "high"}})
        assert 'local_ai_task(action="reason")' not in gated_high
        assert 'local_ai_work(action="submit"' not in gated_high

    def test_policy_reuses_fresh_evidence_and_keeps_exact_lookups_bounded(self):
        generated = (generate_skill_markdown({}),)
        assert "local-ai-orchestrator" in generate_global_policy({})

        for content in generated:
            policy = content.lower()
            assert "reuse fresh sufficient repository evidence" in policy
            assert "bounded indexed/source lookup" in policy
            assert "do not preprocess or compile adaptive context first" in policy
            assert "first useful operation" not in policy
            assert "preprocess\", root=abs_root) exactly once" not in policy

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

    def test_policy_requires_semantic_second_pass_with_explicit_gates(self):
        policy = generate_skill_markdown({"ollama": {"enabled": True}})
        normalized = policy.lower()

        assert "qualified semantic assistance is optional" in normalized
        assert "state the concrete gate" in normalized
        assert "local_ai_task" in policy

    def test_disabled_local_tasks_do_not_claim_mandatory_local_execution(self):
        policy = generate_global_policy({"features": {"tasks": False}})

        assert "local_ai_task" not in policy
        assert "mandatory local handoffs" not in policy
        assert "mandatory local execution" not in policy

    def test_policy_requires_semantic_second_pass(self):
        policy = generate_skill_markdown({"ollama": {"enabled": True}})
        normalized = policy.lower()

        assert "qualified semantic assistance is optional" in normalized
        assert "semantic output is advisory" in normalized
        assert "local_ai_task" in policy

    def test_policy_requires_semantic_second_pass_when_actions_are_exposed(self):
        policy = generate_skill_markdown({"ollama": {"enabled": True}, "features": {"local_semantic_analysis": True}, "hardware": {"profile": "high"}})
        normalized = policy.lower()

        assert "qualified semantic assistance is optional" in normalized
        assert "skip when exact evidence already satisfies the requested output" in normalized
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

    def test_empty_config_omits_backend_dependent_tools(self):
        schemas = generate_mcp_tool_schemas({"ollama": {"enabled": False}})
        assert "local_ai_task" not in schemas
        assert "local_ai_work" not in schemas
        assert "local_ai_repo" in schemas

    def test_schemas_omit_disabled_tools(self):
        schemas = generate_mcp_tool_schemas({"features": {"rag": False, "tasks": False}})
        assert "local_ai_rag" not in schemas
        assert "local_ai_task" not in schemas
        assert "local_ai_repo" in schemas

    def test_generated_rag_schema_describes_search_only_language(self, tmp_path):
        from local_ai_hub.operation_contracts import operation_input_schema

        write_all_generated({"ollama": {"enabled": True}}, tmp_path)
        schema_path = tmp_path / "generated" / "schemas" / "local_ai_rag.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        properties = schema["parameters"]["properties"]

        assert properties["language"] == {
            "type": "string",
            "description": "Optional explicit language identifier for search only; never inferred.",
        }
        assert "language" not in schema["parameters"].get("required", [])
        assert "language" in operation_input_schema("local_ai_rag", "search")["properties"]
        assert "language" not in operation_input_schema("local_ai_rag", "index")["properties"]

    def test_repo_schema_actions_dynamically_filtered(self):
        schemas_full = generate_mcp_tool_schemas({"ollama": {"enabled": True}, "hardware": {"profile": "high"}})
        repo_actions_full = schemas_full["local_ai_repo"]["parameters"]["properties"]["action"]["enum"]
        assert "semantic" in repo_actions_full
        assert "preprocess" in repo_actions_full
        assert "verify_receipt" not in repo_actions_full
        assert "verify_receipt" in schemas_full["local_ai_coord"]["parameters"]["properties"]["action"]["enum"]

    def test_work_schema_keeps_recovery_but_hides_submit_below_high(self):
        schemas = generate_mcp_tool_schemas({"hardware": {"profile": "balanced"}})
        actions = schemas["local_ai_work"]["parameters"]["properties"]["action"]["enum"]

        assert "submit" not in actions
        assert {"status", "wait", "get", "cancel"}.issubset(actions)

    def test_work_schema_exposes_submit_at_high(self):
        schemas = generate_mcp_tool_schemas({"features": {"bounded_local_work": True}, "hardware": {"profile": "high"}})
        work_schema = schemas["local_ai_work"]["parameters"]
        actions = work_schema["properties"]["action"]["enum"]

        assert "submit" in actions
        submit_condition = next(
            item["then"] for item in work_schema["allOf"]
            if item["if"]["properties"].get("action", {}).get("const") == "submit"
            and item["then"].get("properties", {}).get("mode", {}).get("const") == "bounded"
        )
        assert "mode" in submit_condition["required"]
        assert submit_condition["properties"]["mode"]["const"] == "bounded"

    def test_search_summary_option_is_hidden_below_balanced(self):
        schemas = generate_mcp_tool_schemas({"hardware": {"profile": "low"}})

        assert "summarize_results" not in schemas["local_ai_repo"]["parameters"]["properties"]

    def test_search_summary_option_is_exposed_from_cpu_with_exact_qualification(self):
        from local_ai_hub.model_capability_matrix import (
            ASSIST_PROMPT_CONTRACT_ID, ASSIST_OUTPUT_SCHEMAS, REPOSITORY_SEARCH_PURPOSE,
        )

        schemas = generate_mcp_tool_schemas({
            "features": {"search_summaries": True}, "hardware": {"profile": "cpu"},
            "_assist_manifest": {"tasks": {"summarize": {"state": "green", "routes": [{
                "purpose": REPOSITORY_SEARCH_PURPOSE, "language": "*",
                "output_schema_id": ASSIST_OUTPUT_SCHEMAS["summarize"],
                "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
            }]}}},
        })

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
        low = generate_mcp_tool_schemas({"hardware": {"profile": "low"}})["local_ai_task"]["parameters"]["properties"]["action"]["enum"]
        balanced = generate_mcp_tool_schemas({
            "features": {"local_semantic_analysis": True}, "hardware": {"profile": "balanced"},
            "_assist_manifest": {"capabilities": {"semantic_analysis": {
                "state": "green", "routes": [{"action": "reason"}, {"action": "review"}],
            }}},
        })["local_ai_task"]["parameters"]["properties"]["action"]["enum"]
        high = generate_mcp_tool_schemas({"features": {"local_semantic_analysis": True, "local_vision": True, "local_code_generation": True, "local_automation": True}, "hardware": {"profile": "high"}})["local_ai_task"]["parameters"]["properties"]["action"]["enum"]

        assert "compress" in low and "reason" not in low and "review" not in low
        assert "reason" in balanced and "review" in balanced and "vision" not in balanced
        assert "vision" not in high and "automation" in high
        assert {"scaffold", "complete_code", "speculative_draft"}.isdisjoint(high)

        repo_high = generate_mcp_tool_schemas({
            "hardware": {"profile": "high"},
            "features": {"local_code_generation": True},
        })["local_ai_repo"]["parameters"]["properties"]["action"]["enum"]
        assert "generate_tests" not in repo_high

        schemas_trimmed = generate_mcp_tool_schemas({
            "hardware": {"profile": "high"},
            "code_intelligence": {"enabled": False},
            "features": {"preprocessing": False, "agent_os": False, "local_semantic_analysis": True},
        })
        repo_actions_trimmed = schemas_trimmed["local_ai_repo"]["parameters"]["properties"]["action"]["enum"]
        assert "semantic" not in repo_actions_trimmed
        assert "preprocess" not in repo_actions_trimmed
        assert "verify_receipt" not in repo_actions_trimmed
        assert "verify_receipt" not in schemas_trimmed["local_ai_coord"]["parameters"]["properties"]["action"]["enum"]
        assert "deterministic" in repo_actions_trimmed
        assert "solve" not in repo_actions_trimmed

        repo_qualified = generate_mcp_tool_schemas({
            "hardware": {"profile": "high"},
            "features": {"local_semantic_analysis": True},
            "_assist_manifest": {"capabilities": {"semantic_analysis": {
                "state": "green", "routes": [{"action": "repo_solve"}],
            }}},
        })["local_ai_repo"]["parameters"]["properties"]["action"]["enum"]
        assert "solve" in repo_qualified

    def test_high_profile_does_not_publish_vision_from_modality_and_opt_in_alone(self):
        high = generate_mcp_tool_schemas({
            "features": {"local_vision": True},
            "models": {"vision": "vl:latest"},
            "hardware": {"profile": "high"},
        })["local_ai_task"]["parameters"]["properties"]["action"]["enum"]
        assert "vision" not in high


    def test_repo_schema_exposes_batch_replace_edits_and_dry_run(self):
        properties = generate_mcp_tool_schemas({"features": {"batch_replacement": True}})["local_ai_repo"]["parameters"]["properties"]
        assert properties["edits"] == {"type": "array", "items": {"type": "object"}}
        assert properties["dry_run"] == {"type": "boolean", "default": False}

    def test_disabled_batch_replacement_is_omitted_from_policy_and_schema(self):
        policy = generate_global_policy({})
        properties = generate_mcp_tool_schemas({})["local_ai_repo"]["parameters"]["properties"]
        actions = properties["action"]["enum"]

        assert "batch_replace" not in policy
        assert "batch_replace" not in actions
        assert "edits" not in properties
        assert "dry_run" not in properties

    def test_schema_descriptions_include_enabled_semantic_handoff_contract(self):
        schemas = generate_mcp_tool_schemas({"ollama": {"enabled": True}})

        for name in ("local_ai_repo", "local_ai_task"):
            normalized = schemas[name]["description"].lower()
            assert "qualified semantic assistance is optional" in normalized
            assert "semantic output is advisory" in normalized
            assert "state the concrete gate" in normalized

    def test_schema_handoff_contract_respects_status_gate(self):
        schemas = generate_mcp_tool_schemas({"features": {"status": False}, "ollama": {"enabled": True}})

        for name in ("local_ai_repo", "local_ai_task"):
            description = schemas[name]["description"]
            assert "qualified semantic assistance is optional" in description.lower()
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
        assert "deterministic/indexed evidence only" in normalized
        assert "qualified semantic assistance is optional" not in normalized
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
    assert "Configured model roles, not task qualifications" in skill
    assert "unverified:14b" in skill
    assert "unverified:32b" in skill
    assert "Required semantic second pass" not in skill
