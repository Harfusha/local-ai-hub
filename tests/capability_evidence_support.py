"""Synthetic v2 evidence for decision tests, never a shipped qualification."""
from __future__ import annotations


def config():
    return {"_capability_host_id": "test-host", "_hardware": {"profile": "cpu"}}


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
    return {
        "model": "small:1.5b", **identity(), "host_id": "test-host", "device": "cpu",
        "device_kind": "cpu", "runtime_version": "test-runtime.1", "measured": True,
        "measurement_kind": "live", "sample_count": 40, "load_state": "cold",
        "concurrency": 1, "max_input_tokens": 2048, "max_output_tokens": 256,
        "max_context_tokens": 8192, "p95_total_ms": 1800,
        "peak_memory_bytes": 987654321, "memory_budget_bytes": 2_000_000_000,
    }


def evidence():
    return {"schema_version": 2, "installed": [model()],
            "qualifications": [receipt()], "host_results": [perf()]}
