from datetime import datetime, timedelta, timezone
import hashlib
import json
from types import SimpleNamespace

import pytest

from local_ai_hub import recipe_preprocessing_http as endpoint
from local_ai_hub.recipe_preprocessing_benchmark import METHOD, preprocessing_comparison_identity
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


@pytest.fixture
def request_data():
    cases = [{"id": "one", "language": "cs", "source": "Alpha", "phase": "cold",
              "messages": [{"role": "user", "content": "Alpha"}], "expected": {"name": "Alpha"},
              "evidence": [{"start": 0, "end": 5, "quote": "Alpha", "field": "name"}]}]
    schema = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}
    candidate = next(c for c in selected_stock_recipe_candidates("preprocessing")
                     if c["id"] == "gemma-cpu-short-4k")
    spec = {"role": "preprocessing", "workload": {"suite_id": "test", "data_sha256": digest({
        "cases": cases, "output_schema": schema})}, "seed": 0, "methodology": {"id": METHOD}}
    specs = {"baseline": {**spec, "config": candidate["recipe"]},
             "candidate": {**spec, "config": candidate["experiment_options"][0]["parameters"]}}
    arms = {k: {"candidate": candidate, "spec": v} for k, v in specs.items()}
    comparison = preprocessing_comparison_identity(
        arms, cases=cases, output_schema=schema, hardware_sha256="a" * 64)
    return {"action": "evaluate_cpu_preprocessing_recipes", "confirm": True, "run_id": "b" * 32,
            "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            "comparison_id": comparison, "hardware_sha256": "a" * 64, "memory_limit_mib": 8192,
            "arms": {k: {"candidate_id": candidate["id"], "spec": v} for k, v in specs.items()},
            "cases": cases, "output_schema": schema, "stage_receipt_b64": "AA==",
            "stage_receipt_sha256": "c" * 64}


def handler():
    return SimpleNamespace(_authorization_actor="local", _loopback_client=lambda: True,
                           _journal_request_id="b" * 32, _journal_finished=False, connection=object(),
                           headers={"X-LocalAI-Client": "desktop", "X-LocalAI-Cancel-On-Disconnect": "1",
                                    "X-LocalAI-Request-ID": "b" * 32})


def test_requires_local_operator_and_durable_confirmation(request_data):
    h = handler()
    h.headers["Origin"] = "https://example.org"
    assert endpoint.handle_cpu_preprocessing_request(h, request_data)["status_code"] == 403
    h = handler()
    h._journal_finished = True
    assert endpoint.handle_cpu_preprocessing_request(h, request_data)["error_code"] == "recipe_cpu_durable_request_required"
    request_data["confirm"] = False
    assert endpoint.handle_cpu_preprocessing_request(handler(), request_data)["error_code"] == "recipe_cpu_explicit_confirmation_required"


def test_comparison_mismatch_before_resource_admission(request_data):
    request_data["comparison_id"] = "d" * 64
    result = endpoint.handle_cpu_preprocessing_request(handler(), request_data)
    assert result["error_code"] == "recipe_cpu_comparison_mismatch"
    assert result["operation_not_started"]


def test_busy_scheduler_releases_fence(monkeypatch, tmp_path, request_data):
    from local_ai_hub import http_server, operational_mode, state_paths
    events = []
    jobs = SimpleNamespace(try_begin_exclusive_resource_release=lambda: "e" * 32,
                           register_resource_release_worker=lambda *a: True,
                           end_resource_release=lambda t: events.append(t),
                           stats=lambda: {"counts": {}, "counts_truncated": False},
                           inference_actions_active=lambda: False)
    scheduler = SimpleNamespace(status=lambda: {"inflight": 1})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}, async_jobs=jobs, scheduler=scheduler))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(operational_mode, "load_operational_mode",
                        lambda _: SimpleNamespace(mode="active", degraded=False))
    result = endpoint.handle_cpu_preprocessing_request(handler(), request_data)
    assert result["error_code"] == "recipe_cpu_resource_busy"
    assert events == ["e" * 32]


