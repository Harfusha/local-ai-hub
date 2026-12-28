import importlib.util
import json
import sys

import pytest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, get_args

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_tool_schemas
from local_ai_hub.client import HubClient
from local_ai_hub import mcp_server as local_ai_mcp
from local_ai_hub.operation_contracts import (
    OPERATION_CONTRACTS,
    operation_action_guide,
    operation_actions,
    operation_guide_cards,
    operation_input_schema,
    operation_metadata,
    operation_output_schema,
    operation_parameters_schema,
    operation_tool_input_schema,
    validate_operation_arguments,
    validate_operation_output,
)


TOOL = "local_ai_artifact"


def test_task_route_rejects_ignored_prompt_before_dispatch(monkeypatch):
    monkeypatch.setattr(local_ai_mcp, "FEATURES", FeatureSet({"ollama": {"enabled": True}}))
    tool = "local_ai_task"
    assert validate_operation_arguments(tool, "route", {"task": "classify", "context": "blue"}) is None
    assert "prompt" not in operation_input_schema(tool, "route")["properties"]
    assert "prompt" in validate_operation_arguments(tool, "route", {"prompt": "classify"})
    monkeypatch.setattr(local_ai_mcp.CLIENT, "post", lambda *a, **kw: pytest.fail("unexpected dispatch"))
    result = local_ai_mcp._local_ai_task(action="route", prompt="classify")
    assert result["success"] is False and result["terminal"] is True
    assert "prompt" in result["error"]


def test_legacy_board_adoption_is_not_a_runtime_coord_action():
    assert "plan_adopt_legacy_board" not in operation_actions("local_ai_coord")


def test_split_changes_rejects_legacy_path_and_exposes_changed_paths():
    schema = operation_input_schema("local_ai_repo", "split_changes")
    assert "changed_paths" in schema["properties"]
    assert "path" not in schema["properties"]
    assert schema["properties"]["current_observed_change_set_id"]["pattern"] == "^[0-9a-f]{64}$"
    assert set(schema["properties"]["current_observed_change_set_id"]["type"]) == {"string", "null"}


def test_delta_contract_requires_prior_and_completed_current_summaries():
    from local_ai_hub.operation_contracts import validate_operation_arguments

    split_schema = operation_input_schema("local_ai_repo", "split_changes")
    assert split_schema["properties"]["mode"]["enum"] == [
        "summary", "details", "semantic", "preflight", "pr", "release", "artifact", "delta",
    ]
    assert split_schema["properties"]["mode"]["default"] == "summary"
    assert "expected_revision" in validate_operation_arguments(
        "local_ai_repo", "split_changes", {"root": "C:/fixture", "mode": "delta"},
    )
    assert "current_observed_change_set_id" in validate_operation_arguments(
        "local_ai_repo", "split_changes", {"root": "C:/fixture", "mode": "delta", "expected_revision": "a" * 64},
    )
    assert validate_operation_arguments(
        "local_ai_repo", "split_changes",
        {"root": "C:/fixture", "mode": "delta", "expected_revision": "a" * 64, "current_observed_change_set_id": "b" * 64},
    ) is None
    assert validate_operation_arguments(
        "local_ai_repo", "split_changes", {"root": "C:/fixture", "mode": "adaptive"},
    ) is not None
    assert validate_operation_arguments(
        "local_ai_repo", "split_changes",
        {"action": "split_changes", "root": "C:/fixture", "path": "old.py"},
    ) is not None
    assert validate_operation_arguments(
        "local_ai_repo", "split_changes",
        {"action": "split_changes", "root": "C:/fixture", "changed_paths": ["new.py"]},
    ) is None


def test_session_briefing_requires_canonical_repository_scope():
    schema = operation_input_schema("local_ai_coord", "session_briefing")
    assert "root" in schema["required"]
    assert validate_operation_arguments(
        "local_ai_coord", "session_briefing",
        {"action": "session_briefing", "include": ["board"]},
    ) is not None
    assert validate_operation_arguments(
        "local_ai_coord", "session_briefing",
        {"action": "session_briefing", "root": "C:/fixture", "include": ["board"]},
    ) is None


def test_reachability_dead_code_exposes_bounded_result_limit():
    schema = operation_input_schema("local_ai_repo", "reachability_dead_code")
    assert "limit" in schema["properties"]
    assert schema["properties"]["limit"] == {
        "type": "integer", "minimum": 1, "maximum": 200, "default": 100,
    }
    tool_schema = operation_tool_input_schema("local_ai_repo")
    action_rule = next(
        rule["then"] for rule in tool_schema["then"]["allOf"]
        if rule["if"].get("properties", {}).get("action", {}).get("const") == "reachability_dead_code"
    )
    assert action_rule["properties"]["limit"] == {
        "type": "integer", "minimum": 1, "maximum": 200, "default": 100,
    }
    assert validate_operation_arguments(
        "local_ai_repo",
        "reachability_dead_code",
        {"action": "reachability_dead_code", "root": "C:/fixture", "limit": 1},
    ) is None
    for invalid_limit in (0, 201, True):
        assert validate_operation_arguments(
            "local_ai_repo",
            "reachability_dead_code",
            {"action": "reachability_dead_code", "root": "C:/fixture", "limit": invalid_limit},
        ) is not None
    assert "limit" not in operation_input_schema("local_ai_repo", "source")["properties"]


def test_coord_task_list_exposes_and_scopes_pagination():
    schema = operation_input_schema("local_ai_coord", "task_list")
    assert {"limit", "offset"} <= set(schema["properties"])
    assert schema["properties"]["limit"]["default"] == 20
    tool_schema = operation_tool_input_schema("local_ai_coord")
    task_list_rule = next(
        rule["then"] for rule in tool_schema["then"]["allOf"]
        if rule["if"].get("properties", {}).get("action", {}).get("const") == "task_list"
    )
    assert task_list_rule["properties"]["limit"]["default"] == 20
    assert validate_operation_arguments(
        "local_ai_coord", "task_list",
        {"action": "task_list", "root": "C:/fixture", "limit": 25, "offset": 50},
    ) is None
    assert validate_operation_arguments(
        "local_ai_coord", "task_get",
        {"action": "task_get", "root": "C:/fixture", "limit": 25},
    ) is not None


def test_rag_workspace_list_exposes_bounded_pagination():
    schema = operation_input_schema("local_ai_rag", "list")
    assert schema["properties"]["limit"] == {
        "type": "integer", "minimum": 1, "maximum": 100, "default": 20,
    }
    assert schema["properties"]["offset"] == {
        "type": "integer", "minimum": 0, "maximum": 2_147_483_647, "default": 0,
    }

    tool_schema = operation_tool_input_schema("local_ai_rag")
    assert tool_schema["properties"]["limit"] == schema["properties"]["limit"]
    assert tool_schema["properties"]["offset"] == schema["properties"]["offset"]
    assert validate_operation_arguments(
        "local_ai_rag", "list", {"action": "list", "limit": 4, "offset": 8},
    ) is None
    for invalid_limit in (0, 101, True):
        assert validate_operation_arguments(
            "local_ai_rag", "list", {"action": "list", "limit": invalid_limit, "offset": 0},
        ) is not None
    assert validate_operation_arguments(
        "local_ai_rag", "list", {"action": "list", "limit": 20, "offset": 2_147_483_648},
    ) is not None
    assert validate_operation_arguments(
        "local_ai_rag", "search", {
            "action": "search", "root": "C:/fixture", "query": "needle", "limit": 20,
        },
    ) is not None
    assert validate_operation_arguments(
        "local_ai_rag", "search", {"action": "search", "query": "needle"},
    ) is not None
    assert validate_operation_arguments(
        "local_ai_rag", "index", {"action": "index"},
    ) is not None


def test_coord_task_create_requires_canonical_contract():
    action = OPERATION_CONTRACTS["local_ai_coord"]["actions"]["task_create"]
    assert set(action["required"]) == {"root", "contract"}
    assert set(action["allowed"]) == {"root", "task_id", "contract"}
    schema = operation_input_schema("local_ai_coord", "task_create")
    assert set(schema["required"]) == {"action", "root", "contract"}
    contract_schema = schema["properties"]["contract"]
    assert contract_schema["required"] == ["goal"]
    assert set(contract_schema["properties"]) == {
        "goal", "description", "acceptance_criteria", "scope", "non_goals",
        "constraints", "risk_profile", "slo_profile",
    }
    assert contract_schema["properties"]["acceptance_criteria"] == {
        "type": "array", "items": {"type": "string", "minLength": 1},
    }
    assert contract_schema["properties"]["scope"]["enum"] == [
        "global", "repository", "clone", "worktree", "branch", "task", "session",
    ]
    assert {"goal", "objective"}.isdisjoint(schema["properties"])
    assert "objective" not in operation_tool_input_schema("local_ai_coord")["properties"]
    assert validate_operation_arguments(
        "local_ai_coord", "task_create", {"root": "C:/fixture", "contract": {"goal": "g", "acceptance_criteria": ["criterion"]}},
    ) is None
    for field in ("goal", "objective", "task"):
        assert validate_operation_arguments(
            "local_ai_coord", "task_create", {"root": "C:/fixture", field: "g"},
        ) is not None


def test_coord_task_create_contract_requires_non_empty_goal():
    error = validate_operation_arguments(
        "local_ai_coord", "task_create", {"root": "C:/fixture", "contract": {"goal": "  "}},
    )
    assert error == "task_create requires a contract with a non-empty goal"
    for contract in ({"goal": "g"}, {"goal": "g", "acceptance_criteria": []}):
        assert validate_operation_arguments("local_ai_coord", "task_create", {
            "root": "C:/fixture", "contract": contract,
        }) is None
    for criteria in (None, ["  "], [1]):
        assert validate_operation_arguments("local_ai_coord", "task_create", {
            "root": "C:/fixture", "contract": {"goal": "g", "acceptance_criteria": criteria},
        }) is not None
    for field, value in {
        "goal": "g", "task": "g", "title": "g", "description": "g",
        "acceptance_criteria": ["a"], "criteria": ["a"], "scope": "task",
        "paths": ["src/a.py"], "path": "src/a.py", "file": "src/a.py",
    }.items():
        assert validate_operation_arguments(
            "local_ai_coord", "task_create", {"root": "C:/fixture", "contract": {"goal": "g", "acceptance_criteria": ["criterion"]}, field: value},
        ) is not None


def test_coord_task_create_non_empty_contract_uses_object_constraint():
    schema = operation_parameters_schema("local_ai_coord")
    task_create = next(
        rule["then"] for rule in schema["allOf"]
        if rule.get("if", {}).get("properties", {}).get("action", {}).get("const") == "task_create"
        and "required" in rule.get("then", {}).get("properties", {}).get("contract", {})
    )
    contract = task_create["properties"]["contract"]
    assert contract["required"] == ["goal"]
    assert "minItems" not in contract["properties"]["acceptance_criteria"]
    for payload in ({"goal": "routine"}, {"goal": "routine", "acceptance_criteria": []}):
        assert validate_operation_arguments("local_ai_coord", "task_create",
                                            {"root": "C:/fixture", "contract": payload}) is None
    assert validate_operation_arguments("local_ai_coord", "task_create", {
        "root": "C:/fixture", "contract": {"goal": "formal", "slo_profile": {
            "verified_execution": {"version": 1, "units": {}}
        }},
    }) is not None


