from __future__ import annotations

import json
import threading
from typing import Any
from unittest.mock import MagicMock

import pytest

from local_ai_hub.scheduler import SchedulerAdmissionTimeoutError, SchedulerCancelledError, SchedulerTimeoutError
from local_ai_hub.services import LocalAIServices
from local_ai_hub.vision_service import VisionService


class _Runtime:
    def __init__(
        self,
        cancel_event: threading.Event | None = None,
        *,
        cancel_on_show: bool = False,
    ) -> None:
        self.cancel_event = cancel_event
        self.cancel_on_show = cancel_on_show
        self.calls: list[tuple[str, dict[str, Any], float]] = []

    def request(self, endpoint: str, payload: dict[str, Any], *, timeout: float, **_kwargs: Any) -> dict[str, Any]:
        self.calls.append((endpoint, payload, timeout))
        if endpoint == "/api/show":
            if self.cancel_on_show and self.cancel_event is not None:
                self.cancel_event.set()
            return {"capabilities": ["completion", "vision"]}
        if self.cancel_event is not None:
            self.cancel_event.set()
        return {
            "response": json.dumps(
                {
                    "summary": "A clear page.",
                    "findings": [],
                    "unknowns": [],
                    "recommended_checks": [],
                }
            )
        }


class _Artifacts:
    def __init__(self) -> None:
        self.put_calls: list[tuple[Any, ...]] = []

    def put(self, text: str, *, kind: str) -> str:
        self.put_calls.append((text, kind))
        return "vision-output-artifact"