def test_authorized_request_uses_live_owner_and_releases_fence(monkeypatch, tmp_path, request_data):
    import threading
    from local_ai_hub import hardware, http_server, model_capability_matrix, operational_mode, state_paths
    from local_ai_hub import recipe_cpu_preprocessing_owner, recipe_preprocessing_recording

    events = []
    jobs = SimpleNamespace(try_begin_exclusive_resource_release=lambda: "e" * 32,
                           register_resource_release_worker=lambda *a: True,
                           end_resource_release=lambda t: events.append("release"),
                           stats=lambda: {"counts": {}, "counts_truncated": False},
                           inference_actions_active=lambda: False)
    scheduler = SimpleNamespace(status=lambda: {"inflight": 0, "queued": 0, "pending_jobs_total": 0,
        "switching": False, "background_gpu_lease": False, "gpu_admission_state": "available",
        "background_cpu": {"active_leases": 0}})
    mode = SimpleNamespace(mode="active", degraded=False)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}, async_jobs=jobs, scheduler=scheduler))
    monkeypatch.setattr(http_server, "_ACTIVE_DELEGATES", SimpleNamespace(active_count=lambda: 0))
    monkeypatch.setattr(http_server, "_invoke_cancellable_request",
                        lambda registry, run, payload, **kw: run(payload, cancel_event=threading.Event()))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(operational_mode, "load_operational_mode", lambda _: mode)
    monkeypatch.setattr(hardware, "detect_hardware", lambda *a, **k: {})
    monkeypatch.setattr(model_capability_matrix, "host_fingerprint", lambda _: "a" * 64)
    monkeypatch.setattr(endpoint, "_stage_from_request", lambda *a: "verified-stage")
    def make_owner(**kw):
        assert kw["scheduler"] is scheduler and kw["authority_current"]()
        assert set(kw["stages"].values()) == {"verified-stage"}
        events.append("owner")
        return object()
    monkeypatch.setattr(recipe_cpu_preprocessing_owner, "CpuPreprocessingOwner", make_owner)
    monkeypatch.setattr(recipe_preprocessing_recording, "run_recorded_preprocessing_comparison",
                        lambda *a, **kw: {"status": "observed_unreviewed"})
    result = endpoint.handle_cpu_preprocessing_request(handler(), request_data)
    assert result["success"] and result["activation_authorized"] is False
    assert events == ["owner", "release"]


def test_embedding_request_is_bound_to_local_operator_and_exact_stage(monkeypatch, tmp_path):
    import threading
    from local_ai_hub import hardware, http_server, model_capability_matrix, operational_mode, state_paths
    from local_ai_hub import recipe_cpu_embedding_owner
    from local_ai_hub.recipe_embedding_benchmark import embedding_comparison_identity

    docs = [{"document_id": f"d{i}", "text": f"document {i}", "language": "cs" if i < 20 else "en"}
            for i in range(40)]
    cases = [{"case_id": f"q{i}", "text": f"query {i}", "language": docs[i]["language"],
              "relevant_document_ids": [f"d{i}"],
              "judged_negative_document_ids": [d["document_id"] for d in docs if d["document_id"] != f"d{i}"]}
             for i in range(40)]
    raw = json.dumps({"schema": "embedding_retrieval_dataset.v1", "held_out": True, "operator_id": "test",
                      "dataset_role": "holdout", "label_scope": "document", "documents": docs, "cases": cases})
    candidate = next(c for c in selected_stock_recipe_candidates("embedding")
                     if c["id"] == "nomic-notebook-cpu-batch8-t4")
    spec = {"role": "embedding", "seed": 0, "workload": {"suite_id": "embedding_retrieval_dataset.v1",
            "data_sha256": hashlib.sha256(raw.encode()).hexdigest()},
            "methodology": {"id": "embedding-heldout-retrieval-v1", "metric": "ndcg_at_10"}}
    specs = {"baseline": {**spec, "config": candidate["recipe"]},
             "candidate": {**spec, "config": candidate["experiment_options"][0]["parameters"]}}
    arms = {k: {"candidate": candidate, "spec": v} for k, v in specs.items()}
    comparison = embedding_comparison_identity(arms, raw.encode(), "a" * 64, 0.9)
    payload = {"action": "evaluate_cpu_embedding_recipes", "confirm": True, "run_id": "b" * 32,
               "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
               "comparison_id": comparison, "hardware_sha256": "a" * 64, "memory_limit_mib": 8192,
               "arms": {k: {"candidate_id": candidate["id"], "spec": v} for k, v in specs.items()},
               "dataset_json": raw, "quality_floor": 0.9, "stage_receipt_b64": "AA==",
               "stage_receipt_sha256": "c" * 64}
    h = handler()
    h.headers["Origin"] = "https://example.org"
    assert endpoint.handle_cpu_preprocessing_request(h, payload)["status_code"] == 403
    assert endpoint.handle_cpu_preprocessing_request(handler(), {**payload, "comparison_id": "d" * 64})[
        "operation_not_started"]
    events = []
    jobs = SimpleNamespace(try_begin_exclusive_resource_release=lambda: "e" * 32,
                           register_resource_release_worker=lambda *a: True,
                           end_resource_release=lambda t: events.append("release"),
                           stats=lambda: {"counts": {}, "counts_truncated": False},
                           inference_actions_active=lambda: False)
    scheduler = SimpleNamespace(status=lambda: {"inflight": 0, "queued": 0, "pending_jobs_total": 0,
        "switching": False, "background_gpu_lease": False, "gpu_admission_state": "available",
        "background_cpu": {"active_leases": 0}})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}, async_jobs=jobs, scheduler=scheduler))
    monkeypatch.setattr(http_server, "_ACTIVE_DELEGATES", SimpleNamespace(active_count=lambda: 0))
    monkeypatch.setattr(http_server, "_invoke_cancellable_request",
                        lambda registry, run, payload, **kw: run(payload, cancel_event=threading.Event()))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(operational_mode, "load_operational_mode", lambda _: SimpleNamespace(mode="active", degraded=False))
    monkeypatch.setattr(hardware, "detect_hardware", lambda *a, **k: {})
    monkeypatch.setattr(model_capability_matrix, "host_fingerprint", lambda _: "a" * 64)
    def stage(*args):
        assert args[-1] == "nomic-notebook-cpu-batch8-t4"
        return "verified-stage"
    monkeypatch.setattr(endpoint, "_stage_from_request", stage)
    def run(**kw):
        assert kw["authority_current"]() and kw["scheduler"] is scheduler
        assert set(kw["stages"].values()) == {"verified-stage"}
        assert kw["authorized_comparison_id"] == comparison and kw["dataset_raw"] == raw.encode()
        events.append("run")
        return {"status": "observed_unreviewed"}
    monkeypatch.setattr(recipe_cpu_embedding_owner, "run_cpu_embedding_comparison", run)
    result = endpoint.handle_cpu_preprocessing_request(handler(), payload)
    assert result["success"] and result["activation_authorized"] is False
    assert events == ["run", "release"]


