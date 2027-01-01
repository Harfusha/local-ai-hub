from pathlib import Path
import sys
import inspect

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import (
    generate_antigravity_instructions,
    generate_global_policy,
    generate_mcp_tool_schemas,
    generate_skill_markdown,
    generate_skill_references,
)
from local_ai_hub import mcp_server as local_ai_mcp
from work_qualification_support import qualified_work_config


def _config(*, agent_os: bool = True, work_orchestrator: bool = False, speculative_lint: bool = False) -> dict:
    return {
        "features": {
            "agent_os": agent_os,
            "work_orchestrator": work_orchestrator,
        "local_semantic_analysis": True,
        "bounded_local_work": work_orchestrator,
            "tasks": True,
            "rag": True,
            "commands": True,
            "code_intelligence": True,
        },
        "server": {"auto_start_ollama": False},
        "ollama": {"enabled": True},
        # The enabled-surface fixture represents an explicit configured
        # foreground and independent specialist, not an empty stock install.
        "models": {"primary": "fixture-text", "vision": "fixture-image"},
        "commands": {"enabled": True},
        "coord": {"enabled": True},
        "work_orchestrator": {"enabled": work_orchestrator},
        "automation": {"enabled": True},
        "speculative_lint": {"enabled": speculative_lint},
        "hardware": {"profile": "high"},
    }


def _actions(schema: dict) -> list[str]:
    return schema["parameters"]["properties"]["action"]["enum"]


def test_enabled_agent_os_and_tool_actions_are_discoverable():
    cfg = _config()
    features = FeatureSet.from_config(cfg)
    policy = generate_global_policy(cfg)
    skill = generate_skill_markdown(cfg)
    references = generate_skill_references(cfg)
    schemas = generate_mcp_tool_schemas(cfg)

    assert features.agent_os
    assert "local-ai-orchestrator" in policy
    assert "Skip routine solo edits" in skill
    assert "verify_completion" in skill
    assert "Agent OS trigger and lifecycle" in references["tools.md"]
    assert "Use `local_ai_coord` when work needs tracking, cross-owner coordination, or formal acceptance" in references["multi-agent.md"]
    assert "ordinary multi-step solo work needs no task lifecycle" in references["multi-agent.md"]
    assert "create an Agent OS task" in schemas["local_ai_coord"]["description"]
    for semantic_action in ("delegate", "reason", "second_opinion", "compress"):
        assert semantic_action in skill.lower()
    assert "deterministic/indexed evidence" in skill.lower()
    tools_reference = references["tools.md"].lower()
    workflows_reference = references["workflows.md"].lower()
    assert "semantic generation" in tools_reference
    assert "exact facts, symbols, diff and tests" in tools_reference
    assert "semantic tasks & review (`local_ai_task`)" in tools_reference
    assert 'local_ai_task(action="review", ...)' in tools_reference
    assert 'local_ai_task(action="compress", ...)' in tools_reference
    assert "## local semantic work" in workflows_reference
    assert "use only exposed actions" in workflows_reference
    assert "`local_ai_work`: `status`, `wait`, `get`, `cancel`" in tools_reference
    assert "`local_ai_work`: `submit`" not in tools_reference
    assert "local_ai_task" in workflows_reference

    expected_actions = {
        "local_ai_repo": features.supported_repo_actions(),
        "local_ai_task": features.supported_task_actions(),
        "local_ai_rag": features.supported_rag_actions(),
        "local_ai_coord": features.supported_coord_actions(),
    }
    for name, expected in expected_actions.items():
        assert _actions(schemas[name]) == expected
        assert all(action in schemas[name]["description"] for action in expected)

    task_properties = schemas["local_ai_task"]["parameters"]["properties"]
    assert {"prompt", "model", "format", "json_schema", "candidate_data", "evaluation_cohort", "job_id", "latency_budget_ms", "timeout_seconds", "extra_fields"}.issubset(task_properties)
    assert {"docset_index", "docset_search", "ingest_document", "ingest_diagram"}.issubset(_actions(schemas["local_ai_rag"]))
    assert {"contract", "checkpoint", "record", "tool_outcome", "target_scope"}.issubset(schemas["local_ai_coord"]["parameters"]["properties"])
    artifact_parameters = schemas["local_ai_artifact"]["parameters"]
    assert "artifact_id" not in artifact_parameters.get("required", [])
    get_rule = next(
        rule for rule in artifact_parameters["allOf"]
        if set(rule.get("if", {}).get("properties", {}).get("action", {}).get("enum", [])) >= {"get", "slice"}
    )
    assert get_rule["then"]["required"] == ["artifact_id"]
    assert "id" not in artifact_parameters["properties"]
    assert schemas["local_ai_status"]["parameters"]["properties"]["detail"]["enum"] == ["brief"]
    assert set(_actions(schemas["local_ai_work"])) == {"status", "wait", "get", "cancel"}


