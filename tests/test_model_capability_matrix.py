from __future__ import annotations

from local_ai_hub.model_capability_matrix import resolve_assist_manifest, select_assist_route


def model():
    return {"model": "small:1.5b", "model_digest": "a" * 64, "provider": "ollama",
            "quantization": "Q4_K_M", "installed": True, "backend_ready": True,
            "max_context_tokens": 4096}


def receipt():
    return {"model": "small:1.5b", "model_digest": "a" * 64, "provider": "ollama",
            "quantization": "Q4_K_M", "receipt_id": "reviewed-case-set", "suite_version": "1",
            "dataset_hash": "dataset-1", "run_id": "eval-1", "evaluator_id": "reviewer",
            "task_kind": "classify", "purpose": "log_level", "language": "en",
            "passed": True, "critical_failures": 0, "case_count": 40,
            "max_input_tokens": 256, "max_output_tokens": 64,
            "max_context_tokens": 1024, "max_labels": 6}


def perf():
    return {"model": "small:1.5b", "model_digest": "a" * 64, "provider": "ollama",
            "quantization": "Q4_K_M", "device": "cpu", "measured": True,
            "backend_ready": True, "max_input_tokens": 256, "max_output_tokens": 64,
            "p95_total_ms": 1800, "peak_memory_bytes": 987654321, "memory_budget_bytes": 2_000_000_000}


def test_missing_evidence_is_grey_not_inferred_from_14b_name():
    m = resolve_assist_manifest({"features": {"tasks": True}}, installed=[
        {**model(), "model": "unverified:14b"}
    ], qualifications=[], host_results=[])
    assert m["available_kinds"] == []
    assert m["tasks"]["classify"]["state"] == "grey"
    assert m["tasks"]["summarize"]["state"] == "grey"


def test_one_task_evaluation_does_not_promote_other_tasks():
    m = resolve_assist_manifest({}, installed=[model()], qualifications=[receipt()], host_results=[perf()])
    assert m["available_kinds"] == ["classify"]
    assert m["tasks"]["extract"]["state"] == "grey"
    assert m["tasks"]["summarize"]["state"] == "grey"
    assert select_assist_route(m, "classify", purpose="log_level", language="en",
                               input_tokens=100, output_tokens=32, label_count=5) is not None
    assert select_assist_route(m, "classify", purpose="security_review", language="en",
                               input_tokens=100, output_tokens=32, label_count=5) is None
    assert select_assist_route(m, "classify", purpose="log_level", language="en",
                               input_tokens=1000, output_tokens=32, label_count=5) is None
    assert select_assist_route(m, "classify", purpose="log_level", language="en",
                               input_tokens=100, output_tokens=32, label_count=9) is None


def test_nonmatching_model_digest_cannot_grant_green():
    bad = {**receipt(), "model_digest": "b" * 64}
    m = resolve_assist_manifest({}, installed=[model()], qualifications=[bad], host_results=[perf()])
    assert m["tasks"]["classify"]["state"] == "red"


def test_missing_host_measurement_keeps_candidate_amber():
    m = resolve_assist_manifest({}, installed=[model()], qualifications=[receipt()], host_results=[])
    assert m["tasks"]["classify"]["state"] == "amber"


def test_unknown_backend_state_is_not_green():
    m = resolve_assist_manifest({}, installed=[{**model(), "backend_ready": None}],
                                qualifications=[receipt()], host_results=[perf()])
    assert m["tasks"]["classify"]["state"] == "red"


def test_qualified_model_requires_evaluation_scope_and_passed_cases():
    weak = {**receipt(), "case_count": 2}
    m = resolve_assist_manifest({}, installed=[model()], qualifications=[weak], host_results=[perf()])
    assert m["tasks"]["classify"]["state"] == "red"


def test_profile_does_not_forge_task_capability_and_manifest_is_stable():
    cfg = {"_hardware": {"profile": "high"}}
    left = resolve_assist_manifest(cfg, installed=[model()], qualifications=[receipt()], host_results=[perf()])
    right = resolve_assist_manifest(cfg, installed=[model()], qualifications=[receipt()], host_results=[perf()])
    assert left == right
    assert left["generation_id"] != resolve_assist_manifest({"_hardware": {"profile": "max"}},
        installed=[model()], qualifications=[receipt()], host_results=[perf()])["generation_id"]


def test_disabled_local_models_remain_red():
    m = resolve_assist_manifest({"features": {"tasks": False}}, installed=[model()],
                                qualifications=[receipt()], host_results=[perf()])
    assert m["tasks"]["classify"]["state"] == "red"


def test_file_evidence_is_revalidated_not_trusted_as_a_green_flag(tmp_path):
    import json
    from local_ai_hub.model_capability_matrix import load_assist_manifest

    cfg = {"server": {"state_dir": str(tmp_path)}, "_hardware": {"profile": "cpu"}}
    path = tmp_path / "model-capability-evidence.json"
    path.write_text(json.dumps({
        "schema_version": 1, "installed": [model()],
        "qualifications": [receipt()], "host_results": [perf()],
        "tasks": {"reason": {"state": "green"}},
    }))
    good = load_assist_manifest(cfg)
    assert good["available_kinds"] == ["classify"]
    assert "reason" not in good["tasks"]
    path.write_text(json.dumps({"schema_version": 1, "installed": [],
                                "qualifications": [], "host_results": [],
                                "tasks": {"classify": {"state": "green"}}}))
    invalidated = load_assist_manifest(cfg)
    assert invalidated["available_kinds"] == []
    assert invalidated["tasks"]["classify"]["state"] == "grey"


def test_invalid_or_oversized_snapshot_does_not_promote_models(tmp_path):
    from local_ai_hub.model_capability_matrix import load_assist_manifest

    cfg = {"server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    path.write_text("{bad")
    assert load_assist_manifest(cfg)["available_kinds"] == []
    path.write_text("x" * (1024 * 1024 + 1))
    assert load_assist_manifest(cfg)["available_kinds"] == []
