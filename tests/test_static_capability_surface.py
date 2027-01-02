from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_tool_schemas


def _configs(tmp_path, monkeypatch, *, profile="high", actual_vram=16384, declared=""):
    path = tmp_path / "config.toml"
    state = tmp_path / "state"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n'
        f'[hardware]\nprofile="{profile}"\nauto_tune=true\n'
        '[server]\nstate_dir=' + json.dumps(str(state)) + '\n'
        '[ollama]\nenabled=true\n' + declared,
        encoding="utf-8",
    )
    def inventory(_requested):
        return {"profile": profile, "platform": "win32", "os": "windows", "arch": "AMD64",
                "ram": {"total_gb": 32, "available_gb": 12}, "gpus": [
                    {"vendor": "nvidia", "integrated": False, "name": "synthetic",
                     "vram_mb": actual_vram}
                ], "openvino_devices": [], "npus": [], "basalt": {"compatible": False}}
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", inventory)
    local = load_config(path, probe_hardware=False, include_capability_evidence=False)
    server = load_config(path, include_capability_evidence=False)
    return path, state, local, server


def _handler(monkeypatch, app, path, *, address="127.0.0.1", origin=None):
    from local_ai_hub import http_server
    monkeypatch.setattr(http_server, "APP", app)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.command = "GET"
    handler.path = path
    handler.client_address = (address, 12345)
    handler.headers = {"Host": "127.0.0.1"}
    if origin is not None:
        handler.headers["Origin"] = origin
    handler.server = object()
    trace = []
    replies = []
    handler._begin_trace = lambda request: trace.append(request)
    handler._send = lambda code, body, **_kwargs: replies.append((code, body))
    handler.do_GET()
    assert len(replies) == 1
    return handler, trace, replies[0]


def test_static_route_uses_existing_authorization_and_never_full_diagnostics(tmp_path, monkeypatch):
    _, _, local, server = _configs(tmp_path, monkeypatch)
    from local_ai_hub import http_server
    calls = []
    app = SimpleNamespace(config=server, capabilities=lambda: calls.append("full-diagnostics") or {"full": True})
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)

    _, trace, (status, result) = _handler(monkeypatch, app, "/api/capabilities?surface=static")
    assert status == 200 and result["surface"] == "static"
    assert result["config_revision"] == local["_static_capability_config_revision"]
    assert calls == [] and trace == []
    _, trace, (status, _) = _handler(monkeypatch, app, "/api/capabilities?surface=static", address="192.0.2.1")
    assert status == 403 and calls == [] and trace == []
    _, trace, (status, _) = _handler(monkeypatch, app, "/api/capabilities?surface=static", origin="https://foreign.invalid")
    assert status == 403 and calls == [] and trace == []
    for query in ("surface=", "surface=invalid", "surface=static&surface=static", "surface=static&root=foreign"):
        h, trace, (status, result) = _handler(monkeypatch, app, "/api/capabilities?" + query)
        assert status == 400 and result["error_code"] == "invalid_static_surface_request"
        assert not getattr(h, "_request_root", None)
        assert calls == [] and trace == []

    # The existing full diagnostic route retains its original handler.
    _, trace, (status, full) = _handler(monkeypatch, app, "/api/capabilities")
    assert status == 200 and full == {"full": True}
    assert calls == ["full-diagnostics"] and trace == ["/api/capabilities"]