def test_disabled_agent_os_actions_are_omitted_from_generated_surfaces():
    cfg = _config(agent_os=False)
    features = FeatureSet.from_config(cfg)
    schemas = generate_mcp_tool_schemas(cfg)

    assert not features.agent_os
    assert "task_create" not in features.supported_coord_actions()
    assert "task_create" not in _actions(schemas["local_ai_coord"])


def test_codex_and_antigravity_surfaces_follow_profile_gated_semantic_actions():
    cfg = _config()
    cfg["hardware"] = {"profile": "low"}
    features = FeatureSet.from_config(cfg)
    disabled_actions = {"review", "reason", "second_opinion"} - set(features.supported_task_actions())
    detailed_outputs = (generate_antigravity_instructions(cfg), generate_skill_markdown(cfg))
    policy = generate_global_policy(cfg)

    assert "compress" in features.supported_task_actions()
    for output in detailed_outputs:
        assert "compress" in output
        for action in disabled_actions:
            assert f'local_ai_task(action="{action}")' not in output
    assert "local-ai-orchestrator" in policy


@pytest.mark.parametrize("profile", ["cpu", "integrated", "low", "balanced", "medium", "high", "max"])
def test_profile_contract_matches_generated_action_surfaces(profile):
    cfg = _config(work_orchestrator=True)
    cfg["hardware"] = {"profile": profile}
    features = FeatureSet(cfg)
    policy = generate_global_policy(cfg)
    skill = generate_skill_markdown(cfg)
    tools = generate_skill_references(cfg)["tools.md"]
    schemas = generate_mcp_tool_schemas(cfg)
    task = set(_actions(schemas["local_ai_task"]))
    repo = set(_actions(schemas["local_ai_repo"]))
    work = set(_actions(schemas["local_ai_work"]))
    assert task == set(features.supported_task_actions())
    jobs = schemas["local_ai_task"]["parameters"]["properties"]["job_action"]
    assert set(jobs["enum"]) == {action for action in (
        "delegate", "reason", "review", "review_diff", "second_opinion", "compress",
        "route", "batch", "speculative_lint", "rag_index",
    ) if features.async_job_action_enabled(action)}
    assert ("default" in jobs) == features.async_job_action_enabled("reason")
    assert repo == set(features.supported_repo_actions())
    assert work == set(features.supported_work_actions())

    # Configured routes remain discoverable on every profile. Runtime admission
    # checks actual resources; AST review also works without a text route.
    complex_tasks = True
    review = complex_tasks
    # Bounded mutations retain their effective hardware floor even though
    # configured advisory text routes remain discoverable on every profile.
    whole_work = profile in {"balanced", "medium", "high", "max"}
    assert features.tasks and features.has_any_model() and features.search_summaries
    assert features.complex_text_enabled is complex_tasks
    assert features.bounded_work_enabled is whole_work
    assert "assist" in task
    assert ("vision" in task) is complex_tasks
    for action in ("review", "explore"):
        assert (action in task) == review
    for action in ("delegate", "reason", "second_opinion", "complete_code", "scaffold"):
        assert (action in task) == complex_tasks
    for action in ("delegate", "solve"):
        assert (action in repo) == complex_tasks
    assert "review_diff" in repo
    assert ("review_diff" in jobs["enum"]) is complex_tasks
    assert {"transcribe", "browser", "status", "cancel", "compress"}.issubset(task)
    assert {"search", "context", "deterministic"}.issubset(repo)
    assert {"status", "wait", "get", "cancel"}.issubset(work)
    assert ("submit" in work) == whole_work
    assert ('local_ai_work(action="submit"' in policy) == whole_work
    assert ('local_ai_work(action="submit"' in skill) == whole_work
    assert ('local_ai_task(action="review"' in skill) == review
    assert ('local_ai_task(action="reason"' in skill) == complex_tasks
    assert ("complete_code" in tools) == complex_tasks
    assert "summarize_results" in policy
    assert "summarize_results" in skill


