"""Exact configured MCP catalog freshness, with no server/network/host I/O."""
from __future__ import annotations

import ast
import asyncio
import copy
import functools
import importlib.util
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub import config as config_module
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import (
    ASYNC_JOB_ACTIONS, _complex_review_available, _model_test_generation_available,
    _review_diff_constraint, _template_only_constraint,
    capability_feature_gate, capability_minimum_profile, capability_profile_available,
    operation_actions, operation_contract, operation_enabled, operation_tool_input_schema,
    operation_tool_output_schema, validate_operation_call,
)
from local_ai_hub.operational_mode import OperationalModeSnapshot, operational_mode_gate_error
from local_ai_hub.static_capability_surface import (
    apply_static_capability_surface, build_static_capability_surface, observed_static_config_revision,
)


def _source(module):
    spec = importlib.util.find_spec(f"local_ai_hub.{module}")
    assert spec is not None and spec.origin is not None
    return ast.parse(Path(spec.origin).read_text(encoding="utf-8"), filename=spec.origin)


def _config(rag, *, deferred=False, batch=True):
    row = {"hardware": {"profile": "high"},
           "features": {"tasks": True, "repo": True, "local_models": True, "rag": rag, "batch_replacement": batch},
           "models": {"primary": "fixture", "fast_code": "fixture"}, "ollama": {"enabled": True},
           "server": {"port": 41997, "state_dir": "fixture-state"}}
    row["_static_capability_config_revision"] = config_module._static_capability_config_revision(row)
    row.update(_config_path="fixture/config.toml", _runtime_override_path="fixture/runtime.toml",
               _defaults_path="fixture/defaults.toml",
               _hardware={"profile": "high", "inventory_deferred": True} if deferred else {
                   "profile": "high", "gpus": [{"name": "fixture", "vram_mb": 16384, "backend": "cuda"}], "ram_gb": 32,
               })
    return row


def _surface(config):
    status, receipt = build_static_capability_surface(config)
    assert status == 200 and observed_static_config_revision(receipt) == config["_static_capability_config_revision"]
    return receipt