@pytest.mark.parametrize("vram,models,submit", [(4096, True, True), (16384, False, False), (16384, True, True)])
def test_static_surface_round_trip_over_http(tmp_path, monkeypatch, vram, models, submit):
    from http.server import ThreadingHTTPServer
    from threading import Thread

    from local_ai_hub import http_server
    from local_ai_hub.client import HubClient
    from local_ai_hub.static_capability_surface import (
        apply_static_capability_surface, build_static_capability_surface,
    )

    declared = '[models]\nprimary="explicit-text"\n' if models else '[features]\nlocal_models=false\n'
    _, _, local, server = _configs(tmp_path, monkeypatch, actual_vram=vram, declared=declared)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config=server))
    with ThreadingHTTPServer(("127.0.0.1", 0), http_server.Handler) as hub:
        worker = Thread(target=hub.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        worker.start()
        client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
        client._http_port = hub.server_port
        client.base_url = f"http://127.0.0.1:{hub.server_port}"
        try:
            payload = client.read_static_capability_surface()
        finally:
            client.close()
            hub.shutdown()
            worker.join(3)
    assert payload == build_static_capability_surface(server)[1]
    assert "explicit-text" not in repr(payload)
    restored = apply_static_capability_surface(local, FeatureSet(local), payload)
    assert restored is not None and restored.tasks is models
    assert ("submit" in restored.supported_work_actions()) is submit
    assert restored.diagnostic_artifacts is FeatureSet(server).diagnostic_artifacts


def test_actual_configured_surface_restores_deferred_catalog_without_raw_data(tmp_path, monkeypatch):
    from local_ai_hub.static_capability_surface import (
        STATIC_SURFACE_MAX_BYTES, apply_static_capability_surface, build_static_capability_surface,
    )
    from local_ai_hub.operation_contracts import operation_tool_input_schema
    _, _, local, server = _configs(tmp_path, monkeypatch)
    base = FeatureSet(local)
    actual = FeatureSet(server)
    assert not base.tasks and not base.has_any_model() and actual.complex_text_enabled
    assert not base.fast_model and actual.fast_model
    # Deliberately add content which a raw config/evidence dump would expose.
    server["models"]["background_code"] = "private-model-marker"
    server["basalt"]["pack"] = "/private/pack-marker"
    server["_assist_manifest"] = {"private_evidence": "receipt-secret-marker"}
    def denied(*_args, **_kwargs):
        pytest.fail("static projection may not read evidence or probe a provider/host")
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", denied)
    monkeypatch.setattr("local_ai_hub.model_capability_matrix.load_capability_evidence", denied)
    monkeypatch.setattr(FeatureSet, "from_config", denied)
    monkeypatch.setattr(Path, "read_bytes", denied)
    monkeypatch.setattr(Path, "read_text", denied)
    code, result = build_static_capability_surface(server)
    assert code == 200
    packed = json.dumps(result, sort_keys=True).encode()
    assert len(packed) < STATIC_SURFACE_MAX_BYTES
    for private in (b"private-model-marker", b"pack-marker", b"receipt-secret-marker",
                    b"127.0.0.1", b"model_sha256", b"available_gb", str(tmp_path).encode()):
        assert private not in packed
    restored = apply_static_capability_surface(local, base, result)
    assert restored is not None and restored.complex_text_enabled
    assert not base.tasks and not base.fast_model and not restored.fast_model
    assert "configured local model" in restored.cheapest_path_hint()
    assert "reason" in restored.supported_task_actions()
    assert "submit" in restored.supported_work_actions()
    assert restored.capability_status()["advisory_text"]["provider_readiness"] == "not_checked"
    actual = FeatureSet(server)
    for tool in actual.enabled_tools:
        for compact in (False, True):
            assert operation_tool_input_schema(tool, restored, compact=compact) == operation_tool_input_schema(tool, actual, compact=compact)


def test_same_raw_revision_full_and_deferred_mode_independent(tmp_path, monkeypatch):
    from local_ai_hub.static_capability_surface import apply_static_capability_surface, build_static_capability_surface
    from local_ai_hub.operational_mode import set_operational_mode
    path, state, local, server = _configs(tmp_path, monkeypatch)
    revision = local["_static_capability_config_revision"]
    assert len(revision) == 64 and server["_static_capability_config_revision"] == revision
    before = build_static_capability_surface(server)
    for mode in ("active", "gaming", "maintenance", "preprocessing"):
        set_operational_mode(state, mode)
        current = load_config(path, include_capability_evidence=False)
        assert current["_static_capability_config_revision"] == revision
        assert build_static_capability_surface(current) == before
    server["_hardware"]["ram"]["available_gb"] = 0.1
    server["_hardware"]["gpus"][0]["free_vram_mb"] = 0
    assert build_static_capability_surface(server) == before
    # A legitimate configuration update must invalidate a stale server receipt.
    runtime = path.with_name("config.runtime.toml")
    runtime.write_text('[local_ai_hub]\nconfig_schema_version=1\n[features]\nrepo=false\n', encoding="utf-8")
    new_config = load_config(path, probe_hardware=False, include_capability_evidence=False)
    assert new_config["_static_capability_config_revision"] != revision
    assert apply_static_capability_surface(new_config, FeatureSet(new_config), before[1]) is None


def test_static_surface_keeps_recovery_without_local_models(tmp_path, monkeypatch):
    from local_ai_hub.static_capability_surface import apply_static_capability_surface, build_static_capability_surface

    _, _, local, server = _configs(tmp_path, monkeypatch, declared='[features]\nlocal_models=false\n')
    status, projection = build_static_capability_surface(server)
    assert status == 200
    restored = apply_static_capability_surface(local, FeatureSet(local), projection)
    assert restored is not None and restored.bounded_work_profile_available
    assert not restored.tasks and not restored.bounded_work_enabled
    assert set(restored.supported_work_actions()) == {"status", "wait", "get", "cancel"}


def test_observed_dispatch_profile_keeps_configured_cpu_minimum_routes(tmp_path, monkeypatch):
    from local_ai_hub.static_capability_surface import apply_static_capability_surface, build_static_capability_surface
    _, _, local, server = _configs(tmp_path, monkeypatch, actual_vram=4096,
                                  declared='[models]\nprimary="explicit-text"\n')
    assert FeatureSet(local).complex_text_enabled
    status, projection = build_static_capability_surface(server)
    assert status == 200
    assert "hardware_profile" not in projection and "text_capability_profile" not in projection
    restored = apply_static_capability_surface(local, FeatureSet(local), projection)
    assert restored is not None and restored.tasks and restored.complex_text_enabled
    assert "assist" in restored.supported_task_actions()
    assert "reason" in restored.supported_task_actions()
    assert "complete_code" in restored.supported_task_actions()
    assert "review_diff" in restored.supported_repo_actions()
    assert restored.bounded_work_profile_available
    assert restored.bounded_work_enabled
    assert "submit" in restored.supported_work_actions()
    observed = FeatureSet(server)
    assert restored.bounded_work_enabled is observed.bounded_work_enabled
    assert restored.supported_work_actions() == observed.supported_work_actions()
    assert restored.async_job_action_enabled("review_diff")
    tampered = deepcopy(projection)
    tampered["feature_flags"]["bounded_work_enabled"] = False
    assert apply_static_capability_surface(local, FeatureSet(local), tampered) is None

    forged = deepcopy(projection)
    forged["feature_flags"]["bounded_work_enabled"] = True
    forged["tool_actions"]["local_ai_work"].insert(0, "submit")
    assert apply_static_capability_surface(local, FeatureSet(local), forged) is None


@pytest.mark.parametrize("change", [
    "version", "registry", "revision", "unknown_field", "unknown_flag",
    "invalid_flag", "unknown_tool", "unknown_action", "reordered_actions",
    "missing_action", "wrong_job_actions",
    "inconsistent_tier", "inconsistent_route", "policy_broadened", "duplicate_job",
])
def test_projection_rejects_mismatched_malformed_receipt_without_mutating_base(tmp_path, monkeypatch, change):
    from local_ai_hub.static_capability_surface import apply_static_capability_surface, build_static_capability_surface
    _, _, local, server = _configs(tmp_path, monkeypatch,
                                  declared='[features]\ncoord=false\n')
    base = FeatureSet(local)
    original = vars(base).copy()
    status, result = build_static_capability_surface(server)
    assert status == 200
    candidate = deepcopy(result)
    if change == "version": candidate["surface_version"] = True
    elif change == "registry": candidate["registry_revision"] = "a" * 64
    elif change == "revision": candidate["config_revision"] = "b" * 64
    elif change == "unknown_field": candidate["private"] = "foreign"
    elif change == "unknown_flag": candidate["feature_flags"]["unknown"] = True
    elif change == "invalid_flag": candidate["feature_flags"]["tasks"] = 1
    elif change == "unknown_tool": candidate["tool_actions"]["native_shell"] = []
    elif change == "unknown_action": candidate["tool_actions"]["local_ai_task"][0] = "unknown"
    elif change == "reordered_actions": candidate["tool_actions"]["local_ai_task"].reverse()
    elif change == "missing_action": candidate["tool_actions"]["local_ai_task"].pop()
    elif change == "wrong_job_actions": candidate["async_job_actions"] = []
    elif change == "inconsistent_tier": candidate["feature_flags"]["complex_text_enabled"] = False
    elif change == "inconsistent_route": candidate["feature_flags"]["text_route_configured"] = False
    elif change == "policy_broadened": candidate["feature_flags"]["coord"] = True
    elif change == "duplicate_job": candidate["async_job_actions"].append(candidate["async_job_actions"][0])
    assert apply_static_capability_surface(local, base, candidate) is None
    assert vars(base) == original


def test_legacy_profile_metadata_does_not_change_static_actions(tmp_path, monkeypatch):
    from local_ai_hub.static_capability_surface import apply_static_capability_surface, build_static_capability_surface

    _, _, local, server = _configs(tmp_path, monkeypatch, actual_vram=4096,
                                  declared='[models]\nprimary="explicit-text"\n')
    status, projection = build_static_capability_surface(server)
    assert status == 200
    baseline = apply_static_capability_surface(local, FeatureSet(local), projection)
    assert baseline is not None
    altered = deepcopy(projection)
    altered["hardware_profile"] = "max"
    assert apply_static_capability_surface(local, FeatureSet(local), altered) is None


def test_registry_fingerprint_once_per_process_and_optional_failure_is_neutral(tmp_path, monkeypatch):
    from local_ai_hub import static_capability_surface as helper
    _, _, local, server = _configs(tmp_path, monkeypatch)
    helper.static_registry_revision.cache_clear()
    one = helper.build_static_capability_surface(server)
    two = helper.build_static_capability_surface(server)
    assert one == two and one[0] == 200
    assert helper.apply_static_capability_surface(local, FeatureSet(local), one[1]) is not None
    cache = helper.static_registry_revision.cache_info()
    assert cache.misses == 1 and cache.hits == 2

    def unexpected_failure(*_args, **_kwargs):
        raise RuntimeError("private-provider-exception")
    monkeypatch.setattr(helper, "FeatureSet", unexpected_failure)
    status, result = helper.build_static_capability_surface(server)
    assert status == 503 and "private-provider-exception" not in json.dumps(result)


@pytest.mark.parametrize("kind", ["deferred", "missing_revision", "no_inventory", "failed_inventory"])
def test_static_projection_survives_unknown_hardware_inventory(tmp_path, monkeypatch, kind):
    from local_ai_hub.static_capability_surface import build_static_capability_surface
    _, _, local, server = _configs(tmp_path, monkeypatch)
    candidate = deepcopy(local if kind == "deferred" else server)
    if kind == "missing_revision": candidate.pop("_static_capability_config_revision")
    elif kind == "no_inventory": candidate["_hardware"].pop("gpus")
    elif kind == "failed_inventory": candidate["_hardware"]["detection_error"] = "private-exception"
    status, result = build_static_capability_surface(candidate)
    if kind == "missing_revision":
        assert status == 503 and result["success"] is False
        assert "tool_actions" not in result
    else:
        assert status == 200 and result["success"] is True
        assert "tool_actions" in result
        assert "hardware_profile" not in result and "text_capability_profile" not in result
    assert "private-exception" not in json.dumps(result)