def test_whole_task_tool_obeys_its_feature_gate():
    disabled = _config(work_orchestrator=False)
    enabled = _config(work_orchestrator=True)
    enabled["hardware"] = {"profile": "high"}

    disabled_refs = generate_skill_references(disabled)
    disabled_schemas = generate_mcp_tool_schemas(disabled)
    enabled_refs = generate_skill_references(enabled)
    enabled_schemas = generate_mcp_tool_schemas(enabled)
    qualified = qualified_work_config(enabled)
    qualified_schemas = generate_mcp_tool_schemas(qualified)

    assert "`local_ai_work`: `status`, `wait`, `get`, `cancel`" in disabled_refs["tools.md"]
    assert "`local_ai_work`: `submit`" not in disabled_refs["tools.md"]
    assert "local_ai_work" not in disabled_refs["multi-agent.md"]
    assert set(_actions(disabled_schemas["local_ai_work"])) == {"status", "wait", "get", "cancel"}
    assert "local_ai_work" in enabled_refs["tools.md"]
    assert "local_ai_work" in enabled_refs["multi-agent.md"]
    assert "scoped authorization governs edits regardless of model size or quantization" in enabled_refs["workflows.md"].lower()
    assert "local_ai_work" in enabled_schemas
    assert "submit" in _actions(enabled_schemas["local_ai_work"])
    assert "submit" in _actions(qualified_schemas["local_ai_work"])
    assert _actions(enabled_schemas["local_ai_work"]) == _actions(qualified_schemas["local_ai_work"])


def test_external_llama_auto_on_nvidia_exposes_generated_model_tools(monkeypatch):
    cfg = _config(work_orchestrator=True)
    cfg["ollama"] = {"enabled": False}
    cfg["_hardware"] = {"profile": "high", "ram": {"total_gb": 32},
                        "gpus": [{"vendor": "nvidia", "integrated": False, "vram_mb": 16384}]}
    cfg["models"] = {"fast_code": "example"}
    cfg["llama_cpp"] = {
        "mode": "auto", "models": {"example": {"url": "http://127.0.0.1:12438"}},
    }
    schemas = generate_mcp_tool_schemas(cfg)
    assert {"assist", "reason"} <= set(_actions(schemas["local_ai_task"]))
    assert "submit" in _actions(schemas["local_ai_work"])
    monkeypatch.setattr(local_ai_mcp, "FEATURES", FeatureSet.from_config(cfg))
    assert "Local inference is disabled" not in local_ai_mcp._desc_task()


def test_retired_command_tool_stays_absent_when_speculative_lint_is_opted_in():
    disabled = generate_mcp_tool_schemas(_config(speculative_lint=False))
    enabled = generate_mcp_tool_schemas(_config(speculative_lint=True))
    assert "local_ai_command" not in disabled
    assert "local_ai_command" not in enabled


def test_guarded_context_extends_existing_repo_tool_without_duplicate_surface():
    parameters = inspect.signature(local_ai_mcp.local_ai_repo).parameters
    assert {
        "phase", "focus", "preload_profile", "changed_paths", "base", "staged",
        "task_id", "guarded", "since_hash", "approval", "override_reason", "token_budget",
    }.issubset(parameters)

    names = list(local_ai_mcp.mcp._tool_manager._tools)
    assert names.count("local_ai_repo") == 1
    assert not any(name in {"local_ai_context", "local_ai_context_pack"} for name in names)