def test_context_guard_schema_requires_task_identity_when_guarded():
    for schema in (
        operation_input_schema("local_ai_repo", "context"),
        operation_action_guide("local_ai_repo", "context")["input_schema"],
    ):
        assert any(
            rule.get("if", {}).get("properties", {}).get("guarded", {}).get("const") is True
            and "task_id" in rule.get("then", {}).get("required", ())
            for rule in schema.get("allOf", ())
        )


def test_coord_laya_decision_is_base_action_and_requires_only_repository_root():
    schema = operation_input_schema("local_ai_coord", "laya_decision")
    assert {"root", "laya_operation"} <= set(schema["properties"])
    assert "task_id" not in schema["properties"]
    assert validate_operation_arguments(
        "local_ai_coord",
        "laya_decision",
        {
            "action": "laya_decision",
            "root": "C:/fixture",
            "laya_operation": {"action": "evaluate_decision"},
        },
    ) is None
    assert validate_operation_arguments(
        "local_ai_coord", "laya_decision", {"action": "laya_decision", "laya_operation": {"action": "evaluate_decision"}},
    ) is not None


def test_coord_laya_status_remains_discoverable_without_qualified_advice_model():
    from capability_evidence_support import execution_manifest_for_operations

    config = _config()
    config["features"]["coord"] = True
    config["coord"] = {"enabled": True}
    config["laya"] = {"enabled": True}
    config["_execution_manifest"] = execution_manifest_for_operations(
        (("local_ai_task", "compress"),),
    )
    features = FeatureSet(config)

    assert features.laya is True
    assert "laya_decision" in features.supported_coord_actions()


def test_session_bound_task_checkpoint_accepts_complete_cas_fields():
    allowed = set(OPERATION_CONTRACTS["local_ai_coord"]["actions"]["task_checkpoint"]["allowed"])
    assert {
        "expected_revision", "idempotency_key", "expected_binding", "expected_root", "expected_criteria",
    } <= allowed
    arguments = {
        "action": "task_checkpoint",
        "root": "C:/fixture",
        "task_id": "task-1",
        "checkpoint": {"phase": "verify", "next_action": "run focused test"},
        "expected_revision": "a" * 64,
        "expected_binding": {"goal": "bounded integration", "session_id": "session-1"},
        "expected_root": "C:/fixture",
        "expected_criteria": ["preserve task/session binding"],
        "idempotency_key": "checkpoint-session-1-1",
    }

    assert validate_operation_arguments("local_ai_coord", "task_checkpoint", arguments) is None


def test_rag_docsets_require_explicit_canonical_workspace_and_query():
    index_schema = operation_input_schema("local_ai_rag", "docset_index")
    search_schema = operation_input_schema("local_ai_rag", "docset_search")
    assert "workspace" in index_schema["required"]
    assert set(search_schema["required"]) >= {"workspace", "query"}
    assert validate_operation_arguments(
        "local_ai_rag", "docset_index",
        {"action": "docset_index", "root": "C:/fixture", "workspace": "guides"},
    ) is None
    assert validate_operation_arguments(
        "local_ai_rag", "docset_index",
        {"action": "docset_index", "root": "C:/fixture", "query": "guides"},
    ) is not None
    assert validate_operation_arguments(
        "local_ai_rag", "docset_search",
        {"action": "docset_search", "workspace": "guides", "query": "setup"},
    ) is None
    assert validate_operation_arguments(
        "local_ai_rag", "docset_search", {"action": "docset_search", "query": "setup"},
    ) is not None


@pytest.mark.parametrize("profile", ["compact", "standard"])
def test_internal_guide_documents_preserve_empty_required_fields(profile, monkeypatch):
    from local_ai_hub.agent_diagnostics import project_agent_response
    cards = operation_guide_cards()
    result = project_agent_response(cards, enabled=False)
    assert result["guide_cards"] == cards["guide_cards"]
    assert next(card for card in result["guide_cards"] if card["tool"] == "local_ai_status")["required"] == []



def test_guide_examples_use_current_action_inputs():
    for card in operation_guide_cards()["guide_cards"]:
        example = dict(card["example"])
        if example.get("root") == "ABS_ROOT":
            # Guide cards explicitly describe placeholders and execute none of
            # them. Validate the real input after synthetic scope substitution.
            if card["tool"] == "local_ai_repo":
                assert validate_operation_arguments(card["tool"], example[card["selector"]], example) is not None
            example["root"] = "C:/fixture"
        assert validate_operation_arguments(card["tool"], example[card["selector"]], example) is None


def _config(*, enabled: bool = True) -> dict:
    return {
        "features": {
            "status": False,
            "repo": False,
            "tasks": False,
            "rag": False,
            "commands": False,
            "coord": False,
            "artifacts": enabled,
        },
        "artifacts": {"enabled": True},
        "token_saving": {"compact_responses": True},
    }


def _qualified_assist_manifest(generation: str, kind: str, model: str) -> dict[str, Any]:
    from capability_evidence_support import config as evidence_config, evidence, sync_host_result_task_identity
    from local_ai_hub.model_capability_matrix import ASSIST_OUTPUT_SCHEMAS, resolve_execution_manifest

    records = evidence()
    for section in ("installed", "qualifications", "host_results"):
        records[section][0]["model"] = model
    qualification = records["qualifications"][0]
    qualification.update(
        task_kind=kind,
        purpose="log_level",
        receipt_id=f"{generation}-receipt",
        dataset_hash=f"{generation}-dataset",
        run_id=generation,
    )
    if kind == "extract":
        qualification.update(max_fields=2, output_schema_id=ASSIST_OUTPUT_SCHEMAS[kind])
    sync_host_result_task_identity(records)
    return resolve_execution_manifest(
        evidence_config(),
        installed=records["installed"],
        qualifications=[qualification],
        host_results=records["host_results"],
    )


def test_artifact_registry_drives_feature_actions_and_generated_schema():
    config = _config()
    actions = list(operation_actions(TOOL))
    feature_set = FeatureSet.from_config(config)
    schema = generate_mcp_tool_schemas(config)[TOOL]["parameters"]

    assert actions == ["get", "slice", "list", "source"]
    assert feature_set.supported_artifact_actions() == actions
    assert schema["properties"]["action"]["enum"] == actions
    assert "artifact_id" not in schema.get("required", [])
    requirements = {}
    for rule in schema["allOf"]:
        action_schema = rule["if"]["properties"]["action"]
        action_names = action_schema.get("enum", [action_schema.get("const")])
        for action in action_names:
            if action is not None:
                requirements.setdefault(action, {"required": [], "properties": {}})
                requirements[action]["required"] = sorted(set(
                    requirements[action]["required"] + rule["then"].get("required", [])
                ))
                requirements[action]["properties"].update(rule["then"].get("properties", {}))
    assert requirements["get"]["required"] == ["artifact_id"]
    assert requirements["slice"]["required"] == ["artifact_id"]
    assert requirements["source"]["required"] == ["path", "root"]
    assert requirements["get"]["properties"]["artifact_id"]["minLength"] == 1
    assert schema["properties"]["binary"] == {"type": "boolean", "default": False}


def test_artifact_runtime_validation_matches_action_contract():
    assert validate_operation_arguments(TOOL, "get", {"artifact_id": ""}) == "artifact_id is required for action='get'"
    assert validate_operation_arguments(TOOL, "slice", {"artifact_id": ""}) == "artifact_id is required for action='slice'"
    assert validate_operation_arguments(TOOL, "list", {}) is None
    assert "expected one of get, slice, list" in validate_operation_arguments(TOOL, "unknown", {})
    assert validate_operation_arguments(TOOL, "list", {"offset": 0}) == "offset is not valid for action='list'"


def test_memory_record_requires_explicit_identity_and_preserves_session_id(tmp_path):
    assert validate_operation_arguments(
        "local_ai_coord", "memory_record", {"action": "memory_record"}
    ) == "root is required for action='memory_record'"

    valid = {
        "action": "memory_record",
        "root": str(tmp_path),
        "scope": "session",
        "key": "finding",
        "value": "value",
        "session_id": "session-fixture-101",
    }
    assert validate_operation_arguments("local_ai_coord", "memory_record", valid) is None

    for alias_payload in (
        {**valid, "name": "legacy-key"},
        {**valid, "content": "legacy-value"},
        {**valid, "query": "legacy-key"},
    ):
        assert validate_operation_arguments(
            "local_ai_coord", "memory_record", alias_payload
        ) is not None



def test_memory_mutations_accept_absolute_windows_paths_without_accepting_drive_relative():
    for action in ("memory_record", "memory_delete", "memory_promote"):
        payload = {"action": action, "scope": "session", "session_id": "session-fixture"}
        if action == "memory_record":
            payload.update(key="fixture", value="value")
        else:
            payload["record_id"] = "record-test-01"
        if action == "memory_promote":
            payload["target_scope"] = "global"
        for root in ("C:/fixture/repo", r"\\server\share\repo"):
            assert validate_operation_arguments(
                "local_ai_coord", action, {**payload, "root": root},
            ) is None
        for invalid in ("relative/path", "C:relative\\folder", "", "."):
            assert validate_operation_arguments(
                "local_ai_coord", action, {**payload, "root": invalid},
            ) is not None


def test_hub_client_rejects_incomplete_memory_record_before_http():
    calls = []
    client = SimpleNamespace(post=lambda *args, **kwargs: calls.append((args, kwargs)))

    result = HubClient.coord(client, "memory_record")

    assert result["success"] is False
    assert result["error"] == "root is required for action='memory_record'"
    assert calls == []


def test_hub_client_forwards_explicit_memory_record_identity(tmp_path):
    calls = []
    client = SimpleNamespace(
        post=lambda *args, **kwargs: calls.append((args, kwargs)) or {"success": True}
    )

    result = HubClient.coord(
        client,
        "memory_record",
        root=str(tmp_path),
        scope="session",
        key="falsey-value-is-explicit",
        value="",
        session_id="session-fixture-101",
    )

    assert result["success"] is True
    assert len(calls) == 1
    payload = calls[0][0][1]
    assert payload["root"] == str(tmp_path)
    assert payload["scope"] == "session"
    assert payload["key"] == "falsey-value-is-explicit"
    assert payload["value"] == ""
    assert payload["session_id"] == "session-fixture-101"


