from __future__ import annotations

from pathlib import Path

import pytest
from local_ai_hub.config import ConfigError, load_config, load_mcp_config, validate_config
from local_ai_hub.hardware import PROFILE_OVERRIDES, choose_profile, profile_overrides


@pytest.mark.parametrize("config", [{}, {"local_ai_hub": {}}])
def test_config_validation_rejects_missing_schema_version(config):
    with pytest.raises(ConfigError, match="config_schema_version.*updater"):
        validate_config(config)


@pytest.mark.parametrize("probe_hardware,auto_tune", [(False, False), (True, False), (False, True), (True, True)])
def test_hardware_inventory_is_deferred_for_all_transport_configs(
    tmp_path: Path, monkeypatch, probe_hardware: bool, auto_tune: bool,
):
    from local_ai_hub import hardware

    calls = []
    def detect(profile):
        calls.append(profile)
        return {"profile": "cpu", "inventory_marker": "detected"}

    monkeypatch.setattr(hardware, "detect_hardware", detect)
    monkeypatch.setattr(hardware, "profile_overrides", lambda *_args: {"models": {"fast_code": "tuned:test"}})
    path = tmp_path / "manual.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        f'[hardware]\nprofile = "cpu"\nauto_tune = {str(auto_tune).lower()}\n',
        encoding="utf-8",
    )
    cfg = load_config(path, probe_hardware=probe_hardware)
    assert calls == (["cpu"] if probe_hardware else [])
    assert cfg["_hardware"]["profile"] == "cpu"
    if not probe_hardware:
        assert cfg["_hardware"]["inventory_deferred"] is True
    else:
        assert cfg["_hardware"]["inventory_marker"] == "detected"
    assert (cfg["models"]["fast_code"] == "tuned:test") is (probe_hardware and auto_tune)


@pytest.mark.parametrize("requested_profile", ["high", "HIGH"])
def test_transport_config_applies_only_explicit_profile_feature_gates(tmp_path: Path, monkeypatch, requested_profile):
    from local_ai_hub import hardware

    calls = []

    def detect(_profile):
        raise AssertionError("transport config must not probe hardware")

    def overrides(profile, detected):
        calls.append((profile, detected))
        return {
            "features": {"local_semantic_analysis": True, "search_summaries": True},
            "models": {"general": "must-not-apply"},
        }

    monkeypatch.setattr(hardware, "detect_hardware", detect)
    monkeypatch.setattr(hardware, "profile_overrides", overrides)
    path = tmp_path / "manual.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        f'[hardware]\nprofile = "{requested_profile}"\nauto_tune = true\n',
        encoding="utf-8",
    )

    cfg = load_mcp_config(path)

    assert cfg["features"]["local_semantic_analysis"] is True
    assert cfg["features"]["search_summaries"] is True
    assert cfg["models"]["general"] != "must-not-apply"
    assert calls == [("high", {"profile": "high", "inventory_deferred": True})]
    from local_ai_hub.features import FeatureSet

    features = FeatureSet.from_config(cfg)
    assert {"reason", "review", "second_opinion"}.isdisjoint(features.supported_task_actions())
    assert features.capability_status()["semantic_analysis"]["available"] is False
    assert features.capability_status()["search_summaries"]["available"] is False
    assert features.capability_status()["search_summaries"]["reason"] == "no_qualified_repository_search_summary_route"