def test_generated_repo_schema_declares_guarded_context_and_compact_controls():
    schema = generate_mcp_tool_schemas(_config())["local_ai_repo"]
    properties = schema["parameters"]["properties"]

    assert {
        "task", "task_id", "max_tokens", "token_budget", "workspace",
        "phase", "focus", "preload_profile", "guarded", "changed_paths",
        "since_hash", "approval", "override_reason", "max_response_tokens",
        "response_profile", "reuse_key", "extra_fields",
    }.issubset(properties)
    assert properties["focus"] == {"type": "array", "items": {"type": "string"}}
    assert properties["changed_paths"] == {"type": "array", "items": {"type": "string"}}
    assert properties["approval"]["type"] == ["boolean", "string"]
    assert properties["response_profile"]["default"] == "compact"
    assert properties["response_profile"]["enum"] == ["minimal", "compact", "standard", "debug", "delta", "dense"]

    guidance = schema["description"].lower()
    for phrase in (
        "use adaptive context only when focused evidence is insufficient",
        "planning, editing, review or testing",
        "evidence ids",
        "reuse candidates first",
        "override_reason",
        "deterministic/indexed evidence is authoritative",
        "raw model/debug fields",
        "[mcp.response_budget]",
        "max_response_tokens",
    ):
        assert phrase in guidance


def test_http_context_docs_match_guarded_warning_and_degraded_fields():
    docs = (ROOT / "docs/HTTP_API.md").read_text(encoding="utf-8")

    assert "`guarded`" in docs
    for field in (
        "`warnings`", "`model_warnings`", "`degraded`", "`context_source`",
        "`continuation`", "`model_degraded`", "`model_degraded_reason`",
    ):
        assert field in docs


@pytest.mark.parametrize("profile,vram", [("cpu",0),("integrated",0),("low",3072),("low",5120),
    ("low",5662),("low",5663),("balanced",8192),("medium",12288),("high",16384),("max",24576)])
def test_fresh_profile_does_not_advertise_unmapped_native_roles(profile, vram, tmp_path, monkeypatch):
    from local_ai_hub.config import load_config
    path = tmp_path / "config.toml"
    path.write_text("[local_ai_hub]\nconfig_schema_version=1\n", encoding="utf-8")
    gpus = [] if profile == "cpu" else [{"vendor":"intel" if profile == "integrated" else "nvidia",
                                           "name":"GPU fixture",
                                           "integrated":profile == "integrated", "vram_mb":vram}]
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda _: {
        "profile":profile,"platform":"win32","arch":"AMD64","ram":{"total_gb":32},"gpus":gpus})
    cfg = load_config(path, include_capability_evidence=False)
    fs = FeatureSet(cfg)
    # The shipped external legacy mappings are not the current selected roles.
    assert cfg["ollama"]["enabled"] is False and cfg["llama_cpp"]["mode"] == "auto"
    assert not fs.tasks and not fs.has_any_model()
    actions = set(_actions(generate_mcp_tool_schemas(cfg)["local_ai_task"]))
    assert not actions.intersection({"assist","reason","review","vision","complete_code"})
    assert {"transcribe","browser","status","wait","cancel"}.issubset(actions)
    assert fs.preprocessing and not fs.embedding_retrieval_enabled and fs.laya_enabled
    assert fs.embedding_disabled_reason == "nomic_embedding_route_unavailable"
    assert cfg["models"]["embedding"] == "nomic-ai/nomic-embed-text-v2-moe"
    assert cfg["models"]["embedding_backend"] == "llama_cpp"
    assert cfg["models"]["embedding_device"] == ("cuda:0" if profile in {"high", "max"} else "cpu")
    assert "reranker" not in cfg["models"]
    cpu_preprocessing = profile in {"cpu", "integrated"} or (profile == "low" and vram < 5663)
    assert cfg["preprocessing"]["model"] == ("gemma4:e2b-it-qat-q4_0" if cpu_preprocessing else "qwen3.5:4b-q4_K_M")
    if profile == "low":
        assert cfg["background_gpu"]["enabled"] is not cpu_preprocessing
        assert cfg["background_gpu"]["cpu_fallback_enabled"] is True