def test_repository_memory_mutations_are_rejected_before_sqlite_dispatch(tmp_path):
    from local_ai_hub.operation_contracts import operation_parameters_schema

    for action in ("memory_record", "memory_delete", "memory_promote"):
        payload = {"action": action, "root": str(tmp_path), "scope": "repository"}
        if action == "memory_record":
            payload.update(key="finding", value="value")
            expected = "repository memory must be published through /api/repo/knowledge/manage"
        else:
            payload["record_id"] = "record-fixture"
            expected = "repository memory must be changed through /api/repo/knowledge/manage"
        if action == "memory_promote":
            payload["target_scope"] = "task"
        assert validate_operation_arguments("local_ai_coord", action, payload) == expected
        action_rule = next(
            rule for rule in operation_parameters_schema("local_ai_coord")["allOf"]
            if rule.get("if", {}).get("properties", {}).get("action", {}).get("const") == action
        )
        assert "repository" not in action_rule["then"]["properties"]["scope"]["enum"]

    promote_to_repository = {
        "action": "memory_promote", "root": str(tmp_path), "scope": "task",
        "task_id": "task-fixture", "record_id": "record-fixture", "target_scope": "repository",
    }
    assert validate_operation_arguments("local_ai_coord", "memory_promote", promote_to_repository) == (
        "repository memory must be published through /api/repo/knowledge/manage"
    )
    promote_rule = next(
        rule for rule in operation_parameters_schema("local_ai_coord")["allOf"]
        if rule.get("if", {}).get("properties", {}).get("action", {}).get("const") == "memory_promote"
    )
    assert "repository" not in promote_rule["then"]["properties"]["target_scope"]["enum"]


def test_hub_client_rejects_repository_memory_mutations_before_http(tmp_path):
    calls = []
    client = SimpleNamespace(post=lambda *args, **kwargs: calls.append((args, kwargs)))

    result = HubClient.coord(
        client, "memory_delete", root=str(tmp_path), scope="repository", record_id="record-fixture",
    )

    assert result["success"] is False
    assert result["error"] == "repository memory must be changed through /api/repo/knowledge/manage"
    assert calls == []


def test_hub_client_rejects_memory_mutations_without_explicit_root_and_scope():
    calls = []
    client = SimpleNamespace(post=lambda *args, **kwargs: calls.append((args, kwargs)))

    for action in ("memory_delete", "memory_promote"):
        result = HubClient.coord(client, action, record_id="mem_fixture")
        assert result["success"] is False
        assert result["status_code"] == 400
    assert calls == []


def test_artifact_handler_applies_registry_validation_before_backend_call(monkeypatch):
    monkeypatch.setattr(local_ai_mcp, "FEATURES", FeatureSet.from_config(_config()))
    monkeypatch.setattr(local_ai_mcp, "_record_adoption", lambda *args, **kwargs: None)

    result = local_ai_mcp.local_ai_artifact(action="get")

    assert result["success"] is False
    assert result["error"] == "artifact_id is required for action='get'"


def test_artifact_operation_metadata_and_disabled_gate_are_explicit():
    contract = OPERATION_CONTRACTS[TOOL]
    assert contract["feature_gate"] == "artifacts"
    assert contract["timeout"]
    assert contract["projection"] == "artifact"
    assert all(
        operation["side_effects"] == "read_only"
        and operation["idempotent"] is True
        and operation["retry_safe"] is True
        and operation["automatic_replay"] is False
        for operation in contract["actions"].values()
    )
    assert FeatureSet.from_config(_config(enabled=False)).supported_artifact_actions() == []
    assert TOOL not in generate_mcp_tool_schemas(_config(enabled=False))
    expected_parameters = operation_parameters_schema(TOOL)
    generated_parameters = generate_mcp_tool_schemas(_config())[TOOL]["parameters"]
    assert generated_parameters["type"] == expected_parameters["type"]
    assert generated_parameters["allOf"] == expected_parameters["allOf"]
    assert all(
        generated_parameters["properties"][key] == value
        for key, value in expected_parameters["properties"].items()
    )


def test_surface_inventory_uses_generated_operation_contract_metadata():
    spec = importlib.util.spec_from_file_location("surface_inventory_contract_test", ROOT / "tools" / "surface_inventory.py")
    assert spec is not None and spec.loader is not None
    inventory_module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = inventory_module
    spec.loader.exec_module(inventory_module)

    inventory = inventory_module.collect_inventory(ROOT)
    action_findings = {
        row["name"]: row
        for row in inventory_module._findings(inventory)
        if row["surface"] == f"MCP action {TOOL}"
    }
    action_rows = {name: row["contract"] for name, row in action_findings.items()}

    assert set(action_rows) == set(operation_actions(TOOL))
    assert action_rows["get"]["required_fields"] == ["artifact_id"]
    assert action_rows["list"]["required_fields"] == []
    assert all(action_rows[action]["idempotent"] is True for action in action_rows)
    assert all(action_rows[action]["retry_safe"] is True for action in action_rows)
    assert all(action_rows[action]["automatic_replay"] is False for action in action_rows)
    assert all(action_rows[action]["projection"] == "artifact" for action in action_rows)
    assert all(
        "src/local_ai_hub/operation_contracts.py:OPERATION_CONTRACTS" in row["evidence"]
        for row in action_findings.values()
    )