def _harness(local, current, response, monkeypatch, *, shared=False, compact=False):
    observations = SimpleNamespace(response=response, current=current, reads=[], config_reads=[], notifications=[])
    def read():
        observations.reads.append(observations.response)
        return observations.response
    def load(path, *, probe_hardware, include_capability_evidence):
        observations.config_reads.append((path, probe_hardware, include_capability_evidence))
        assert path == local["_config_path"] and probe_hardware is False and include_capability_evidence is False
        return copy.deepcopy(observations.current)
    monkeypatch.setattr(config_module, "load_config", load)
    adapter = SimpleNamespace(capabilities=SimpleNamespace(compact_mcp_schemas=compact), mutate_tool_description=lambda n, d: d)
    session = SimpleNamespace()
    async def notify():
        observations.notifications.append("changed")
    session.send_tool_list_changed = notify
    manager = {}
    mcp = SimpleNamespace(_tool_manager=SimpleNamespace(_tools=manager), _mcp_server=SimpleNamespace(request_context=SimpleNamespace(session=session)))
    features = FeatureSet(local)
    names = ("local_ai_status", "local_ai_task", "local_ai_repo", "local_ai_rag", "local_ai_artifact")
    registered = {name: SimpleNamespace(parameters=operation_tool_input_schema(name, features), description=name,
                                        fn_metadata=SimpleNamespace(output_schema=None))
                  for name in names if operation_enabled(features, name)}
    manager.update(registered)
    scope = dict(Any=Any, Mapping=Mapping, copy=copy, asyncio=asyncio, functools=functools, FeatureSet=FeatureSet,
                 operation_actions=operation_actions, operation_contract=operation_contract, operation_enabled=operation_enabled,
                 operation_tool_input_schema=operation_tool_input_schema, operation_tool_output_schema=operation_tool_output_schema,
                 capability_feature_gate=capability_feature_gate, capability_minimum_profile=capability_minimum_profile,
                 capability_profile_available=capability_profile_available, _client_adapter=adapter, mcp=mcp, LEAN_SCHEMAS=True,
                 ASYNC_JOB_ACTIONS=ASYNC_JOB_ACTIONS, _complex_review_available=_complex_review_available,
                 _model_test_generation_available=_model_test_generation_available,
                 _review_diff_constraint=_review_diff_constraint, _template_only_constraint=_template_only_constraint,
                 _CATALOG_SCHEMA_RECEIPT=None, _STATIC_SURFACE_RECEIPT=None, _STATIC_SURFACE_FEATURES=None,
                 _STATIC_SURFACE_ATTEMPTED=False, _STATIC_SURFACE_TASK=None, _STATIC_SURFACE_LOCK=threading.Lock(),
                 _SHARED_HTTP_TRANSPORT=shared, _STATIC_RECONNECT_REVISION=None, _STATIC_RECONNECT_OBSERVATION=None,
                 _STATIC_REVOKED_ACTIONS={}, _STATIC_REVOKED_FIELDS={}, _STATIC_REVOKED_JOBS=(), _STATIC_REVOKED_REPO_VARIANTS=(),
                 CLIENT=SimpleNamespace(read_static_capability_surface=read),
                 CFG=local, FEATURES=features, _ALL_REGISTERED_TOOLS=registered,
                 _all_desc_map={name: (lambda name=name: name) for name in registered},
                 _publish_catalog_accounting_estimate=lambda _: None, _project_repo_batch_schema=lambda *a: None,
                 local_ai_repo=None, __package__="local_ai_hub")
    names = {"_current_catalog_actions", "_catalog_reconnect_error", "_repo_variant_revoked", "_catalog_condition",
             "_narrow_repo_pipeline_schema", "_live_input_schema", "_remember_catalog_schemas",
             "_reconcile_feature_catalog", "_validated_static_surface_active", "_read_static_surface_once",
             "_observe_static_surface", "_adopt_static_surface", "_bootstrap_static_surface", "_await_static_surface",
             "_refresh_assist_capability_projection", "_refresh_before_tools_list", "_classify_mcp_operation"}
    nodes = [node for node in ast.walk(_source("mcp_server"))
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names]
    assert len(nodes) == len(names)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "mcp_server", "exec"), scope)
    http = next(node for node in _source("http_server").body
                if isinstance(node, ast.FunctionDef) and node.name == "_http_hardware_capability_error")
    exec(compile(ast.Module(body=[http], type_ignores=[]), "http_server", "exec"), scope)
    async def handler(_):
        return {name: copy.deepcopy(tool.parameters) for name, tool in manager.items()}
    listing = scope["_refresh_before_tools_list"](handler)
    return scope, manager, observations, listing