def test_mcp_host_snapshot_is_deferred_then_taken_once_when_reranker_evidence_appears(tmp_path: Path, monkeypatch):
    import json
    import threading
    import local_ai_hub.model_capability_matrix as matrix
    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet

    host = {"profile": "high", "platform": "Windows", "os": "windows", "arch": "amd64",
            "cpu": {"name": "Test CPU", "logical_cores": 8}, "ram": {"total_gb": 16},
            "gpus": [], "npus": []}
    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "a" * 64)
    probes = []
    probe_finished = threading.Event()

    def detect(profile):
        probes.append(profile)
        probe_finished.set()
        return dict(host)

    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", detect)
    monkeypatch.setattr("local_ai_hub.hardware.refresh_detect_hardware", detect)
    state_dir = tmp_path / "state"
    config_path = tmp_path / "mcp.toml"
    config_path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{state_dir.as_posix()}"\n'
        '[hardware]\nprofile = "high"\nauto_tune = true\n'
        '[features]\nlocal_reranking = true\n'
        '[models]\nreranker = "cross-encoder:test"\n'
        '[cpu_retrieval]\nreranker_max_length = 512\n'
        '[rag]\nrerank_candidates = 16\n', encoding="utf-8",
    )

    cfg = load_mcp_config(config_path)
    assert cfg["_hardware"].get("inventory_deferred") is True
    assert cfg["_assist_manifest"]["capabilities"]["reranking"]["state"] == "grey"
    assert probes == []
    monkeypatch.setattr(mcp_server, "CFG", cfg)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet.from_config(cfg))

    host_fp = matrix.host_fingerprint(host)
    future = "2099-01-01T00:00:00Z"
    installed = {"model": "cross-encoder:test", "model_digest": "c" * 64,
                 "installed": True, "backend_ready": True}
    qualification = {
        "model": "cross-encoder:test", "model_digest": "c" * 64,
        "receipt_id": "rerank-receipt", "suite_version": "search-v1", "dataset_hash": "d" * 64,
        "run_id": "run-rerank-1", "evaluator_id": "reviewed-evaluator", "task_kind": "rerank",
        "purpose": matrix.RERANKER_PURPOSE, "evaluation_id": matrix.RERANKER_EVALUATION_ID,
        "runtime_fingerprint": "f" * 64, "language": "*", "language_coverage": ["cs", "en"],
        "operator_reviewed": True, "reviewer_id": "reviewer", "passed": True, "critical_failures": 0,
        "case_count": 24, "max_candidates": 16, "max_length": 512,
        "retrieval_metrics": {"status": "measured", "k": 8,
            "baseline": {"ndcg_at_k": .6, "reciprocal_rank": .5, "recall_at_k": .8},
            "candidate": {"ndcg_at_k": .7, "reciprocal_rank": .6, "recall_at_k": .8}},
        "valid_until": future,
    }
    host_result = {
        "model": qualification["model"], "model_digest": qualification["model_digest"],
        "qualification_receipt_id": qualification["receipt_id"], "task_kind": "rerank",
        "purpose": qualification["purpose"], "evaluation_id": qualification["evaluation_id"],
        "dataset_hash": qualification["dataset_hash"], "runtime_fingerprint": qualification["runtime_fingerprint"],
        "max_candidates": 16, "max_length": 512, "measured": True, "backend": "torch", "device": "cpu",
        "p95_total_ms": 800, "latency_budget_ms": 800,
        "peak_memory_bytes": 100, "memory_budget_bytes": 1000,
        "host_fingerprint": host_fp, "valid_until": future,
    }
    (state_dir / "model-capability-evidence.json").parent.mkdir(parents=True, exist_ok=True)
    (state_dir / "model-capability-evidence.json").write_text(json.dumps({
        "schema_version": 2, "installed": [installed], "reranker_qualifications": [qualification],
        "reranker_host_results": [host_result],
    }), encoding="utf-8")

    mcp_server._refresh_assist_capability_projection()
    assert probe_finished.wait(1.0)
    cfg["_mcp_host_snapshot_probe_thread"].join(1.0)
    mcp_server._refresh_assist_capability_projection()
    assert mcp_server.FEATURES.assist_manifest["capabilities"]["reranking"]["state"] == "green"
    assert mcp_server.FEATURES.reranker_qualification is not None
    assert probes == ["high"]
    assert mcp_server._refresh_assist_capability_projection() is False
    assert probes == ["high"]


@pytest.mark.parametrize("evidence_key", ["semantic_qualifications", "code_generation_qualifications"])
def test_mcp_host_snapshot_is_requested_by_capability_qualifications(tmp_path: Path, monkeypatch, evidence_key):
    import json
    from local_ai_hub.config import refresh_mcp_host_snapshot
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "a" * 64)

    evidence_path = tmp_path / "model-capability-evidence.json"
    evidence_path.write_text(json.dumps({
        "schema_version": 2,
        evidence_key: [{"task_kind": "reason"}],
    }), encoding="utf-8")
    config = {
        "_hardware": {"profile": "high", "inventory_deferred": True},
        "_assist_evidence_path": str(evidence_path),
        "features": {"local_semantic_analysis": True},
    }
    snapshots = []
    snapshot = {
        "profile": "high", "platform": "test", "os": "test", "arch": "test",
        "cpu": {"name": "test cpu", "logical_cores": 4}, "ram": {"total_gb": 8},
        "gpus": [], "npus": [],
    }
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda profile: (
        snapshots.append(profile) or dict(snapshot)
    ))
    monkeypatch.setattr("local_ai_hub.hardware.refresh_detect_hardware", lambda profile: (
        snapshots.append(profile) or dict(snapshot)
    ))

    assert refresh_mcp_host_snapshot(config) is True
    assert snapshots == ["high"]
    assert config["_hardware"]["cpu"]["name"] == "test cpu"
    assert config["_mcp_host_snapshot_attempted"] is True
    assert config["_assist_manifest"]["capabilities"]["semantic_analysis"]["state"] == "grey"


