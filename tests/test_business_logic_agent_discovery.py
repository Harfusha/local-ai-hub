"""Capability-gated business-logic discovery across actual generated agent surfaces."""
from __future__ import annotations

import ast

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub.business_logic_commands import business_logic_command
from local_ai_hub.business_logic_record_pages import business_record_page_target
from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import (
    _common_mcp_call_examples,
    generate_antigravity_instructions,
    generate_global_policy,
    generate_mcp_tool_schemas,
    generate_skill_markdown,
    generate_skill_references,
)
from local_ai_hub.mcp_tool_descriptions import describe_repo
from local_ai_hub.operation_contracts import operation_tool_input_schema, validate_operation_call
from local_ai_hub.repo_knowledge import is_business_logic_overview_query


def _runtime_description(features, *, lean):
    return describe_repo(
        features, lean, lambda text: text,
        lambda actions: "", lambda enabled, status: "", lambda tool: "",
    )


@pytest.mark.parametrize("profile", ["cpu", "integrated", "low", "balanced", "high", "max"])
@pytest.mark.parametrize("local_models", [False, True])
@pytest.mark.parametrize("repo,preprocessing,agent_os", [
    (True, True, False), (True, False, False), (True, True, True),
    (False, True, True), (False, False, False),
])
def test_discovery_matches_advertised_business_actions(profile, local_models, repo, preprocessing, agent_os):
    cfg = {
        "hardware": {"profile": profile},
        "features": {
            "repo": repo, "preprocessing": preprocessing, "agent_os": agent_os,
            "local_models": local_models, "tasks": True,
        },
        "ollama": {"enabled": local_models},
        "models": {"primary": "synthetic-configured-model"} if local_models else {},
    }
    features = FeatureSet.from_config(cfg)
    actions = set(features.supported_repo_actions())
    generated_schema = generate_mcp_tool_schemas(cfg).get("local_ai_repo", {})
    surfaces = (
        generate_skill_markdown(cfg),
        generate_global_policy(cfg),
        generate_skill_references(cfg)["tools.md"],
        generate_antigravity_instructions(cfg),
        generated_schema.get("description", ""),
        _runtime_description(features, lean=True),
        _runtime_description(features, lean=False),
    )
    for surface in surfaces:
        for hint in (
            'query="business logic"',
            'query="business logic search <term>"',
            'query="business logic source page 0"',
            'query="business logic records page 0"',
            "Follow returned next_query/restart_query only as needed",
            "source freshness and review provenance",
            "drafts and matching source citations are not runtime verification",
        ):
            assert (hint in surface) == ("knowledge_query" in actions)
        assert ("business_logic_progress is cached card metadata, not a fresh source check" in surface) == (
            "preprocess_status" in actions
        )
        assert ("all-project status does not measure it" in surface) == ("preprocess_status" in actions)
        assert ("only for an explicitly requested, authorized refresh" in surface) == (
            "preprocess_business_logic_refresh" in actions
        )


def test_overview_recipe_and_browsing_commands_match_current_action_contracts(tmp_path):
    cfg = {"features": {"repo": True, "agent_os": False, "local_models": False}}
    features = FeatureSet.from_config(cfg)
    assert "knowledge_query" in features.supported_repo_actions()
    text = _common_mcp_call_examples(features)
    line = next(line for line in text.splitlines() if 'query="business logic", limit=8' in line)
    call = ast.parse(line.split("`")[1], mode="eval").body
    args = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords}
    assert call.func.id == "local_ai_repo"
    args["root"] = "/repo"
    assert args == {"action": "knowledge_query", "root": "/repo", "query": "business logic", "limit": 8}
    args["root"] = str(tmp_path)
    assert is_business_logic_overview_query(args["query"])
    for query in (
        "business logic", "business logic search refund", "business logic source page 0",
        "business logic records page 0",
    ):
        candidate = {**args, "query": query}
        for compact in (False, True):
            Draft202012Validator(operation_tool_input_schema("local_ai_repo", features, compact=compact)).validate(candidate)
        assert validate_operation_call("local_ai_repo", candidate, features) is None
    assert business_logic_command("business logic search refund") == ("search", "refund")
    assert business_logic_command("business logic source page 0") == ("page", (0, None))
    assert business_record_page_target("business logic records page 0") == (0, None)
    if "preprocess_status" in features.supported_repo_actions():
        status = {"action": "preprocess_status", "root": str(tmp_path)}
        for compact in (False, True):
            Draft202012Validator(operation_tool_input_schema("local_ai_repo", features, compact=compact)).validate(status)
        assert validate_operation_call("local_ai_repo", status, features) is None
    if "preprocess_business_logic_refresh" in features.supported_repo_actions():
        refresh = {"action": "preprocess_business_logic_refresh", "root": str(tmp_path)}
        for compact in (False, True):
            Draft202012Validator(operation_tool_input_schema("local_ai_repo", features, compact=compact)).validate(refresh)
        assert validate_operation_call("local_ai_repo", refresh, features) is None