class _ModelPolicy:
    def __init__(self) -> None:
        self.models: list[str] = []

    def apply_payload(
        self, model: str, payload: dict[str, Any], **_kwargs: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        self.models.append(model)
        return payload, {"model": model}


def _service(runtime: _Runtime, artifacts: _Artifacts) -> VisionService:
    return VisionService(
        config={"models": {"vision": "local-vl"}},
        runtime=runtime,
        artifacts=artifacts,
        model_policy=_ModelPolicy(),
        repo_tools=None,
        max_output_tokens=4096,
    )


def test_tiered_managed_vision_keeps_identity_through_service_envelope() -> None:
    from local_ai_hub.tiered_ollama import TieredOllamaRuntime

    model = "qwen3.5:9b-nvfp4-vision"
    candidate = {"model_sha256": "a" * 64, "mmproj_sha256": "b" * 64}

    class ManagedRuntime(_Runtime):
        def __init__(self) -> None:
            super().__init__()
            self.managed_calls: list[tuple[str, Any]] = []

        def request(self, endpoint: str, payload: dict[str, Any], timeout: float, **kwargs: Any) -> dict[str, Any]:
            return super().request(endpoint, payload, timeout=timeout, **kwargs)

        def managed_vision_candidate(self, selected_model: str) -> dict[str, str]:
            self.managed_calls.append(("candidate", selected_model))
            return candidate

        def managed_vision_preflight(self, selected_model: str, selected_candidate: dict, **kwargs):
            self.managed_calls.append(("preflight", (selected_model, selected_candidate)))
            kwargs["proof"].update({"verified": True})
            return None

    class InlineScheduler:
        error: Exception | None = None

        def submit(self, _model, *, execute, **_kwargs):
            try:
                return execute()
            except Exception as exc:
                self.error = exc
                raise

    scheduler = InlineScheduler()
    fast = ManagedRuntime()
    config = {
        "models": {"vision": model},
        "smart_ollama": {"enabled": True, "model": "qwen3.5:9b"},
    }
    runtime = TieredOllamaRuntime(config, fast_runtime=fast, smart_runtime=_Runtime())
    runtime._handoff = lambda *_args, **_kwargs: None
    service = VisionService(
        config=config,
        runtime=runtime,
        artifacts=_Artifacts(),
        model_policy=_ModelPolicy(),
        repo_tools=None,
        max_output_tokens=4096,
        scheduler=scheduler,
    )

    result = service.run({"image": "data:image/png;base64,ZmFrZQ=="})

    assert scheduler.error is None, repr(scheduler.error)
    assert result["success"] is True, result
    assert result["identity_verified"] is True, result
    assert result["model_sha256"] == candidate["model_sha256"]
    assert result["mmproj_sha256"] == candidate["mmproj_sha256"]
    assert fast.managed_calls == [
        ("candidate", model),
        ("preflight", (model, candidate)),
    ]


def test_cancelled_before_input_preparation_skips_runtime_and_artifacts() -> None:
    event = threading.Event()
    event.set()
    runtime = _Runtime()
    artifacts = _Artifacts()

    result = _service(runtime, artifacts).run(
        {"image": "data:image/png;base64,ZmFrZQ=="}, cancel_event=event
    )

    assert result == VisionService.cancelled_result()
    assert runtime.calls == []
    assert artifacts.put_calls == []


def test_cancellation_after_preflight_skips_generation_and_artifact_write() -> None:
    event = threading.Event()
    runtime = _Runtime(event, cancel_on_show=True)
    artifacts = _Artifacts()

    result = _service(runtime, artifacts).run(
        {"image": "data:image/png;base64,ZmFrZQ=="}, cancel_event=event
    )

    assert result == VisionService.cancelled_result("local-vl")
    assert [call[0] for call in runtime.calls] == ["/api/show"]
    assert artifacts.put_calls == []


def test_cancellation_after_generation_discards_output_before_artifact_write() -> None:
    event = threading.Event()
    runtime = _Runtime(event)
    artifacts = _Artifacts()

    result = _service(runtime, artifacts).run(
        {"image": "data:image/png;base64,ZmFrZQ=="}, cancel_event=event
    )

    assert result == VisionService.cancelled_result("local-vl")
    assert [call[0] for call in runtime.calls] == ["/api/show", "/api/generate"]
    assert artifacts.put_calls == []


@pytest.mark.parametrize("phase", ["admission", "pending", "running", "cancelled"])
def test_vision_scheduler_failure_preserves_dispatch_state(phase):
    runtime = _Runtime()
    artifacts = _Artifacts()
    service = _service(runtime, artifacts)
    service.scheduler = MagicMock()
    job = MagicMock(id=42, done=threading.Event())
    if phase == "admission":
        error = SchedulerAdmissionTimeoutError("expired before enqueue")
    elif phase == "cancelled":
        job.done.set()
        error = SchedulerCancelledError(job, "pending")
    else:
        error = SchedulerTimeoutError(job, phase, 0.1, wait_reason="gpu_capacity_leased")
    service.scheduler.submit.side_effect = error
    result = service.run({"image": "data:image/png;base64,ZmFrZQ=="})
    service.scheduler.submit.assert_called_once()
    assert result["success"] is False and result["retryable"] is False
    assert result["cancelled" if phase == "cancelled" else "timed_out"] is True
    assert result["terminal"] is (phase != "running")
    assert result.get("outcome_unknown", False) is (phase == "running")
    assert result.get("operation_not_started", False) is (phase != "running")
    assert result.get("request_not_sent", False) is (phase != "running")
    if phase in {"pending", "running"}:
        from local_ai_hub.vision_runtime import vision_generation_error
        assert result["wait_reason"] == "gpu_capacity_leased"
        assert vision_generation_error(result, "fixture")["wait_reason"] == "gpu_capacity_leased"
    assert [call[0] for call in runtime.calls] == ["/api/show"]
    assert not artifacts.put_calls


def test_vision_mcp_preserves_scheduler_wait_reason(monkeypatch):
    import asyncio
    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet

    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({
        "features": {"tasks": True, "local_models": True, "vision": True},
        "ollama": {"enabled": True}, "models": {"vision": ""},
    }))
    response = {
        "success": False, "error_code": "scheduler_caller_timeout",
        "timed_out": True, "terminal": True, "retryable": False,
        "operation_not_started": True, "request_not_sent": True,
        "scheduler_state": "pending", "scheduler_job_id": 42,
        "wait_reason": "gpu_capacity_leased",
    }
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: response)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *_a, **_kw: None)
    _, result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_task", {"action": "vision", "model": "fixture-vl",
                          "image_artifact_id": "art_123456789012345678901234",
                          "response_profile": "compact"}
    ))
    assert result["wait_reason"] == "gpu_capacity_leased"
    assert result["operation_not_started"] is True


def test_success_preserves_runtime_phase_order_and_output_artifact() -> None:
    runtime = _Runtime()
    artifacts = _Artifacts()

    result = _service(runtime, artifacts).run(
        {"image": "data:image/png;base64,ZmFrZQ==", "prompt": "Review UI"}
    )

    assert result["success"] is True
    assert result["model"] == "local-vl"
    assert result["raw_output_artifact_id"] == "vision-output-artifact"
    assert [call[0] for call in runtime.calls] == ["/api/show", "/api/generate"]
    assert runtime.calls[0][2] <= 1.0
    assert runtime.calls[1][1]["think"] is False
    assert len(artifacts.put_calls) == 1
    assert artifacts.put_calls[0][1] == "vision-output"


def test_default_schema_keeps_closed_root_and_finding_objects() -> None:
    schema = VisionService.default_schema()

    assert schema["additionalProperties"] is False
    finding = schema["properties"]["findings"]["items"]
    assert finding["additionalProperties"] is False
    assert "observation_facts" in finding["required"]