def test_mcp_host_snapshot_retries_after_incomplete_snapshot_with_backoff(tmp_path: Path, monkeypatch):
    import json
    import local_ai_hub.config as config_module
    from local_ai_hub.config import refresh_mcp_host_snapshot
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "a" * 64)
    evidence_path = tmp_path / "model-capability-evidence.json"
    evidence_path.write_text(json.dumps({
        "schema_version": 2, "semantic_qualifications": [{"task_kind": "reason"}],
    }), encoding="utf-8")
    initial_hardware = {"profile": "high", "inventory_deferred": True}
    config = {
        "server": {"state_dir": str(tmp_path)}, "_hardware": initial_hardware,
        "_assist_evidence_path": str(evidence_path),
        "features": {"local_semantic_analysis": True},
    }
    now = [100.0]
    monkeypatch.setattr(config_module.time, "monotonic", lambda: now[0])
    calls = []
    complete_snapshot = {
        "profile": "high", "platform": "test", "os": "test", "arch": "test",
        "cpu": {"name": "test cpu", "logical_cores": 4}, "ram": {"total_gb": 8},
        "gpus": [], "npus": [],
    }
    snapshots = [{"profile": "high"}, complete_snapshot]

    def detect(profile):
        calls.append(profile)
        return snapshots.pop(0)

    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", detect)
    monkeypatch.setattr("local_ai_hub.hardware.refresh_detect_hardware", detect)
    assert refresh_mcp_host_snapshot(config) is False
    assert config["_hardware"] == initial_hardware
    assert config.get("_mcp_host_snapshot_attempted") is not True
    assert refresh_mcp_host_snapshot(config) is False
    assert calls == ["high"]  # no retry loop during the backoff window

    now[0] = 106.0
    assert refresh_mcp_host_snapshot(config) is True
    assert calls == ["high", "high"]
    assert config["_hardware"]["cpu"]["name"] == "test cpu"
    assert config["_mcp_host_snapshot_attempted"] is True


def test_fresh_hardware_probe_invalidates_serialized_inventory_cache(monkeypatch):
    from local_ai_hub import hardware

    calls = []

    def nvidia():
        calls.append("nvidia")
        return []

    monkeypatch.setattr(hardware, "_memory_bytes", lambda: (8 * 1024**3, 4 * 1024**3))
    monkeypatch.setattr(hardware, "_nvidia", nvidia)
    monkeypatch.setattr(hardware, "_amd", lambda: [])
    monkeypatch.setattr(hardware, "_intel", lambda: [])
    monkeypatch.setattr(hardware, "_generic_windows", lambda: [])
    monkeypatch.setattr(hardware, "_apple", lambda _total: [])
    monkeypatch.setattr(hardware, "_windows_npus", lambda: [])

    hardware.detect_hardware.cache_clear()
    hardware.detect_hardware("cpu", include_openvino=False)
    hardware.detect_hardware("cpu", include_openvino=False)
    assert calls == ["nvidia"]
    hardware.refresh_detect_hardware("cpu", include_openvino=False)
    assert calls == ["nvidia", "nvidia"]