def test_mcp_boundary_rejects_invalid_operation_before_handler(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from local_ai_hub import mcp_server

    called = False

    async def forbidden_handler_call(_name, _arguments, *, convert_result):
        nonlocal called
        called = True
        raise AssertionError("invalid contract must be rejected before handler dispatch")

    monkeypatch.setattr(
        mcp_server,
        "FEATURES",
        SimpleNamespace(repo=True, code_intelligence=False, status=True, agent_os=False),
    )
    monkeypatch.setattr(mcp_server.mcp._tool_manager, "call_tool", forbidden_handler_call)

    response = asyncio.run(
        mcp_server.mcp.call_tool("local_ai_repo", {"action": "graph"})
    )

    assert response[1]["status_code"] == 400
    assert "action" in response[1]["error"]
    assert called is False

    response = asyncio.run(
        mcp_server.mcp.call_tool(
            "local_ai_repo",
            {"action": "context", "root": "C:/fixture", "query": "fixture", "phase": "bogus"},
        )
    )
    assert response[1]["status_code"] == 400
    assert "phase" in response[1]["error"]
    assert called is False

    response = asyncio.run(
        mcp_server.mcp.call_tool("local_ai_status", {"action": "agent_state"})
    )
    assert response[1]["status_code"] == 400
    assert "unexpected argument" in response[1]["error"]
    assert called is False


def test_runtime_validation_uses_gate_selector_and_action_fields():
    from types import SimpleNamespace

    from local_ai_hub.operation_contracts import validate_operation_call

    features = SimpleNamespace(
        repo=True,
        code_intelligence=False,
        status=True,
        work_orchestrator=True,
        hardware_profile="high",
        bounded_work_enabled=True,
    )

    assert validate_operation_call("local_ai_repo", {"action": "search", "root": "C:/fixture"}, features=features) is None
    assert validate_operation_call("local_ai_repo", {"action": "search"}, features=features) == (400, "root is required for action='search'")

    invalid_action = validate_operation_call(
        "local_ai_repo", {"action": "graph"}, features=features
    )
    assert invalid_action is not None
    assert invalid_action[0] == 400
    assert "invalid action" in invalid_action[1]

    disabled = validate_operation_call(
        "local_ai_repo", {"action": "search"}, features=SimpleNamespace(repo=False)
    )
    assert disabled is not None
    assert disabled[0] == 403
    assert "disabled" in disabled[1]

    missing_required = validate_operation_call(
        "local_ai_work", {"action": "submit"}, features=features
    )
    assert missing_required is not None
    assert missing_required[0] == 400
    assert "root is required" in missing_required[1]

    # Only selectors with declared defaults may be omitted.
    assert validate_operation_call("local_ai_status", {}, features=features) is None
    missing_repo_action = validate_operation_call(
        "local_ai_repo", {"query": "x"}, features=features
    )
    assert missing_repo_action is not None
    assert missing_repo_action[0] == 400
    assert "invalid action" in missing_repo_action[1]


def test_registry_metadata_and_selector_schemas_cover_all_public_tools():
    expected_selectors = {
        "local_ai_status": "detail",
        "local_ai_repo": "action",
        "local_ai_task": "action",
        "local_ai_rag": "action",
        "local_ai_coord": "action",
        "local_ai_artifact": "action",
        "local_ai_work": "action",
    }
    config = _config()
    config["features"].update({
        "status": True,
        "repo": True,
        "tasks": True,
        "local_models": True,
        "rag": True,
        "commands": True,
        "coord": True,
        "agent_os": True,
        "artifacts": True,
        "work_orchestrator": True,
        "preprocessing": True,
        "batch_replacement": True,
        "local_semantic_analysis": True,
        "local_code_generation": True,
        "bounded_local_work": True,
    })
    config["hardware"] = {"profile": "high"}
    config.update({
        "automation": {"enabled": True},
        "server": {"auto_start_ollama": True},
        "commands": {"enabled": True},
        "coord": {"enabled": True},
        "preprocessing": {"enabled": True},
        "work_orchestrator": {"enabled": True},
        "code_intelligence": {"enabled": True, "serena_enabled": True},
        "speculative_lint": {"enabled": True},
        "models": {"fast_code": "test-code", "vision": "test-vision"},
    })

    schemas = generate_mcp_tool_schemas(config)

    assert set(OPERATION_CONTRACTS) == set(expected_selectors)
    assert set(schemas) == set(expected_selectors)
    for tool, selector in expected_selectors.items():
        contract = OPERATION_CONTRACTS[tool]
        schema = schemas[tool]
        available = operation_actions(tool, FeatureSet(config))
        assert schema["x-operation-contract"]["actions"] == operation_metadata(tool, FeatureSet(config))["actions"]
        assert schema["parameters"]["properties"][selector]["enum"] == list(available)


@pytest.mark.parametrize(
    ("profile", "opted_in"),
    [(profile, opted_in) for profile in ("cpu", "integrated", "low", "balanced", "medium", "high", "max")
     for opted_in in (False, True)],
)
def test_rag_reranking_availability_ignores_qualification_and_rollout_records(profile, opted_in):
    capability_cell = {"state": "green", "reason": "qualified_and_measured", "routes": [{
        "model": "BAAI/bge-reranker-v2-m3", "model_digest": "a" * 64,
        "receipt_id": "receipt-1", "host_fingerprint": "host-1",
    }]} if opted_in else {"state": "grey", "reason": "insufficient_retrieval_evidence", "routes": []}
    config = {
        "features": {"rag": True, "tasks": True, "local_reranking": opted_in},
        "hardware": {"profile": profile},
        "server": {"auto_start_ollama": True},
        "_assist_manifest": {"capabilities": {"reranking": capability_cell}},
    }

    feature_set = FeatureSet.from_config(config)
    status = feature_set.capability_status()["reranking"]

    assert status["available"] is True
    assert "qualified" not in status
    assert status["state"] == capability_cell["state"]
    assert status["provider_readiness"] == "not_checked"
    assert status["operational_state"] == "available"
    assert status["minimum_profile"] == "cpu"
    assert "search" in feature_set.supported_rag_actions()
    assert status["reason"] is None


def test_rag_reranking_qualification_is_independent_of_task_tool_toggle():
    feature_set = FeatureSet.from_config({
        "features": {"rag": True, "tasks": False, "local_reranking": True},
        "hardware": {"profile": "high"},
        "_assist_manifest": {"capabilities": {"reranking": {"state": "green", "routes": [{
            "model": "BAAI/bge-reranker-v2-m3", "model_digest": "a" * 64,
            "receipt_id": "receipt-1", "host_fingerprint": "host-1",
        }]}}},
    })
    status = feature_set.capability_status()["reranking"]
    assert "qualified" not in status
    assert status["available"] is True
    assert status["state"] == "green"
    assert status["provider_readiness"] == "not_checked"
    assert status["operational_state"] == "available"


def test_generated_parameters_are_registry_sourced_for_all_eight_tools():
    config = _config()
    config["features"].update({
        "status": True,
        "repo": True,
        "tasks": True,
        "local_models": True,
        "rag": True,
        "commands": True,
        "coord": True,
        "agent_os": True,
        "artifacts": True,
        "work_orchestrator": True,
        "preprocessing": True,
        "batch_replacement": True,
        "local_semantic_analysis": True,
        "local_code_generation": True,
        "bounded_local_work": True,
        "vision": True,
        "code_intelligence": True,
        "serena": True,
    })
    config["hardware"] = {"profile": "high"}
    config.update({
        "automation": {"enabled": True},
        "server": {"auto_start_ollama": True},
        "commands": {"enabled": True},
        "coord": {"enabled": True},
        "preprocessing": {"enabled": True},
        "work_orchestrator": {"enabled": True},
        "code_intelligence": {"enabled": True, "serena_enabled": True},
        "speculative_lint": {"enabled": True},
        "models": {"fast_code": "test-code", "vision": "test-vision"},
    })

    schemas = generate_mcp_tool_schemas(config)

    assert set(schemas) == set(OPERATION_CONTRACTS)
    for tool, schema in schemas.items():
        assert schema["parameters"] == operation_parameters_schema(tool, FeatureSet.from_config(config))


def test_registry_schemas_keep_feature_filters_and_action_specific_requirements():
    from capability_evidence_support import execution_manifest_for_operations

    config = _config()
    config["_execution_manifest"] = execution_manifest_for_operations((
        ("local_ai_work", "submit"), ("local_ai_work", "continue"),
    ))
    config["features"].update({
        "status": True,
        "repo": True,
        "tasks": True,
        "local_models": True,
        "rag": True,
        "commands": True,
        "coord": True,
        "agent_os": False,
        "artifacts": True,
        "work_orchestrator": True,
        "preprocessing": False,
        "batch_replacement": False,
        "vision": False,
        "code_intelligence": False,
        "serena": False,
        "bounded_local_work": True,
    })
    config["hardware"] = {"profile": "high"}
    config.update({
        "server": {"auto_start_ollama": True},
        "commands": {"enabled": True},
        "coord": {"enabled": True},
        "preprocessing": {"enabled": False},
        "work_orchestrator": {"enabled": True},
        "code_intelligence": {"enabled": False, "serena_enabled": False},
        "speculative_lint": {"enabled": False},
        "models": {"fast_code": "test-code", "vision": "test-vision"},
    })

    schemas = generate_mcp_tool_schemas(config)
    feature_set = FeatureSet.from_config(config)
    for tool, schema in schemas.items():
        assert schema["parameters"] == operation_parameters_schema(tool, feature_set)

    status = schemas["local_ai_status"]["parameters"]["properties"]
    repo = schemas["local_ai_repo"]["parameters"]["properties"]
    task = schemas["local_ai_task"]["parameters"]["properties"]
    coord = schemas["local_ai_coord"]["parameters"]["properties"]

    assert "agent_state" not in status["detail"]["enum"]
    assert "action" not in status
    assert "graph" not in repo["action"]["enum"]
    assert "dry_run" not in repo and "edits" not in repo
    assert "" in repo["phase"]["enum"]
    assert {"plan", "edit", "review", "test", "handoff"}.issubset(repo["phase"]["enum"])
    assert "vision" not in task["action"]["enum"]
    assert "local_ai_command" not in schemas
    assert "task_create" not in coord["action"]["enum"]
    assert operation_input_schema("local_ai_coord", "plan_list", feature_set)["properties"]["limit"]["default"] == 50
    assert schemas["local_ai_repo"]["parameters"]["properties"]["max_response_tokens"]["minimum"] == 128

    work_parameters = schemas["local_ai_work"]["parameters"]
    assert work_parameters["required"] == ["action"]
    work_action_rules = {}
    for row in work_parameters["allOf"]:
        action_schema = row["if"]["properties"]["action"]
        action_names = action_schema.get("enum", [action_schema.get("const")])
        for action in action_names:
            if action is not None:
                work_action_rules.setdefault(action, set()).update(row["then"].get("required", []))
    assert work_action_rules["submit"] == {"root", "task", "mode"}
    assert work_action_rules["status"] == {"work_id"}
    assert work_action_rules["continue"] == {"work_id", "answer"}


def test_task_checkpoint_schema_exposes_fencing_contract():
    from local_ai_hub.operation_contracts import operation_argument_hint

    config = _config()
    config["features"].update({"coord": True, "agent_os": True})
    config["coord"] = {"enabled": True}
    feature_set = FeatureSet.from_config(config)
    schemas = generate_mcp_tool_schemas(config)
    coord = schemas["local_ai_coord"]["parameters"]["properties"]
    lifecycle_actions = ("task_checkpoint", "task_transition", "task_complete", "task_resume")
    action_arguments = {
        action: set(operation_argument_hint("local_ai_coord", action, feature_set)["allowed_arguments"])
        for action in lifecycle_actions
    }

    for action in lifecycle_actions:
        assert {"expected_binding", "expected_root", "expected_criteria", "idempotency_key"} <= action_arguments[action]
    assert "expected_revision" in action_arguments["task_checkpoint"]
    assert all("expected_task_revision" not in action_arguments[action] for action in lifecycle_actions)
    assert coord["expected_binding"]["type"] == "object"
    assert coord["expected_root"]["type"] == "string"
    assert coord["expected_criteria"]["type"] == "array"
    assert coord["expected_revision"]["type"] == "string"
    assert not ({"expected_binding", "expected_root", "expected_criteria", "expected_revision"} & set(
        operation_argument_hint("local_ai_coord", "task_list", feature_set)["allowed_arguments"]
    ))


def test_status_uses_only_canonical_detail_schema():
    config = _config()
    config["features"].update({"status": True, "agent_os": True})
    feature_set = FeatureSet.from_config(config)
    schema = generate_mcp_tool_schemas(config)["local_ai_status"]["parameters"]["properties"]
    detail_actions = list(operation_actions("local_ai_status", feature_set))

    assert schema["detail"]["enum"] == detail_actions
    assert "action" not in schema

    import asyncio

    live_tool = next(
        tool for tool in asyncio.run(local_ai_mcp.mcp.list_tools())
        if tool.name == "local_ai_status"
    )
    assert "action" not in live_tool.inputSchema["properties"]


def test_live_repo_action_literal_respects_batch_replacement_feature():
    from local_ai_hub.operation_contracts import operation_tool_input_schema, validate_operation_arguments

    disabled_config = _config()
    disabled_config["features"].update({"repo": True, "batch_replacement": False})
    disabled_features = FeatureSet.from_config(disabled_config)
    enabled_config = _config()
    enabled_config["features"].update({"repo": True, "batch_replacement": True})
    enabled_features = FeatureSet.from_config(enabled_config)

    disabled_actions = get_args(local_ai_mcp._repo_action_type(disabled_features))
    enabled_actions = get_args(local_ai_mcp._repo_action_type(enabled_features))
    assert "batch_replace" not in disabled_actions
    assert "batch_replace" in enabled_actions
    disabled_schema = operation_tool_input_schema("local_ai_repo", disabled_features)
    enabled_schema = operation_tool_input_schema("local_ai_repo", enabled_features)
    assert "edits" not in disabled_schema["properties"]
    assert "dry_run" not in disabled_schema["properties"]
    assert "edits" in enabled_schema["properties"]
    assert "dry_run" in enabled_schema["properties"]
    assert validate_operation_arguments(
        "local_ai_repo", "context", {"edits": []}, features=disabled_features
    ) is not None


def test_repo_search_timeout_respects_120_second_protocol_limit(monkeypatch):
    captured = {}

    def post(path, payload, *, timeout, path_hints=None):
        captured.update(path=path, payload=payload, timeout=timeout, path_hints=path_hints)
        return {"success": True, "results": []}

    monkeypatch.setattr(
        local_ai_mcp,
        "FEATURES",
        SimpleNamespace(
            repo=True,
            enriched_search=False,
            supported_repo_actions=lambda: ["search"],
        ),
    )
    monkeypatch.setattr(local_ai_mcp, "CLIENT", SimpleNamespace(post=post))
    monkeypatch.setattr(local_ai_mcp, "MCP_CFG", {"quick_timeout_seconds": 180})
    monkeypatch.setattr(local_ai_mcp, "_client_root", lambda root: root)

    local_ai_mcp._local_ai_repo_impl(action="search", root="C:/repo", query="needle")

    assert captured == {
        "path": "/api/search",
        "payload": {"root": "C:/repo", "query": "needle", "top_k": 12, "limit": 24, "offset": 0, "enrich": False, "search_mode": "hybrid"},
        "timeout": 120,
        "path_hints": None,
    }

    captured.clear()
    local_ai_mcp._local_ai_repo_impl(
        action="search", root="C:/repo", query="repo_search", search_mode="lexical",
    )
    assert captured["payload"]["search_mode"] == "lexical"
    assert "exact_count" not in captured["payload"]

    with pytest.raises(TypeError, match="unexpected keyword argument 'exact_count'"):
        local_ai_mcp.local_ai_repo(action="search", root="C:/repo", query="needle", exact_count=True)
    with pytest.raises(TypeError, match="unexpected keyword argument 'exact_count'"):
        local_ai_mcp.local_ai_repo(
            action="search", root="C:/repo", query="needle", search_mode="hybrid", exact_count=False,
        )


@pytest.mark.parametrize(
    ("action", "alias_field", "alias_value"),
    (
        ("search", "diff", ""),
        ("search", "task", ""),
        ("search", "workspace", ""),
        ("git_history_search", "max_tokens", 0),
        ("dependency_slice", "relation", ""),
        ("generate_types", "diff", ""),
        ("hotspots", "diff", ""),
        ("hotspots", "max_tokens", 0),
    ),
)
def test_repo_rejects_falsey_retired_aliases(monkeypatch, action, alias_field, alias_value):
    monkeypatch.setattr(
        local_ai_mcp,
        "FEATURES",
        SimpleNamespace(
            repo=True,
            enriched_search=False,
            supported_repo_actions=lambda: [action],
        ),
    )

    result = local_ai_mcp._local_ai_repo_impl(
        action=action,
        root="C:/repo",
        query="needle" if action in {"search", "git_history_search", "dependency_slice"} else None,
        path="src/local_ai_hub/__init__.py" if action == "generate_types" else None,
        **{alias_field: alias_value},
    )

    assert result["success"] is False
    assert alias_field in result["error"]


def test_repo_path_hints_schema_is_bounded_and_context_scoped():
    from local_ai_hub.operation_contracts import (
        operation_input_schema,
        operation_tool_input_schema,
        validate_operation_arguments,
    )

    schema = operation_tool_input_schema("local_ai_repo")
    hints = schema["properties"]["path_hints"]
    assert hints["type"] == "array"
    assert hints["maxItems"] == 64
    item = hints["items"]
    assert item["required"] == ["path", "purpose", "scope"]
    assert item["properties"]["path"]["maxLength"] == 1024
    assert item["additionalProperties"] is False
    context_schema = operation_input_schema("local_ai_repo", "context")
    search_schema = operation_input_schema("local_ai_repo", "search")
    assert search_schema["properties"]["search_mode"]["enum"] == ["lexical", "rag", "hybrid"]
    assert "default" not in search_schema["properties"]["search_mode"]
    assert "hybrid for natural-language queries" in search_schema["properties"]["search_mode"]["description"]
    context_fields = ("path_hints", "directory_hints", "exclude_paths", "force_include_paths")
    assert all(field in context_schema["properties"] for field in context_fields)
    assert all(field not in search_schema["properties"] for field in context_fields[1:])
    assert all(schema["properties"][field]["maxItems"] == 64 for field in context_fields[1:])
    for field in context_fields:
        assert any(
            rule.get("if", {}).get("properties", {}).get("mode") == {"not": {"const": "adaptive"}}
            and rule.get("then", {}).get("not", {}).get("required") == [field]
            for rule in schema.get("then", {}).get("allOf", [])
        )

    valid = {"root": "C:/fixture", "path_hints": [{"path": "src/auth.py", "purpose": "repository_search", "scope": "repo_search"}]}
    assert validate_operation_arguments("local_ai_repo", "search", valid) is None
    assert validate_operation_arguments("local_ai_repo", "search", {"root": "C:/fixture", "search_mode": "hybrid"}) is None
    assert validate_operation_arguments("local_ai_repo", "search", {"root": "C:/fixture", "search_mode": "semantic"}) is not None
    assert validate_operation_arguments("local_ai_repo", "context", {"root": "C:/fixture", "search_mode": "hybrid"}) is not None
    context_hints = {
        "query": "Find authentication code",
        **valid,
        "directory_hints": ["src"],
        "exclude_paths": ["vendor"],
        "force_include_paths": ["README.md"],
    }
    assert validate_operation_arguments("local_ai_repo", "context", context_hints) is None
    assert validate_operation_arguments(
        "local_ai_repo", "context", {"mode": "adaptive", **context_hints}
    ) is None
    for mode in ("fast", "full", "custom", None):
        assert validate_operation_arguments(
            "local_ai_repo", "context", {"root": "C:/fixture", "query": "Find authentication code", "mode": mode, "path_hints": None}
        ) is not None
    assert validate_operation_arguments(
        "local_ai_repo", "search", {"root": "C:/fixture", "path_hints": [{"path": "src/auth.py", "purpose": "repository_search"}]}
    ) is not None
    assert validate_operation_arguments(
        "local_ai_repo", "search", {"root": "C:/fixture", "path_hints": [{"path": "x" * 1025, "purpose": "repository_search", "scope": "repo_search"}]}
    ) is not None
    assert validate_operation_arguments(
        "local_ai_repo", "search", {"root": "C:/fixture", "path_hints": [{"path": "src/auth.py", "purpose": "repository_search", "scope": "repo_search", "extra": "x"}]}
    ) is not None
    assert validate_operation_arguments("local_ai_repo", "search", {"root": "C:/fixture", "path_hints": [{}] * 65}) is not None


def test_verification_has_one_canonical_coordination_owner():
    assert "receipt" not in operation_input_schema("local_ai_repo", "search")["properties"]
    assert "receipt" not in operation_input_schema("local_ai_repo", "context")["properties"]
    assert "verify_receipt" not in operation_actions("local_ai_repo")
    assert "receipt" in operation_input_schema("local_ai_coord", "verify_receipt")["properties"]
    assert validate_operation_arguments("local_ai_repo", "verify_receipt", {}) is not None
    assert validate_operation_arguments("local_ai_repo", "search", {"receipt": {}}) is not None



def test_local_ai_repo_path_hints_normalize_and_reject_root_escape(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server

    captured = []
    hint = {"path": str(tmp_path / "src"), "purpose": "repository_search", "scope": "repo_search"}

    def consumer(*args, path_hints=None, **kwargs):
        captured.append(path_hints)
        return {"success": True, "results": []}

    monkeypatch.setattr(mcp_server, "_local_ai_repo_impl", consumer)
    monkeypatch.setattr(mcp_server.FEATURES, "repo", True)
    result = mcp_server.local_ai_repo("search", root=str(tmp_path),  path_hints=[hint])
    assert result["success"] is True
    assert captured == [[{**hint, "path": "src"}]]

    rejected = mcp_server.local_ai_repo(
        "search",
        root=str(tmp_path),
        path_hints=[{"path": "../escape", "purpose": "repository_search", "scope": "repo_search"}],
    )
    assert rejected["success"] is False
    assert len(captured) == 1


def test_coord_verify_receipt_schema_and_runtime_require_complete_typed_receipt():
    config = _config()
    config["features"].update({"repo": True, "coord": True, "agent_os": True})
    feature_set = FeatureSet.from_config(config)
    parameters = generate_mcp_tool_schemas(config)["local_ai_coord"]["parameters"]
    receipt_schema = parameters["properties"]["receipt"]

    assert receipt_schema["type"] == "object"
    assert receipt_schema["required"] == ["task_id", "criterion", "passed"]
    assert receipt_schema["properties"]["passed"]["type"] == "boolean"
    verify_rule = next(
        row for row in parameters["allOf"]
        if row["if"]["properties"]["action"]["enum"] == ["verify_receipt"]
    )
    # Root is an allowed repository binding, not a receipt-schema field.
    # HTTP still requires an authorized root and a matching scoped task.
    assert verify_rule["then"]["required"] == ["receipt"]
    assert "root" in parameters["properties"]

    assert validate_operation_arguments(
        "local_ai_coord", "verify_receipt",
        {"root": "C:/project", "receipt": {"task_id": "task-1", "criterion": "focused test", "passed": False}},
        features=feature_set,
    ) is None
    assert validate_operation_arguments(
        "local_ai_coord", "verify_receipt",
        {"root": "C:/project", "receipt": {"task_id": "task-1", "criterion": "focused test"}},
        features=feature_set,
    ) == "receipt.passed is required for action='verify_receipt'"
    assert validate_operation_arguments(
        "local_ai_coord", "verify_receipt",
        {"root": "C:/project", "receipt": {"task_id": "task-1", "criterion": "focused test", "passed": "false"}},
        features=feature_set,
    ) == "receipt.passed must be boolean for action='verify_receipt'"



def test_coord_verify_receipt_requires_evidence_for_passed_receipts():
    config = _config()
    config["features"].update({"repo": True, "coord": True, "agent_os": True})
    feature_set = FeatureSet.from_config(config)
    receipt_schema = generate_mcp_tool_schemas(config)["local_ai_coord"]["parameters"]["properties"]["receipt"]

    assert receipt_schema["properties"]["receipt_id"]["type"] == "string"
    assert receipt_schema["properties"]["observed_at"]["type"] == "number"
    assert receipt_schema["properties"]["expires_at"]["type"] == ["number", "null"]
    evidence_rule = next(
        row for row in receipt_schema["allOf"]
        if row["if"]["properties"]["passed"]["enum"] == [True]
    )
    assert evidence_rule["then"]["required"] == ["evidence_id"]
    assert evidence_rule["then"]["properties"]["evidence_id"]["minLength"] == 1

    assert validate_operation_arguments(
        "local_ai_coord", "verify_receipt",
        {"root": "C:/project", "receipt": {"task_id": "task-1", "criterion": "focused test", "passed": True}},
        features=feature_set,
    ) == "receipt.evidence_id is required for passed verification receipts"
    assert validate_operation_arguments(
        "local_ai_coord", "verify_receipt",
        {"root": "C:/project", "receipt": {
            "task_id": "task-1", "criterion": "focused test", "passed": True,
            "evidence_id": "test-run-1",
        }},
        features=feature_set,
    ) is None



def test_coord_verify_receipt_validates_nested_schema_types():
    config = _config()
    config["features"].update({"repo": True, "coord": True, "agent_os": True})
    feature_set = FeatureSet.from_config(config)
    receipt = {"task_id": "task-1", "criterion": "focused test", "passed": False}

    invalid_observed_at = validate_operation_arguments(
        "local_ai_coord", "verify_receipt",
        {"root": "C:/project", "receipt": {**receipt, "observed_at": "not-a-number"}},
        features=feature_set,
    )
    invalid_expires_at = validate_operation_arguments(
        "local_ai_coord", "verify_receipt",
        {"root": "C:/project", "receipt": {**receipt, "expires_at": True}},
        features=feature_set,
    )
    invalid_receipt_id = validate_operation_arguments(
        "local_ai_coord", "verify_receipt",
        {"root": "C:/project", "receipt": {**receipt, "receipt_id": ""}},
        features=feature_set,
    )
    whitespace_task_id = validate_operation_arguments(
        "local_ai_coord", "verify_receipt",
        {"root": "C:/project", "receipt": {**receipt, "task_id": "   "}},
        features=feature_set,
    )

    assert invalid_observed_at == "receipt.observed_at must be number for action='verify_receipt'"
    assert invalid_expires_at == "receipt.expires_at must be number or null for action='verify_receipt'"
    assert invalid_receipt_id == "receipt.receipt_id must have at least 1 characters for action='verify_receipt'"
    assert whitespace_task_id == "receipt.task_id is required for action='verify_receipt'"



def test_runtime_validation_enforces_registered_schema_constraints():
    assert validate_operation_arguments(
        "local_ai_artifact", "list", {"max_response_tokens": -1}
    ) == "max_response_tokens must be >= 128 for action='list'"
    assert validate_operation_arguments(
        "local_ai_artifact", "list", {"max_response_tokens": 0}
    ) == "max_response_tokens must be >= 128 for action='list'"
    assert validate_operation_arguments(
        "local_ai_artifact", "list", {"response_profile": "unregistered"}
    ) == "response_profile must be one of minimal, compact, standard, debug, delta, dense for action='list'"
    assert validate_operation_arguments(
        "local_ai_task", "reason", {"quality_pass": "true"}
    ) == "quality_pass must be boolean or null for action='reason'"


def test_mcp_compaction_preserves_reliability_evidence_and_cancel_metadata(monkeypatch):
    monkeypatch.setattr(
        local_ai_mcp,
        "PROJECTOR",
        SimpleNamespace(project=lambda value, *_args, **_kwargs: value),
    )
    monkeypatch.setattr(local_ai_mcp, "RESPONSE_BUDGET_ENABLED", True)
    options_token = local_ai_mcp._CURRENT_RESPONSE_OPTIONS.set({
        "max_response_tokens": 512,
        "response_profile": "minimal",
    })
    try:
        result = local_ai_mcp._compact({
            "success": False,
            "terminal": True,
            "retryable": False,
            "degraded": True,
            "stale": True,
            "evidence_ids": ["E123"],
            "cancelled": True,
            "cancel_requested": True,
            "cancel_reason": "operator request",
            "text": "detail " * 4000,
            "bulk": {f"field_{index}": index for index in range(1000)},
        })
    finally:
        local_ai_mcp._CURRENT_RESPONSE_OPTIONS.reset(options_token)

    assert result["success"] is False
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert result["degraded"] is True
    assert result["stale"] is True
    assert result["evidence_ids"] == ["E123"]
    assert result["cancelled"] is True
    assert result["cancel_requested"] is True
    assert result["cancel_reason"] == "operator request"


def test_action_metadata_exposes_consistent_input_and_output_schemas():
    config = _config()
    config["features"].update({
        "status": True,
        "repo": True,
        "tasks": True,
        "local_models": True,
        "rag": True,
        "commands": True,
        "coord": True,
        "agent_os": True,
        "artifacts": True,
        "work_orchestrator": True,
        "preprocessing": True,
        "batch_replacement": True,
        "vision": True,
        "code_intelligence": True,
        "serena": True,
    })
    config.update({
        "server": {"auto_start_ollama": True},
        "commands": {"enabled": True},
        "coord": {"enabled": True},
        "preprocessing": {"enabled": True},
        "work_orchestrator": {"enabled": True},
        "code_intelligence": {"enabled": True, "serena_enabled": True},
        "speculative_lint": {"enabled": True},
        "models": {"fast_code": "test-code", "vision": "test-vision"},
    })
    schemas = generate_mcp_tool_schemas(config)
    features = FeatureSet(config)

    assert set(schemas) == set(OPERATION_CONTRACTS)
    for tool, generated in schemas.items():
        metadata = operation_metadata(tool, features)
        selector = OPERATION_CONTRACTS[tool]["selector_field"]
        actions = operation_actions(tool, features)

        assert list(metadata["actions"]) == list(actions)
        generated_actions = generated["x-operation-contract"]["actions"]
        assert list(generated_actions) == list(actions)
        for action in actions:
            action_metadata = metadata["actions"][action]
            input_schema = operation_input_schema(tool, action, features)
            output_schema = operation_output_schema(tool, action)

            assert action_metadata["input_schema"] == input_schema
            assert action_metadata["output_schema"] == output_schema
            assert OPERATION_CONTRACTS[tool]["actions"][action]["input_schema"] == operation_input_schema(tool, action)
            assert OPERATION_CONTRACTS[tool]["actions"][action]["output_schema"] == output_schema
            assert input_schema["type"] == "object"
            assert input_schema["properties"][selector]["enum"] == [action]
            assert {selector, *action_metadata["required"]} <= set(input_schema["required"])
            assert output_schema["type"] == "object"
            assert output_schema["additionalProperties"] is True
            assert output_schema["title"] == f"{tool}.{action} result"
            if action in generated_actions:
                assert generated_actions[action] == action_metadata


def test_artifact_list_schema_rejects_fields_used_only_by_get_and_slice():
    schema = operation_input_schema("local_ai_artifact", "list")

    assert "artifact_id" not in schema["properties"]
    assert validate_operation_arguments(
        "local_ai_artifact", "list", {"artifact_id": "artifact-1"}
    ) == "artifact_id is not valid for action='list'"


@pytest.mark.parametrize("action", ["get", "slice"])
def test_artifact_slice_numeric_bounds_are_published_and_enforced(action):
    schema = operation_input_schema("local_ai_artifact", action)
    assert schema["properties"]["offset"]["minimum"] == 0
    assert schema["properties"]["max_chars"]["minimum"] == 1
    assert schema["properties"]["max_chars"]["maximum"] == 50000

    base = {"artifact_id": "artifact-1"}
    assert validate_operation_arguments(
        "local_ai_artifact", action, {**base, "offset": 0, "max_chars": 1}
    ) is None
    assert validate_operation_arguments(
        "local_ai_artifact", action, {**base, "max_chars": 50000}
    ) is None
    assert validate_operation_arguments(
        "local_ai_artifact", action, {**base, "offset": -1}
    ) is not None
    for max_chars in (0, 50001):
        assert validate_operation_arguments(
            "local_ai_artifact", action, {**base, "max_chars": max_chars}
        ) is not None


def test_artifact_output_schemas_describe_source_payload_variants():
    list_schema = operation_output_schema("local_ai_artifact", "list")
    get_schema = operation_output_schema("local_ai_artifact", "get")

    list_success = next(
        branch for branch in list_schema["anyOf"]
        if branch.get("properties", {}).get("artifacts")
    )
    artifact = list_success["properties"]["artifacts"]["items"]
    assert artifact["properties"] == {
        "artifact_id": {"type": "string"},
        "kind": {"type": "string"},
        "size_bytes": {"type": "integer"},
        "created_at": {"type": "number"},
        "mime_type": {"type": "string"},
    }
    variants = [branch.get("properties", {}) for branch in get_schema["anyOf"]]
    for field in ("text", "evidence_id", "binary_payload"):
        assert any(properties.get(field) == {"type": "string"} for properties in variants)
    binary = next(branch for branch in get_schema["anyOf"] if "binary_payload" in branch.get("properties", {}))
    assert {"sha256", "size_bytes", "encoding", "binary_payload"}.issubset(binary["required"])


def test_mcp_tools_list_publishes_shared_output_envelope():
    import asyncio

    from local_ai_hub import mcp_server
    from local_ai_hub.operation_contracts import operation_tool_output_schema

    tool = next(
        item for item in asyncio.run(mcp_server.mcp.list_tools())
        if item.name == "local_ai_artifact"
    )
    output_schema = tool.outputSchema

    assert output_schema == operation_tool_output_schema("local_ai_artifact")
    assert output_schema["type"] == "object"
    assert output_schema["additionalProperties"] is True
    assert "anyOf" not in output_schema
    assert {"success", "status", "status_code", "error", "warning", "terminal", "retryable"} <= set(
        output_schema["properties"]
    )


def test_mcp_tools_list_publishes_rag_search_output_contract():
    import asyncio

    from local_ai_hub import mcp_server
    from local_ai_hub.operation_contracts import operation_tool_output_schema

    rag_tool = next(
        item for item in asyncio.run(mcp_server.mcp.list_tools())
        if item.name == "local_ai_rag"
    )
    registered = mcp_server.mcp._tool_manager._tools["local_ai_rag"]
    expected = operation_tool_output_schema("local_ai_rag", mcp_server.FEATURES)
    search_delta = expected["x-action-output-contracts"]["search"]
    result_item = search_delta["results"]["items"]

    assert rag_tool.outputSchema == expected
    assert registered.output_schema == expected
    assert search_delta["workspace"] == {"type": "string"}
    assert search_delta["embedding_error_code"] == {"type": "string"}
    assert search_delta["embedding_retryable"] == {"type": "boolean"}
    assert search_delta["embedding_failure_kind"] == {"type": "string"}
    assert result_item["properties"] == {
        "path": {"type": "string"},
        "chunk_no": {"type": "integer"},
        "text": {"type": "string"},
        "content_hash": {"type": "string"},
        "score": {"type": "number"},
    }


def test_rag_tool_schema_exposes_only_canonical_input_names():
    from local_ai_hub.operation_contracts import operation_tool_input_schema

    properties = operation_tool_input_schema("local_ai_rag")["properties"]
    assert {"query", "top_k", "workspace", "content", "image_path", "limit", "offset"} <= set(properties)
    assert {"task", "name", "text", "path", "file"}.isdisjoint(properties)


def test_work_tool_schema_exposes_only_canonical_input_names():
    from local_ai_hub.operation_contracts import operation_tool_input_schema

    properties = operation_tool_input_schema("local_ai_work")["properties"]
    assert {"root", "task", "work_id"} <= set(properties)
    assert "allowed_paths" in properties
    assert {"id", "goal", "prompt", "workspace"}.isdisjoint(properties)


def test_coord_schema_rejects_retired_alias_inputs():
    from local_ai_hub.operation_contracts import operation_tool_input_schema

    properties = operation_tool_input_schema("local_ai_coord")["properties"]
    assert {"path", "file", "id", "timeout_seconds", "resource", "notes", "state_data", "error"}.isdisjoint(properties)
    for action, field in (
        ("task_complete", "summary"), ("task_complete", "result"),
        ("task_fail", "message"), ("task_fail", "error"),
        ("task_list", "state"), ("context_compile", "changed_paths"),
        ("wait_for_event", "timeout_seconds"), ("semaphore_acquire", "resource"),
        ("claim", "path"),
    ):
        assert validate_operation_arguments(
            "local_ai_coord", action, {"action": action, field: "legacy-value"},
        ) is not None


def test_task_schema_rejects_retired_batch_and_media_aliases():
    from local_ai_hub.operation_contracts import operation_tool_input_schema

    properties = operation_tool_input_schema("local_ai_task")["properties"]
    assert "tasks" in properties
    assert {"items", "path", "image_path", "audio_path", "file"}.isdisjoint(properties)


def test_semantic_task_actions_use_canonical_inputs():
    from local_ai_hub.operation_contracts import operation_input_schema, operation_tool_input_schema

    task_schema = operation_tool_input_schema("local_ai_task")
    properties = task_schema["properties"]
    assert {"query", "diff"}.isdisjoint(properties)
    assert validate_operation_arguments(
        "local_ai_task", "reason", {"action": "reason", "problem": "why?"},
    ) is None
    assert validate_operation_arguments(
        "local_ai_task", "reason", {"action": "reason", "task": "why?"},
    ) is not None
    assert validate_operation_arguments(
        "local_ai_task", "second_opinion", {"action": "second_opinion", "question": "safe?"},
    ) is None
    assert validate_operation_arguments(
        "local_ai_task", "second_opinion", {"action": "second_opinion", "task": "safe?"},
    ) is not None
    review_schema = operation_input_schema("local_ai_task", "review")
    assert "code" in review_schema["required"]
    assert review_schema["properties"]["code"].get("minLength") == 1
    review_condition = next(
        item for item in task_schema["then"]["allOf"]
        if (
            item["if"].get("properties", {}).get("action", {}).get("const") == "review"
            or "review" in item["if"].get("properties", {}).get("action", {}).get("enum", [])
        )
    )
    assert "code" in review_condition["then"]["required"]
    assert review_condition["then"]["properties"]["code"]["minLength"] == 1
    assert validate_operation_arguments("local_ai_task", "review", {"action": "review"}) is not None
    assert validate_operation_arguments(
        "local_ai_task", "review", {"action": "review", "code": "  "},
    ) is not None
    assert validate_operation_arguments(
        "local_ai_task", "review", {"action": "review", "code": "print('ok')"},
    ) is None


def test_assist_schema_keeps_generic_contract_independent_of_route_manifest():
    config = _config()
    config["features"]["tasks"] = True
    config["models"] = {"primary": "model-a"}
    config["_assist_manifest"] = _qualified_assist_manifest("compact", "classify", "model-a")
    features = FeatureSet.from_config(config)

    schema = operation_tool_input_schema("local_ai_task", features)

    assert "assist" in schema["properties"]["action"]["enum"]
    assert "enum" not in schema["properties"]["purpose"]
    assert "not a qualification key" in schema["properties"]["purpose"]["description"]
    assert schema["properties"]["task_kind"]["enum"] == ["classify", "extract", "summarize"]
    action_schema = operation_input_schema("local_ai_task", "assist", features)
    assert "anyOf" not in action_schema
    assert "enum" not in action_schema["properties"]["purpose"]

    compact = operation_tool_input_schema("local_ai_task", features, compact=True)
    assert "enum" not in compact["properties"]["purpose"]
    assert compact["properties"]["task_kind"]["enum"] == ["classify", "extract", "summarize"]

    config["_assist_manifest"]["tasks"]["classify"] = {"state": "grey", "routes": []}
    no_qualified_kinds = FeatureSet.from_config(config)
    unavailable = operation_tool_input_schema("local_ai_task", no_qualified_kinds, compact=True)
    assert "assist" in unavailable["properties"]["action"]["enum"]


def test_generated_assist_schema_does_not_depend_on_capability_generation():
    config = _config()
    config["features"]["tasks"] = True

    def activate(generation_id, kind, model):
        config["_assist_manifest"] = _qualified_assist_manifest(generation_id, kind, model)
        parameters = generate_mcp_tool_schemas(config)["local_ai_task"]["parameters"]
        return parameters["properties"]["task_kind"]["enum"]

    generic_kinds = ["classify", "extract", "summarize"]
    assert activate("assist-generation-test-a", "classify", "model-a") == generic_kinds
    assert activate("assist-generation-test-b", "classify", "model-b") == generic_kinds
    assert activate("assist-generation-test-c", "extract", "model-c") == generic_kinds


def test_repo_schema_rejects_file_and_symbol_aliases():
    from local_ai_hub.operation_contracts import operation_tool_input_schema

    properties = operation_tool_input_schema("local_ai_repo")["properties"]
    assert "file" not in properties
    assert "symbol" not in properties
    assert {"id", "goal", "prompt"}.isdisjoint(properties)
    actions = set(properties["action"]["enum"])
    assert {"diff", "stat", "read_file", "definition", "references", "find_references", "find_symbol", "glob"}.isdisjoint(actions)
    assert {"target", "replacement"}.isdisjoint(properties)
    assert validate_operation_arguments(
        "local_ai_repo", "callers", {"action": "callers", "root": "C:/project", "query": "Widget.run"},
    ) is None
    for action in ("diff", "stat", "read_file", "definition", "references", "find_references", "find_symbol", "glob"):
        assert validate_operation_arguments(
            "local_ai_repo", action, {"action": action},
        ) is not None
    assert validate_operation_arguments(
        "local_ai_repo", "generate_tests_for_diff", {
            "action": "generate_tests_for_diff", "diff": "diff", "changed_paths": ["src/a.py"],
        },
    ) is not None
    assert validate_operation_arguments(
        "local_ai_repo", "find_files", {"action": "find_files", "root": "C:/fixture", "pattern": "*.py"},
    ) is None
    assert validate_operation_arguments(
        "local_ai_repo", "find_files", {"action": "find_files", "root": "C:/fixture", "query": "*.py"},
    ) is not None
    assert validate_operation_arguments(
        "local_ai_repo", "patch", {"action": "patch", "root": "C:/fixture", "path": "a.py", "old_code": "a", "new_code": "b"},
    ) is None
    assert validate_operation_arguments(
        "local_ai_repo", "patch", {"action": "patch", "root": "C:/fixture", "path": "a.py", "target": "a", "replacement": "b"},
    ) is not None


def test_mcp_tools_list_scopes_artifact_list_arguments():
    import asyncio

    from local_ai_hub import mcp_server

    tool = next(
        item for item in asyncio.run(mcp_server.mcp.list_tools())
        if item.name == "local_ai_artifact"
    )
    input_schema = tool.inputSchema
    list_rule = next(
        rule for rule in input_schema["then"]["allOf"]
        if (
            rule.get("if", {}).get("properties", {}).get("action", {}).get("const") == "list"
            or "list" in rule.get("if", {}).get("properties", {}).get("action", {}).get("enum", [])
        )
        and rule.get("then", {}).get("not", {}).get("required") == ["artifact_id"]
    )

    assert list_rule["if"]["properties"]["action"].get("const", "list") == "list"
    assert list_rule["then"]["not"] == {"required": ["artifact_id"]}


def test_public_mcp_input_schemas_stay_bounded_after_action_scoping():
    import json

    tools = (
        "local_ai_status", "local_ai_task", "local_ai_repo", "local_ai_rag",
        "local_ai_coord", "local_ai_work", "local_ai_artifact",
    )
    size = sum(
        len(json.dumps(operation_tool_input_schema(tool), separators=(",", ":")))
        for tool in tools
    )

    assert size < 100_000
    assert validate_operation_arguments(
        "local_ai_task",
        "hardware_benchmark",
        {
            "action": "hardware_benchmark",
            "model": "qwen2.5-coder:0.5b",
            "prompt": "bounded validation",
            "task": "must remain server-rejected",
        },
    ) == "task is not valid for action='hardware_benchmark'"


def test_receipt_schema_conditionally_requires_evidence_only_when_passed():
    config = _config()
    config["features"].update({"repo": True, "coord": True, "agent_os": True})
    feature_set = FeatureSet.from_config(config)
    receipt_schema = generate_mcp_tool_schemas(config)["local_ai_coord"]["parameters"]["properties"]["receipt"]
    evidence_rule = next(
        row for row in receipt_schema["allOf"]
        if row["if"]["properties"]["passed"]["enum"] == [True]
    )

    assert evidence_rule["then"]["required"] == ["evidence_id"]
    assert evidence_rule["then"]["properties"]["evidence_id"]["minLength"] == 1
    assert validate_operation_arguments(
        "local_ai_coord", "verify_receipt",
        {"root": "C:/project", "receipt": {"task_id": "task-1", "criterion": "focused test", "passed": False}},
        features=feature_set,
    ) is None
    assert validate_operation_arguments(
        "local_ai_coord", "verify_receipt",
        {"root": "C:/project", "receipt": {
            "task_id": "task-1", "criterion": "focused test", "passed": True,
            "evidence_id": "  ",
        }},
        features=feature_set,
    ) == "receipt.evidence_id is required for passed verification receipts"



def test_output_validation_checks_shared_envelope_and_keeps_extra_payloads():
    valid_result = {
        "success": True,
        "terminal": False,
        "retryable": True,
        "error": "temporary",
        "action_payload": {"count": 3},
    }

    assert validate_operation_output("local_ai_repo", "search", valid_result) is None
    assert validate_operation_output("local_ai_repo", "search", "plain text") == "result must be an object"
    assert validate_operation_output("local_ai_repo", "search", None) == "result must be an object"
    assert validate_operation_output(
        "local_ai_repo", "search", {**valid_result, "success": "yes"}
    ) == "success must be boolean for action='search'"
    assert validate_operation_output(
        "local_ai_repo", "search", {**valid_result, "terminal": 1}
    ) == "terminal must be boolean for action='search'"
    assert validate_operation_output(
        "local_ai_repo", "search", {**valid_result, "retryable": None}
    ) == "retryable must be boolean for action='search'"
    assert validate_operation_output(
        "local_ai_repo", "search", {**valid_result, "error": False}
    ) == "error must be string for action='search'"


def test_status_readiness_has_typed_identity_and_failure_contract():
    brief = {"success": True, "version": "1.0", "ollama_online": None,
             "active_model": None, "degraded": False, "vram_pressure": "nominal",
             "hardware_profile": "low",
             "capabilities": FeatureSet({"hardware": {"profile": "low"}}).capability_status()}
    assert validate_operation_output("local_ai_status", "brief", brief) is None
    assert validate_operation_output("local_ai_status", "brief", {**brief, "degraded": "false"}) is not None
    assert validate_operation_output("local_ai_status", "brief", {**brief, "active_model": 42}) is not None
    assert operation_actions("local_ai_status") == ("brief",)



def test_aggregate_telemetry_is_not_a_status_tool_action():
    assert "telemetry" not in operation_actions("local_ai_status")
    from local_ai_hub.agent_diagnostics import project_aggregate_response
    report = {"summary": {"events": 1, "net_cloud_token_delta_est": -7.5}, "runtime_snapshots": [{"raw": "private"}]}
    projected = project_aggregate_response(report, enabled=False)
    assert projected["summary"]["net_cloud_token_delta_est"] == -7.5
    assert "runtime_snapshots" not in projected




def _stub_registered_mcp_tool(monkeypatch, tool_name: str, value: Any):
    import local_ai_hub.mcp_server as mcp_server

    if tool_name == "local_ai_task":
        # Keep the fake transport on the portable catalog for these wire tests.
        monkeypatch.setattr(mcp_server.FEATURES, "execution_manifest", None)
        monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda **_kwargs: False)
    calls: list[dict[str, Any]] = []
    manager = mcp_server.mcp._tool_manager
    registered_tool = manager._tools.get(tool_name)
    if registered_tool is None:
        # Model-dependent public tools are pruned from this worktree's registry.
        # Register the real handler only within this test's monkeypatch scope.
        monkeypatch.setattr(manager, "_tools", dict(manager._tools))
        public_tools = getattr(mcp_server.mcp, "tools", None)
        if isinstance(public_tools, list):
            monkeypatch.setattr(mcp_server.mcp, "tools", list(public_tools))
        if tool_name == "local_ai_task":
            monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
            monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
        mcp_server.mcp.tool()(getattr(mcp_server, tool_name))
        registered_tool = manager._tools[tool_name]
        monkeypatch.setattr(registered_tool, "is_async", True)

    async def fake_handler(**arguments: Any):
        calls.append(arguments)
        return value

    monkeypatch.setattr(registered_tool, "fn", fake_handler)
    return calls


def test_disabled_tool_dispatch_registration_is_scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import local_ai_hub.mcp_server as mcp_server

    manager = mcp_server.mcp._tool_manager
    original_registry = manager._tools
    original_public_tools = getattr(mcp_server.mcp, "tools", None)
    with monkeypatch.context() as scoped:
        scoped.setattr(manager, "_tools", dict(original_registry))
        if isinstance(original_public_tools, list):
            scoped.setattr(mcp_server.mcp, "tools", list(original_public_tools))
        manager._tools.pop("local_ai_task", None)

        calls = _stub_registered_mcp_tool(
            scoped, "local_ai_task", {"success": True}
        )
        response = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_task", {"action": "cancel", "job_id": "job-1"}
        ))

        assert response[1]["success"] is True
        assert calls[0]["action"] == "cancel"
        assert calls[0]["job_id"] == "job-1"
        assert "local_ai_task" in manager._tools

    assert manager._tools is original_registry
    if isinstance(original_public_tools, list):
        assert mcp_server.mcp.tools is original_public_tools


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("local_ai_rag", {"action": "ingest_document", "root": "C:/project", "content": "body", "title": "doc", "metadata": {}}),
        ("local_ai_rag", {"action": "ingest_diagram", "root": "C:/project", "image_path": "diagram.svg", "caption": "diagram"}),
        ("local_ai_task", {"action": "cancel", "job_id": "job-1"}),
        ("local_ai_task", {
            "action": "reason", "problem": "review", "phase": "review", "focus": ["src"],
            "preload_profile": "balanced", "repository_revision": "abc123", "changed_paths": ["src/a.py"],
        }),
        ("local_ai_coord", {
            "action": "context_compile", "root": "C:/project", "task_id": "task-compile", "include_diagnostics": True, "clone_id": "clone",
            "worktree_id": "worktree", "branch": "main", "repository_id": "repo",
            "session_id": "session", "repository_revision": "abc123",
        }),
        ("local_ai_repo", {"action": "pipeline", "root": "C:/project", "steps": [{"action": "profile"}]}),
        ("local_ai_repo", {"action": "preprocess", "root": "C:/project/worktree", "is_worktree": True, "parent_root": "C:/project"}),
        ("local_ai_status", {"detail": "brief"}),
        ("local_ai_task", {"action": "compress", "text": "Evaluate Python cases"}),
        ("local_ai_coord", {"action": "task_complete", "task_id": "task-1", "criterion": "c1", "board_id": "board-1"}),
    ],
)
def test_registered_mcp_dispatch_accepts_handler_inputs(
    tool_name: str, arguments: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import local_ai_hub.mcp_server as mcp_server

    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"hardware": {"profile": "high"},
                                                           "models": {"primary": "fixture-explicit"},
                                                           "ollama": {"enabled": True}}))

    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda **_kwargs: False)
    result: dict[str, Any] = {"success": True}
    if tool_name == "local_ai_status":
        result.update({
            "version": "1.0",
            "degraded": False,
            "ollama_online": None,
            "active_model": None,
            "queued": 0,
            "inflight": None,
            "net_cloud_token_delta_est": 0.0,
            "cache_hits": 0,
            "coalesced_waiters": 0,
            "vram_pressure": "nominal",
            "context_budget_factor": 1.0,
            "hardware_profile": "low",
            "capabilities": FeatureSet({"hardware": {"profile": "low"}}).capability_status(),
        })
    calls = _stub_registered_mcp_tool(monkeypatch, tool_name, result)
    if tool_name == "local_ai_task" and arguments.get("action") == "reason":
        monkeypatch.setattr(local_ai_mcp.FEATURES, "hardware_profile", "high")
    response = asyncio.run(mcp_server.mcp.call_tool(tool_name, arguments))

    assert response[1]["success"] is True, response[1].get("error", response[1])
    assert len(calls) == 1
    assert all(calls[0][key] == value for key, value in arguments.items())


