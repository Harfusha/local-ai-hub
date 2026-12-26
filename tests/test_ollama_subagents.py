from __future__ import annotations

from pathlib import Path
import tomllib
from types import SimpleNamespace
from local_ai_hub.model_policy import ModelExecutionPolicy

import pytest

from local_ai_hub.ollama_subagents import OllamaSubagentCatalog
from local_ai_hub.tool_agent import TOOLS, ToolAwareLocalAgent
from local_ai_hub.config import ConfigError, validate_config
from local_ai_hub.services import LocalAIServices
from local_ai_hub.generator import generate_skill_markdown


def _catalog(extra: dict | None = None) -> OllamaSubagentCatalog:
    config = {
        "models": {"fast_code": "qwen2.5-coder:7b"},
        "ollama_subagents": {
            "enabled": True,
            "profiles": {
                "qwen-explorer": {"model": "qwen2.5-coder:7b", "role": "explorer"},
                "qwen-drafter": {"model": "qwen2.5-coder:7b", "role": "drafter"},
                "qwen-critic": {"model": "qwen2.5-coder:7b", "role": "critic"},
            },
        },
    }
    if extra:
        config["ollama_subagents"].update(extra)
    return OllamaSubagentCatalog(config)


def test_removed_codegraph_tool_is_not_offered_to_local_agents() -> None:
    names = {tool["function"]["name"] for tool in TOOLS}

    assert "code_graph" not in names
    assert "code_graph" not in OllamaSubagentCatalog.READ_ONLY_TOOLS
    assert "code_graph" not in {
        tool["function"]["name"] for tool in ToolAwareLocalAgent._tools_for_role("worker")
    }


def test_default_profiles_are_advisory_and_use_fast_model() -> None:
    catalog = _catalog()

    assert catalog.resolve("qwen-explorer").role == "explorer"
    assert catalog.resolve("qwen-drafter").model == "qwen2.5-coder:7b"
    assert catalog.resolve("qwen-critic").advisory_only is True


def test_short_profile_aliases_and_unknown_profiles_are_rejected() -> None:
    catalog = _catalog()

    for name in ("explorer", "drafter", "critic", "writer"):
        with pytest.raises(ValueError, match="qwen-explorer"):
            catalog.resolve(name)


def test_model_resolution_does_not_select_unavailable_model() -> None:
    catalog = _catalog({"profiles": {"qwen-explorer": {"model": "missing:99b"}}})

    resolved = catalog.resolve("qwen-explorer", available_models={"qwen2.5-coder:7b"})

    assert resolved.model == "missing:99b"
    assert resolved.model_fallback is False
    assert resolved.model_fallback_reason == "declared_model_unavailable_no_fallback"

    catalog.config["resilience"] = {"model_fallbacks": {"missing:99b": ["qwen2.5-coder:7b"]}}
    resolved = catalog.resolve("qwen-explorer", available_models={"qwen2.5-coder:7b"})
    assert resolved.model == "qwen2.5-coder:7b"
    assert resolved.model_fallback is True
    assert resolved.declared_model == "missing:99b"
    assert resolved.model_fallback_reason == "declared_model_unavailable"


def test_profile_fallback_respects_disabled_and_retired_candidates(monkeypatch) -> None:
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    catalog = _catalog({"profiles": {"qwen-explorer": {"model": "missing:99b"}}})
    catalog.config["resilience"] = {
        "model_fallbacks": {"missing:99b": ["qwen2.5-coder:3b", "available:7b"]},
    }
    available = {"qwen2.5-coder:3b", "available:7b"}
    assert catalog.resolve("qwen-explorer", available).model == "available:7b"
    catalog.config["resilience"]["model_fallback_enabled"] = False
    result = catalog.resolve("qwen-explorer", available)
    assert result.model == "missing:99b" and not result.model_fallback


def test_profile_tool_allowlist_excludes_mutation_and_commands() -> None:
    catalog = _catalog()

    for name in ("qwen-explorer", "qwen-drafter", "qwen-critic"):
        profile = catalog.resolve(name)
        assert "file_slice" in profile.tools
        assert "local_ai_command" not in profile.tools
        assert "write_file" not in profile.tools
        assert profile.advisory_only is True


def test_system_contract_requires_hub_tools_advisory_mode_and_matching_language() -> None:
    contract = _catalog().system_contract(_catalog().resolve("qwen-explorer"), "Najdi příčinu chyby")

    assert "Local AI Hub" in contract
    assert "ADVISORY_ONLY" in contract
    assert "same language as TASK" in contract
    assert "deterministic facts" in contract