@pytest.mark.parametrize("change", ["age", "identity"])
def test_expired_host_snapshot_is_invalidated_then_reprobed_nonblocking(tmp_path: Path, monkeypatch, change):
    import json
    import time as time_module
    import threading
    import local_ai_hub.config as config_module
    import local_ai_hub.model_capability_matrix as matrix
    from local_ai_hub.config import _MCP_HOST_SNAPSHOT_MAX_AGE_SECONDS, refresh_mcp_host_snapshot

    now = [1000.0]
    current_machine_id = ["a" * 64]
    monkeypatch.setattr(config_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: current_machine_id[0])
    profile = "high"
    old_snapshot = {
        "profile": profile, "platform": "test", "os": "test", "arch": "test",
        "cpu": {"name": "test cpu", "logical_cores": 4}, "ram": {"total_gb": 8},
        "gpus": [{"vendor": "test", "name": "old gpu", "vram_mb": 4096}], "npus": [],
    }
    fresh_snapshot = {**old_snapshot, "gpus": [{"vendor": "test", "name": "new gpu", "vram_mb": 8192}]}
    old_fingerprint = matrix.host_fingerprint(old_snapshot)
    evidence_path = tmp_path / "model-capability-evidence.json"
    evidence_path.write_text(json.dumps({
        "schema_version": 2, "semantic_qualifications": [{"task_kind": "reason"}],
    }), encoding="utf-8")
    snapshot_at = now[0] - 1 if change == "identity" else now[0] - _MCP_HOST_SNAPSHOT_MAX_AGE_SECONDS - 1
    if change == "identity":
        current_machine_id[0] = "b" * 64
    else:
        old_fingerprint = matrix.host_fingerprint(old_snapshot)
    config = {
        "server": {"state_dir": str(tmp_path)},
        "_hardware": old_snapshot,
        "_mcp_host_snapshot_at": snapshot_at,
        "_mcp_host_snapshot_fingerprint": old_fingerprint,
        "_mcp_host_snapshot_attempted": True,
        "_assist_evidence_path": str(evidence_path),
        "features": {"local_semantic_analysis": True},
    }
    probe_started = threading.Event()
    release_probe = threading.Event()
    probe_finished = threading.Event()
    calls = []

    def blocked_probe(selected_profile):
        calls.append(selected_profile)
        probe_started.set()
        release_probe.wait(1.0)
        probe_finished.set()
        return fresh_snapshot

    monkeypatch.setattr("local_ai_hub.hardware.refresh_detect_hardware", blocked_probe)
    started = time_module.perf_counter()
    assert refresh_mcp_host_snapshot(config, background=True) is False
    probe_thread = config["_mcp_host_snapshot_probe_thread"]
    elapsed = time_module.perf_counter() - started
    assert elapsed < 0.5
    assert probe_started.wait(1.0)
    assert config["_hardware"] == {"profile": profile, "inventory_deferred": True}
    assert config["_mcp_host_snapshot_expired"] is True
    assert refresh_mcp_host_snapshot(config, background=True) is False
    assert calls == [profile]

    evidence_path.write_text(json.dumps({"schema_version": 2}), encoding="utf-8")
    release_probe.set()
    assert probe_finished.wait(1.0)
    probe_thread.join(1.0)
    assert config["_hardware"]["gpus"][0]["name"] == "new gpu"
    assert config["_mcp_host_snapshot_attempted"] is True
    assert config["_mcp_host_snapshot_fingerprint"] == matrix.host_fingerprint(fresh_snapshot)
    assert config["_assist_manifest"]["capabilities"]["semantic_analysis"]["reason"] == "no_semantic_task_evidence"


def test_concurrent_expiry_requests_coalesce_without_bumping_generation_twice(tmp_path: Path, monkeypatch):
    import json
    import threading
    from concurrent.futures import ThreadPoolExecutor
    import local_ai_hub.config as config_module
    import local_ai_hub.model_capability_matrix as matrix
    from local_ai_hub.config import _MCP_HOST_SNAPSHOT_MAX_AGE_SECONDS, refresh_mcp_host_snapshot

    now = [1000.0]
    monkeypatch.setattr(config_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "a" * 64)
    snapshot = {
        "profile": "high", "platform": "test", "os": "test", "arch": "test",
        "cpu": {"name": "test cpu", "logical_cores": 4}, "ram": {"total_gb": 8},
        "gpus": [], "npus": [],
    }
    evidence_path = tmp_path / "model-capability-evidence.json"
    evidence_path.write_text(json.dumps({
        "schema_version": 2, "semantic_qualifications": [{"task_kind": "reason"}],
    }), encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path)}, "_hardware": snapshot,
        "_mcp_host_snapshot_at": now[0] - _MCP_HOST_SNAPSHOT_MAX_AGE_SECONDS - 1,
        "_mcp_host_snapshot_fingerprint": matrix.host_fingerprint(snapshot),
        "_assist_evidence_path": str(evidence_path),
    }
    evidence_barrier = threading.Barrier(2)
    original_evidence_state = config_module._host_evidence_state

    def synchronized_evidence_state(value):
        state = original_evidence_state(value)
        evidence_barrier.wait(timeout=1.0)
        return state

    monkeypatch.setattr(config_module, "_host_evidence_state", synchronized_evidence_state)
    probe_started, release_probe, probe_finished = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def probe(profile):
        calls.append(profile)
        probe_started.set()
        release_probe.wait(1.0)
        probe_finished.set()
        return snapshot

    monkeypatch.setattr("local_ai_hub.hardware.refresh_detect_hardware", probe)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(refresh_mcp_host_snapshot, config, background=True) for _ in range(2)]
        assert [future.result(timeout=1.0) for future in futures] == [False, False]
    assert probe_started.wait(1.0)
    probe_thread = config["_mcp_host_snapshot_probe_thread"]
    assert config["_mcp_host_snapshot_generation"] == 1
    assert config["_hardware"].get("inventory_deferred") is True
    assert calls == ["high"]
    release_probe.set()
    assert probe_finished.wait(1.0)
    probe_thread.join(1.0)
    assert config["_hardware"].get("inventory_deferred") is not True
    assert config["_mcp_host_snapshot_generation"] == 1


