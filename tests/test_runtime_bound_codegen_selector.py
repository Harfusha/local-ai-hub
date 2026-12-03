from __future__ import annotations

from local_ai_hub import model_capability_matrix as matrix


def _route(identity: dict[str, str]) -> dict:
    return {
        "action": "complete_code",
        "purpose": matrix.CODE_GENERATION_PURPOSES["complete_code"],
        "model": identity["model"],
        "model_digest": identity["model_digest"],
        "provider": identity["provider"],
        "runtime_fingerprint": identity["runtime_fingerprint"],
        "runtime_closure_sha256": identity["runtime_closure_sha256"],
        "output_schema_id": matrix.CODE_GENERATION_OUTPUT_SCHEMAS["complete_code"],
        "prompt_contract_id": matrix.CODE_GENERATION_PROMPT_CONTRACTS["complete_code"],
        "limits": {"max_input_tokens": 512, "max_output_tokens": 128, "max_context_tokens": 640},
        "receipt_id": "qualified-receipt",
        "host_fingerprint": "b" * 64,
    }


def _identity() -> dict[str, str]:
    return {
        "model": "model.gguf",
        "provider": "llama.cpp",
        "model_digest": "a" * 64,
        "runtime_fingerprint": "c" * 64,
        "runtime_closure_sha256": "f" * 64,
        "session_id": "session-1",
        "preset_sha256": "d" * 64,
    }


def _codegen_evidence(identity: dict[str, str]) -> tuple[dict, dict]:
    hardware = {
        "platform": "Windows", "os": "windows", "arch": "amd64",
        "cpu": {"name": "Test CPU", "logical_cores": 8}, "ram": {"total_gb": 16},
        "gpus": [], "npus": [], "profile": "high",
    }
    config = {
        "_hardware": hardware,
        "features": {"local_code_generation": True},
        "models": {"fast_code": identity["model"]},
    }
    receipt = {
        "model": identity["model"], "model_digest": identity["model_digest"],
        "provider": "llama.cpp", "quantization": "Q4_K_M", "receipt_id": "receipt-1",
        "suite_version": "1", "dataset_hash": "dataset-1", "run_id": "run-1",
        "evaluator_id": "reviewer", "task_kind": "complete_code",
        "purpose": matrix.CODE_GENERATION_PURPOSES["complete_code"], "language": "*",
        "passed": True, "critical_failures": 0, "case_count": 40,
        "max_input_tokens": 512, "max_output_tokens": 256, "max_context_tokens": 1024,
        "runtime_fingerprint": identity["runtime_fingerprint"],
        "runtime_closure_sha256": identity["runtime_closure_sha256"],
        "output_schema_id": matrix.CODE_GENERATION_OUTPUT_SCHEMAS["complete_code"],
        "prompt_contract_id": matrix.CODE_GENERATION_PROMPT_CONTRACTS["complete_code"],
        "valid_until": "2099-01-01T00:00:00Z",
    }
    host = {
        **receipt,
        "measured": True, "backend_ready": True, "device": "cpu",
        "max_input_tokens": 512, "max_output_tokens": 256, "max_context_tokens": 1024,
        "p95_total_ms": 800, "latency_budget_ms": 1000,
        "peak_memory_bytes": 100, "memory_budget_bytes": 1000,
        "qualification_receipt_id": receipt["receipt_id"],
        "host_fingerprint": matrix.host_fingerprint(hardware),
    }
    evidence = {
        "installed": [{
            "model": identity["model"], "model_digest": identity["model_digest"],
            "provider": "llama.cpp", "quantization": "Q4_K_M", "installed": True,
            "backend_ready": True,
        }],
        "qualifications": [], "host_results": [],
        "code_generation_qualifications": [receipt],
        "code_generation_host_results": [host],
    }
    return config, evidence


def test_current_codegen_route_requires_matching_live_locked_session(monkeypatch):
    identity = _identity()
    monkeypatch.setattr(matrix, "load_assist_manifest", lambda _config, **_kwargs: {
        "capabilities": {"code_generation": {"state": "green", "routes": [_route(identity)]}},
    })

    class Runtime:
        def qualified_model_identity(self, model: str, *, deadline=None):
            assert model == identity["model"]
            return dict(identity)

    route = matrix.current_code_generation_route(
        {}, Runtime(), "complete_code", model=identity["model"], input_tokens=100,
        output_tokens=50, prompt_contract_id=matrix.CODE_GENERATION_PROMPT_CONTRACTS["complete_code"],
        runtime_identity=identity,
    )
    assert route is not None
    assert route["receipt_id"] == "qualified-receipt"

    stale = {**identity, "session_id": "old-session"}
    assert matrix.current_code_generation_route(
        {}, Runtime(), "complete_code", model=identity["model"], input_tokens=100,
        output_tokens=50, prompt_contract_id=matrix.CODE_GENERATION_PROMPT_CONTRACTS["complete_code"],
        runtime_identity=stale,
    ) is None

    production_identity = {key: value for key, value in identity.items() if key != "runtime_closure_sha256"}
    class UnpinnedRuntime:
        def qualified_model_identity(self, model: str, *, deadline=None):
            return production_identity

    assert matrix.current_code_generation_route(
        {}, UnpinnedRuntime(), "complete_code", model=identity["model"], input_tokens=100,
        output_tokens=50, prompt_contract_id=matrix.CODE_GENERATION_PROMPT_CONTRACTS["complete_code"],
        runtime_identity=production_identity,
    ) is None


