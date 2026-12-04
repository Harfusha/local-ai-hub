from __future__ import annotations

import json
from unittest.mock import MagicMock

from local_ai_hub.model_capability_matrix import execution_settings_identity
from capability_evidence_support import sync_host_result_task_identity
from test_generation_execution_policy import MODEL, PROMPT, SYSTEM, _service


def proxy_service(tmp_path):
    service, runtime, scheduler = _service(tmp_path)
    request = {"model": MODEL, "prompt": PROMPT, "system": SYSTEM, "think": False,
               "options": {"num_predict": 64, "temperature": 0.0, "num_gpu": 0, "num_thread": 1}}
    payload, _ = service.model_policy.apply_payload(MODEL, request, role="proxy", input_tokens=30,
                                                   output_tokens=64, preserve_explicit_think=True)
    path = tmp_path / "model-capability-evidence.json"
    records = json.loads(path.read_text())
    for section in ("installed", "qualifications", "host_results"):
        records[section][0]["execution_settings_hash"] = execution_settings_identity(payload)
    records["qualifications"][0].update(task_kind="semantic_analysis", purpose="local_ai_task.delegate")
    sync_host_result_task_identity(records)
    path.write_text(json.dumps(records))
    return service, runtime, scheduler, request, path


def test_installed_proxy_uses_fresh_task_admission_and_avoids_shared_mutable_state(tmp_path):
    service, runtime, scheduler, request, path = proxy_service(tmp_path)
    service.generation_cache.get_or_compute = MagicMock(side_effect=AssertionError("proxy reused a request"))
    service.semantic_cache.get.side_effect = AssertionError("proxy reused semantic text")
    first = service.proxy_request("/api/generate", request, source="proxy:agent")
    second = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert first.get("response") == second.get("response") == "ERROR", (first, second)
    assert len(runtime.calls) == len(scheduler.calls) == 2
    assert first["execution_budget"]["usage"]["physical_calls"] == 1
    assert scheduler.calls[0]["execution_resource"]["device_kind"] == "cpu"
    assert not first["_local_ai_cache"]["hit"] and not second["_local_ai_cache"]["coalesced"]
    records = json.loads(path.read_text())
    records["qualifications"][0]["revoked"] = True
    path.write_text(json.dumps(records))
    revoked = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert revoked["error_code"] == "model_task_not_qualified" and revoked["operation_not_started"]
    assert len(runtime.calls) == 2


def test_proxy_tool_loop_cannot_borrow_direct_text_qualification(tmp_path):
    service, runtime, _, request, _ = proxy_service(tmp_path)
    result = service.proxy_request("/api/chat", {**request, "tools": [{"type": "function", "function": {"name": "read"}}]},
                                   source="proxy:agent")
    assert result["error_code"] == "model_task_not_qualified"
    assert runtime.calls == []


def test_proxy_preserves_unknown_outcome_and_its_recovery_handle(tmp_path):
    service, runtime, _, request, _ = proxy_service(tmp_path)
    runtime.behavior = lambda **_kwargs: {"success": True, "in_progress": True, "outcome_unknown": True,
                                         "retryable": True, "job_id": "running-1", "error": "response pending"}
    result = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert not result["success"] and not result["terminal"] and not result["retryable"]
    assert result["job_id"] == "running-1" and result["outcome_unknown"]
    assert len(runtime.calls) == 1