@pytest.mark.parametrize(("url", "available"), [
    ("http://127.0.0.1:12438", True),
    ("http://[::1]:12438/", True),
    ("", False),
    ("https://example.com", False),
    ("http://localhost:bad", False),
    ("http://[::1", False),
    ("http://localhost:0", False),
    ("http://user@localhost", False),
    ("http://localhost/api", False),
])
def test_native_route_capabilities_match_router_url_admission(url, available):
    from local_ai_hub.llama_cpp import LlamaCppRouter

    cfg = {"ollama": {"enabled": False}, "models": {"fast_code": "selected", "vision": "selected"},
           "hardware": {"profile": "high"},
           "llama_cpp": {"mode": "auto", "models": {"selected": {"url": url}}}}
    features = FeatureSet(cfg)
    assert (LlamaCppRouter(cfg)._entry("selected") is not None) is available
    assert features.llama_cpp is available
    assert features.tasks is available
    assert features.vision is available


def test_native_route_identity_and_explicit_vision_capability():
    cfg = {"hardware":{"profile":"high"}, "ollama":{"enabled":False},
           "models":{"fast_code":"selected","vision":"image"},
           "llama_cpp":{"mode":"auto","models":{"other":{"url":"http://127.0.0.1:12438"}}}}
    assert not FeatureSet(cfg).tasks
    cfg["llama_cpp"]["models"]["selected"] = {"url":"http://127.0.0.1:12438"}
    assert FeatureSet(cfg).tasks and not FeatureSet(cfg).vision
    cfg["llama_cpp"]["models"]["image"] = {"url":"http://127.0.0.1:12438"}
    assert FeatureSet(cfg).vision
    cfg["llama_cpp"].update(managed_with_ollama=True, managed_model_logicals=["other"])
    assert not FeatureSet(cfg).tasks
    cfg["llama_cpp"].update(mode="on", managed_with_ollama=False)
    assert not FeatureSet(cfg).tasks
    cfg["basalt"] = {"enabled":True,"alias":"fixture","executable":"engine.exe","python":"python.exe","models":{"selected":{"pack":"C:/models/text.basalt"},
                                                       "image":{"pack":"C:/models/image.basalt"}}}
    cfg["_hardware"] = {"profile":"high","basalt":{"compatible":True,"candidate":{"pack":"theoretical"}}}
    assert FeatureSet(cfg).tasks and not FeatureSet(cfg).vision
    cfg["basalt"]["models"]["image"]["allow_images"] = True
    assert FeatureSet(cfg).vision


@pytest.mark.parametrize("role,foreground", [("opencode", True), ("draft_code", False), ("background_code", False)])
def test_selected_foreground_route_not_confused_with_auxiliary_roles(role, foreground):
    cfg = {"hardware": {"profile": "high"}, "ollama": {"enabled": False},
           "models": {role: "selected"}, "llama_cpp": {"mode": "auto", "models": {
               "selected": {"url": "http://127.0.0.1:12438"}}}}
    fs = FeatureSet(cfg)
    assert fs.tasks is foreground
    assert fs.has_any_model() is foreground
    assert ("assist" in fs.supported_task_actions()) is foreground
    assert ("reason" in fs.supported_task_actions()) is foreground
    # A draft alone is not the primary/fast role that the speculative draft
    # service needs for the actual result, even if a provider maps that draft.
    cfg["models"][role] = "unavailable"
    assert not FeatureSet(cfg).tasks