@pytest.mark.parametrize(
    ("tool_name", "arguments", "field"),
    [
        ("local_ai_task", {"action": "cancel", "phase": "review"}, "phase"),
        ("local_ai_repo", {"action": "search", "clone_id": "clone"}, "clone_id"),
        ("local_ai_repo", {"action": "preprocess", "root": "C:/project", "include_diagnostics": True}, "include_diagnostics"),
        ("local_ai_coord", {"action": "context_compile", "is_worktree": True}, "is_worktree"),
    ],
)
def test_registered_mcp_dispatch_rejects_context_fields_for_wrong_action(
    tool_name: str, arguments: dict[str, Any], field: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import local_ai_hub.mcp_server as mcp_server

    calls = _stub_registered_mcp_tool(monkeypatch, tool_name, {"success": True})
    response = asyncio.run(mcp_server.mcp.call_tool(tool_name, arguments))

    assert response[1]["status_code"] == 400
    assert field in response[1]["error"]
    assert calls == []


def test_registered_status_dispatch_rejects_retired_adoption_fields(monkeypatch):
    import asyncio
    class NeverCallClient:
        def get(self, *_args, **_kwargs):
            raise AssertionError("retired status argument reached backend")
    monkeypatch.setattr(local_ai_mcp, "CLIENT", NeverCallClient())
    response = asyncio.run(local_ai_mcp.mcp.call_tool("local_ai_status", {"adoption_signal": "bypassed"}))
    assert response[1]["success"] is False
    assert response[1]["status_code"] == 400
    assert "adoption_signal" in response[1]["error"]



def test_registered_mcp_dispatch_accepts_feature_enabled_batch_replace(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from typing import Any, Literal

    import local_ai_hub.mcp_server as mcp_server
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.operation_contracts import operation_tool_input_schema

    features = FeatureSet({"features": {"repo": True, "batch_replacement": True}})
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    fresh_mcp = mcp_server.FastMCP("batch-replacement-test")
    calls: list[dict[str, Any]] = []

    def batch_tool(
        action: Literal["batch_replace"],
        root: str,
        edits: list[dict[str, Any]],
        dry_run: bool = False,
    ) -> dict[str, Any]:
        calls.append({"action": action, "root": root, "edits": edits, "dry_run": dry_run})
        return {"success": True}

    fresh_mcp.tool(name="local_ai_repo")(batch_tool)
    registered_tool = fresh_mcp._tool_manager._tools["local_ai_repo"]
    registry_schema = operation_tool_input_schema("local_ai_repo", features)
    assert {"root", "edits", "dry_run"} <= set(registry_schema["properties"])
    assert {"root", "edits", "dry_run"} <= set(registered_tool.parameters["properties"])

    monkeypatch.setattr(mcp_server, "mcp", fresh_mcp)
    fresh_mcp.call_tool = mcp_server._compact_mcp_call_tool
    fresh_mcp._mcp_server.call_tool(validate_input=False)(mcp_server._compact_mcp_call_tool)
    arguments = {
        "action": "batch_replace",
        "root": "C:/fixture",
        "edits": [{"path": "a.py", "old": "x", "new": "y"}],
        "dry_run": True,
    }

    response = asyncio.run(fresh_mcp.call_tool("local_ai_repo", arguments))

    assert response[1]["success"] is True
    assert calls == [{"action": "batch_replace", "root": arguments["root"], "edits": arguments["edits"], "dry_run": True}]


def test_registered_mcp_dispatch_validates_unknown_field_when_selector_omitted(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    import local_ai_hub.mcp_server as mcp_server

    calls = _stub_registered_mcp_tool(monkeypatch, "local_ai_status", {"success": True})
    response = asyncio.run(mcp_server.mcp.call_tool("local_ai_status", {"unexpected": "value"}))

    assert response[1]["status_code"] == 400
    assert "unexpected" in response[1]["error"]
    assert calls == []


def test_registered_mcp_dispatch_rejects_non_object_output_without_replaying_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    import local_ai_hub.mcp_server as mcp_server

    calls = _stub_registered_mcp_tool(monkeypatch, "local_ai_repo", "plain text")
    response = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "search", "root": "C:/fixture"}))

    assert response[1]["status_code"] == 500
    assert "output contract" in response[1]["error"]
    assert len(calls) == 1