def test_verified_backend_revision_removes_only_revoked_actions_until_matching_receipt(monkeypatch):
    old_local = _config(True, deferred=True)
    new_local = _config(False, deferred=True, batch=False)
    old_surface, new_surface = _surface(_config(True)), _surface(_config(False, batch=False))
    assert apply_static_capability_surface(old_local, FeatureSet(old_local), old_surface) is not None
    assert apply_static_capability_surface(new_local, FeatureSet(new_local), new_surface) is not None
    assert apply_static_capability_surface(old_local, FeatureSet(old_local), new_surface) is None
    assert apply_static_capability_surface(new_local, FeatureSet(new_local), old_surface) is None
    scope, manager, obs, listing = _harness(old_local, old_local, old_surface, monkeypatch)
    rag = {"action": "search", "root": "C:/fixture", "query": "fixture"}
    async def run():
        first = await listing(object())
        assert len(first["local_ai_rag"]["properties"]["action"]["enum"]) == 7
        assert scope["_validated_static_surface_active"]() is True
        assert obs.config_reads == [] and len(obs.reads) == 1
        assert validate_operation_call("local_ai_rag", rag, scope["FEATURES"]) is None
        assert scope["_catalog_reconnect_error"]("local_ai_rag", rag) is None
        # A mode pause is deliberately not a replacement of the configured catalog.
        action, heavy = scope["_classify_mcp_operation"]("local_ai_rag", rag)
        assert operational_mode_gate_error(OperationalModeSnapshot("gaming", 1, None), action,
                                           requires_heavy_work=heavy)["error_code"] == "operational_mode_blocked"
        obs.current, obs.response = new_local, new_surface
        before_notifies = len(obs.notifications)
        second, simultaneous = await asyncio.gather(listing(object()), listing(object()))
        assert second == simultaneous and "local_ai_rag" not in second
        assert "batch_replace" not in second["local_ai_repo"]["properties"]["action"]["enum"]
        batch_fields = {"dry_run", "edits", "lease_id", "owner"}
        old_properties = first["local_ai_repo"]["properties"]
        new_properties = second["local_ai_repo"]["properties"]
        assert batch_fields <= old_properties.keys() and batch_fields.isdisjoint(new_properties)
        assert batch_fields <= old_properties["steps"]["items"]["properties"].keys()
        assert batch_fields.isdisjoint(new_properties["steps"]["items"]["properties"])
        assert scope["_catalog_reconnect_error"]("local_ai_repo", {"action": "git_status", "owner": "fixture"})["status_code"] == 409
        assert "git_status" in second["local_ai_repo"]["properties"]["action"]["enum"]
        assert "batch_replace" not in second["local_ai_repo"]["properties"]["steps"]["items"]["properties"]["action"]["enum"]
        assert "rag_index" not in second["local_ai_task"]["properties"]["job_action"]["enum"]
        assert second["local_ai_task"]["properties"]["job_action"]["default"] == "reason"
        assert scope["_catalog_reconnect_error"]("local_ai_task", {"action": "submit", "job_action": "rag_index"}) is not None
        assert scope["_catalog_reconnect_error"]("local_ai_task", {"action": "submit"}) is None
        assert second["local_ai_artifact"] == first["local_ai_artifact"]
        assert scope["_validated_static_surface_active"]() is False
        assert len(obs.notifications) == before_notifies + 1 and len(obs.reads) == 2
        assert obs.config_reads == [(old_local["_config_path"], False, False)]
        assert scope["CFG"] is old_local and scope["FEATURES"].rag is True
        assert "reconnect MCP" in manager["local_ai_status"].description
        stale = scope["_catalog_reconnect_error"]("local_ai_rag", rag)
        assert stale["status_code"] == 409 and stale["error_code"] == "capability_reconnect_required"
        assert stale["operation_not_started"] is True and stale["outcome_unknown"] is False
        assert stale["terminal"] is True and stale["retryable"] is False
        assert scope["_catalog_reconnect_error"]("local_ai_repo", {"action": "git_status"}) is None
        assert scope["_catalog_reconnect_error"]("local_ai_repo", {"action": "pipeline", "steps": [{"action": "batch_replace"}]}) is not None
        # Real SDK call_tool cache miss invokes the list handler with None.
        assert await listing(None) == second
        assert len(obs.reads) == 2 and len(obs.config_reads) == 1
        assert scope["_http_hardware_capability_error"]("/api/rag/search", rag, new_local)["status_code"] == 403
        # Exact observation cache: unchanged new revision, unavailable or malformed
        # later response never restores a revoked action or rereads config blindly.
        assert await listing(object()) == second
        assert len(obs.config_reads) == 1 and len(obs.notifications) == before_notifies + 1
        obs.response = None
        assert await listing(object()) == second
        obs.response = {**old_surface, "registry_revision": "0" * 64}
        assert await listing(object()) == second
        assert scope["_catalog_reconnect_error"]("local_ai_rag", rag) is not None
        # Re-enable only a newly observed matching original local receipt.
        obs.response, obs.current = old_surface, old_local
        restored = await listing(object())
        assert restored == first
        assert scope["_catalog_reconnect_error"]("local_ai_rag", rag) is None
        assert scope["_validated_static_surface_active"]() is True
        assert "reconnect MCP" not in manager["local_ai_status"].description
        assert len(obs.notifications) == before_notifies + 2
    asyncio.run(run())


def test_unknown_changed_owner_never_enables_or_guesses_revocation(monkeypatch):
    old_local = _config(True, deferred=True)
    old_surface, next_surface = _surface(_config(True)), _surface(_config(False))
    foreign = _config(False, deferred=True)
    foreign["server"] = {**foreign["server"], "port": 9}
    scope, manager, obs, listing = _harness(old_local, old_local, old_surface, monkeypatch)
    async def run():
        first = await listing(object())
        obs.current, obs.response = foreign, next_surface
        second = await listing(object())
        assert second == first  # No verified current owner, do not invent exact changed actions.
        assert scope["_validated_static_surface_active"]() is False
        assert scope["_STATIC_REVOKED_ACTIONS"] == {}
        assert "reconnect MCP" in manager["local_ai_status"].description
    asyncio.run(run())
    # Originally disabled remains disabled even on a proven newer enabled revision.
    disabled = _config(False, deferred=True)
    scope, _, obs, listing = _harness(disabled, disabled, _surface(_config(False)), monkeypatch)
    async def reverse():
        assert "local_ai_rag" not in await listing(object())
        obs.response, obs.current = old_surface, old_local
        assert "local_ai_rag" not in await listing(object())
        assert scope["_validated_static_surface_active"]() is False
    asyncio.run(reverse())