@pytest.mark.parametrize("projector,expected", [("absent", False), ("unpinned", False), ("pinned", True)])
def test_exclusive_managed_cuda_vision_requires_pinned_projector_declaration(tmp_path, projector, expected):
    import hashlib
    from types import SimpleNamespace
    from local_ai_hub.config import validate_config
    from local_ai_hub.ollama import OllamaRuntime

    model_bytes, projector_bytes = b"synthetic-model", b"synthetic-projector"
    (tmp_path / "model.gguf").write_bytes(model_bytes)
    (tmp_path / "proj.gguf").write_bytes(projector_bytes)
    route = {"url": "http://127.0.0.1:12438", "served_model": "fixture", "context_length": 65536,
             "model_filename": "model.gguf", "model_sha256": hashlib.sha256(model_bytes).hexdigest()}
    if projector != "absent":
        route["mmproj_filename"] = "proj.gguf"
    if projector == "pinned":
        route["mmproj_sha256"] = hashlib.sha256(projector_bytes).hexdigest()
    cfg = {"local_ai_hub": {"config_schema_version": 1}, "features": {"vision": True},
           "hardware": {"profile": "high"}, "ollama": {"enabled": False},
           "models": {"fast_code": "fixture", "vision": "fixture"},
           "llama_cpp": {"mode": "on", "backend": "cuda", "lazy_load_models": True,
                         "allow_cpu_fallback": False, "fallback_to_ollama": False,
                         "managed_model_logicals": ["fixture"], "models": {"fixture": route}}}
    validate_config(cfg)
    owner = SimpleNamespace(model_dir=tmp_path, _port_and_url=lambda: (12438, route["url"]),
                            _route_model_dir=lambda entry: tmp_path)
    runtime = SimpleNamespace(config=cfg, llama_cpp_managed=owner, basalt=None,
                              llama_cpp=SimpleNamespace(managed_runtime=owner))
    candidate = OllamaRuntime.managed_vision_candidate(runtime, "fixture")
    if expected:
        assert candidate["mmproj_filename"] == "proj.gguf"
    else:
        assert candidate["error_code"] == "managed_vision_identity_invalid" and candidate["terminal"] is True
    fs = FeatureSet(cfg)
    assert fs.tasks  # The independent text role remains advertised.
    assert fs.vision is expected
    assert ("vision" in fs.supported_task_actions()) is expected
    assert ("vision" in _actions(generate_mcp_tool_schemas(cfg)["local_ai_task"])) is expected

    if projector == "absent":
        # Valid explicit Basalt image routing retains precedence over a native
        # text-only declaration. A text-only Basalt route is still not vision.
        cfg["basalt"] = {"enabled": True, "alias": "fixture", "executable": "engine.exe", "python": "python.exe", "models": {"fixture": {"pack": "C:/models/image.basalt"}}}
        cfg["_hardware"] = {"profile": "high", "basalt": {"compatible": True, "candidate": {"pack": "theoretical"}}}
        assert not FeatureSet(cfg).vision
        cfg["basalt"]["models"]["fixture"]["allow_images"] = True
        assert FeatureSet(cfg).vision


@pytest.mark.parametrize("flags,lint,async_enabled,expected", [
    ({}, False, True, set()),
    ({"rag": True}, False, True, {"rag_index"}),
    ({"commands": True}, True, True, {"speculative_lint"}),
    ({"local_models": True}, False, True, {"delegate", "reason", "review", "review_diff", "second_opinion", "compress", "route", "batch"}),
    ({"rag": True}, False, False, {"rag_index"}),
])
def test_async_submit_retry_projection_requires_a_legal_configured_job(flags, lint, async_enabled, expected):
    from types import SimpleNamespace
    from local_ai_hub.async_jobs import AsyncJobManager
    from local_ai_hub.http_server import _http_hardware_capability_error
    from local_ai_hub.operation_contracts import ASYNC_JOB_ACTIONS

    assert set(ASYNC_JOB_ACTIONS) == AsyncJobManager.ACTIONS
    cfg = {"hardware": {"profile": "high"}, "ollama": {"enabled": True}, "models": {"fast_code": "fixture"},
           "features": {"tasks": True, "local_models": False, "rag": False, "commands": False, **flags},
           "speculative_lint": {"enabled": lint}, "async_jobs": {"enabled": async_enabled}}
    # Routing and compression have deterministic paths. The generic async
    # review_diff job does not carry an AST-only constraint; direct review
    # with mode=ast remains available via the repository selector.
    expected = expected | {"compress", "route"}
    fs = FeatureSet(cfg)
    assert "review_diff" in fs.supported_repo_actions()
    assert {kind for kind in AsyncJobManager.ACTIONS if fs.async_job_action_enabled(kind)} == expected
    # The same per-kind admission is called by new jobs and safe retry.
    fake_manager = SimpleNamespace(config=cfg)
    for kind in AsyncJobManager.ACTIONS:
        rejection = AsyncJobManager._action_capability_rejection(fake_manager, kind)
        assert (rejection is None) is (kind in expected)
        http = _http_hardware_capability_error("/api/async-jobs", {"action": "submit", "job_action": kind}, cfg)
        assert (http is None) is (async_enabled and kind in expected)
    supported = set(fs.supported_task_actions())
    properties = generate_mcp_tool_schemas(cfg)["local_ai_task"]["parameters"]["properties"]
    schema_actions = set(properties["action"]["enum"])
    lifecycle = {"status", "wait", "result", "cancel"}
    assert lifecycle <= supported and lifecycle <= schema_actions
    can_submit = async_enabled and bool(expected)
    assert ({"submit", "retry"} <= supported) is can_submit
    assert ({"submit", "retry"} <= schema_actions) is can_submit
    if can_submit:
        assert set(properties["job_action"]["enum"]) == expected
    else:
        assert not {"submit", "retry"} & supported and not {"submit", "retry"} & schema_actions
        assert "job_action" not in properties