def test_status_brief_output_requires_identity_and_preserves_failures():
    payload = {"success": True, "version": "1.0", "ollama_online": True, "active_model": None, "degraded": False,
               "hardware_profile": "low",
               "capabilities": FeatureSet({"hardware": {"profile": "low"}}).capability_status()}
    schema = operation_output_schema("local_ai_status", "brief")
    assert schema["anyOf"]
    encoded_schema = json.dumps(schema)
    assert '"qualified":' not in encoded_schema
    assert '"quality_gate":' not in encoded_schema
    assert '"unqualified"' not in encoded_schema
    assert validate_operation_output("local_ai_status", "brief", payload) is None
    assert validate_operation_output("local_ai_status", "brief", {"success": False, "error": "unavailable"}) is None
    reranking = payload["capabilities"]["reranking"]
    assert reranking["state"] in {"green", "amber", "red", "grey"}
    assert reranking["operational_state"] in {
        "available", "profile_blocked", "feature_disabled", "runtime_not_ready",
    }
    assert validate_operation_output("local_ai_status", "brief", {
        **payload, "capabilities": {"reranking": {**reranking, "state": "enabled_by_operator"}},
    }) is not None
    for field in payload:
        assert validate_operation_output("local_ai_status", "brief", {key: value for key, value in payload.items() if key != field}) is not None


