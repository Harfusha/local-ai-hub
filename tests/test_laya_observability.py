def test_telemetry_requires_managed_dispatch_receipt_for_verified_execution(tmp_path, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    import json
    import pytest
    from local_ai_hub.app_laya_observation import AppLayaObservationMixin
    from local_ai_hub.laya_candidates import _dispatch_hash
    from local_ai_hub.laya_decisions import DecisionCategory, DecisionInput, DecisionMode, DecisionRequest, DecisionResult, DecisionStatus
    from local_ai_hub.laya_runtime import LayaRuntimeAdapter, LayaRuntimeMetadata, _ManagedNpuReceipt
    from local_ai_hub.telemetry import TelemetryStore

    request = DecisionRequest(decision_id="decision-1", mode=DecisionMode.ADVISORY,
        category=DecisionCategory.MODEL_ROUTE, repository_id="repo-1", task_id="task-1",
        session_id="session-1", evidence_ids=("ev-1",), options=("fast", "smart"))
    decision = DecisionResult(request=request, success=True, status=DecisionStatus.SUCCESS,
                              suggestion="fast", reason_codes=("EVIDENCE_SUFFICIENT",))
    identity = {"model_id": "fixture", "revision": "rev", "model_digest": "a" * 64,
                "tokenizer_digest": "b" * 64, "provider": "openvino", "device": "NPU", "runtime_version": "1"}
    evidence = DecisionInput.from_mapping({"state": {"task_kind": "code"}, "training_content": {}})
    swapped = DecisionInput.from_mapping({"state": {"task_kind": "docs"}, "training_content": {}})
    dispatched = LayaRuntimeAdapter._decision_input(request, evidence)
    receipt = _ManagedNpuReceipt({"schema": "laya-npu-dispatch/1", **identity,
        "decision_id": request.decision_id, "category": request.category.value, "suggestion": "fast",
        "repository_id": request.repository_id, "task_id": request.task_id, "session_id": request.session_id,
        "evidence_ids": list(request.evidence_ids),
        "input_sha256": _dispatch_hash(list(dispatched)), "result_sha256": _dispatch_hash({"category": "model_route", "suggestion": "fast"}),
        "execution_devices": ["NPU"]})
    runtime = LayaRuntimeMetadata(**identity, device_class="npu", device_name="fixture", parameter_device="NPU",
        execution_verification="VERIFIED", quality_status="NOT_EVALUATED", latency_ms=1,
        adapter_queue_wait_ms=0, inference_latency_ms=1, input_tokens=1, output_tokens=1,
        fallback_reason=None, execution_receipt=receipt)
    store = TelemetryStore(tmp_path)
    records = []
    monkeypatch.setattr(store, "_enqueue", lambda kind, payload: records.append((kind, payload)) or True)
    try:
        app = SimpleNamespace(telemetry=store, logger=None)
        assert AppLayaObservationMixin._record_laya_runtime_decision(app, request, decision, runtime, evidence=evidence)
        saved = json.loads(records[-1][1]["metrics_json"])
        assert saved["execution_verification"] == "VERIFIED"
        assert saved["execution_receipt"] == receipt
        assert AppLayaObservationMixin._record_laya_runtime_decision(app, request, decision, runtime, evidence=swapped)
        rejected = json.loads(records[-1][1]["metrics_json"])
        assert rejected["execution_verification"] == "NOT_VERIFIED"
        assert rejected["execution_receipt"] is None
        swapped_request = replace(request, evidence_ids=("ev-2",))
        swapped_decision = replace(decision, request=swapped_request)
        assert AppLayaObservationMixin._record_laya_runtime_decision(
            app, swapped_request, swapped_decision, runtime, evidence=evidence)
        rejected = json.loads(records[-1][1]["metrics_json"])
        assert rejected["execution_verification"] == "NOT_VERIFIED"
        assert rejected["execution_receipt"] is None
        metadata = decision.metadata()
        metadata.update({"execution_verification": "VERIFIED", "execution_receipt": dict(receipt),
            "baseline_available": False, "baseline_match": None, "runtime_latency_ms": 1,
            "inference_latency_ms": 1, "queue_wait_ms": 0, "backend": "openvino",
            "fallback_used": False, "fallback_reason": None})
        context = dict(repository_id="repo-1", task_id="task-1", session_id="session-1")
        with pytest.raises(ValueError, match="provenance"):
            store.record_laya_decision(metadata, **context)
        with pytest.raises(ValueError, match="provenance"):
            store.record_laya_decision(metadata, execution_runtime=(replace(runtime, execution_receipt=dict(receipt)), request, evidence), **context)
        with pytest.raises(ValueError, match="provenance"):
            store.record_laya_decision(metadata, execution_runtime=(runtime, request, swapped), **context)
        altered = {**metadata, "execution_receipt": {**receipt, "input_sha256": "d" * 64}}
        with pytest.raises(ValueError, match="provenance"):
            store.record_laya_decision(altered, execution_runtime=(runtime, request, evidence), **context)
    finally:
        store.close()


def test_realtime_status_exposes_laya_runtime_and_features():
    from tests.test_status_snapshot_quality import make_realtime_app

    app = make_realtime_app()
    app.config.update({"laya": {"enabled": True}})
    status = app.realtime_status(light=True)

    assert "laya_runtime" in status
    assert status["laya_runtime"]["available"] is False
    assert status["laya_runtime"]["model_configuration"] == "unconfigured"
    # Feature enablement is separate from actual runtime readiness.
    assert status["features"]["laya"] is True
    assert "mode" not in status["laya"]
    assert status["laya"]["enabled"] is True


def test_telemetry_realtime_summary_forwards_laya_reports(tmp_path):
    from local_ai_hub.telemetry import TelemetryStore

    store = TelemetryStore(tmp_path)
    try:
        store.session_start(1234, "1.0")
        store.record_laya_eligibility(
            decision_id="decision-1", mode="advisory", category="context_source"
        )
        store.record_laya_decision(
            {
                "decision_id": "decision-1",
                "success": False,
                "mode": "advisory",
                "status": "skipped",
                "category": "context_source",
                "repository_id": "repo-1",
                "task_id": "task-1",
                "session_id": "session-1",
                "provider_label": "generic_mcp",
                "suggestion": None,
                "reason_codes": ["MODEL_TASK_NOT_QUALIFIED"],
                "evidence_ids": ["evidence-1"],
                "model_estimate": False,
                "uncertainty": "NOT_APPLICABLE",
                "execution_verification": "NOT_VERIFIED",
                "runtime_latency_ms": 15.0,
                "inference_latency_ms": 12.0,
                "queue_wait_ms": 3.0,
                "backend": "onnx",
                "fallback_used": False,
                "fallback_reason": None,
            },
            repository_id="repo-1", task_id="task-1", session_id="session-1",
        )
        store.flush(1.0)
        summary = store.realtime_summary(scope="process")
        assert "laya_decisions" in summary
        assert "laya_capture_stages" in summary
        assert "laya_capture_reasons" in summary
        assert summary["laya_decisions"]["records"] == 1
        assert summary["laya_decisions"]["by_mode"]["advisory"]["records"] == 1
    finally:
        store.close()


def test_realtime_status_exposes_all_subsystems():
    from tests.test_status_snapshot_quality import make_realtime_app

    app = make_realtime_app()
    status = app.realtime_status(light=True)

    expected_keys = [
        "circuit_breakers",
        "recovery",
        "embeddings",
        "reranker",
        "async_jobs",
        "work_orchestrator",
        "autotune",
        "learning",
        "evidence_store",
        "lossless_router",
        "vram_balancer",
    ]
    for key in expected_keys:
        assert key in status, f"Expected key '{key}' in realtime_status snapshot"