def test_stale_host_probe_generation_cannot_install_snapshot(tmp_path: Path, monkeypatch):
    import json
    import threading
    import local_ai_hub.config as config_module
    import local_ai_hub.model_capability_matrix as matrix
    from local_ai_hub.config import _MCP_HOST_SNAPSHOT_MAX_AGE_SECONDS, refresh_mcp_host_snapshot

    now = [1000.0]
    monkeypatch.setattr(config_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "a" * 64)
    snapshot = {
        "profile": "high", "platform": "test", "os": "test", "arch": "test",
        "cpu": {"name": "test cpu", "logical_cores": 4}, "ram": {"total_gb": 8},
        "gpus": [], "npus": [],
    }
    evidence_path = tmp_path / "model-capability-evidence.json"
    evidence_path.write_text(json.dumps({
        "schema_version": 2, "semantic_qualifications": [{"task_kind": "reason"}],
    }), encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path)}, "_hardware": snapshot,
        "_mcp_host_snapshot_at": now[0] - _MCP_HOST_SNAPSHOT_MAX_AGE_SECONDS - 1,
        "_mcp_host_snapshot_fingerprint": matrix.host_fingerprint(snapshot),
        "_assist_evidence_path": str(evidence_path),
    }
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def probe(_profile):
        started.set()
        release.wait(1.0)
        finished.set()
        return snapshot

    monkeypatch.setattr("local_ai_hub.hardware.refresh_detect_hardware", probe)
    assert refresh_mcp_host_snapshot(config, background=True) is False
    assert started.wait(1.0)
    probe_thread = config["_mcp_host_snapshot_probe_thread"]
    config["_mcp_host_snapshot_generation"] += 1
    release.set()
    assert finished.wait(1.0)
    probe_thread.join(1.0)
    assert config["_hardware"].get("inventory_deferred") is True
    assert config.get("_mcp_host_snapshot_attempted") is False


def test_mcp_refresh_updates_repo_schema_signature_for_mocked_semantic_projection(tmp_path: Path, monkeypatch):
    import json
    import inspect
    from typing import get_args
    from types import SimpleNamespace
    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.operation_contracts import operation_tool_input_schema

    evidence_path = tmp_path / "model-capability-evidence.json"
    evidence_path.write_text(json.dumps({"schema_version": 2}), encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path)},
        "_hardware": {"profile": "high", "platform": "test", "os": "test", "arch": "test",
                      "cpu": {"name": "test cpu"}, "ram": {"total_gb": 8}, "gpus": [], "npus": []},
        "_assist_evidence_path": str(evidence_path),
        "features": {"local_semantic_analysis": True},
    }
    initial_features = FeatureSet(config)

    def projected(generation_id, state, routes):
        return FeatureSet({
            **config,
            "_assist_manifest": {
                "generation_id": generation_id,
                "capabilities": {"semantic_analysis": {
                    "state": state, "reason": "mocked_projection", "routes": routes,
                }},
            },
        })

    # These are explicit projection fixtures for refresh/signature wiring only;
    # they do not represent a real qualification receipt or serving green state.
    qualified_projection = projected("projection-with-semantic-evidence", "green", [
        {"action": "repo_solve"},
    ])
    revoked_projection = projected("projection-after-revocation", "grey", [])
    fresh_projections = [qualified_projection, revoked_projection]

    def registered(tool_name):
        return SimpleNamespace(
            parameters=operation_tool_input_schema(tool_name, initial_features),
            description="", fn_metadata=SimpleNamespace(output_schema=None),
        )

    tools = {name: registered(name) for name in ("local_ai_task", "local_ai_repo")}

    def repo_callable(action: str, root: str = "", query: str = ""):
        return {"success": True}

    monkeypatch.setattr(mcp_server, "CFG", config)
    monkeypatch.setattr(mcp_server, "FEATURES", initial_features)
    monkeypatch.setattr(mcp_server, "_ALL_REGISTERED_TOOLS", tools)
    monkeypatch.setattr(mcp_server, "mcp", SimpleNamespace(
        _tool_manager=SimpleNamespace(_tools=tools),
    ))
    monkeypatch.setattr(mcp_server, "local_ai_repo", repo_callable)
    monkeypatch.setattr(mcp_server, "_desc_task", lambda: "task description")
    monkeypatch.setattr(mcp_server, "_desc_repo", lambda: "repo description")
    monkeypatch.setattr(mcp_server, "_client_adapter", SimpleNamespace(
        capabilities=SimpleNamespace(compact_mcp_schemas=False),
        mutate_tool_description=lambda _name, description: description,
    ))
    monkeypatch.setattr("local_ai_hub.config.refresh_mcp_host_snapshot", lambda _config, **_kwargs: False)
    monkeypatch.setattr(FeatureSet, "from_config", classmethod(lambda cls, _config: fresh_projections.pop(0)))

    before_schema = tools["local_ai_repo"].parameters
    before_actions = before_schema["properties"]["action"]["enum"]
    assert "search" in before_actions and "context" in before_actions and "solve" not in before_actions
    evidence_path.write_text(json.dumps({
        "schema_version": 2,
        "semantic_qualifications": [{"evidence_revision": "mock-added"}],
    }), encoding="utf-8")
    assert mcp_server._refresh_assist_capability_projection() is True
    after_add_schema = tools["local_ai_repo"].parameters
    assert after_add_schema is not before_schema
    after_add_actions = after_add_schema["properties"]["action"]["enum"]
    assert {"search", "context", "solve"}.issubset(after_add_actions)
    assert "review_diff" not in after_add_actions
    assert "solve" in get_args(inspect.signature(repo_callable).parameters["action"].annotation)

    evidence_path.write_text(json.dumps({"schema_version": 2}), encoding="utf-8")
    assert mcp_server._refresh_assist_capability_projection() is True
    after_revoke_schema = tools["local_ai_repo"].parameters
    assert after_revoke_schema is not after_add_schema
    after_revoke_actions = after_revoke_schema["properties"]["action"]["enum"]
    assert "search" in after_revoke_actions and "context" in after_revoke_actions
    assert "solve" not in after_revoke_actions
    assert "solve" not in get_args(inspect.signature(repo_callable).parameters["action"].annotation)