@pytest.mark.parametrize("compact", [False, True])
def test_verified_conditional_and_async_revocation_preserves_cheap_variants(monkeypatch, compact):
    old = _config(True, deferred=True)
    new = _config(True, deferred=True)
    new["features"]["local_models"] = False  # Ordinary single feature toggle.
    new["_static_capability_config_revision"] = config_module._static_capability_config_revision(new)
    active = copy.deepcopy(new)
    active["_hardware"] = _config(True)["_hardware"]
    receipt = _surface(active)
    assert apply_static_capability_surface(new, FeatureSet(new), receipt) is not None
    old_receipt = _surface(_config(True))
    scope, _, obs, listing = _harness(old, old, old_receipt, monkeypatch, compact=compact)
    async def run():
        first = await listing(object())
        assert "reason" in first["local_ai_task"]["properties"]["job_action"]["enum"]
        obs.current, obs.response = new, receipt
        second = await listing(object())
        task = second["local_ai_task"]
        assert set(task["properties"]["job_action"]["enum"]) == {"compress", "route", "rag_index"}
        assert "default" not in task["properties"]["job_action"]
        validator = Draft202012Validator(task)
        assert validator.is_valid({"action": "submit", "job_action": "compress", "task": "fixture"})
        assert not validator.is_valid({"action": "submit", "job_action": "reason", "task": "fixture"})
        assert not validator.is_valid({"action": "submit", "task": "fixture"})
        assert scope["_catalog_reconnect_error"]("local_ai_task", {"action": "submit"})["status_code"] == 409
        assert scope["_catalog_reconnect_error"]("local_ai_task", {"action": "submit", "job_action": "reason"})["status_code"] == 409
        assert scope["_catalog_reconnect_error"]("local_ai_task", {"action": "submit", "job_action": "compress"}) is None
        assert scope["_catalog_reconnect_error"]("local_ai_task", {"action": "status"}) is None
        repo = second["local_ai_repo"]
        check = Draft202012Validator(repo)
        root = "C:/fixture"
        valid_ast = {"action": "review_diff", "mode": "ast", "root": root}
        valid_template = {"action": "generate_tests", "template_only": True, "root": root, "query": "fixture"}
        bad_review = {"action": "review_diff", "mode": "adaptive", "root": root}
        bad_generation = {"action": "generate_tests", "template_only": False, "root": root, "query": "fixture"}
        ordinary_search = {"action": "search", "root": root, "query": "fixture"}
        summary_search = {**ordinary_search, "summarize_results": True}
        repo_fields = {"summarize_results", "profile", "evidence_gaps", "publish_task_products"}
        old_props = first["local_ai_repo"]["properties"]
        assert repo_fields <= old_props.keys()
        assert repo_fields.isdisjoint(repo["properties"])
        # Pipeline step schema is a restricted action projection; only fields
        # that it originally declared can be revoked there.
        for field in repo_fields:
            assert field not in repo["properties"]["steps"]["items"]["properties"]
        assert "profile" in first["local_ai_task"]["properties"] and "profile" not in task["properties"]
        assert scope["_catalog_reconnect_error"]("local_ai_task", {"action": "submit", "job_action": "compress", "profile": "qwen-explorer"})["status_code"] == 409
        for allowed in (valid_ast, valid_template, ordinary_search):
            assert check.is_valid(allowed)
            assert scope["_catalog_reconnect_error"]("local_ai_repo", allowed) is None
            pipe = {"action": "pipeline", "root": root, "steps": [{k: v for k, v in allowed.items() if k != "root"}]}
            assert check.is_valid(pipe)
            assert scope["_catalog_reconnect_error"]("local_ai_repo", pipe) is None
        for denied in (bad_review, bad_generation, summary_search, {**ordinary_search, "summarize_results": False},
                       {**ordinary_search, "profile": "qwen-explorer"}):
            assert not check.is_valid(denied)
            assert scope["_catalog_reconnect_error"]("local_ai_repo", denied)["status_code"] == 409
            pipe = {"action": "pipeline", "root": root, "steps": [{k: v for k, v in denied.items() if k != "root"}]}
            assert not check.is_valid(pipe)
            assert scope["_catalog_reconnect_error"]("local_ai_repo", pipe)["status_code"] == 409
        obs.response, obs.current = old_receipt, old
        assert await listing(object()) == first
        assert scope["_catalog_reconnect_error"]("local_ai_task", {"action": "submit"}) is None
    asyncio.run(run())