@pytest.mark.parametrize("route,flags,profile,expected", [
    ("external", {}, "high", True),
    ("managed_pinned", {}, "high", True),
    ("basalt_vision", {}, "high", True),
    ("external", {"local_models": False}, "high", False),
    ("external", {"tasks": False}, "high", False),
    ("external", {"vision": False}, "high", False),
    ("external", {}, "low", True),
    ("unmapped", {}, "high", False),
    ("managed_unpinned", {}, "high", False),
    ("basalt_text", {}, "high", False),
])
def test_specialist_vision_only_route_independent_of_text_role(route, flags, profile, expected):
    from local_ai_hub.http_server import _http_hardware_capability_error
    from local_ai_hub.vision_request import select_vision_model

    cfg = {
        "hardware": {"profile": profile},
        "features": {"tasks": True, "local_models": True, "vision": True, **flags},
        "ollama": {"enabled": False},
        "models": {"fast_code": "", "heavy_code": "", "reasoning": "",
                   "general": "", "background_code": "", "vision": "image"},
        "llama_cpp": {"mode": "auto", "models": {"image": {"url": "http://127.0.0.1:12438"}}},
    }
    if route == "unmapped":
        cfg["llama_cpp"]["models"] = {"other": {"url": "http://127.0.0.1:12438"}}
    elif route.startswith("managed_"):
        cfg["llama_cpp"].update(mode="on", backend="cuda", lazy_load_models=True,
                                managed_model_logicals=["image"], fallback_to_ollama=False)
        cfg["llama_cpp"]["models"]["image"].update(
            model_filename="fixture.gguf", model_sha256="a" * 64, mmproj_filename="projector.gguf")
        if route == "managed_pinned":
            cfg["llama_cpp"]["models"]["image"]["mmproj_sha256"] = "b" * 64
    elif route.startswith("basalt_"):
        cfg["basalt"] = {"enabled": True, "alias": "fixture", "executable": "engine.exe", "python": "python.exe", "models": {"image": {
            "pack": "fixture.basalt", "allow_images": route == "basalt_vision",
        }}}
        cfg["_hardware"] = {"profile": profile, "basalt": {
            "compatible": True, "candidate": {"pack": "fixture"},
        }}

    fs = FeatureSet(cfg)
    # The configured specialist is selected independently by the actual service;
    # neither execution nor readiness is being claimed from configuration.
    assert select_vision_model({}, cfg) == ("image", None)
    assert not fs.tasks and not fs.has_any_model()
    assert fs.model_task_available("vision") is expected
    assert fs.operation_enabled("local_ai_task", "vision") is expected
    assert ("vision" in fs.supported_task_actions()) is expected
    assert fs.capability_status()["vision"]["available"] is expected
    assert fs.capability_status()["vision"]["provider_readiness"] == "not_checked"
    assert (_http_hardware_capability_error("/api/task/vision", {}, cfg) is None) is expected
    schemas = generate_mcp_tool_schemas(cfg)
    if flags.get("tasks") is False:
        assert "local_ai_task" not in schemas
    else:
        actions = set(_actions(schemas["local_ai_task"]))
        assert ("vision" in actions) is expected
        assert not actions.intersection({"assist", "reason", "review", "complete_code"})