def test_transport_config_does_not_guess_profile_features_for_auto(tmp_path: Path, monkeypatch):
    from local_ai_hub import hardware

    monkeypatch.setattr(hardware, "detect_hardware", lambda _profile: pytest.fail("unexpected hardware probe"))
    monkeypatch.setattr(
        hardware,
        "profile_overrides",
        lambda *_args: pytest.fail("auto profile must not guess profile feature gates"),
    )
    path = tmp_path / "auto.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        '[hardware]\nprofile = "auto"\nauto_tune = true\n',
        encoding="utf-8",
    )

    cfg = load_config(path, probe_hardware=False)

    assert cfg["_hardware"]["profile"] == "auto"
    assert "local_semantic_analysis" not in cfg["features"]


def _config(tmp_path: Path, extra: str = "", server_bind: str | None = None):
    path = tmp_path / "config.toml"
    bind_line = f'bind = "{server_bind}"\n' if server_bind else ""
    path.write_text(
        f'''[local_ai_hub]\nconfig_schema_version = 1\n[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n{bind_line}[hardware]\nprofile = "cpu"\nauto_tune = true\n{extra}\n''',
        encoding="utf-8",
    )
    return load_config(str(path))


def test_cpu_profile_respects_supported_model_roles(tmp_path: Path):
    cfg = _config(tmp_path)
    assert cfg["_hardware"]["profile"] == "cpu"
    assert cfg["models"]["background_code"] == "qwen2.5-coder:3b"
    assert cfg["models"]["fast_code"] == "qwen2.5-coder:3b"
    assert cfg["models"]["heavy_code"] == "qwen2.5-coder:7b"
    assert cfg["models"]["reasoning"].startswith("qwen3.5:9b")
    assert cfg["models"]["general"] == "qwen2.5-coder:7b"
    assert cfg["background_gpu"]["enabled"] is False
    assert cfg["features"]["local_reranking"] is True


@pytest.mark.parametrize("profile", ("cpu", "integrated", "low", "balanced", "medium", "high", "max"))
def test_hardware_profiles_do_not_use_preprocess_model_for_inference(profile: str) -> None:
    models = PROFILE_OVERRIDES[profile]["models"]
    inference_roles = ("heavy_code", "reasoning", "general")
    assert all(models[role] not in {"qwen2.5-coder:0.5b", "qwen2.5-coder:1.5b"} for role in inference_roles)
    subagents = PROFILE_OVERRIDES[profile].get("ollama_subagents", {}).get("profiles", {})
    assert all(item.get("model") != "qwen2.5-coder:1.5b" for item in subagents.values())