def test_static_bounded_work_verifier_matches_actual_single_model_toggle():
    previous, changed = _config(True), _config(True)
    changed["features"]["local_models"] = False
    changed["_static_capability_config_revision"] = config_module._static_capability_config_revision(changed)
    for config, expected in ((previous, True), (changed, False)):
        features = FeatureSet(config)
        assert features.work_orchestrator is True and features.bounded_work_allowed is True
        assert features.tasks is expected and features.bounded_work_enabled is expected
        receipt = _surface(config)
        assert receipt["feature_flags"]["bounded_work_enabled"] is expected
        assert apply_static_capability_surface(config, features, receipt) is not None
        tampered = copy.deepcopy(receipt)
        tampered["feature_flags"]["bounded_work_enabled"] = not expected
        assert apply_static_capability_surface(config, features, tampered) is None
    assert apply_static_capability_surface(previous, FeatureSet(previous), _surface(changed)) is None


def test_explicit_status_revocation_uses_its_canonical_default_selector(monkeypatch):
    old = _config(True, deferred=True)
    new = _config(True, deferred=True)
    new["features"]["status"] = False
    new["_static_capability_config_revision"] = config_module._static_capability_config_revision(new)
    active = copy.deepcopy(new)
    active["_hardware"] = _config(True)["_hardware"]
    receipt = _surface(active)
    assert apply_static_capability_surface(new, FeatureSet(new), receipt) is not None
    scope, _, obs, listing = _harness(old, old, _surface(_config(True)), monkeypatch)
    async def run():
        first = await listing(object())
        assert "local_ai_status" in first
        obs.current, obs.response = new, receipt
        second = await listing(object())
        assert "local_ai_status" not in second
        assert second["local_ai_rag"] == first["local_ai_rag"]
        assert scope["_catalog_reconnect_error"]("local_ai_status", {})["status_code"] == 409
        assert scope["_catalog_reconnect_error"]("local_ai_status", {"detail": "brief"})["status_code"] == 409
    asyncio.run(run())


def test_initial_unavailable_and_shared_transport_do_not_start_extra_observations(monkeypatch):
    local = _config(True, deferred=True)
    scope, _, obs, listing = _harness(local, local, None, monkeypatch)
    async def unavailable():
        first, second = await listing(object()), await listing(object())
        assert first == second and len(obs.reads) == 1 and obs.config_reads == []
        assert scope["_STATIC_RECONNECT_REVISION"] is None
    asyncio.run(unavailable())
    _, _, obs, listing = _harness(local, local, _surface(_config(True)), monkeypatch, shared=True)
    async def shared():
        assert await listing(object()) == await listing(object())
        assert obs.reads == [] and obs.config_reads == []
    asyncio.run(shared())


def test_wire_calls_reconnect_fence_before_regular_validation():
    # Exercise exact source ordering: revocation is checked before tool dispatch
    # or generic unknown-action validation; no model/HTTP calls are needed.
    wire = next(node for node in _source("mcp_wire").body
                if isinstance(node, ast.AsyncFunctionDef) and node.name == "_compact_mcp_call_tool")
    outer_try = next(node for node in wire.body if isinstance(node, ast.Try)
                     and any(isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "validation_arguments" for n in node.body))
    labels = [ast.unparse(node) for node in outer_try.body[:5]]
    assert "_catalog_reconnect_error" in labels[2]
    assert "return finalize" in labels[3] and "reconnect" in labels[3]
    assert "validate_operation_call" in labels[4]