def test_public_vision_boundary_observes_replaced_call_time_dependencies(tmp_path) -> None:
    original_runtime = _Runtime()
    replacement_runtime = _Runtime()
    original_artifacts = _Artifacts()
    replacement_artifacts = _Artifacts()
    replacement_policy = _ModelPolicy()
    initial_config = {
        "server": {"state_dir": str(tmp_path)},
        "models": {"vision": "original-vl"},
    }
    services = LocalAIServices(
        config=initial_config,
        runtime=original_runtime,
        scheduler=MagicMock(),
        embeddings=MagicMock(),
        artifacts=original_artifacts,
        telemetry=MagicMock(),
        repo_tools=MagicMock(),
        deterministic=None,
    )

    # Select the portable fake-runtime contract for this dependency-binding test.
    initial_config.pop("_execution_manifest", None)
    initial_config.pop("_capability_evidence_path", None)
    services.scheduler = None
    first = services.vision(
        {"image": "data:image/png;base64,ZmFrZQ=="}
    )
    services.config = {
        **initial_config,
        "models": {"vision": "replacement-vl"},
    }
    services.runtime = replacement_runtime
    services.artifacts = replacement_artifacts
    services.model_policy = replacement_policy
    second = services.vision(
        {"image": "data:image/png;base64,ZmFrZQ=="}
    )
    services.config = {
        **services.config,
        "features": {"vision": False},
    }
    third = services.vision(
        {"image": "data:image/png;base64,ZmFrZQ=="}
    )

    assert first["success"] is True
    assert second["success"] is True
    assert [call[0] for call in original_runtime.calls] == ["/api/show", "/api/generate"]
    assert [call[0] for call in replacement_runtime.calls] == ["/api/show", "/api/generate"]
    assert replacement_runtime.calls[0][1] == {"name": "replacement-vl"}
    assert len(original_artifacts.put_calls) == 1
    assert len(replacement_artifacts.put_calls) == 1
    assert replacement_policy.models == ["replacement-vl"]
    assert third["error_code"] == "vision_disabled"
    assert len(replacement_runtime.calls) == 2


def test_unreadable_capability_probe_does_not_reject_actual_gpu_generation() -> None:
    class RuntimeWithUnreadableShow(_Runtime):
        def request(self, endpoint, payload, *, timeout, **kwargs):
            result = super().request(endpoint, payload, timeout=timeout, **kwargs)
            return None if endpoint == "/api/show" else result

    runtime = RuntimeWithUnreadableShow()
    result = _service(runtime, _Artifacts()).run(
        {"image": "data:image/png;base64,ZmFrZQ==", "prompt": "Review UI"}
    )
    assert result["success"] is True
    assert [call[0] for call in runtime.calls] == ["/api/show", "/api/generate"]


def test_unsupported_metadata_endpoint_does_not_block_generation() -> None:
    class RuntimeWithUnsupportedShow(_Runtime):
        def request(self, endpoint, payload, *, timeout, **kwargs):
            result = super().request(endpoint, payload, timeout=timeout, **kwargs)
            return {"error": "metadata endpoint unsupported"} if endpoint == "/api/show" else result

    runtime = RuntimeWithUnsupportedShow()
    result = _service(runtime, _Artifacts()).run(
        {"image": "data:image/png;base64,ZmFrZQ==", "prompt": "Review UI"}
    )
    assert result["success"] is True
    assert [call[0] for call in runtime.calls] == ["/api/show", "/api/generate"]