def test_codegen_selector_rejects_missing_identity_and_mismatched_runtime_fingerprint():
    identity = _identity()
    manifest = {"capabilities": {"code_generation": {"state": "green", "routes": [_route(identity)]}}}
    args = {
        "input_tokens": 100,
        "output_tokens": 50,
        "variant": identity["model"],
        "model_digest": identity["model_digest"],
        "prompt_contract_id": matrix.CODE_GENERATION_PROMPT_CONTRACTS["complete_code"],
    }
    assert matrix.select_code_generation_route(
        manifest, "complete_code", runtime_identity={}, **args,
    ) is None
    changed = {**identity, "runtime_fingerprint": "e" * 64}
    assert matrix.select_code_generation_route(
        manifest, "complete_code", runtime_identity=changed, **args,
    ) is None
    assert matrix.select_code_generation_route(
        manifest, "complete_code", runtime_identity=identity, input_tokens=True,
        **{key: value for key, value in args.items() if key != "input_tokens"},
    ) is None


def test_static_codegen_manifest_stays_grey_until_live_matching_identity():
    identity = _identity()
    config, evidence = _codegen_evidence(identity)

    def resolve(runtime_identity=None):
        return matrix.resolve_assist_manifest(
            config, **evidence, code_generation_runtime_identity=runtime_identity,
        )["capabilities"]["code_generation"]

    assert resolve()["state"] == "grey"
    assert resolve()["routes"] == []
    assert resolve({identity["model"]: {key: value for key, value in identity.items()
                                        if key != "runtime_closure_sha256"}})["reason"] == "runtime_closure_unverified"
    live = resolve({identity["model"]: identity})
    assert live["state"] == "green"
    assert live["routes"][0]["runtime_fingerprint"] == identity["runtime_fingerprint"]

    host = evidence["code_generation_host_results"][0]
    for bad_host in (
        {key: value for key, value in host.items() if key != "runtime_closure_sha256"},
        {**host, "runtime_closure_sha256": "0" * 64},
    ):
        bad_evidence = {
            **evidence,
            "code_generation_host_results": [bad_host],
        }
        cell = matrix.resolve_assist_manifest(
            config, **bad_evidence,
            code_generation_runtime_identity={identity["model"]: identity},
        )["capabilities"]["code_generation"]
        assert cell["state"] == "grey"
        assert cell["routes"] == []


def test_app_capability_projection_tracks_live_session_and_mcp_refresh(monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub.app import AppRuntimeMixin
    from local_ai_hub import mcp_server

    identity = _identity()
    config, evidence = _codegen_evidence(identity)
    production_identity = {key: value for key, value in identity.items() if key != "runtime_closure_sha256"}
    runtime = SimpleNamespace(qualified_model_identity=lambda model: dict(production_identity) if model == identity["model"] else None)
    app = SimpleNamespace(
        config=config, services=SimpleNamespace(runtime=runtime), rag=None,
        external_tools=SimpleNamespace(status=lambda: {}),
    )

    def load(_config, *, code_generation_runtime_identity=None):
        return matrix.resolve_assist_manifest(
            config, **evidence,
            code_generation_runtime_identity=code_generation_runtime_identity,
        )

    monkeypatch.setattr(matrix, "load_assist_manifest", load)
    capability_response = AppRuntimeMixin.capabilities(app)
    live = capability_response["model_capabilities"]["capabilities"]["code_generation"]
    assert live["available"] is False
    assert live["routes"] == []
    app.config = {**config, "models": {"fast_code": [], "draft_code": {}}}
    malformed = AppRuntimeMixin.capabilities(app)["model_capabilities"]["capabilities"]["code_generation"]
    assert malformed["available"] is False

    # MCP refresh uses the API projection; when the session is gone it receives
    # a grey cell and removes the action from the published enum.
    identity_stopped = capability_response
    class DynamicFeatureSet:
        def __init__(self, _config):
            self.assist_manifest = _config.get("_assist_manifest", {
                "generation_id": "static", "capabilities": {"code_generation": {"state": "grey", "routes": []}},
            })
            self.local_code_generation_opt_in = True

        @classmethod
        def from_config(cls, _config):
            return cls(_config)

    responses = iter((identity_stopped, {"success": False}, {"success": False}))
    monkeypatch.setattr(mcp_server, "CFG", config)
    monkeypatch.setattr(mcp_server, "FEATURES", SimpleNamespace(assist_manifest={"generation_id": "old"}))
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(get=lambda *_args, **_kwargs: next(responses)))
    monkeypatch.setattr(mcp_server, "FeatureSet", DynamicFeatureSet, raising=False)
    monkeypatch.setattr(mcp_server, "_ALL_REGISTERED_TOOLS", {})
    monkeypatch.setattr(mcp_server, "mcp", SimpleNamespace(_tool_manager=SimpleNamespace(_tools={})))
    monkeypatch.setattr("local_ai_hub.config.refresh_mcp_host_snapshot", lambda *_args, **_kwargs: False)

    assert mcp_server._refresh_assist_capability_projection() is True
    assert mcp_server.FEATURES.assist_manifest["capabilities"]["code_generation"]["routes"] == []
    assert mcp_server._refresh_assist_capability_projection() is True
    assert mcp_server.FEATURES.assist_manifest["generation_id"] == "static"
    assert mcp_server._refresh_assist_capability_projection() is False
