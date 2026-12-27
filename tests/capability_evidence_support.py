"""Synthetic v2 evidence for decision tests, never a shipped qualification."""
from __future__ import annotations


def config(profile="cpu", **extra):
    return {**extra, "_capability_host_id": "test-host", "_hardware": {
        "profile": profile, "platform": "Windows", "os": "windows", "arch": "amd64",
        "cpu": {"name": "Test CPU", "logical_cores": 8}, "ram": {"total_gb": 16},
        "gpus": [], "npus": [],
    }}


def identity():
    return {
        "model_digest": "a" * 64, "provider": "ollama", "quantization": "Q4_K_M",
        "tokenizer_digest": "b" * 64, "template_digest": "c" * 64,
        "prompt_contract": "bounded-assist-v2", "recipe_version": "direct-v1",
        "stop_contract": "bounded-json-abstention-v1", "execution_settings_hash": "d" * 64,
    }


def model():
    return {
        "model": "small:1.5b", **identity(), "installed": True,
        "identity_verified": True, "backend_compatible": True,
        "backend_ready": True, "max_context_tokens": 8192,
        "provider_max_context_tokens": 8192, "context_reserve_tokens": 256,
        "host_id": "test-host", "device": "cpu", "runtime_version": "test-runtime.1",
        "size_bytes": 500_000_000,
    }


def receipt():
    return {
        "model": "small:1.5b", **identity(), "receipt_id": "reviewed-case-set",
        "suite_version": "1", "dataset_hash": "dataset-1", "run_id": "eval-1",
        "evaluator_id": "test-reviewer", "evidence_artifact_id": "test-only-artifact",
        "task_kind": "classify", "purpose": "log_level", "language": "en",
        "domain": "general", "modality": "text", "output_schema_id": "bounded_assist.classify.v1", "passed": True,
        "critical_failures": 0, "case_count": 40, "group_count": 4,
        "case_ids": [f"heldout-{i}" for i in range(40)],
        "evaluation_kind": "held_out", "operator_reviewed": True,
        "metrics": {"case_count": 40, "grounded_rate": 1.0, "schema_pass_rate": 1.0,
                    "abstention_accuracy": 1.0, "hallucinated_path_rate": 0.0,
                    "false_positive_rate": 0.0},
        "max_input_tokens": 2048, "max_output_tokens": 256,
        "max_context_tokens": 8192, "max_labels": 6,
    }


def perf(*, hardware_config=None):
    from local_ai_hub.model_capability_matrix import current_hardware_fingerprint

    return {
        "model": "small:1.5b", **identity(), "host_id": "test-host", "device": "cpu",
        "hardware_fingerprint": current_hardware_fingerprint(config() if hardware_config is None else hardware_config),
        "device_kind": "cpu", "runtime_version": "test-runtime.1", "measured": True,
        "measurement_kind": "live", "sample_count": 40, "load_state": "cold",
        "concurrency": 1, "max_input_tokens": 2048, "max_output_tokens": 256,
        "max_context_tokens": 8192, "p95_total_ms": 1800, "latency_budget_ms": 2400,
        "peak_memory_bytes": 987654321, "memory_budget_bytes": 2_000_000_000,
        "task_kind": "classify", "purpose": "log_level", "language": "en",
        "output_schema_id": "bounded_assist.classify.v1", "receipt_id": "reviewed-case-set",
    }


def evidence(*, hardware_config=None):
    return {"schema_version": 2, "installed": [model()],
            "qualifications": [receipt()], "host_results": [perf(hardware_config=hardware_config)]}


def sync_host_result_task_identity(records):
    qualification = records["qualifications"][0]
    records["host_results"][0].update(
        task_kind=qualification["task_kind"], purpose=qualification["purpose"],
        language=qualification["language"], output_schema_id=qualification["output_schema_id"],
        receipt_id=qualification["receipt_id"],
    )


def execution_manifest_for_operations(operations):
    from local_ai_hub.model_capability_matrix import ASSIST_OUTPUT_SCHEMAS, TASK_ACTIONS, resolve_execution_manifest

    operations = tuple(dict.fromkeys(operations))
    qualifications = []
    for tool, action in operations:
        kind = next(kind for kind, operations in TASK_ACTIONS.items()
                    if (tool, action) in operations)
        modality = {"vision": "vision", "transcription": "audio"}.get(kind, "text")
        qualification = receipt() | {
            "task_kind": kind, "purpose": f"{tool}.{action}", "modality": modality,
            "output_schema_id": ASSIST_OUTPUT_SCHEMAS.get(kind, f"test.{kind}.v1"),
        }
        if kind == "vision":
            qualification["max_images"] = 1
        elif kind == "transcription":
            qualification["max_audio_seconds"] = 1
        qualifications.append(qualification)

    hosts = [perf() | {
        "task_kind": row["task_kind"], "purpose": row["purpose"],
        "language": row["language"], "output_schema_id": row["output_schema_id"],
        "receipt_id": row["receipt_id"], "max_images": 1, "max_audio_seconds": 1,
    } for row in qualifications]
    manifest = resolve_execution_manifest(
        config(), installed=[model()], qualifications=qualifications, host_results=hosts,
    )
    missing = [
        (tool, action) for tool, action in operations
        if not any(route.get("purpose") == f"{tool}.{action}"
                   for task in manifest["tasks"].values() for route in task["routes"])
    ]
    if missing:
        raise AssertionError(f"Synthetic qualified task routes unavailable: {missing}")
    return manifest


def execution_manifest_for_task_actions(actions):
    return execution_manifest_for_operations(("local_ai_task", action) for action in actions)


def run_vision_scheduler_inline(scheduler):
    """Execute scheduled vision work inline in service contract tests."""
    scheduler.submit.side_effect = lambda _model, *, execute, **_kwargs: execute()


def configured_complex_text_features():
    """Configured balanced dispatch fixture; no model evaluation or readiness claim."""
    from local_ai_hub.features import FeatureSet

    features = FeatureSet({
        "features": {"tasks": True, "local_models": True},
        "hardware": {"profile": "balanced"},
        "_hardware": {"profile": "balanced", "inventory_deferred": True},
        "ollama": {"enabled": True},
        "models": {"fast_code": "fixture:3b", "general": "fixture:3b"},
    })
    assert features.tasks and features.complex_text_enabled
    return features