def test_profile_docs_describe_hub_tools_and_advisory_boundary() -> None:
    config = {"hardware": {"profile": "high"}, "features": {"local_semantic_analysis": True},
              "ollama": {"enabled": True}, "models": {"fast_code": "qwen2.5-coder:7b"}}
    text = generate_skill_markdown(config)

    assert "qwen-explorer" in text
    assert "qwen-drafter" in text
    assert "qwen-critic" in text
    assert "advisory" in text.lower()
    assert "local_ai_repo" in text
    assert "local_ai_artifact" in text

    config["features"]["local_semantic_analysis"] = False
    # Advisory profiles have their own operator switch and do not require
    # repository semantic analysis to be enabled.
    assert "qwen-explorer" in generate_skill_markdown(config)
    config["features"]["subagents"] = False
    disabled = generate_skill_markdown(config)
    assert "qwen-explorer" not in disabled
    assert "## Local advisory subagents" not in disabled


def test_default_config_declares_three_advisory_profiles() -> None:
    with Path("src/local_ai_hub/defaults.toml").open("rb") as handle:
        config = tomllib.load(handle)

    profiles = config["ollama_subagents"]["profiles"]
    assert set(profiles) == {"qwen-explorer", "qwen-drafter", "qwen-critic"}
    assert all(profile["model"] == "" for profile in profiles.values())
    from local_ai_hub.hardware import profile_overrides
    overlay = profile_overrides("high", {"gpus": [{"vendor": "nvidia", "vram_mb": 16384}],
                                        "ram": {"total_gb": 32}})
    assert overlay["ollama_subagents"]["enabled"] is True
    assert all(profile["model"] for profile in overlay["ollama_subagents"]["profiles"].values())


def test_profile_limits_are_validated_at_config_load() -> None:
    with pytest.raises(ConfigError, match="max_steps"):
        validate_config({
            "local_ai_hub": {"config_schema_version": 1},
            "ollama_subagents": {
                "profiles": {"qwen-explorer": {"max_steps": 0}},
            },
        })


def test_profile_tool_loop_uses_only_hub_read_tools() -> None:
    agent = object.__new__(ToolAwareLocalAgent)
    profile = _catalog().resolve("qwen-explorer")

    schemas = agent._tools_for_profile(profile)
    schema_names = {schema["function"]["name"] for schema in schemas}

    assert schema_names <= set(profile.tools)
    assert "local_ai_command" not in schema_names
    assert "write_file" not in schema_names
    assert {schema["function"]["name"] for schema in TOOLS} >= schema_names


def test_rooted_profile_executes_multiple_bounded_model_steps(tmp_path) -> None:
    from local_ai_hub.request_budget import current_execution_budget

    config = {"_execution_manifest": {}, "hardware": {"profile": "cpu"},
              "local_tools": {"max_steps": 3, "bootstrap_deterministic_tools": False},
              "ollama_subagents": {"profiles": {"qwen-explorer": {
                  "model": "fixture", "role": "explorer", "max_steps": 3, "max_tokens": 3072}}}}
    calls = []
    budgets = []

    def request(path, payload, **_kwargs):
        if path == "/api/show":
            return {"capabilities": ["tools"]}
        calls.append(payload)
        budgets.append(current_execution_budget())
        if len(calls) <= 2:
            return {"done": True, "message": {"tool_calls": [{"id": str(len(calls)),
                "function": {"name": "evidence_get", "arguments": {"evidence_id": str(len(calls))}}}]}}
        return {"done": True, "message": {"content": "Synthesis from evidence"}}

    services = SimpleNamespace(config=config, runtime=SimpleNamespace(request=request,
        installed_models=lambda: ["fixture"]), repo_tools=SimpleNamespace(_root=lambda root: root),
        scheduler=SimpleNamespace(submit=lambda *_args, **kwargs: kwargs["execute"]()),
        model_policy=SimpleNamespace(resolve_task_strategy=ModelExecutionPolicy(config).resolve_task_strategy, apply_payload=lambda _model, payload, **_kwargs: (payload, None)),
        _battery_context_budget_factor=lambda: 1.0, _available_vram_mb=lambda: None)
    preprocessor = SimpleNamespace(context_revision=lambda _root: "fixture", compact_context=lambda *_args: "")
    agent = ToolAwareLocalAgent(config, services, preprocessor, SimpleNamespace())
    agent._execute_tool = lambda *_args: {"success": True, "text": "fixture evidence"}
    result = agent.run_profile("qwen-explorer", "Find evidence", str(tmp_path), workspace="fixture")
    assert result["success"] is True, result.get("error")
    assert len(calls) == 3
    assert result["tool_agent"]["tool_evidence"]["completed"] == 2
    assert budgets[-1].snapshot()["usage"]["model_calls"] == 3