def test_cuda_comparison_uses_exact_profile_and_device_fence(monkeypatch, tmp_path, request_data):
    import threading
    from local_ai_hub import hardware, http_server, model_capability_matrix, operational_mode, state_paths
    from local_ai_hub import recipe_cuda_preprocessing_owner as cuda, recipe_preprocessing_recording as recording

    candidate = next(c for c in selected_stock_recipe_candidates("preprocessing")
                     if c["id"] == "qwen-cuda-short-q4-dflash2-n7")
    spec = {**request_data["arms"]["baseline"]["spec"], "config": candidate["recipe"]}
    variant = {**spec, "config": candidate["experiment_options"][0]["parameters"]}
    arms = {"baseline": {"candidate": candidate, "spec": spec},
            "candidate": {"candidate": candidate, "spec": variant}}
    inputs = {k: request_data[k] for k in ("cases", "output_schema", "hardware_sha256")}
    payload = {**request_data, "action": "evaluate_cuda_preprocessing_recipes",
               "gpu_identity": "d" * 64, "gpu_limit_mib": 8192,
               "comparison_id": preprocessing_comparison_identity(arms, **inputs),
               "arms": {k: {"candidate_id": candidate["id"], "spec": v["spec"]} for k, v in arms.items()}}
    assert endpoint.handle_cpu_preprocessing_request(handler(), {**payload, "gpu_identity": "invalid"})[
        "operation_not_started"]
    events = []
    jobs = SimpleNamespace(try_begin_exclusive_resource_release=lambda: "e" * 32,
                           register_resource_release_worker=lambda *a: True,
                           end_resource_release=lambda t: events.append("release"),
                           stats=lambda: {"counts": {}, "counts_truncated": False},
                           inference_actions_active=lambda: False)
    scheduler = SimpleNamespace(status=lambda: {"inflight": 0, "queued": 0, "pending_jobs_total": 0,
        "switching": False, "background_gpu_lease": False, "gpu_admission_state": "available",
        "background_cpu": {"active_leases": 0}})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={"recipe_discovery": {"models_root": str(tmp_path)}},
                                                            async_jobs=jobs, scheduler=scheduler))
    monkeypatch.setattr(http_server, "_ACTIVE_DELEGATES", SimpleNamespace(active_count=lambda: 0))
    monkeypatch.setattr(http_server, "_invoke_cancellable_request",
                        lambda registry, run, payload, **kw: run(payload, cancel_event=threading.Event()))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(operational_mode, "load_operational_mode", lambda _: SimpleNamespace(mode="active", degraded=False))
    monkeypatch.setattr(hardware, "detect_hardware", lambda *a, **k: {})
    monkeypatch.setattr(model_capability_matrix, "host_fingerprint", lambda _: "a" * 64)
    def stage(*args):
        assert args[-2:] == (tmp_path, candidate["id"])
        return "stage"
    monkeypatch.setattr(endpoint, "_stage_from_request", stage)
    def make_owner(**kw):
        assert kw["gpu_identity"] == "d" * 64 and kw["gpu_limit_bytes"] == 8192 * 1024**2
        assert kw["authority_current"]() and kw["scheduler"] is scheduler
        events.append("owner")
        return object()
    monkeypatch.setattr(cuda, "CudaPreprocessingOwner", make_owner)
    monkeypatch.setattr(recording, "run_recorded_preprocessing_comparison",
                        lambda *a, **kw: {"status": "observed_unreviewed"})
    result = endpoint.handle_cpu_preprocessing_request(handler(), payload)
    assert result["success"] and result["activation_authorized"] is False, result
    assert events == ["owner", "release"]


def test_external_schema_never_reaches_scheduler(request_data):
    request_data["output_schema"]["properties"]["name"] = {"$ref": "https://example.org/schema"}
    result = endpoint.handle_cpu_preprocessing_request(handler(), request_data)
    assert not result["success"] and result["operation_not_started"]