@pytest.mark.parametrize("profile", ("cpu", "integrated", "low", "balanced", "medium", "high", "max"))
def test_every_hardware_profile_enables_local_reranking(profile: str) -> None:
    assert profile_overrides(profile, {})["features"]["local_reranking"] is True


@pytest.mark.parametrize("profile", ("cpu", "integrated", "low", "balanced", "medium", "high", "max"))
def test_every_nvidia_profile_keeps_auto_retrieval_routes(profile: str) -> None:
    overrides = profile_overrides(
        profile,
        {"gpus": [{"vendor": "nvidia", "vram_mb": 4 * 1024}], "ram": {"total_gb": 32}},
    )
    assert overrides["models"].get("embedding_device", "auto") == "auto"
    assert overrides["models"].get("reranker_device", "auto") == "auto"


def test_background_work_defaults_to_low_os_priority(tmp_path: Path):
    cfg = _config(tmp_path)
    assert cfg["preprocessing"]["cpu_priority"] == "idle"
    assert cfg["background_gpu"]["process_priority"] == "idle"


def test_explicit_model_override_wins(tmp_path: Path):
    cfg = _config(tmp_path, '[models]\nfast_code = "custom:latest"')
    assert cfg["models"]["fast_code"] == "custom:latest"


def test_profile_selection_thresholds():
    assert choose_profile([], 8, "auto") == "cpu"
    assert choose_profile([], 32, "auto") == "low"
    assert choose_profile([{"vendor": "nvidia", "vram_mb": 8 * 1024}], 32, "auto") == "balanced"
    assert choose_profile([{"vendor": "nvidia", "vram_mb": 10 * 1024}], 32, "auto") == "medium"
    assert choose_profile([{"vendor": "nvidia", "vram_mb": 16 * 1024}], 32, "auto") == "high"
    assert choose_profile([{"vendor": "nvidia", "vram_mb": 24 * 1024}], 64, "auto") == "max"
    assert choose_profile([{"vendor": "apple", "unified_memory_mb": 24 * 1024}], 24, "auto") == "medium"
    assert choose_profile([{"vendor": "apple", "unified_memory_mb": 32 * 1024}], 32, "auto") == "high"


@pytest.mark.parametrize("profile", ("high", "max"))
def test_16gb_nvidia_profiles_bound_parallelism_and_keep_auto_retrieval(profile: str):
    overrides = profile_overrides(
        profile,
        {"gpus": [{"vendor": "nvidia", "vram_mb": 16_303}], "ram": {"total_gb": 32}},
    )

    assert overrides["scheduler"]["max_parallel"] == 2
    assert overrides["ollama"]["num_parallel"] == 2
    assert overrides["ollama"]["kv_cache_type"] == "q4_0"
    assert overrides["llama_cpp"]["cache_type_k"] == "q4_0"
    assert overrides["llama_cpp"]["cache_type_v"] == "q4_0"
    assert overrides["models"].get("embedding_device", "auto") == "auto"
    assert overrides["models"].get("reranker_device", "auto") == "auto"
    assert overrides["model_execution"]["smart"]["context_tokens"] == 65_536
    assert overrides["model_execution"]["smart"]["parallel"] == 1
    retired_models = {"qwen3.5:4b-q4_K_M", "gemma4:12b"}
    assert retired_models.isdisjoint(overrides["models"].values())


def test_high_and_max_share_reasoning_route_while_max_expands_preprocessing_capacity():
    from local_ai_hub.model_policy import ModelExecutionPolicy

    high = profile_overrides("high", {"gpus": [], "ram": {"total_gb": 32}})
    maximum = profile_overrides(
        "max", {"gpus": [{"vendor": "nvidia", "vram_mb": 32 * 1024}], "ram": {"total_gb": 64}},
    )

    assert maximum["models"]["reasoning"] == high["models"]["reasoning"]
    assert maximum["models"]["heavy_code"] == "qwen2.5-coder:32b-instruct-q4_K_M"
    assert maximum["background_gpu"]["parallel"] > high["background_gpu"]["parallel"]
    context = {"input_tokens": 60_000, "output_tokens": 512, "vram_free_mb": 16 * 1024}
    high_context = ModelExecutionPolicy(high).profile(
        high["models"]["reasoning"], role="reasoning", **context,
    )
    max_context = ModelExecutionPolicy(maximum).profile(
        maximum["models"]["reasoning"], role="reasoning", **context,
    )
    assert high_context.num_ctx == max_context.num_ctx == 65_536


