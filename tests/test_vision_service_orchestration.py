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
        error = SchedulerTimeoutError(job, phase, 0.1)
    service.scheduler.submit.side_effect = error
    result = service.run({"image": "data:image/png;base64,ZmFrZQ=="})
    service.scheduler.submit.assert_called_once()
    assert result["success"] is False and result["retryable"] is False
    assert result["cancelled" if phase == "cancelled" else "timed_out"] is True
    assert result["terminal"] is (phase != "running")
    assert result.get("outcome_unknown", False) is (phase == "running")
    assert result.get("operation_not_started", False) is (phase != "running")
    assert result.get("request_not_sent", False) is (phase != "running")
    assert [call[0] for call in runtime.calls] == ["/api/show"]
    assert not artifacts.put_calls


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