def test_profile_system_contract_detects_czech_and_marks_advisory_only() -> None:
    catalog = _catalog()
    profile = catalog.resolve("qwen-drafter")

    contract = catalog.system_contract(profile, "Navrhni opravu chyby v souboru")

    assert "Detected task language: cs" in contract
    assert "ADVISORY_ONLY" in contract


def test_run_profile_routes_resolved_profile_and_metadata() -> None:
    agent = object.__new__(ToolAwareLocalAgent)
    agent.profile_catalog = _catalog()
    agent.services = SimpleNamespace(runtime=SimpleNamespace(installed_models=lambda: ["qwen2.5-coder:7b"]))
    captured = {}

    def fake_run(model, role, task, root, max_tokens, priority, *, profile=None, **kwargs):
        captured.update({"model": model, "role": role, "task": task, "root": root, "max_tokens": max_tokens, "profile": profile})
        return {"success": True, "text": "návrh"}

    agent.run = fake_run
    result = agent.run_profile("qwen-drafter", "Navrhni opravu", "C:\\repo")

    assert captured["model"] == "qwen2.5-coder:7b"
    assert captured["role"] == "drafter"
    assert captured["profile"].name == "qwen-drafter"
    assert result["profile"] == "qwen-drafter"
    assert result["language"] == "cs"
    assert result["advisory_only"] is True


def test_run_profile_rejects_short_profile_alias() -> None:
    agent = object.__new__(ToolAwareLocalAgent)
    agent.profile_catalog = _catalog()

    result = agent.run_profile("drafter", "Navrhni opravu", "C:\\repo")

    assert result["unsupported"] is True
    assert "qwen-explorer" in result["error"]


def test_run_profile_rejects_unavailable_model_without_fallback() -> None:
    config = {
        "ollama_subagents": {
            "enabled": True,
            "profiles": {
                "qwen-explorer": {
                    "model": "missing-model",
                    "role": "explorer",
                },
            },
        },
        "models": {"fast_code": "also-missing"},
    }
    agent = object.__new__(ToolAwareLocalAgent)
    agent.enabled = True
    agent.profile_catalog = OllamaSubagentCatalog(config)
    agent.services = SimpleNamespace(runtime=SimpleNamespace(installed_models=lambda: ["other-model"]))
    agent.run = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("run must not start"))

    result = agent.run_profile("qwen-explorer", "inspect", "C:\\repo")

    assert result["success"] is False
    assert result["unsupported"] is True
    assert "unavailable" in result["error"]


def test_services_route_repo_profile_to_read_only_tool_agent() -> None:
    services = object.__new__(LocalAIServices)
    services.profile_catalog = _catalog()
    services.runtime = SimpleNamespace(installed_models=lambda: ["qwen2.5-coder:7b"])
    calls = {}

    class Agent:
        def run_profile(self, *args, **kwargs):
            calls["args"] = args
            calls["kwargs"] = kwargs
            return {"success": True, "profile": args[0], "advisory_only": True}

    services.tool_agent = Agent()
    result = services.delegate_profile({"profile": "qwen-explorer", "root": "C:\\repo", "task": "Najdi vstup"})

    assert result["success"] is True
    assert calls["args"][:3] == ("qwen-explorer", "Najdi vstup", "C:\\repo")


def test_disabled_critic_does_not_fall_back_to_fast_or_appear_in_generated_profiles():
    from local_ai_hub.features import FeatureSet
    config = {
        "models": {"fast_code": "minicpm5:15b-a2.5b-q4-k-m"},
        "ollama_subagents": {"enabled": True, "profiles": {
            "qwen-explorer": {"model": "minicpm5:15b-a2.5b-q4-k-m"},
            "qwen-drafter": {"model": "minicpm5:15b-a2.5b-q4-k-m"},
            "qwen-critic": {"enabled": False, "model": ""},
        }},
    }
    catalog = OllamaSubagentCatalog(config)
    with pytest.raises(ValueError, match="profile is disabled"):
        catalog.resolve("qwen-critic", {"minicpm5:15b-a2.5b-q4-k-m"})
    assert FeatureSet(config).subagent_profiles == ("qwen-explorer", "qwen-drafter")
    config["local_ai_hub"] = {"config_schema_version": 1}
    validate_config(config)
    config["ollama_subagents"]["profiles"]["qwen-critic"]["enabled"] = "false"
    with pytest.raises(ConfigError, match="qwen-critic.enabled"):
        validate_config(config)
