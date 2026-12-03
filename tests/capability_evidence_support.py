"""Synthetic v2 evidence for decision tests, never a shipped qualification."""
from __future__ import annotations

import threading

_GENERATION_EVIDENCE_LOCK = threading.Lock()


def config():
    return {"_capability_host_id": "test-host", "_hardware": {
        "profile": "cpu", "platform": "test", "os": "test", "arch": "x86_64",
        "cpu": {"name": "test-cpu", "logical_cores": 8}, "gpus": [], "npus": [],
        "ram": {"total_gb": 32},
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
        "domain": "general", "modality": "text", "passed": True,
        "critical_failures": 0, "case_count": 40, "group_count": 4,
        "case_ids": [f"heldout-{i}" for i in range(40)],
        "evaluation_kind": "held_out", "operator_reviewed": True,
        "metrics": {"case_count": 40, "grounded_rate": 1.0, "schema_pass_rate": 1.0,
                    "abstention_accuracy": 1.0, "hallucinated_path_rate": 0.0,
                    "false_positive_rate": 0.0},
        "max_input_tokens": 2048, "max_output_tokens": 256,
        "max_context_tokens": 8192, "max_labels": 6,
    }


def perf():
    from local_ai_hub.model_capability_matrix import current_hardware_fingerprint

    return {
        "model": "small:1.5b", **identity(), "host_id": "test-host", "device": "cpu",
        "hardware_fingerprint": current_hardware_fingerprint(config()),
        "device_kind": "cpu", "runtime_version": "test-runtime.1", "measured": True,
        "measurement_kind": "live", "sample_count": 40, "load_state": "cold",
        "concurrency": 1, "max_input_tokens": 2048, "max_output_tokens": 256,
        "max_context_tokens": 8192, "p95_total_ms": 1800,
        "peak_memory_bytes": 987654321, "memory_budget_bytes": 2_000_000_000,
    }


def evidence():
    return {"schema_version": 2, "installed": [model()],
            "qualifications": [receipt()], "host_results": [perf()]}


def write_generation_evidence(config, *, model_name, source, system, payload, modality=None,
                              recipe_version="direct-v1", max_output_tokens=None, route=None):
    """Write exact synthetic v2 evidence for one final generation envelope."""
    import hashlib
    import json
    from pathlib import Path
    from local_ai_hub.model_capability_matrix import (
        current_hardware_fingerprint,
        current_host_identity,
        execution_settings_identity,
    )
    from local_ai_hub.planner import generation_task

    task = generation_task(source, route if isinstance(route, dict) else {})
    modality = modality or task.modality
    path = Path(config["server"]["state_dir"]) / "model-capability-evidence.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = evidence()
    config.setdefault("_capability_host_id", "test-host")
    hardware = globals()["config"]()["_hardware"]
    supplied_hardware = config.get("_hardware")
    if isinstance(supplied_hardware, dict):
        hardware |= supplied_hardware
    config["_hardware"] = hardware
    qualified_payload = dict(payload)
    qualified_payload["options"] = dict(payload.get("options", {})) | {"num_gpu": 0, "num_thread": 1}
    requested_output = qualified_payload["options"].get("num_predict")
    output_limit = (max_output_tokens if type(max_output_tokens) is int and max_output_tokens > 0
                    else min(8192, requested_output if type(requested_output) is int and requested_output > 0 else 8192))
    execution_identity = globals()["identity"]()
    requested_contract = route.get("prompt_contract") if isinstance(route, dict) else None
    execution_identity["prompt_contract"] = str(requested_contract or hashlib.sha256(system.encode("utf-8")).hexdigest())
    execution_identity["execution_settings_hash"] = execution_settings_identity(qualified_payload)
    execution_identity["recipe_version"] = recipe_version
    installed = rows["installed"][0] | execution_identity | {
        "model": model_name, "max_context_tokens": 65536,
        "provider_max_context_tokens": 65536,
    }
    qualification = rows["qualifications"][0] | execution_identity | {
        "model": model_name, "task_kind": task.task_kind, "purpose": task.purpose,
        "language": task.language, "domain": task.domain, "modality": modality,
        "max_input_tokens": 56000, "max_output_tokens": output_limit,
        "max_context_tokens": 65536,
    }
    qualification["execution_parameters"] = {"options": qualified_payload["options"]}
    if modality == "vision":
        qualification["max_images"] = 8
    host = rows["host_results"][0] | execution_identity | {
        "model": model_name, "max_context_tokens": 65536, "max_output_tokens": output_limit,
    }
    host_id = current_host_identity(config)
    for row in (installed, qualification, host):
        row["host_id"] = host_id
    host["hardware_fingerprint"] = current_hardware_fingerprint(config)
    host.update(max_input_tokens=56000, max_images=8, p95_total_ms=1)
    with _GENERATION_EVIDENCE_LOCK:
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
            if current.get("schema_version") != 2:
                current = {"schema_version": 2, "installed": [], "qualifications": [], "host_results": []}
        except (OSError, ValueError):
            current = {"schema_version": 2, "installed": [], "qualifications": [], "host_results": []}
        for key, row in (("installed", installed), ("qualifications", qualification), ("host_results", host)):
            rows_now = current.setdefault(key, [])
            identity_key = (row.get("model"), row.get("execution_settings_hash"), row.get("prompt_contract"),
                            row.get("task_kind"), row.get("purpose"))
            rows_now[:] = [existing for existing in rows_now if
                           (existing.get("model"), existing.get("execution_settings_hash"), existing.get("prompt_contract"),
                            existing.get("task_kind"), existing.get("purpose")) != identity_key]
            rows_now.append(row)
        path.write_text(json.dumps(current), encoding="utf-8")
    return path


def execution_manifest_for_operations(operations):
    from local_ai_hub.model_capability_matrix import TASK_ACTIONS, resolve_execution_manifest

    operations = tuple(dict.fromkeys(operations))
    qualifications = []
    for tool, action in operations:
        kind = next(kind for kind, operations in TASK_ACTIONS.items()
                    if (tool, action) in operations)
        modality = {"vision": "vision", "transcription": "audio"}.get(kind, "text")
        qualification = receipt() | {
            "task_kind": kind, "purpose": f"{tool}.{action}", "modality": modality,
        }
        if kind == "vision":
            qualification["max_images"] = 1
        elif kind == "transcription":
            qualification["max_audio_seconds"] = 1
        qualifications.append(qualification)

    host = perf() | {"max_images": 1, "max_audio_seconds": 1}
    manifest = resolve_execution_manifest(
        config(), installed=[model()], qualifications=qualifications, host_results=[host],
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


def qualify_service_generation(service):
    """Install exact synthetic admission evidence for each real service payload."""
    from copy import deepcopy
    from threading import local

    active = local()
    original_generate = service._generate
    original_apply_payload = service.model_policy.apply_payload

    def generate(model, prompt, system, max_tokens, temperature, **kwargs):
        active.source = str(kwargs.get("source", "delegate"))
        active.format = kwargs.get("format")
        try:
            return original_generate(model, prompt, system, max_tokens, temperature, **kwargs)
        finally:
            active.source = ""
            active.format = None

    def apply_payload(model, payload, *args, **kwargs):
        actual, profile = original_apply_payload(model, payload, *args, **kwargs)
        source = getattr(active, "source", "")
        if source:
            actual = deepcopy(actual)
            actual["options"] = dict(actual.get("options", {})) | {"num_gpu": 0, "num_thread": 1}
            if getattr(active, "format", None) is not None:
                actual["format"] = active.format
            write_generation_evidence(
                service.config,
                model_name=model,
                source=source,
                system=str(actual.get("system", "")),
                payload=actual,
            )
        return actual, profile

    service._generate = generate
    service.model_policy.apply_payload = apply_payload
    runtime = service.runtime
    runtime.model_digest = lambda _model: "a" * 64
    runtime.execution_identity = lambda _model, **_kwargs: {
        "model_digest": "a" * 64, "provider": "ollama", "quantization": "Q4_K_M",
        "tokenizer_digest": "b" * 64, "template_digest": "c" * 64,
        "runtime_version": "test-runtime.1", "device": "cpu", "device_kind": "cpu",
    }
    return service