def test_coord_ask_requires_session_for_private_questions_and_omits_it_for_tasks():
    assert validate_operation_arguments("local_ai_coord", "ask", {
        "root": "C:/repo", "task_id": "task-1", "question": "Choose?",
    }) is None
    assert validate_operation_arguments("local_ai_coord", "ask", {
        "root": "C:/repo", "task_id": "task-1", "session_id": "", "question": "Choose?",
    }) is not None
    assert validate_operation_arguments("local_ai_coord", "ask", {
        "root": "C:/repo", "question": "Choose?",
    }) is not None
    assert validate_operation_arguments("local_ai_coord", "ask", {
        "root": "C:/repo", "session_id": "session-1", "question": "Choose?",
    }) is None


def test_assist_schema_does_not_depend_on_route_manifest_order():
    from local_ai_hub.operation_contracts import operation_tool_input_schema

    routes = [{
        "task_kind": "summarize", "domain": "general", "modality": "text",
        "purpose": "overview", "language": "en", "model": "model",
        "model_digest": "digest", "provider": "ollama", "receipt_id": "receipt",
        "limits": {
            "max_input_tokens": 128, "max_output_tokens": 64, "max_context_tokens": 512,
            "fixture_prefix": value,
        },
    } for value in ("prefix", "prefix-more")]
    manifest = {
        "schema_version": 2, "generation_id": "generation",
        "tasks": {"summarize": {"state": "green", "routes": list(reversed(routes))}},
    }
    config = {"features": {"tasks": True}, "_assist_manifest": manifest}
    reverse = {
        "schema_version": 2,
        "generation_id": "generation",
        "tasks": {"summarize": {"state": "green", "routes": routes}},
    }
    first = operation_tool_input_schema("local_ai_task", FeatureSet.from_config(config), compact=True)
    second = operation_tool_input_schema(
        "local_ai_task", FeatureSet.from_config({"features": {"tasks": True}, "_assist_manifest": reverse}),
        compact=True,
    )
    assert first == second

@pytest.mark.parametrize("action", ["resolve_imports", "circular_dependencies"])
def test_repository_auto_language_is_limited_to_supported_actions(action):
    from local_ai_hub.operation_contracts import validate_operation_call

    arguments = {"action": action, "root": "C:/fixture", "language": "auto"}
    if action == "resolve_imports":
        arguments["query"] = "calculate"
    assert validate_operation_call("local_ai_repo", arguments) is None
    for invalid in ("*", "unknown", ""):
        assert validate_operation_call("local_ai_repo", {**arguments, "language": invalid}) is not None


def test_task_submit_accepts_forwarded_project_context():
    from local_ai_hub.operation_contracts import validate_operation_arguments

    arguments = {
        "action": "submit", "job_action": "reason", "task": "inspect",
        "task_id": "task-1", "phase": "review", "focus": ["src/a.py"],
        "preload_profile": "balanced", "changed_paths": ["src/a.py"],
        "repository_revision": "revision-1",
    }
    assert validate_operation_arguments("local_ai_task", "submit", arguments) is None
    assert validate_operation_arguments("local_ai_task", "benchmark", arguments) is not None