@pytest.mark.parametrize("key", ("cache_type_k", "cache_type_v"))
def test_config_rejects_unknown_llama_cpp_kv_cache_type(key: str):
    with pytest.raises(ConfigError, match=f"llama_cpp\\.{key}"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "llama_cpp": {key: "q9_0"}})


def test_high_profile_without_nvidia_does_not_force_cuda_retrieval():
    overrides = profile_overrides("high", {"gpus": [], "ram": {"total_gb": 32}})
    assert "embedding_device" not in overrides["models"]
    assert "reranker_device" not in overrides["models"]


def test_security_validation_refuses_unconfigured_remote_bind(tmp_path: Path):
    with pytest.raises(ConfigError, match="server.bind must be 127.0.0.1"):
        _config(tmp_path, server_bind="0.0.0.0")


def test_health_probe_timeout_rejects_absurd_values(tmp_path: Path):
    with pytest.raises(ConfigError, match="headless.health_probe_timeout_seconds must be <= 5"):
        _config(tmp_path, '[headless]\nhealth_probe_timeout_seconds = 3600\n')


def test_default_health_probe_timeout_matches_supervisor_fallback(tmp_path: Path):
    path = tmp_path / "config.toml"
    state_dir = (tmp_path / "state").as_posix()
    path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n[server]\nstate_dir = "{state_dir}"\n',
        encoding="utf-8",
    )

    config = load_config(path, probe_hardware=False)

    assert config["headless"]["health_probe_timeout_seconds"] == 5.0
    assert config["headless"]["unhealthy_grace_seconds"] == 60.0


@pytest.mark.parametrize("value", ["true", "false"])
def test_security_validation_rejects_removed_remote_access_option(tmp_path: Path, value: str):
    with pytest.raises(ConfigError, match="security.allow_remote was removed"):
        _config(tmp_path, f"[security]\nallow_remote = {value}\n")


def test_security_validation_rejects_removed_client_host_option(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\nclient_host = "remote.example"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="server.client_host was removed"):
        load_config(str(path))


@pytest.mark.parametrize(
    ("key", "value"),
    [("allowed_hosts", '["remote.example"]'), ("allowed_origins", '["https://remote.example"]')],
)
def test_security_validation_rejects_host_and_origin_overrides(tmp_path: Path, key: str, value: str):
    with pytest.raises(ConfigError, match=f"security.{key} was removed"):
        _config(tmp_path, f"[security]\n{key} = {value}\n")


def test_security_validation_rejects_alternate_loopback_bind(tmp_path: Path):
    with pytest.raises(ConfigError, match="server.bind must be 127.0.0.1"):
        _config(tmp_path, server_bind="localhost")


def test_high_profile_background_ollama_avoids_mcp_http_port(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        '[hardware]\nprofile = "high"\nauto_tune = false\n'
        '[mcp_http]\nenabled = true\nport = 11436\n',
        encoding="utf-8",
    )
    cfg = load_config(str(path), probe_hardware=False)

    background_port = cfg["background_gpu"]["ollama_url"].rsplit(":", 1)[-1]
    assert background_port != str(cfg["mcp_http"]["port"])


def test_model_routes_match_install_update_prompts_and_capability_matrix():
    root = Path(__file__).resolve().parents[1]
    roles = ("background_code", "fast_code", "heavy_code", "reasoning", "general", "vision")
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        prompt = (root / "docs" / name).read_text(encoding="utf-8")
        assert "(MODEL_CAPABILITIES.md)" in prompt
        assert "from the active configuration" in prompt

    capability_doc = (root / "docs" / "MODEL_CAPABILITIES.md").read_text(encoding="utf-8")
    for profile in PROFILE_OVERRIDES:
        row = "| `" + profile + "` | " + " | ".join(
            f"`{PROFILE_OVERRIDES[profile]['models'][role]}`" for role in roles
        ) + " |"
        assert row in capability_doc
        preprocess_model = PROFILE_OVERRIDES[profile].get("preprocessing", {}).get("model", "<default>")
        assert f"`{profile}={preprocess_model}`" in capability_doc


def test_fp4_detection_and_model_overrides():
    from local_ai_hub.fp4_capabilities import static_fp4_routes

    routes = static_fp4_routes(
        {"os": "windows", "arch": "amd64", "has_fp4": True}, "auto"
    )
    assert routes["qwen3.5:9b-q4_K_M"] == "qwen3.5:9b-nvfp4"
    assert "qwen2.5-coder:14b" not in routes