@pytest.mark.parametrize("state", ["cold", "warm", "wrong_modalities", "wrong_alias", "wrong_metadata", "missing_metadata", "unowned", "missing_projector", "wrong_projector_pin", "fallback", "no_scheduler"])
def test_managed_vision_requires_scheduler_and_exact_image_metadata(tmp_path, state):
    from types import SimpleNamespace
    from local_ai_hub.ollama import OllamaRuntime

    model = "qwen3.5:9b-nvfp4-vision"
    alias = "native-qwen9-image"
    url = "http://127.0.0.1:12438"
    route = {"url": url, "served_model": alias, "model_filename": "model.gguf",
             "model_sha256": "a" * 64, "mmproj_filename": "projector.gguf",
             "mmproj_sha256": "b" * 64}
    (tmp_path / "model.gguf").write_bytes(b"GGUF model")
    if state != "missing_projector":
        (tmp_path / "projector.gguf").write_bytes(b"GGUF projector")
    if state == "wrong_projector_pin":
        route["mmproj_sha256"] = "not-a-sha"
    config = {"models": {"vision": model}, "ollama": {"enabled": True}, "llama_cpp": {
        "mode": "on", "backend": "cuda", "managed_with_ollama": True,
        "managed_model_logicals": [model], "models": {model: route},
        "fallback_to_ollama": state == "fallback"}}
    calls = []
    resident = state == "warm"
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = config
    managed = SimpleNamespace(model_dir=tmp_path, _route_model_dir=lambda _entry: tmp_path.resolve(),
                              _port_and_url=lambda: (12438, url),
                              process_identity=lambda: (123, 456) if resident and state != "unowned" else None,
                              current_device=lambda: "CUDA0")
    runtime.llama_cpp_managed = managed
    runtime.basalt = None

    def describe(name):
        calls.append("native_metadata")
        assert name == model and resident
        if state == "missing_metadata":
            return None
        return {"model": "wrong" if state == "wrong_metadata" else model, "capabilities": ["completion", "vision"],
                "details": {"architecture": {"input_modalities": ["text"] if state == "wrong_modalities" else ["text", "image"]}}}

    runtime.llama_cpp = SimpleNamespace(managed_runtime=managed, model_capabilities=describe)

    def inventory(**kwargs):
        calls.append("native_inventory")
        assert kwargs["force_refresh"] is True and resident
        return {"complete": True, "models": [{"name": model, "model": model,
                "served_model": "wrong" if state == "wrong_alias" else alias, "backend": "llama.cpp-cuda",
                "endpoint_url": url, "status": "loaded"}]}

    runtime.loaded_model_inventory = inventory
    def request(endpoint, payload, **kwargs):
        calls.append(endpoint)
        if endpoint == "/api/show":
            return {"error": "model not found"} if not resident else {"capabilities": ["completion", "vision"]}
        return {"response": json.dumps({"summary": "A clear page.", "findings": [], "unknowns": [], "recommended_checks": []}), "done": True}
    runtime.request = request
    def submit(name, *, execute, **kwargs):
        nonlocal resident
        calls.append("scheduler_prepare")
        assert name == model
        resident = True
        return execute()
    scheduler = None if state == "no_scheduler" else SimpleNamespace(submit=submit)
    service = VisionService(config=config, runtime=runtime, artifacts=_Artifacts(), model_policy=_ModelPolicy(),
                            repo_tools=None, max_output_tokens=4096, scheduler=scheduler)
    result = service.run({"image": "data:image/png;base64,ZmFrZQ=="})
    if state in {"cold", "warm"}:
        assert result["success"] is True
        assert result["requested_model_id"] == model
        assert result["model_id"] == model
        assert result["identity_verified"] is True
        assert result["model_identity_verified"] is True
        assert result["resident_dispatch"] == "VERIFIED_MANAGED_NATIVE"
        assert calls == ["scheduler_prepare", "native_inventory", "native_metadata", "/api/generate"]
    elif state == "unowned":
        assert result["success"] is False and result["operation_not_started"] is True
        assert result["request_not_sent"] is True and calls == ["scheduler_prepare"]
    elif state in {"wrong_modalities", "wrong_alias", "wrong_metadata", "missing_metadata"}:
        assert result["success"] is False and result["operation_not_started"] is True
        assert result["request_not_sent"] is True and "/api/generate" not in calls
        assert calls[:2] == ["scheduler_prepare", "native_inventory"]
    else:
        assert result["success"] is False and result["operation_not_started"] is True
        assert result["request_not_sent"] is True and not calls


def test_managed_vision_preset_validates_exact_projector_digest(tmp_path):
    import hashlib
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

    model = "native-image"
    weights, projector = b"GGUF-fixture-model", b"GGUF-fixture-projector"
    route = {"url": "http://127.0.0.1:12438", "served_model": "native-vision", "context_length": 8192,
             "model_filename": "model.gguf", "model_sha256": hashlib.sha256(weights).hexdigest(),
             "mmproj_filename": "projector.gguf", "mmproj_sha256": hashlib.sha256(projector).hexdigest()}
    managed = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}, "models": {"vision": model},
        "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                      "managed_model_logicals": [model], "models": {model: route}}})
    managed.model_dir.mkdir(parents=True)
    (managed.model_dir / "model.gguf").write_bytes(weights)
    (managed.model_dir / "projector.gguf").write_bytes(b"wrong")
    with pytest.raises(RuntimeError, match="wrong SHA-256 digest: projector.gguf"):
        managed._write_preset()
    (managed.model_dir / "projector.gguf").write_bytes(projector)
    managed._write_preset()
    assert "mmproj = " in (managed.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
