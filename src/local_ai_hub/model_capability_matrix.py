"""Evidence-based eligibility for bounded local semantic assistance.

This module never runs inference, pulls weights, or probes hardware.  It combines
explicit installed-model identity, reproducible task evaluation and measured
host performance.  Missing evidence is unknown, not a model-size guess.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Mapping, Sequence
from typing import Any

from .host_identity import host_fingerprint as host_instance_fingerprint

import platform

from .model_policy import ModelExecutionPolicy

from .model_quality import quality_floor_failures

from .operation_contracts import CAPABILITY_REGISTRY

ASSIST_KINDS = ("classify", "extract", "summarize")
CODE_GENERATION_ACTIONS = ("complete_code", "generate_tests", "scaffold", "speculative_draft")
CODE_GENERATION_PURPOSES = {action: f"code_generation.{action}.v1" for action in CODE_GENERATION_ACTIONS}
CODE_GENERATION_PROMPT_CONTRACTS = {
    "complete_code": "code_generation.complete_code.fim.v1",
    "generate_tests": "code_generation.generate_tests.unit_tests.v1",
    "scaffold": "code_generation.scaffold.source.v1",
    "speculative_draft": "code_generation.speculative_draft.candidate.v1",
    "speculative_draft_tier1": "code_generation.speculative_draft.tier1.v1",
    "speculative_draft_tier3": "code_generation.speculative_draft.tier3.v1",
}
CODE_GENERATION_OUTPUT_SCHEMAS = {
    "complete_code": "code_generation.completion_text.v1",
    "generate_tests": "code_generation.unit_test_source.v1",
    "scaffold": "code_generation.source_text.v1",
    "speculative_draft": "code_generation.candidate_text.v1",
}
ASSIST_OUTPUT_SCHEMAS = {
    "classify": "bounded_assist.classify.v1",
    "extract": "bounded_assist.extract.v1",
    "summarize": "bounded_assist.summarize.v1",
}
SEMANTIC_PURPOSES = {
    "reason": "semantic.reason.v1",
    "review": "semantic.review.v1",
    "second_opinion": "semantic.second_opinion.v1",
    "explore": "semantic.explore.v1",
    "compress": "semantic.compress.v1",
    "review_diff": "semantic.review_diff.v1",
    "repo_solve": "semantic.repo_solve.v1",
    "repo_delegate": "semantic.repo_delegate.v1",
    "delegate_code": "semantic.delegate.code.v1",
    "delegate_review": "semantic.delegate.review.v1",
    "delegate_reasoning": "semantic.delegate.reasoning.v1",
    "delegate_general": "semantic.delegate.general.v1",
    "context_relevance": "semantic.context_relevance.v1",
    "critic": "semantic.critic.v1",
    "conversation": "semantic.conversation.v1",
    "profile_delegate": "semantic.profile_delegate.v1",
}
SEMANTIC_OUTPUT_SCHEMAS = {
    action: f"{purpose.rsplit('.', 1)[0]}.output.v1"
    for action, purpose in SEMANTIC_PURPOSES.items()
}
SEMANTIC_PROMPT_CONTRACTS = {
    action: f"{purpose}.prompt.v1"
    for action, purpose in SEMANTIC_PURPOSES.items()
}
SEMANTIC_TOOL_ACTIONS = {
    "local_ai_task": {
        "delegate": "delegate_general", "explore": "explore", "reason": "reason",
        "review": "review", "second_opinion": "second_opinion",
    },
    "local_ai_repo": {"delegate": "repo_delegate", "solve": "repo_solve"},
}
VISION_PURPOSES = {
    "describe": "vision.describe.v1",
    "fix": "vision.fix.v1",
    "review": "vision.review.v1",
    "compare": "vision.compare.v1",
}
VISION_OUTPUT_SCHEMAS = {purpose: f"{purpose.rsplit('.', 1)[0]}.output.v1" for purpose in VISION_PURPOSES.values()}
VISION_PROMPT_CONTRACTS = {purpose: f"{purpose}.prompt.v1" for purpose in VISION_PURPOSES.values()}
REPOSITORY_SEARCH_PURPOSE = "repository_search.v1"
ASSIST_PROMPT_CONTRACT_ID = "bounded_assist.prompt.v1"
RERANKER_PURPOSE = "rag_search.reranking.v1"
RERANKER_EVALUATION_ID = "rag_reranker.source_anchored.v1"
EVIDENCE_SCHEMA_VERSION = 2
_MIN_EVALUATED_CASES = 20
_RECEIPT_FIELDS = ("receipt_id", "model_digest", "suite_version", "dataset_hash", "run_id", "evaluator_id")
_SERVING_BACKEND_DIGEST_PIN_SUPPORTED = False
_TRANSCRIPTION_ARTIFACT_PIN_SUPPORTED = False
TRANSCRIPTION_PURPOSE = "transcription.transcribe.v1"
TRANSCRIPTION_OUTPUT_SCHEMA = "transcription.transcript.v1"
TRANSCRIPTION_PROMPT_CONTRACT = "transcription.asr.v1"
EMBEDDING_RETRIEVAL_PURPOSES = {
    "query": "embedding_retrieval.query.v1",
    "document": "embedding_retrieval.document.v1",
}



SCHEMA_VERSION = 2

AUXILIARY_KINDS = ("embedding", "reranking", "laya_advice")

_AUXILIARY_COUNT = {"embedding": "items", "reranking": "candidates", "laya_advice": "payload_bytes"}

_CAPABILITY_KINDS = {
    "semantic_analysis": "task.semantic_analysis",
    "repository_review": "repo.diff_review",
    "cross_file_design": "repo.solve",
    "code_generation": "task.code_generation",
    "vision": "task.vision",
    "automation": "task.automation",
    "reranking": "retrieval.reranking",
    "bounded_local_work": "work.bounded_submission",
    "search_summaries": "repo.search_summary",
}

TASK_ACTIONS: dict[str, tuple[tuple[str, str], ...]] = {
    kind: tuple(CAPABILITY_REGISTRY[capability]["operations"])
    for kind, capability in _CAPABILITY_KINDS.items()
}

TASK_ACTIONS["semantic_analysis"] = tuple(
    operation for operation in TASK_ACTIONS["semantic_analysis"]
    if operation not in TASK_ACTIONS["repository_review"]
)

# Preserve execution-manifest task kinds from the candidate while keeping the
# PR capability registry as the source for its specialized operations.
TASK_ACTIONS.update({kind: (("local_ai_task", "assist"),) for kind in ASSIST_KINDS})
TASK_ACTIONS.update({
    "compress": (("local_ai_task", "compress"),), "preprocess": (), "embedding": (),
    "laya_advice": (("local_ai_coord", "laya_decision"),),
    "transcription": (("local_ai_task", "transcribe"),),
})

TASK_KINDS = tuple(TASK_ACTIONS)

EXECUTION_IDENTITY_FIELDS = (
    "model_digest", "provider", "quantization", "tokenizer_digest",
    "template_digest", "prompt_contract", "recipe_version", "stop_contract",
    "execution_settings_hash",
)

_MAX_RECORDS = 512

_MAX_EVIDENCE_BYTES = 4 * 1024 * 1024

def _positive_int(value: Any) -> int:
    return value if type(value) is int and value > 0 else 0


def _positive_finite(value: Any) -> float:
    return float(value) if type(value) in (int, float) and math.isfinite(float(value)) and value > 0 else 0.0


def _fresh(record: Mapping[str, Any]) -> bool:
    value = record.get("valid_until")
    if type(value) is not str:
        return False
    try:
        expiry = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return expiry.tzinfo is not None and expiry > datetime.now(timezone.utc)
    except (ValueError, OverflowError):
        return False


def _identity_matches(model: Mapping[str, Any], receipt: Mapping[str, Any]) -> bool:
    return all(
        type(model.get(key)) is str and bool(model[key])
        and receipt.get(key) == model.get(key)
        for key in ("model_digest", "provider", "quantization")
    )


def host_fingerprint(hardware: Mapping[str, Any]) -> str:
    """Bind hardware capabilities to this host, not just another identical machine."""
    cpu = hardware.get("cpu")
    ram = hardware.get("ram")
    if not isinstance(cpu, Mapping) or not isinstance(ram, Mapping):
        return ""
    cpu_name = cpu.get("name")
    ram_gb = ram.get("total_gb")
    platform = hardware.get("platform")
    os_name = hardware.get("os")
    arch = hardware.get("arch")
    if (any(type(value) is not str or not value.strip() for value in (platform, os_name, arch, cpu_name))
            or type(ram_gb) not in (int, float) or not math.isfinite(float(ram_gb)) or ram_gb <= 0):
        return ""

    def devices(key: str) -> list[dict[str, Any]]:
        raw = hardware.get(key)
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
            return []
        result = []
        for item in raw:
            if not isinstance(item, Mapping):
                continue
            result.append({name: item.get(name) for name in ("vendor", "name", "vram_mb", "backend", "kind")})
        return sorted(result, key=lambda item: json.dumps(item, sort_keys=True, default=str))

    host_id = host_instance_fingerprint()
    if not host_id:
        return ""
    identity = {
        "host_instance": host_id,
        "platform": platform.strip().lower(), "os": os_name.strip().lower(),
        "arch": arch.strip().lower(), "cpu": " ".join(cpu_name.casefold().split()),
        "logical_cores": _positive_int(cpu.get("logical_cores")),
        "ram_total_gb": round(float(ram_gb), 1), "gpus": devices("gpus"), "npus": devices("npus"),
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _sha256_digest(value: Any) -> bool:
    return type(value) is str and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def _reranker_metrics(record: Mapping[str, Any]) -> tuple[bool, bool]:
    metrics = record.get("retrieval_metrics")
    if not isinstance(metrics, Mapping) or metrics.get("status") != "measured" or metrics.get("k") != 8:
        return False, False
    baseline = metrics.get("baseline")
    candidate = metrics.get("candidate")
    if not isinstance(baseline, Mapping) or not isinstance(candidate, Mapping):
        return False, False
    keys = ("ndcg_at_k", "reciprocal_rank", "recall_at_k")
    values: dict[str, tuple[float, float]] = {}
    for key in keys:
        left, right = baseline.get(key), candidate.get(key)
        if (type(left) not in (int, float) or type(right) not in (int, float)
                or not math.isfinite(float(left)) or not math.isfinite(float(right))
                or not 0 <= float(left) <= 1 or not 0 <= float(right) <= 1):
            return False, False
        values[key] = (float(left), float(right))
    return True, all(candidate_value >= baseline_value for baseline_value, candidate_value in values.values())


def _reranker_cell(config: Mapping[str, Any], installed: Sequence[Mapping[str, Any]],
                   qualifications: Sequence[Mapping[str, Any]],
                   host_results: Sequence[Mapping[str, Any]], current_host: str) -> dict[str, Any]:
    cfg = config if isinstance(config, Mapping) else {}
    features = cfg.get("features", {})
    features = features if isinstance(features, Mapping) else {}
    models = cfg.get("models", {})
    models = models if isinstance(models, Mapping) else {}
    cpu_retrieval = cfg.get("cpu_retrieval", {})
    cpu_retrieval = cpu_retrieval if isinstance(cpu_retrieval, Mapping) else {}
    rag_config = cfg.get("rag", {})
    rag_config = rag_config if isinstance(rag_config, Mapping) else {}
    expected_model = models.get("reranker")
    expected_max_length = _positive_int(cpu_retrieval.get("reranker_max_length")) or 1024
    requested_candidates = min(64, max(16, _positive_int(rag_config.get("rerank_candidates")) or 16))
    # RAG reranking belongs to the RAG route; the unrelated local_ai_task
    # toggle must not revoke its independently qualified capability.
    enabled = features.get("rag", True) is True and features.get("local_models", True) is not False
    if features.get("local_reranking", False) is not True:
        return {"state": "grey", "reason": "disabled_by_operator", "routes": []}
    if type(expected_model) is not str or not expected_model.strip() or not current_host:
        return {"state": "grey", "reason": "host_or_model_identity_unavailable", "routes": []}
    known_models = {
        item.get("model"): item for item in installed
        if isinstance(item, Mapping) and item.get("model") == expected_model
        and item.get("installed") is True and item.get("backend_ready") is True
        and _sha256_digest(item.get("model_digest"))
    }
    matches: list[dict[str, Any]] = []
    incomplete = False
    rejected = False
    for record in qualifications:
        if not isinstance(record, Mapping) or record.get("task_kind") != "rerank":
            continue
        model_name = record.get("model")
        model = known_models.get(model_name) if isinstance(model_name, str) else None
        if model is None or record.get("model_digest") != model.get("model_digest"):
            incomplete = True
            continue
        required_text = ("receipt_id", "suite_version", "dataset_hash", "run_id", "evaluator_id")
        if any(type(record.get(key)) is not str or not record[key].strip() for key in required_text):
            incomplete = True
            continue
        cases = record.get("case_count")
        failures = record.get("critical_failures")
        metrics_valid, metrics_passed = _reranker_metrics(record)
        language_coverage = record.get("language_coverage")
        evidence_shape_valid = (
            record.get("purpose") == RERANKER_PURPOSE
            and record.get("evaluation_id") == RERANKER_EVALUATION_ID
            and record.get("language") == "*" and _sha256_digest(record.get("dataset_hash"))
            and _sha256_digest(record.get("runtime_fingerprint"))
            and isinstance(language_coverage, list) and bool(language_coverage)
            and all(type(language) is str and language.strip() for language in language_coverage)
            and len(set(language_coverage)) == len(language_coverage)
            and record.get("operator_reviewed") is True
            and type(record.get("reviewer_id")) is str and bool(record["reviewer_id"].strip())
            and _fresh(record) and type(cases) is int and cases >= _MIN_EVALUATED_CASES
            and type(failures) is int and failures >= 0 and metrics_valid
        )
        if not evidence_shape_valid:
            incomplete = True
            continue
        if failures > 0 or record.get("passed") is False or not metrics_passed:
            rejected = True
            continue
        if (record.get("passed") is not True
                or _positive_int(record.get("max_candidates")) < requested_candidates
                or _positive_int(record.get("max_length")) != expected_max_length):
            incomplete = True
            continue
        host = next((item for item in host_results if isinstance(item, Mapping)
                     and item.get("model") == model_name
                     and item.get("model_digest") == model.get("model_digest")
                     and item.get("qualification_receipt_id") == record.get("receipt_id")
                     and item.get("host_fingerprint") == current_host
                     and item.get("task_kind") == "rerank"
                     and item.get("purpose") == record.get("purpose")
                     and item.get("dataset_hash") == record.get("dataset_hash")
                     and item.get("evaluation_id") == record.get("evaluation_id")
                     and item.get("runtime_fingerprint") == record.get("runtime_fingerprint")
                     and item.get("max_candidates") == record.get("max_candidates")
                     and item.get("max_length") == record.get("max_length")
                     and item.get("measured") is True and _fresh(item)
                     and type(item.get("backend")) is str and bool(item["backend"].strip())
                     and type(item.get("device")) is str and bool(item["device"].strip())
                     and _positive_finite(item.get("p95_total_ms")) > 0
                     and _positive_int(item.get("peak_memory_bytes")) > 0
                     and _positive_int(item.get("memory_budget_bytes")) > 0
                     and _positive_int(item.get("peak_memory_bytes")) <= _positive_int(item.get("memory_budget_bytes"))), None)
        if host is None:
            incomplete = True
            continue
        matches.append({
            "model": model_name, "model_digest": model["model_digest"],
            "purpose": record["purpose"], "evaluation_id": record["evaluation_id"],
            "runtime_fingerprint": record["runtime_fingerprint"],
            "language_coverage": record["language_coverage"],
            "receipt_id": record["receipt_id"], "dataset_hash": record["dataset_hash"],
            "host_fingerprint": current_host, "backend": host["backend"], "device": host["device"],
            "max_candidates": record["max_candidates"], "max_length": record["max_length"],
            "p95_total_ms": host["p95_total_ms"],
        })
    if not enabled:
        return {"state": "red", "reason": "tasks_disabled", "routes": []}
    if matches:
        matches.sort(key=lambda route: (float(route["p95_total_ms"]), route["model"], route["receipt_id"]))
        return {"state": "green", "reason": "qualified_and_measured", "routes": matches}
    if incomplete:
        return {"state": "grey", "reason": "insufficient_or_stale_retrieval_evidence", "routes": []}
    if rejected:
        return {"state": "red", "reason": "retrieval_evaluation_failed", "routes": []}
    return {"state": "grey", "reason": "insufficient_or_stale_retrieval_evidence" if incomplete else "no_retrieval_qualification", "routes": []}


def _receipt_qualified(receipt: Mapping[str, Any], task_kind: str) -> bool:
    if any(type(receipt.get(field)) is not str or not receipt[field].strip() for field in _RECEIPT_FIELDS):
        return False
    return (
        _fresh(receipt) and receipt.get("passed") is True
        and _positive_int(receipt.get("case_count")) >= _MIN_EVALUATED_CASES
        and type(receipt.get("critical_failures")) is int and receipt["critical_failures"] == 0
        and _positive_int(receipt.get("max_input_tokens")) > 0
        and _positive_int(receipt.get("max_output_tokens")) > 0
        and _positive_int(receipt.get("max_context_tokens")) > 0
        and type(receipt.get("purpose")) is str and bool(receipt["purpose"].strip())
        and type(receipt.get("language")) is str and bool(receipt["language"].strip())
        and receipt.get("output_schema_id") == ASSIST_OUTPUT_SCHEMAS.get(task_kind)
        and receipt.get("prompt_contract_id") == ASSIST_PROMPT_CONTRACT_ID
    )


def _measured_host_eligible(host: Mapping[str, Any], model: Mapping[str, Any],
                            receipt: Mapping[str, Any], expected_host: str) -> bool:
    if host.get("measured") is not True or not _fresh(host):
        return False
    if not _identity_matches(model, host):
        return False
    if not expected_host or host.get("host_fingerprint") != expected_host:
        return False
    if host.get("output_schema_id") != receipt.get("output_schema_id"):
        return False
    if host.get("prompt_contract_id") != receipt.get("prompt_contract_id"):
        return False
    if any(host.get(key) != receipt.get(key) for key in ("task_kind", "purpose", "language")):
        return False
    if host.get("qualification_receipt_id") != receipt.get("receipt_id"):
        return False
    if _positive_int(host.get("max_context_tokens")) < _positive_int(receipt.get("max_context_tokens")):
        return False
    if type(host.get("device")) is not str or not host["device"].strip():
        return False
    if host.get("backend_ready") is not True:
        return False
    if _positive_int(host.get("max_input_tokens")) < _positive_int(receipt.get("max_input_tokens")):
        return False
    if _positive_int(host.get("max_output_tokens")) < _positive_int(receipt.get("max_output_tokens")):
        return False
    if _positive_finite(host.get("p95_total_ms")) <= 0:
        return False
    if _positive_int(host.get("peak_memory_bytes")) <= 0:
        return False
    memory_limit = _positive_int(host.get("memory_budget_bytes"))
    if not memory_limit or _positive_int(host["peak_memory_bytes"]) > memory_limit:
        return False
    return True


def _semantic_receipt_qualified(record: Mapping[str, Any], task_kind: str) -> bool:
    purpose = SEMANTIC_PURPOSES.get(task_kind)
    if purpose is None:
        return False
    return (
        all(type(record.get(key)) is str and record[key].strip() for key in _RECEIPT_FIELDS)
        and _fresh(record)
        and record.get("task_kind") == task_kind
        and record.get("purpose") == purpose
        and record.get("language") == "*"
        and record.get("output_schema_id") == SEMANTIC_OUTPUT_SCHEMAS[task_kind]
        and record.get("prompt_contract_id") == SEMANTIC_PROMPT_CONTRACTS[task_kind]
        and _sha256_digest(record.get("dataset_hash"))
        and _sha256_digest(record.get("runtime_fingerprint"))
        and record.get("passed") is True
        and type(record.get("case_count")) is int and record["case_count"] >= _MIN_EVALUATED_CASES
        and type(record.get("critical_failures")) is int and record["critical_failures"] == 0
        and _positive_int(record.get("max_input_tokens")) > 0
        and _positive_int(record.get("max_output_tokens")) > 0
        and _positive_int(record.get("max_context_tokens")) >= (
            _positive_int(record.get("max_input_tokens")) + _positive_int(record.get("max_output_tokens"))
        )
    )


def _semantic_cell(config: Mapping[str, Any], installed: Sequence[Mapping[str, Any]],
                   qualifications: Sequence[Mapping[str, Any]],
                   host_results: Sequence[Mapping[str, Any]], current_host: str) -> dict[str, Any]:
    features = config.get("features", {})
    features = features if isinstance(features, Mapping) else {}
    if features.get("tasks", True) is not True or features.get("local_models", True) is not True:
        return {"state": "red", "reason": "tasks_disabled", "routes": []}
    if features.get("local_semantic_analysis") is not True:
        return {"state": "grey", "reason": "disabled_by_operator", "routes": []}
    if not current_host:
        return {"state": "grey", "reason": "host_identity_unavailable", "routes": []}

    known_models = {
        item.get("model"): item for item in installed
        if isinstance(item, Mapping) and item.get("installed") is True
        and item.get("backend_ready") is True and _sha256_digest(item.get("model_digest"))
    }
    routes: list[dict[str, Any]] = []
    incomplete = False
    rejected = False
    digest_pin_blocked = False
    for record in qualifications:
        if not isinstance(record, Mapping):
            continue
        task_kind = record.get("task_kind")
        if task_kind not in SEMANTIC_PURPOSES:
            continue
        model_name = record.get("model")
        model = known_models.get(model_name) if isinstance(model_name, str) else None
        if model is None or not _identity_matches(model, record):
            incomplete = True
            continue
        if not _semantic_receipt_qualified(record, task_kind):
            rejected |= record.get("passed") is False or record.get("critical_failures", 0) not in (0, None)
            incomplete |= not rejected
            continue
        host = next((item for item in host_results if isinstance(item, Mapping)
                     and item.get("model") == model_name
                     and item.get("task_kind") == task_kind
                     and item.get("purpose") == record.get("purpose")
                     and item.get("qualification_receipt_id") == record.get("receipt_id")
                     and item.get("dataset_hash") == record.get("dataset_hash")
                     and item.get("runtime_fingerprint") == record.get("runtime_fingerprint")
                     and _measured_host_eligible(item, model, record, current_host)), None)
        if host is None:
            incomplete = True
            continue
        if not _SERVING_BACKEND_DIGEST_PIN_SUPPORTED:
            digest_pin_blocked = True
            continue
        routes.append({
            "action": task_kind, "model": model_name, "model_digest": model["model_digest"],
            "provider": model["provider"], "quantization": model["quantization"],
            "purpose": record["purpose"], "language": record["language"],
            "output_schema_id": record["output_schema_id"],
            "prompt_contract_id": record["prompt_contract_id"],
            "limits": {key: record[key] for key in (
                "max_input_tokens", "max_output_tokens", "max_context_tokens",
            )},
            "receipt_id": record["receipt_id"], "host_fingerprint": current_host,
            "device": host["device"], "p95_total_ms": host["p95_total_ms"],
        })
    if routes:
        routes.sort(key=lambda route: (route["purpose"], route["model"], route["receipt_id"]))
        return {"state": "green", "reason": "qualified_and_measured", "routes": routes}
    if digest_pin_blocked:
        return {"state": "grey", "reason": "backend_digest_pin_unavailable", "routes": []}
    if rejected:
        return {"state": "red", "reason": "semantic_evaluation_failed", "routes": []}
    return {"state": "grey", "reason": "insufficient_or_stale_semantic_evidence" if incomplete else "no_semantic_task_evidence", "routes": []}


def _vision_cell(config: Mapping[str, Any], installed: Sequence[Mapping[str, Any]],
                 qualifications: Sequence[Mapping[str, Any]],
                 host_results: Sequence[Mapping[str, Any]], current_host: str) -> dict[str, Any]:
    features = config.get("features", {})
    features = features if isinstance(features, Mapping) else {}
    models_cfg = config.get("models", {})
    models_cfg = models_cfg if isinstance(models_cfg, Mapping) else {}
    if features.get("tasks", True) is not True or features.get("local_models", True) is not True:
        return {"state": "red", "reason": "tasks_disabled", "routes": []}
    if features.get("vision", True) is not True or features.get("local_vision") is not True:
        return {"state": "grey", "reason": "disabled_by_operator", "routes": []}
    expected_model = models_cfg.get("vision")
    if type(expected_model) is not str or not expected_model.strip() or not current_host:
        return {"state": "grey", "reason": "host_or_model_identity_unavailable", "routes": []}
    known_models = {
        item.get("model"): item for item in installed
        if isinstance(item, Mapping) and item.get("model") == expected_model
        and item.get("installed") is True and item.get("backend_ready") is True
        and _sha256_digest(item.get("model_digest"))
    }
    model = known_models.get(expected_model)
    if model is None:
        return {"state": "grey", "reason": "installed_vision_model_evidence_unavailable", "routes": []}
    routes: list[dict[str, Any]] = []
    incomplete = False
    rejected = False
    digest_pin_blocked = False
    for record in qualifications:
        if not isinstance(record, Mapping) or record.get("task_kind") != "vision":
            continue
        purpose = record.get("purpose")
        if purpose not in VISION_PURPOSES.values():
            continue
        valid = (
            all(type(record.get(key)) is str and record[key].strip() for key in _RECEIPT_FIELDS)
            and _fresh(record) and record.get("passed") is True
            and record.get("model") == expected_model and _identity_matches(model, record)
            and record.get("output_schema_id") == VISION_OUTPUT_SCHEMAS[purpose]
            and record.get("prompt_contract_id") == VISION_PROMPT_CONTRACTS[purpose]
            and _sha256_digest(record.get("dataset_hash"))
            and _sha256_digest(record.get("runtime_fingerprint"))
            and type(record.get("case_count")) is int and record["case_count"] >= _MIN_EVALUATED_CASES
            and type(record.get("critical_failures")) is int and record["critical_failures"] == 0
            and _positive_int(record.get("max_input_tokens")) > 0
            and _positive_int(record.get("max_output_tokens")) > 0
            and _positive_int(record.get("max_context_tokens")) >= (
                _positive_int(record.get("max_input_tokens")) + _positive_int(record.get("max_output_tokens"))
            )
        )
        if not valid:
            rejected |= record.get("passed") is False or record.get("critical_failures", 0) not in (0, None)
            incomplete |= not rejected
            continue
        host = next((item for item in host_results if isinstance(item, Mapping)
                     and item.get("model") == expected_model and item.get("task_kind") == "vision"
                     and item.get("purpose") == purpose
                     and item.get("qualification_receipt_id") == record.get("receipt_id")
                     and item.get("dataset_hash") == record.get("dataset_hash")
                     and item.get("runtime_fingerprint") == record.get("runtime_fingerprint")
                     and _measured_host_eligible(item, model, record, current_host)), None)
        if host is None:
            incomplete = True
            continue
        if not _SERVING_BACKEND_DIGEST_PIN_SUPPORTED:
            digest_pin_blocked = True
            continue
        operation = next(key for key, value in VISION_PURPOSES.items() if value == purpose)
        routes.append({
            "action": operation, "model": expected_model, "model_digest": model["model_digest"],
            "provider": model["provider"], "quantization": model["quantization"],
            "purpose": purpose, "output_schema_id": record["output_schema_id"],
            "prompt_contract_id": record["prompt_contract_id"],
            "limits": {key: record[key] for key in ("max_input_tokens", "max_output_tokens", "max_context_tokens")},
            "receipt_id": record["receipt_id"], "host_fingerprint": current_host,
            "device": host["device"], "p95_total_ms": host["p95_total_ms"],
        })
    if routes:
        routes.sort(key=lambda route: (route["purpose"], route["model"], route["receipt_id"]))
        return {"state": "green", "reason": "qualified_and_measured", "routes": routes}
    if digest_pin_blocked:
        return {"state": "grey", "reason": "backend_digest_pin_unavailable", "routes": []}
    if rejected:
        return {"state": "red", "reason": "vision_evaluation_failed", "routes": []}
    return {"state": "grey", "reason": "insufficient_or_stale_vision_evidence" if incomplete else "no_vision_task_evidence", "routes": []}


def _transcription_language(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    language = value.strip().casefold()
    if language in {"", "auto"}:
        return "auto"
    return language if re.fullmatch(r"[a-z]{2,3}", language) else None


def _transcription_host_eligible(host: Mapping[str, Any], model: Mapping[str, Any],
                                receipt: Mapping[str, Any], current_host: str) -> bool:
    return (
        _fresh(host) and host.get("measured") is True and host.get("backend_ready") is True
        and all(host.get(key) == model.get(key) for key in ("model", "model_digest", "provider", "quantization"))
        and host.get("host_fingerprint") == current_host
        and host.get("task_kind") == "transcribe"
        and host.get("purpose") == TRANSCRIPTION_PURPOSE
        and host.get("language") == receipt.get("language")
        and host.get("output_schema_id") == receipt.get("output_schema_id")
        and host.get("prompt_contract_id") == receipt.get("prompt_contract_id")
        and host.get("qualification_receipt_id") == receipt.get("receipt_id")
        and host.get("dataset_hash") == receipt.get("dataset_hash")
        and host.get("runtime_fingerprint") == receipt.get("runtime_fingerprint")
        and type(host.get("device")) is str and bool(host.get("device", "").strip())
        and _positive_finite(host.get("p95_total_ms")) > 0
        and _positive_int(host.get("peak_memory_bytes")) > 0
        and _positive_int(host.get("memory_budget_bytes")) >= _positive_int(host.get("peak_memory_bytes"))
    )


def _transcription_cell(config: Mapping[str, Any], installed: Sequence[Mapping[str, Any]],
                        qualifications: Sequence[Mapping[str, Any]],
                        host_results: Sequence[Mapping[str, Any]], current_host: str) -> dict[str, Any]:
    features = config.get("features", {})
    features = features if isinstance(features, Mapping) else {}
    policy = config.get("transcription", {})
    policy = policy if isinstance(policy, Mapping) else {}
    if features.get("tasks", True) is not True:
        return {"state": "red", "reason": "tasks_disabled", "routes": []}
    if features.get("local_models", True) is not True:
        return {"state": "red", "reason": "local_models_disabled", "routes": []}
    if policy.get("enabled", True) is False:
        return {"state": "grey", "reason": "disabled_by_operator", "routes": []}
    if not current_host:
        return {"state": "grey", "reason": "host_identity_unavailable", "routes": []}
    known_models = {
        item.get("model"): item for item in installed
        if isinstance(item, Mapping) and type(item.get("model")) is str and item.get("model")
        and item.get("installed") is True and item.get("backend_ready") is True
        and _sha256_digest(item.get("model_digest"))
    }
    routes: list[dict[str, Any]] = []
    incomplete = False
    rejected = False
    pin_blocked = False
    for record in qualifications:
        if not isinstance(record, Mapping) or record.get("task_kind") != "transcribe":
            continue
        model_name = record.get("model")
        model = known_models.get(model_name) if isinstance(model_name, str) else None
        language = _transcription_language(record.get("language"))
        metrics = record.get("transcription_metrics")
        metrics_valid = (
            isinstance(metrics, Mapping) and metrics.get("status") == "measured"
            and type(metrics.get("reference_words")) is int and metrics["reference_words"] > 0
            and type(metrics.get("word_error_rate")) in (int, float)
            and math.isfinite(float(metrics["word_error_rate"])) and 0 <= float(metrics["word_error_rate"]) <= 1
            and type(metrics.get("max_word_error_rate")) in (int, float)
            and math.isfinite(float(metrics["max_word_error_rate"]))
            and 0 <= float(metrics["max_word_error_rate"]) <= 1
            and float(metrics["word_error_rate"]) <= float(metrics["max_word_error_rate"])
        )
        valid = (
            model is not None and _identity_matches(model, record)
            and all(type(record.get(key)) is str and record[key].strip() for key in _RECEIPT_FIELDS)
            and _fresh(record) and record.get("passed") is True
            and record.get("purpose") == TRANSCRIPTION_PURPOSE
            and language is not None and record.get("language") == language
            and record.get("output_schema_id") == TRANSCRIPTION_OUTPUT_SCHEMA
            and record.get("prompt_contract_id") == TRANSCRIPTION_PROMPT_CONTRACT
            and _sha256_digest(record.get("dataset_hash"))
            and _sha256_digest(record.get("runtime_fingerprint"))
            and type(record.get("case_count")) is int and record["case_count"] >= _MIN_EVALUATED_CASES
            and type(record.get("critical_failures")) is int and record["critical_failures"] == 0
            and record.get("operator_reviewed") is True
            and type(record.get("reviewer_id")) is str and bool(record["reviewer_id"].strip())
            and metrics_valid
        )
        if not valid:
            rejected |= (
                record.get("passed") is False
                or record.get("critical_failures", 0) not in (0, None)
                or not metrics_valid
            )
            incomplete |= not rejected
            continue
        host = next((item for item in host_results if isinstance(item, Mapping)
                     and item.get("model") == model_name
                     and item.get("task_kind") == "transcribe"
                     and item.get("purpose") == TRANSCRIPTION_PURPOSE
                     and item.get("language") == language
                     and _transcription_host_eligible(item, model, record, current_host)), None)
        if host is None:
            incomplete = True
            continue
        if not _TRANSCRIPTION_ARTIFACT_PIN_SUPPORTED:
            pin_blocked = True
            continue
        routes.append({
            "action": "transcribe", "model": model_name, "model_digest": model["model_digest"],
            "provider": model["provider"], "quantization": model["quantization"],
            "purpose": TRANSCRIPTION_PURPOSE, "language": language,
            "output_schema_id": TRANSCRIPTION_OUTPUT_SCHEMA,
            "prompt_contract_id": TRANSCRIPTION_PROMPT_CONTRACT,
            "receipt_id": record["receipt_id"], "host_fingerprint": current_host,
            "device": host["device"], "p95_total_ms": host["p95_total_ms"],
            "word_error_rate": float(metrics["word_error_rate"]),
        })
    if routes:
        routes.sort(key=lambda route: (route["model"], route["language"], route["receipt_id"]))
        return {"state": "green", "reason": "qualified_and_measured", "routes": routes}
    if pin_blocked:
        return {"state": "grey", "reason": "whisper_artifact_pin_unavailable", "routes": []}
    if rejected:
        return {"state": "red", "reason": "transcription_evaluation_failed", "routes": []}
    return {"state": "grey", "reason": "insufficient_or_stale_transcription_evidence" if incomplete else "no_transcription_task_evidence", "routes": []}


def _embedding_retrieval_cell(config: Mapping[str, Any]) -> dict[str, Any]:
    """Keep vector retrieval unavailable until its own task/backend evidence exists.

    Semantic LLM receipts do not qualify query/document embeddings, and current
    serving backends cannot attest that a mutable model tag still names the
    evaluated weights. Lexical FTS remains a separate capability.
    """
    features = config.get("features", {})
    features = features if isinstance(features, Mapping) else {}
    if features.get("rag", True) is not True:
        return {"state": "red", "reason": "rag_disabled", "routes": []}
    if features.get("local_models", True) is not True:
        return {"state": "grey", "reason": "local_models_disabled", "routes": []}
    return {"state": "grey", "reason": "embedding_retrieval_evidence_unavailable", "routes": []}


def _code_generation_cell(config: Mapping[str, Any], installed: Sequence[Mapping[str, Any]],
                          qualifications: Sequence[Mapping[str, Any]],
                          host_results: Sequence[Mapping[str, Any]], current_host: str) -> dict[str, Any]:
    features = config.get("features", {})
    features = features if isinstance(features, Mapping) else {}
    models_cfg = config.get("models", {})
    models_cfg = models_cfg if isinstance(models_cfg, Mapping) else {}
    if features.get("tasks", True) is not True or features.get("local_models", True) is not True:
        return {"state": "red", "reason": "tasks_disabled", "routes": []}
    if features.get("local_code_generation") is not True:
        return {"state": "grey", "reason": "disabled_by_operator", "routes": []}
    if not current_host:
        return {"state": "grey", "reason": "host_identity_unavailable", "routes": []}

    known_models = {
        item.get("model"): item for item in installed
        if isinstance(item, Mapping) and item.get("installed") is True and item.get("backend_ready") is True
        and _sha256_digest(item.get("model_digest"))
    }
    routes: list[dict[str, Any]] = []
    incomplete = False
    rejected = False
    for action in CODE_GENERATION_ACTIONS:
        for record in qualifications:
            if not isinstance(record, Mapping) or record.get("task_kind") != action:
                continue
            prompt_contract_id = record.get("prompt_contract_id")
            if action == "speculative_draft" and prompt_contract_id == CODE_GENERATION_PROMPT_CONTRACTS["speculative_draft_tier1"]:
                model_name = models_cfg.get("draft_code")
            else:
                model_name = models_cfg.get("fast_code")
            model = known_models.get(model_name) if isinstance(model_name, str) else None
            if model is None:
                incomplete = True
                continue
            valid_receipt = (
                all(type(record.get(key)) is str and record[key].strip() for key in _RECEIPT_FIELDS)
                and _fresh(record) and record.get("passed") is True
                and type(record.get("case_count")) is int and record["case_count"] >= _MIN_EVALUATED_CASES
                and type(record.get("critical_failures")) is int and record["critical_failures"] == 0
                and _positive_int(record.get("max_input_tokens")) > 0
                and _positive_int(record.get("max_output_tokens")) > 0
                and _positive_int(record.get("max_context_tokens")) > 0
                and record.get("model") == model_name
                and _identity_matches(model, record)
                and record.get("purpose") == CODE_GENERATION_PURPOSES[action]
                and record.get("language") == "*"
                and record.get("output_schema_id") == CODE_GENERATION_OUTPUT_SCHEMAS[action]
                and prompt_contract_id in tuple(
                    value for key, value in CODE_GENERATION_PROMPT_CONTRACTS.items()
                    if key == action or key.startswith(action + "_")
                )
            )
            if not valid_receipt:
                rejected = record.get("passed") is False or record.get("critical_failures", 0) not in (0, None)
                incomplete = incomplete or not rejected
                continue
            host = next((item for item in host_results if isinstance(item, Mapping)
                         and item.get("model") == model_name
                         and _measured_host_eligible(item, model, record, current_host)), None)
            if host is None:
                incomplete = True
                continue
            routes.append({
                "action": action, "model": model_name, "model_digest": model["model_digest"],
                "provider": model["provider"], "quantization": model["quantization"],
                "purpose": record["purpose"], "language": "*",
                "output_schema_id": record["output_schema_id"],
                "prompt_contract_id": record["prompt_contract_id"],
                "limits": {key: record[key] for key in (
                    "max_input_tokens", "max_output_tokens", "max_context_tokens",
                )},
                "receipt_id": record["receipt_id"], "host_fingerprint": current_host,
                "device": host["device"], "p95_total_ms": host["p95_total_ms"],
            })
    if routes:
        # Current inference adapters send mutable Ollama tags in /api/generate.
        # No supported adapter contract pins the evaluated digest through inference.
        return {"state": "grey", "reason": "backend_digest_pin_unavailable", "routes": []}
    return {
        "state": "red" if rejected else "grey",
        "reason": "evaluation_failed" if rejected else "insufficient_or_stale_code_generation_evidence",
        "routes": [],
    }


def resolve_assist_manifest(
    config: Mapping[str, Any],
    *,
    installed: Sequence[Mapping[str, Any]],
    qualifications: Sequence[Mapping[str, Any]],
    host_results: Sequence[Mapping[str, Any]],
    code_generation_qualifications: Sequence[Mapping[str, Any]] = (),
    code_generation_host_results: Sequence[Mapping[str, Any]] = (),
    semantic_qualifications: Sequence[Mapping[str, Any]] = (),
    semantic_host_results: Sequence[Mapping[str, Any]] = (),
    vision_qualifications: Sequence[Mapping[str, Any]] = (),
    vision_host_results: Sequence[Mapping[str, Any]] = (),
    transcription_qualifications: Sequence[Mapping[str, Any]] = (),
    transcription_host_results: Sequence[Mapping[str, Any]] = (),
    reranker_qualifications: Sequence[Mapping[str, Any]] = (),
    reranker_host_results: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Resolve the installation's eligible bounded-assistance *variants*.

    Every green cell names an actual installed and task-qualified model, a
    specific purpose/language, the enforceable input/output envelope and a host
    measurement.  The caller must enforce these constraints at request time.
    """
    cfg = config if isinstance(config, Mapping) else {}
    features = cfg.get("features", {})
    features = features if isinstance(features, Mapping) else {}
    models_cfg = cfg.get("models", {})
    models_cfg = models_cfg if isinstance(models_cfg, Mapping) else {}
    enabled = features.get("tasks", True) is True and features.get("local_models", True) is not False
    known_models = {
        str(m.get("model")): m for m in installed
        if isinstance(m, Mapping) and type(m.get("model")) is str and m.get("model")
    }
    cells: dict[str, dict[str, Any]] = {}
    hardware = cfg.get("_hardware", {})
    current_host = host_fingerprint(hardware) if isinstance(hardware, Mapping) else ""
    for kind in ASSIST_KINDS:
        matches: list[dict[str, Any]] = []
        incomplete = False
        rejected = False
        for record in qualifications:
            if not isinstance(record, Mapping) or record.get("task_kind") != kind:
                continue
            model_name = record.get("model")
            model = known_models.get(model_name) if isinstance(model_name, str) else None
            if model is None or not _identity_matches(model, record):
                incomplete = True
                continue
            if not _receipt_qualified(record, kind):
                if (type(record.get("critical_failures")) is int and record["critical_failures"] >= 0
                    and (record.get("passed") is False or record["critical_failures"] > 0)) and _receipt_qualified(
                    {**record, "passed": True, "critical_failures": 0}, kind
                ):
                    rejected = True
                else:
                    incomplete = True
                continue
            context = _positive_int(model.get("max_context_tokens"))
            need = _positive_int(record["max_input_tokens"]) + _positive_int(record["max_output_tokens"])
            if context < need or context < _positive_int(record["max_context_tokens"]):
                rejected = True
                continue
            if model.get("backend_ready") is not True or model.get("installed") is not True:
                incomplete = True
                continue
            matched_host = next(
                (h for h in host_results if isinstance(h, Mapping) and
                 h.get("model") == model_name and _measured_host_eligible(h, model, record, current_host)),
                None,
            )
            if matched_host is None:
                incomplete = True
                continue
            limits = {
                "max_input_tokens": record["max_input_tokens"],
                "max_output_tokens": record["max_output_tokens"],
                "max_context_tokens": min(record["max_context_tokens"], context),
            }
            if kind == "classify":
                limits["max_labels"] = _positive_int(record.get("max_labels"))
                if not limits["max_labels"]:
                    incomplete = True
                    continue
            if kind == "extract":
                limits["max_fields"] = _positive_int(record.get("max_fields"))
                if not limits["max_fields"]:
                    incomplete = True
                    continue
            matches.append({
                "model": model_name, "model_digest": model["model_digest"],
                "provider": model["provider"], "quantization": model["quantization"],
                "purpose": record["purpose"], "language": record["language"],
                "output_schema_id": record["output_schema_id"],
                **({"prompt_contract_id": record["prompt_contract_id"]}
                   if isinstance(record.get("prompt_contract_id"), str) else {}),
                "limits": limits, "receipt_id": record["receipt_id"],
                "host_fingerprint": current_host,
                "device": matched_host["device"], "p95_total_ms": matched_host["p95_total_ms"],
            })
        if not enabled:
            cell = {"state": "red", "reason": "tasks_disabled", "routes": []}
        elif matches:
            matches.sort(key=lambda m: (float(m["p95_total_ms"]), m["model"], m["purpose"], m["language"]))
            # Ollama requests still address mutable tags. Evaluation digests
            # therefore cannot be bound to the weights used by serving.
            cell = ({"state": "grey", "reason": "backend_digest_pin_unavailable", "routes": []}
                    if not _SERVING_BACKEND_DIGEST_PIN_SUPPORTED else
                    {"state": "green", "reason": "qualified_and_measured", "routes": matches})
        elif incomplete:
            cell = {"state": "grey", "reason": "insufficient_or_stale_evidence", "routes": []}
        elif rejected:
            cell = {"state": "red", "reason": "identity_or_qualification_failed", "routes": []}
        else:
            cell = {"state": "grey", "reason": "insufficient_task_evidence", "routes": []}
        cells[kind] = cell
    # Stable identity represents model/qualification/host evidence, not queue
    # pressure or a temporary residency choice.
    reranking = _reranker_cell(
        cfg, installed, reranker_qualifications, reranker_host_results, current_host,
    )
    code_generation = _code_generation_cell(
        cfg, installed, code_generation_qualifications, code_generation_host_results, current_host,
    )
    semantic = _semantic_cell(
        cfg, installed, semantic_qualifications, semantic_host_results, current_host,
    )
    vision = _vision_cell(
        cfg, installed, vision_qualifications, vision_host_results, current_host,
    )
    transcription = _transcription_cell(
        cfg, installed, transcription_qualifications, transcription_host_results, current_host,
    )
    embedding_retrieval = _embedding_retrieval_cell(cfg)
    basis = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "profile": (cfg.get("_hardware", {}) if isinstance(cfg.get("_hardware"), Mapping) else
                    cfg.get("hardware", {})).get("profile", "unknown"),
        "tasks": cells,
        "capabilities": {"reranking": reranking, "code_generation": code_generation,
                         "semantic_analysis": semantic, "vision": vision,
                         "transcription": transcription,
                         "embedding_retrieval": embedding_retrieval},
    }
    encoded = json.dumps(basis, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    execution_manifest = resolve_execution_manifest(
        cfg, installed=installed, qualifications=qualifications, host_results=host_results,
        reranker_qualifications=reranker_qualifications,
        reranker_host_results=reranker_host_results,
    )
    return {
        **basis,
        "generation_id": execution_manifest["generation_id"],
        "capability_generation_id": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
        "available_kinds": [kind for kind in ASSIST_KINDS if cells[kind]["state"] == "green"],
    }


def select_assist_route(
    manifest: Mapping[str, Any], kind: str, *, purpose: str, language: str,
    input_tokens: int, output_tokens: int, variant: str = "", label_count: int = 0,
    field_count: int = 0, prompt_contract_id: str = "",
) -> dict[str, Any] | None:
    """Select from either full execution evidence or the bounded-assist projection."""
    if isinstance(manifest, Mapping) and "host_id" in manifest:
        route = select_task_route(
            manifest, kind, purpose=purpose, language=language,
            input_tokens=input_tokens, output_tokens=output_tokens,
            variant=variant, label_count=label_count, field_count=field_count,
        )
        if route is not None and prompt_contract_id and route.get("prompt_contract_id") != prompt_contract_id:
            return None
        return route
    return _select_bounded_assist_route(
        manifest, kind, purpose=purpose, language=language,
        input_tokens=input_tokens, output_tokens=output_tokens, variant=variant,
        label_count=label_count, field_count=field_count,
        prompt_contract_id=prompt_contract_id,
    )


def select_code_generation_route(
    manifest: Mapping[str, Any], action: str, *, input_tokens: int, output_tokens: int,
    variant: str, model_digest: str, prompt_contract_id: str,
) -> dict[str, Any] | None:
    """Require the current model, exact code-generation prompt, and measured envelope."""
    capabilities = manifest.get("capabilities", {})
    cell = capabilities.get("code_generation") if isinstance(capabilities, Mapping) else None
    if not isinstance(cell, Mapping) or cell.get("state") != "green":
        return None
    if (action not in CODE_GENERATION_ACTIONS or not isinstance(input_tokens, int) or input_tokens < 0
            or not isinstance(output_tokens, int) or output_tokens < 1):
        return None
    for route in cell.get("routes", ()):
        if not isinstance(route, Mapping):
            continue
        limits = route.get("limits", {})
        if not isinstance(limits, Mapping):
            continue
        if (route.get("action") != action or route.get("purpose") != CODE_GENERATION_PURPOSES[action]
                or route.get("model") != variant or route.get("model_digest") != model_digest
                or route.get("output_schema_id") != CODE_GENERATION_OUTPUT_SCHEMAS[action]
                or route.get("prompt_contract_id") != prompt_contract_id):
            continue
        if (input_tokens > _positive_int(limits.get("max_input_tokens"))
                or output_tokens > _positive_int(limits.get("max_output_tokens"))
                or input_tokens + output_tokens > _positive_int(limits.get("max_context_tokens"))):
            continue
        return dict(route)
    return None


def capability_evidence_path(config: Mapping[str, Any]) -> Path | None:
    """Return the one local state file used by explicit qualification/setup."""
    server = config.get("server", {})
    server = server if isinstance(server, Mapping) else {}
    state_dir = server.get("state_dir")
    if type(state_dir) is not str or not state_dir.strip() or "\0" in state_dir:
        return None
    try:
        return Path(state_dir).expanduser() / "model-capability-evidence.json"
    except (OSError, ValueError):
        return None


def load_assist_manifest(config: Mapping[str, Any]) -> dict[str, Any]:
    """Read bounded reviewed evidence, not a pre-computed, writable green flag.

    The file is created through an explicit qualification/setup workflow.  It
    cannot be generated by discovery or an ordinary model request.  Invalid,
    missing or oversized evidence is equivalent to no qualification.
    """
    path = capability_evidence_path(config)
    evidence: dict[str, Any] = {}
    if path is not None:
        try:
            if path.is_file() and path.stat().st_size <= 1024 * 1024:
                obj = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(obj, dict) and obj.get("schema_version") == EVIDENCE_SCHEMA_VERSION:
                    evidence = obj
        except (OSError, ValueError, UnicodeError):
            evidence = {}
    return resolve_assist_manifest(
        config,
        installed=evidence.get("installed", []) if isinstance(evidence.get("installed"), list) else [],
        qualifications=evidence.get("qualifications", []) if isinstance(evidence.get("qualifications"), list) else [],
        host_results=evidence.get("host_results", []) if isinstance(evidence.get("host_results"), list) else [],
        code_generation_qualifications=(evidence.get("code_generation_qualifications", [])
                                        if isinstance(evidence.get("code_generation_qualifications"), list) else []),
        code_generation_host_results=(evidence.get("code_generation_host_results", [])
                                      if isinstance(evidence.get("code_generation_host_results"), list) else []),
        reranker_qualifications=(evidence.get("reranker_qualifications", [])
                                 if isinstance(evidence.get("reranker_qualifications"), list) else []),
        reranker_host_results=(evidence.get("reranker_host_results", [])
                               if isinstance(evidence.get("reranker_host_results"), list) else []),
        semantic_qualifications=(evidence.get("semantic_qualifications", [])
                                 if isinstance(evidence.get("semantic_qualifications"), list) else []),
        semantic_host_results=(evidence.get("semantic_host_results", [])
                               if isinstance(evidence.get("semantic_host_results"), list) else []),
        vision_qualifications=(evidence.get("vision_qualifications", [])
                               if isinstance(evidence.get("vision_qualifications"), list) else []),
        vision_host_results=(evidence.get("vision_host_results", [])
                             if isinstance(evidence.get("vision_host_results"), list) else []),
        transcription_qualifications=(evidence.get("transcription_qualifications", [])
                                      if isinstance(evidence.get("transcription_qualifications"), list) else []),
        transcription_host_results=(evidence.get("transcription_host_results", [])
                                    if isinstance(evidence.get("transcription_host_results"), list) else []),
    )


def select_vision_route(
    manifest: Mapping[str, Any], *, purpose: str, model: str, model_digest: str = "",
) -> dict[str, Any] | None:
    """Select only exact task-purpose/model evidence from a green vision cell."""
    capabilities = manifest.get("capabilities", {})
    cell = capabilities.get("vision") if isinstance(capabilities, Mapping) else None
    if not isinstance(cell, Mapping) or cell.get("state") != "green":
        return None
    if purpose not in VISION_PURPOSES.values() or not isinstance(model, str) or not model:
        return None
    for route in cell.get("routes", ()):
        if not isinstance(route, Mapping):
            continue
        if route.get("purpose") != purpose or route.get("model") != model:
            continue
        digest = route.get("model_digest")
        if not _sha256_digest(digest) or (model_digest and model_digest != digest):
            continue
        if (route.get("output_schema_id") != VISION_OUTPUT_SCHEMAS[purpose]
                or route.get("prompt_contract_id") != VISION_PROMPT_CONTRACTS[purpose]
                or not isinstance(route.get("receipt_id"), str)
                or not route.get("receipt_id")):
            continue
        return dict(route)
    return None


def current_vision_route(config: Mapping[str, Any], *, purpose: str, model: str) -> dict[str, Any] | None:
    """Resolve current host/model evidence, fail-closed on missing serving pin."""
    return select_vision_route(load_assist_manifest(config), purpose=purpose, model=model)


def select_transcription_route(
    manifest: Mapping[str, Any], *, model: str, language: str | None,
    model_digest: str = "",
) -> dict[str, Any] | None:
    """Select task, language and exact model route; never use modality inference."""
    capabilities = manifest.get("capabilities", {})
    cell = capabilities.get("transcription") if isinstance(capabilities, Mapping) else None
    requested_language = _transcription_language("auto" if language is None else language)
    if not isinstance(cell, Mapping) or cell.get("state") != "green":
        return None
    if not isinstance(model, str) or not model or requested_language is None:
        return None
    for route in cell.get("routes", ()):
        if not isinstance(route, Mapping):
            continue
        if (route.get("purpose") != TRANSCRIPTION_PURPOSE or route.get("language") != requested_language
                or route.get("model") != model or route.get("output_schema_id") != TRANSCRIPTION_OUTPUT_SCHEMA
                or route.get("prompt_contract_id") != TRANSCRIPTION_PROMPT_CONTRACT):
            continue
        digest = route.get("model_digest")
        if not _sha256_digest(digest) or (model_digest and model_digest != digest):
            continue
        if not isinstance(route.get("receipt_id"), str) or not route["receipt_id"]:
            continue
        return dict(route)
    return None


def current_transcription_route(
    config: Mapping[str, Any], *, model: str, language: str | None,
) -> dict[str, Any] | None:
    return select_transcription_route(load_assist_manifest(config), model=model, language=language)


def select_embedding_retrieval_route(
    manifest: Mapping[str, Any], *, operation: str, model: str, backend: str,
    device: str, language: str | None = None,
) -> dict[str, Any] | None:
    """Select an exact query/document embedding route from its own evidence cell."""
    capabilities = manifest.get("capabilities", {})
    cell = capabilities.get("embedding_retrieval") if isinstance(capabilities, Mapping) else None
    purpose = EMBEDDING_RETRIEVAL_PURPOSES.get(operation)
    if not isinstance(cell, Mapping) or cell.get("state") != "green" or purpose is None:
        return None
    if not all(type(value) is str and value.strip() for value in (model, backend, device)):
        return None
    if (type(language) is not str or not language.strip() or language != language.strip()
            or language.casefold() in {"*", "auto", "default", "unknown", "unspecified", "none"}):
        return None
    unresolved = {"auto", "default", "unknown", "unspecified", "none"}
    if any(value.strip().casefold() in unresolved for value in (backend, device)):
        return None
    if backend.strip().casefold() == "ollama":
        # Current Ollama embeddings accept mutable model tags and return no
        # digest/device attestation, so configured identity cannot pin inference.
        return None
    for route in cell.get("routes", ()):
        if not isinstance(route, Mapping):
            continue
        if (route.get("purpose") != purpose or route.get("model") != model
                or route.get("backend") != backend or route.get("device") != device
                or route.get("language") != language):
            continue
        artifact = route.get("artifact_attestation")
        if not isinstance(artifact, Mapping):
            continue
        if (artifact.get("artifact_digest") != route.get("model_digest")
                or artifact.get("pin_mode") != "immutable_digest"
                or not isinstance(artifact.get("attestation_id"), str)
                or not artifact.get("attestation_id")):
            continue
        if (not _sha256_digest(route.get("model_digest"))
                or not isinstance(route.get("receipt_id"), str) or not route["receipt_id"]
                or not isinstance(route.get("host_fingerprint"), str) or not route["host_fingerprint"]
                or not isinstance(route.get("runtime_fingerprint"), str) or not route["runtime_fingerprint"]):
            continue
        return dict(route)
    return None


def current_embedding_retrieval_route(
    config: Mapping[str, Any], *, operation: str, language: str | None = None,
) -> dict[str, Any] | None:
    models = config.get("models", {})
    models = models if isinstance(models, Mapping) else {}
    return select_embedding_retrieval_route(
        load_assist_manifest(config), operation=operation,
        model=str(models.get("embedding", "")),
        backend=str(models.get("embedding_backend", "")),
        device=str(models.get("embedding_device", "")), language=language,
    )


def current_code_generation_route(
    config: Mapping[str, Any], runtime: Any, action: str, *, model: str, input_tokens: int,
    output_tokens: int, prompt_contract_id: str,
) -> dict[str, Any] | None:
    """Fail closed until the serving backend can pin digest through inference."""
    # A tag digest read is only a snapshot. Ollama's generate request accepts the
    # mutable tag and exposes no digest pin/attestation, so it cannot prove which
    # model handled the request after a tag changes in the admission-to-inference gap.
    return None


def _text(value: Any) -> bool:
    return type(value) is str and bool(value.strip()) and value == value.strip() and "\0" not in value

def _nonnegative_int(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None

def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()

def execution_identity(record: Mapping[str, Any]) -> dict[str, str] | None:
    """Return the complete material execution identity, or no identity at all."""
    if not isinstance(record, Mapping) or any(not _text(record.get(k)) for k in EXECUTION_IDENTITY_FIELDS):
        return None
    return {key: record[key] for key in EXECUTION_IDENTITY_FIELDS}


def _execution_identity_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Match the complete execution contract; bounded assist keeps its narrower evidence helper."""
    identity = execution_identity(left)
    return identity is not None and identity == execution_identity(right)

def execution_settings_parameters(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Expose material settings while keeping context/output envelope separate."""
    options = payload.get("options", {})
    if not isinstance(options, Mapping):
        raise ValueError("execution options must be a mapping")
    return {
        "options": {key: value for key, value in options.items()
                    if key not in {"num_ctx", "num_predict"}},
        "think": payload.get("think", False), "format": payload.get("format"),
        **{key: payload[key] for key in ("truncate", "dimensions", "tools", "tool_choice", "response_format", "raw")
           if key in payload},
    }

def execution_settings_identity(payload: Mapping[str, Any]) -> str:
    """Fingerprint final sampler/execution settings, excluding bounded envelope.

    ``num_ctx`` and ``num_predict`` are admitted separately against measured
    limits. All other supplied options, thinking mode and output format remain
    material; stream transport and keep-alive do not change answer semantics.
    Embedding truncation policy, vector dimensions, tool definitions, tool
    choice and response schemas bind when supplied. Absent optional settings
    preserve existing generative identities.
    """
    return _digest(execution_settings_parameters(payload))

def current_host_identity(config: Mapping[str, Any] | None = None) -> str:
    """Bind host measurements locally without querying or loading a backend."""
    # Runtime injection supports installations with their own stable device ID.
    supplied = config.get("_capability_host_id") if isinstance(config, Mapping) else None
    if _text(supplied):
        return str(supplied)
    return _digest({"node": platform.node(), "system": platform.system(),
                    "machine": platform.machine()})

def _assist_identity_matches(model: Mapping[str, Any], receipt: Mapping[str, Any]) -> bool:
    return all(
        type(model.get(key)) is str and bool(model[key])
        and receipt.get(key) == model.get(key)
        for key in ("model_digest", "provider", "quantization")
    )

def _not_expired(record: Mapping[str, Any]) -> bool:
    expiry = record.get("expires_at")
    if expiry is None:
        return True
    if not _text(expiry):
        return False
    try:
        parsed = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
        return parsed.tzinfo is not None and parsed > datetime.now(timezone.utc)
    except (ValueError, OverflowError):
        return False

def _qualification_reason(receipt: Mapping[str, Any]) -> str | None:
    if receipt.get("revoked") is True:
        return "qualification_revoked"
    if receipt.get("passed") is False or _positive_int(receipt.get("critical_failures")):
        return "task_quality_failed"
    if execution_identity(receipt) is None or any(not _text(receipt.get(k)) for k in _RECEIPT_FIELDS):
        return "qualification_identity_incomplete"
    expected_schema = ASSIST_OUTPUT_SCHEMAS.get(str(receipt.get("task_kind")))
    if "output_schema_id" in receipt and expected_schema and receipt.get("output_schema_id") != expected_schema:
        return "output_schema_mismatch"
    if not _not_expired(receipt):
        return "qualification_expired"
    if receipt.get("evaluation_kind") != "held_out" or receipt.get("operator_reviewed") is not True:
        return "reviewed_held_out_evidence_required"
    if receipt.get("passed") is not True or type(receipt.get("critical_failures")) is not int or receipt["critical_failures"] != 0:
        return "task_quality_unknown"
    case_count = _positive_int(receipt.get("case_count"))
    case_ids = receipt.get("case_ids")
    if (case_count < _MIN_EVALUATED_CASES or not isinstance(case_ids, list)
            or len(case_ids) != case_count or any(not _text(case) for case in case_ids)
            or len(set(case_ids)) != case_count or _positive_int(receipt.get("group_count")) < 2):
        return "insufficient_independent_cases"
    metrics = receipt.get("metrics")
    if not isinstance(metrics, Mapping) or metrics.get("case_count") != case_count or quality_floor_failures(metrics):
        return "task_quality_failed"
    if receipt.get("modality") not in ("text", "vision", "audio", "embedding", "ranking"):
        return "unsupported_modality"
    if any(not _positive_int(receipt.get(k)) for k in ("max_input_tokens", "max_context_tokens")):
        return "qualification_envelope_missing"
    if receipt.get("task_kind") in AUXILIARY_KINDS:
        count = _AUXILIARY_COUNT[str(receipt["task_kind"])]
        if type(receipt.get("max_output_tokens")) is not int or receipt["max_output_tokens"] != 0 or not _positive_int(receipt.get("max_" + count)):
            return "qualification_envelope_missing"
    elif not _positive_int(receipt.get("max_output_tokens")):
        return "qualification_envelope_missing"
    if receipt["max_input_tokens"] + receipt["max_output_tokens"] > receipt["max_context_tokens"]:
        return "qualification_envelope_invalid"
    if receipt.get("task_kind") == "classify" and not _positive_int(receipt.get("max_labels")):
        return "qualification_envelope_missing"
    if receipt.get("task_kind") == "extract" and not _positive_int(receipt.get("max_fields")):
        return "qualification_envelope_missing"
    return None

def effective_context_envelope(
    config: Mapping[str, Any], model: Mapping[str, Any],
    qualification: Mapping[str, Any], host: Mapping[str, Any],
) -> dict[str, int] | None:
    """Intersect measured context/KV capacity, model/provider and active policy.

    This is an upper envelope, not permission to truncate evidence. Every final
    packed payload must still be admitted by the same ModelExecutionPolicy.
    """
    caps = [model.get("max_context_tokens"), model.get("provider_max_context_tokens"),
            qualification.get("max_context_tokens"), host.get("max_context_tokens")]
    if any(not _positive_int(value) for value in caps):
        return None
    if qualification.get("task_kind") in AUXILIARY_KINDS:
        if (type(qualification.get("max_output_tokens")) is not int or qualification["max_output_tokens"] != 0
                or type(host.get("max_output_tokens")) is not int or host["max_output_tokens"] != 0):
            return None
        count = _AUXILIARY_COUNT[str(qualification["task_kind"])]
        resource_limit = min(_positive_int(qualification.get("max_" + count)),
                             _positive_int(host.get("max_" + count)))
        input_limit = min(_positive_int(qualification.get("max_input_tokens")),
                          _positive_int(host.get("max_input_tokens")), *(int(value) for value in caps))
        if not input_limit or not resource_limit:
            return None
        return {"min_input_tokens": 0, "max_input_tokens": input_limit,
                "max_output_tokens": 0, "max_context_tokens": min(int(value) for value in caps),
                "context_reserve_tokens": 0, "max_" + count: resource_limit}
    output = min(_positive_int(qualification.get("max_output_tokens")),
                 _positive_int(host.get("max_output_tokens")))
    source_limit = min(_positive_int(qualification.get("max_input_tokens")),
                       _positive_int(host.get("max_input_tokens")))
    if not output or not source_limit:
        return None
    context = min(int(value) for value in caps)
    provider_reserve = _nonnegative_int(model.get("context_reserve_tokens", 0))
    if provider_reserve is None:
        return None
    if qualification.get("task_kind") == "transcription" and qualification.get("modality") == "audio":
        # A speech decoder exposes its own finite text context. Applying LLM
        # context buckets or a synthetic 256-token reserve would make measured
        # 448-token decoders unusable and misrepresent their actual envelope.
        input_limit = min(source_limit, context - output - provider_reserve)
        audio_limit = min(_positive_int(qualification.get("max_audio_seconds")),
                          _positive_int(host.get("max_audio_seconds")))
        minimums = [_nonnegative_int(row.get("min_input_tokens", 0)) for row in (qualification, host)]
        if input_limit < 1 or not audio_limit or any(value is None for value in minimums):
            return None
        minimum = max(minimums)
        if minimum > input_limit:
            return None
        return {"min_input_tokens": minimum, "max_input_tokens": input_limit,
                "max_output_tokens": output, "max_context_tokens": context,
                "context_reserve_tokens": provider_reserve, "max_audio_seconds": audio_limit}
    try:
        memory_mb = _positive_int(host.get("vram_budget_bytes", host.get("memory_budget_bytes"))) // (1024 * 1024)
        execution = ModelExecutionPolicy(dict(config)).profile(
            str(model.get("model", "")), role=str(qualification.get("role", "")),
            input_tokens=source_limit, output_tokens=output, requested_ctx=context,
            force_think=qualification.get("thinking") if type(qualification.get("thinking")) is bool else None,
            vram_free_mb=memory_mb if host.get("device_kind") == "gpu" else None,
        )
    except (TypeError, ValueError, OverflowError):
        return None
    policy_reserve = max(0, execution.num_ctx - execution.prompt_budget_tokens - max(256, output))
    reserve = max(provider_reserve, policy_reserve)
    context = min(context, execution.max_ctx, execution.num_ctx)
    input_limit = min(source_limit, execution.prompt_budget_tokens, context - max(256, output) - reserve)
    if input_limit < 1:
        return None
    limits = {
        "min_input_tokens": max(0, _nonnegative_int(qualification.get("min_input_tokens", 0)) or 0,
                                _nonnegative_int(host.get("min_input_tokens", 0)) or 0),
        "max_input_tokens": input_limit,
        "max_output_tokens": output,
        "max_context_tokens": context,
        "context_reserve_tokens": reserve,
    }
    if limits["min_input_tokens"] > input_limit:
        return None
    for name in ("max_labels", "max_fields", "max_images", "max_audio_seconds", "max_files", "max_steps"):
        value = _positive_int(qualification.get(name))
        if value:
            limits[name] = value
    return limits

def _host_reason(host: Mapping[str, Any], model: Mapping[str, Any], host_id: str,
                 host_fingerprint_id: str = "") -> str | None:
    if not _execution_identity_matches(model, host) or host.get("host_id") != host_id:
        return "host_identity_mismatch"
    if "host_fingerprint" in host and (
        not host_fingerprint_id or host.get("host_fingerprint") != host_fingerprint_id
    ):
        return "host_identity_mismatch"
    if host.get("device_kind") not in {"cpu", "gpu", "unified", "npu"}:
        return "host_device_kind_unknown"
    if not _text(host.get("device")) or not _text(host.get("runtime_version")):
        return "host_identity_incomplete"
    if host.get("runtime_version") != model.get("runtime_version"):
        return "host_runtime_changed"
    if host.get("device") != model.get("device") or model.get("host_id") != host_id:
        return "host_device_changed"
    if host.get("measured") is not True or host.get("measurement_kind") != "live":
        return "live_host_measurement_required"
    if _positive_int(host.get("sample_count")) < 20:
        return "host_sample_count_insufficient"
    if host.get("load_state") not in ("cold", "warm") or not _positive_int(host.get("concurrency")):
        return "host_execution_bucket_missing"
    if host.get("load_state") == "warm" and not _positive_finite(host.get("cold_load_p95_ms")):
        return "cold_load_measurement_missing"
    if not _positive_finite(host.get("p95_total_ms")):
        return "host_latency_unknown"
    peak = _positive_int(host.get("peak_memory_bytes"))
    memory_budget = _positive_int(host.get("memory_budget_bytes"))
    if not peak or not memory_budget:
        return "host_memory_unknown"
    if peak > memory_budget:
        return "host_memory_exceeded"
    for resource in ("ram", "vram"):
        used = host.get(f"peak_{resource}_bytes")
        budget = host.get(f"{resource}_budget_bytes")
        if used is not None or budget is not None:
            if _nonnegative_int(used) is None or _nonnegative_int(budget) is None:
                return "host_memory_unknown"
            if used > budget:
                return "host_memory_exceeded"
    if not _not_expired(host):
        return "host_measurement_expired"
    return None

def _safe_records(records: Any) -> list[Mapping[str, Any]]:
    if not isinstance(records, (list, tuple)) or len(records) > _MAX_RECORDS:
        return []
    return [record for record in records if isinstance(record, Mapping)]

def _stable_route(route: Mapping[str, Any]) -> dict[str, Any]:
    # Ordinary timing/history/queue changes do not publish a new agent contract.
    return {key: value for key, value in route.items()
            if key not in {"p95_total_ms", "performance", "quality_metrics", "case_count"}}

def resolve_execution_manifest(
    config: Mapping[str, Any], *, installed: Sequence[Mapping[str, Any]],
    qualifications: Sequence[Mapping[str, Any]], host_results: Sequence[Mapping[str, Any]],
    reranker_qualifications: Sequence[Mapping[str, Any]] = (),
    reranker_host_results: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Derive eligible routes for each exact task, never infer them from names."""
    cfg = config if isinstance(config, Mapping) else {}
    features = cfg.get("features", {})
    features = features if isinstance(features, Mapping) else {}
    enabled = features.get("tasks", True) is True and features.get("local_models", True) is True
    host_id = current_host_identity(cfg)
    hardware = cfg.get("_hardware", cfg.get("hardware", {}))
    hardware = hardware if isinstance(hardware, Mapping) else {}
    hardware_fingerprint = host_fingerprint(hardware)
    inventory, receipts, measurements = map(_safe_records, (installed, qualifications, host_results))
    revoked_ids = {row.get("receipt_id") for row in receipts
                   if row.get("revoked") is True and _text(row.get("receipt_id"))}
    cells: dict[str, dict[str, Any]] = {}
    for kind in TASK_KINDS:
        routes: list[dict[str, Any]] = []
        diagnostics: list[dict[str, str]] = []
        quality_eligible = False
        blocked = False
        for record in receipts:
            if record.get("task_kind") != kind:
                continue
            reason = "qualification_revoked" if record.get("receipt_id") in revoked_ids else _qualification_reason(record)
            if reason:
                blocked = blocked or reason in {"task_quality_failed", "qualification_revoked"}
                diagnostics.append({"receipt_id": str(record.get("receipt_id", "")), "reason": reason})
                continue
            model = next((item for item in inventory if item.get("model") == record.get("model")
                          and _execution_identity_matches(item, record)), None)
            quality_eligible = True
            if model is None:
                diagnostics.append({"receipt_id": str(record["receipt_id"]), "reason": "verified_execution_identity_missing"})
                continue
            if model.get("installed") is not True or model.get("identity_verified") is not True:
                blocked = True
                diagnostics.append({"receipt_id": str(record["receipt_id"]), "reason": "verified_weights_missing"})
                continue
            # A brief outage/residency change belongs to live admission. A
            # confirmed compatibility withdrawal is a stable revocation.
            if model.get("backend_compatible") is not True or model.get("backend_disabled") is True:
                blocked = True
                diagnostics.append({"receipt_id": str(record["receipt_id"]), "reason": "backend_incompatible_or_disabled"})
                continue
            matching = [host for host in measurements if host.get("model") == model.get("model")
                        and _host_reason(host, model, host_id, hardware_fingerprint) is None]
            admitted = False
            for host in matching:
                limits = effective_context_envelope(cfg, model, record, host)
                if limits is None:
                    continue
                if kind == "vision" and record["modality"] != "vision":
                    continue
                if record["modality"] == "vision" and not limits.get("max_images"):
                    continue
                if record["modality"] == "audio" and not limits.get("max_audio_seconds"):
                    continue
                identity = execution_identity(record)
                assert identity is not None
                qualification_id = _digest({"identity": identity, "receipt_id": record["receipt_id"],
                                             "dataset_hash": record["dataset_hash"], "kind": kind,
                                             "purpose": record["purpose"], "language": record["language"],
                                             "domain": record["domain"], "modality": record["modality"],
                                             "host_fingerprint": hardware_fingerprint or host_id,
                                             "output_schema_id": record.get("output_schema_id"),
                                             "limits": limits})
                p95 = float(host["p95_total_ms"])
                cold_load = _positive_finite(host.get("cold_load_p95_ms"))
                if host["load_state"] == "warm":
                    p95 += cold_load
                route = {
                    "model": model["model"], **identity, "task_kind": kind,
                    "purpose": record["purpose"], "language": record["language"],
                    "domain": record["domain"], "modality": record["modality"],
                    "host_fingerprint": hardware_fingerprint or host_id,
                    "output_schema_id": record.get("output_schema_id"),
                    "prompt_contract_id": record.get("prompt_contract_id"),
                    "limits": limits, "receipt_id": record["receipt_id"],
                    "dataset_hash": record["dataset_hash"], "suite_version": record["suite_version"],
                    "evidence_artifact_id": record["evidence_artifact_id"],
                    "qualification_id": qualification_id, "host_id": host_id,
                    "device": host["device"], "device_kind": host["device_kind"],
                    "runtime_version": host["runtime_version"],
                    "p95_total_ms": p95,
                    "quality_metrics": dict(record["metrics"]), "case_count": record["case_count"],
                    "performance": {key: host.get(key) for key in (
                        "sample_count", "load_state", "concurrency", "p95_total_ms", "cold_load_p95_ms",
                        "peak_memory_bytes", "memory_budget_bytes", "max_context_tokens", "queue_p95_ms", "prefill_p95_ms",
                        "generation_p95_ms", "validation_p95_ms")},
                }
                parameters = record.get("execution_parameters")
                if isinstance(parameters, Mapping):
                    try:
                        normalized_parameters = execution_settings_parameters(parameters)
                        if execution_settings_identity(normalized_parameters) == record["execution_settings_hash"]:
                            # Export only material, fingerprint-matching fields;
                            # arbitrary prompts/context/output fields cannot be
                            # injected through recorded reproduction metadata.
                            route["execution_parameters"] = json.loads(json.dumps(normalized_parameters, allow_nan=False))
                    except (TypeError, ValueError, OverflowError):
                        pass
                routes.append(route)
                admitted = True
            if not admitted:
                diagnostics.append({"receipt_id": str(record["receipt_id"]), "reason": "compatible_host_envelope_missing"})
        routes.sort(key=lambda route: (route["model"], route["qualification_id"], route["device"]))
        # Several timing buckets can admit the same stable envelope. Keep the
        # conservative total so inventory order never changes the contract.
        unique: dict[str, dict[str, Any]] = {}
        for route in routes:
            key = _digest(_stable_route(route))
            if key not in unique or route["p95_total_ms"] > unique[key]["p95_total_ms"]:
                unique[key] = route
        routes = list(unique.values())
        if not enabled:
            state, reason, routes = "red", "tasks_disabled", []
        elif routes:
            state, reason = "green", "qualified_and_measured"
        elif blocked:
            state, reason = "red", "qualification_or_installation_unavailable"
        elif quality_eligible:
            state, reason = "amber", "compatible_host_envelope_missing"
        else:
            state, reason = "grey", "insufficient_task_evidence"
        cells[kind] = {"state": state, "reason": reason, "routes": routes,
                       "quality": "qualified" if quality_eligible else "unqualified" if blocked else "unknown",
                       "diagnostics": sorted(diagnostics, key=lambda row: (row["receipt_id"], row["reason"]))}
    reranking = _reranker_cell(
        cfg, inventory, _safe_records(reranker_qualifications),
        _safe_records(reranker_host_results), hardware_fingerprint,
    )
    result = {"schema_version": SCHEMA_VERSION, "profile": hardware.get("profile", "unknown"),
              "host_id": host_id, "tasks": cells, "capabilities": {"reranking": reranking},
              "available_kinds": [kind for kind in TASK_KINDS if cells[kind]["state"] == "green"]}
    stable = {**result, "tasks": {kind: {**cell, "routes": [_stable_route(route) for route in cell["routes"]]}
                                   for kind, cell in cells.items()}}
    result["generation_id"] = _digest(stable)
    return result

def select_task_route(
    manifest: Mapping[str, Any], kind: str, *, purpose: str, language: str = "en",
    modality: str = "text", domain: str = "general", input_tokens: int,
    output_tokens: int, variant: str = "", label_count: int = 0, field_count: int = 0,
    image_count: int = 0, audio_seconds: int = 0, max_total_ms: float | None = None,
    execution: Mapping[str, Any] | None = None, resource_counts: Mapping[str, int] | None = None,
    preference: str = "adaptive",
) -> dict[str, Any] | None:
    """Choose only a currently qualified exact purpose and bounded envelope."""
    if not isinstance(manifest, Mapping) or manifest.get("schema_version") != SCHEMA_VERSION:
        return None
    tasks = manifest.get("tasks", {})
    cell = tasks.get(kind) if isinstance(tasks, Mapping) else None
    if not isinstance(cell, Mapping) or cell.get("state") != "green":
        return None
    auxiliary = kind in AUXILIARY_KINDS
    if type(input_tokens) is not int or input_tokens < 0 or type(output_tokens) is not int:
        return None
    if (auxiliary and output_tokens != 0) or (not auxiliary and output_tokens < 1):
        return None
    if auxiliary:
        count = _AUXILIARY_COUNT[kind]
        if (not isinstance(resource_counts, Mapping) or set(resource_counts) != {count}
                or not _positive_int(resource_counts.get(count))):
            return None
    if max_total_ms is not None and not _positive_finite(max_total_ms):
        return None
    raw_routes = cell.get("routes", ())
    if not isinstance(raw_routes, (list, tuple)):
        return None
    candidates = [route for route in raw_routes if isinstance(route, Mapping)]
    candidates.sort(key=lambda route: (_positive_finite(route.get("p95_total_ms")) or float("inf"),
                                       str(route.get("model", ""))))
    eligible: list[Mapping[str, Any]] = []
    for route in candidates:
        limits = route.get("limits", {})
        if not isinstance(limits, Mapping) or execution_identity(route) is None:
            continue
        if (route.get("purpose") != purpose or route.get("language") != language
                or route.get("domain") != domain or route.get("modality") != modality):
            continue
        if variant and route.get("model") != variant:
            continue
        if execution is not None and not _execution_identity_matches(route, execution):
            continue
        minimum = _nonnegative_int(limits.get("min_input_tokens", 0))
        reserve = _nonnegative_int(limits.get("context_reserve_tokens", 0))
        if minimum is None or reserve is None:
            continue
        if not (minimum <= input_tokens <= _positive_int(limits.get("max_input_tokens"))):
            continue
        if auxiliary:
            if limits.get("max_output_tokens") != 0 or resource_counts[count] > _positive_int(limits.get("max_" + count)):
                continue
        elif output_tokens > _positive_int(limits.get("max_output_tokens")):
            continue
        decoder = kind == "transcription" and modality == "audio"
        output_reserve = 0 if auxiliary else output_tokens if decoder else max(256, output_tokens)
        if input_tokens + output_reserve + reserve > _positive_int(limits.get("max_context_tokens")):
            continue
        if kind == "classify" and (type(label_count) is not int or not 1 <= label_count <= _positive_int(limits.get("max_labels"))):
            continue
        if kind == "extract" and (type(field_count) is not int or not 1 <= field_count <= _positive_int(limits.get("max_fields"))):
            continue
        if modality == "vision" and (type(image_count) is not int or not 1 <= image_count <= _positive_int(limits.get("max_images"))):
            continue
        if modality == "audio" and (type(audio_seconds) is not int or not 1 <= audio_seconds <= _positive_int(limits.get("max_audio_seconds"))):
            continue
        if max_total_ms is not None and _positive_finite(route.get("p95_total_ms")) > max_total_ms:
            continue
        eligible.append(route)
    from .planner import rank_qualified_routes
    ranked = rank_qualified_routes(eligible, preference)
    return dict(ranked[0]) if ranked else None

def load_capability_evidence(config: Mapping[str, Any]) -> dict[str, Any]:
    """Read the bounded versioned source snapshot; no derived flags are trusted."""
    path = capability_evidence_path(config)
    evidence: dict[str, Any] = {}
    if path is not None:
        try:
            if path.is_file() and path.stat().st_size <= _MAX_EVIDENCE_BYTES:
                def reject_constant(value: str) -> None:
                    raise ValueError(f"non-finite JSON value: {value}")
                obj = json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)
                if isinstance(obj, dict) and obj.get("schema_version") == SCHEMA_VERSION:
                    evidence = obj
        except (OSError, ValueError, UnicodeError, RecursionError):
            evidence = {}
    return evidence

def load_execution_manifest(config: Mapping[str, Any]) -> dict[str, Any]:
    """Revalidate bounded source evidence; ignore all precomputed green flags."""
    evidence = load_capability_evidence(config)
    return resolve_execution_manifest(config, installed=_safe_records(evidence.get("installed", [])),
                                      qualifications=_safe_records(evidence.get("qualifications", [])),
                                      host_results=_safe_records(evidence.get("host_results", [])),
                                      reranker_qualifications=_safe_records(evidence.get("reranker_qualifications", [])),
                                      reranker_host_results=_safe_records(evidence.get("reranker_host_results", [])))

def resolve_bounded_assist_manifest(config: Mapping[str, Any], *, installed: Sequence[Mapping[str, Any]],
                                     qualifications: Sequence[Mapping[str, Any]],
                                      host_results: Sequence[Mapping[str, Any]],
                                      reranker_qualifications: Sequence[Mapping[str, Any]] = (),
                                      reranker_host_results: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Resolve strictly qualified bounded-assist routes from fresh evidence."""
    cfg = config if isinstance(config, Mapping) else {}
    features = cfg.get("features", {})
    features = features if isinstance(features, Mapping) else {}
    enabled = features.get("tasks", True) is True and features.get("local_models", True) is not False
    known_models = {
        str(model.get("model")): model for model in installed
        if isinstance(model, Mapping) and type(model.get("model")) is str and model.get("model")
    }
    hardware = cfg.get("_hardware", {})
    current_host = host_fingerprint(hardware) if isinstance(hardware, Mapping) else ""
    cells: dict[str, dict[str, Any]] = {}
    for kind in ASSIST_KINDS:
        routes: list[dict[str, Any]] = []
        incomplete = False
        rejected = False
        for record in qualifications:
            if not isinstance(record, Mapping) or record.get("task_kind") != kind:
                continue
            model_name = record.get("model")
            model = known_models.get(model_name) if isinstance(model_name, str) else None
            if model is None or not _assist_identity_matches(model, record):
                incomplete = True
                continue
            if not _receipt_qualified(record, kind):
                failed_quality = (
                    type(record.get("critical_failures")) is int and record["critical_failures"] >= 0
                    and (record.get("passed") is False or record["critical_failures"] > 0)
                    and _receipt_qualified({**record, "passed": True, "critical_failures": 0}, kind)
                )
                rejected = rejected or failed_quality
                incomplete = incomplete or not failed_quality
                continue
            context = _positive_int(model.get("max_context_tokens"))
            if (context < _positive_int(record["max_input_tokens"]) + _positive_int(record["max_output_tokens"])
                    or context < _positive_int(record["max_context_tokens"])):
                rejected = True
                continue
            if model.get("backend_ready") is not True or model.get("installed") is not True:
                incomplete = True
                continue
            host = next((item for item in host_results if isinstance(item, Mapping)
                         and item.get("model") == model_name
                         and _measured_host_eligible(item, model, record, current_host)), None)
            if host is None:
                incomplete = True
                continue
            limits = {
                "max_input_tokens": record["max_input_tokens"],
                "max_output_tokens": record["max_output_tokens"],
                "max_context_tokens": min(record["max_context_tokens"], context),
            }
            if kind == "classify":
                limits["max_labels"] = _positive_int(record.get("max_labels"))
                if not limits["max_labels"]:
                    incomplete = True
                    continue
            if kind == "extract":
                limits["max_fields"] = _positive_int(record.get("max_fields"))
                if not limits["max_fields"]:
                    incomplete = True
                    continue
            routes.append({
                "model": model_name, "model_digest": model["model_digest"],
                "provider": model["provider"], "quantization": model["quantization"],
                "task_kind": kind, "purpose": record["purpose"], "language": record["language"],
                "domain": "general", "modality": "text",
                "output_schema_id": record["output_schema_id"],
                "prompt_contract_id": record["prompt_contract_id"],
                "limits": limits, "receipt_id": record["receipt_id"],
                "host_fingerprint": current_host, "device": host["device"],
                "p95_total_ms": host["p95_total_ms"],
            })
        if not enabled:
            cell = {"state": "red", "reason": "tasks_disabled", "routes": []}
        elif routes:
            routes.sort(key=lambda route: (float(route["p95_total_ms"]), route["model"], route["purpose"], route["language"]))
            cell = {"state": "green", "reason": "qualified_and_measured", "routes": routes}
        elif rejected:
            cell = {"state": "red", "reason": "identity_or_qualification_failed", "routes": []}
        elif incomplete:
            cell = {"state": "grey", "reason": "insufficient_or_stale_evidence", "routes": []}
        else:
            cell = {"state": "grey", "reason": "insufficient_task_evidence", "routes": []}
        cells[kind] = cell
    # Stable identity represents model/qualification/host evidence, not queue
    # pressure or a temporary residency choice.
    reranking = _reranker_cell(
        cfg, installed, _safe_records(reranker_qualifications), _safe_records(reranker_host_results), current_host,
    )
    basis = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "profile": (cfg.get("_hardware", {}) if isinstance(cfg.get("_hardware"), Mapping)
                    else cfg.get("hardware", {})).get("profile", "unknown"),
        "tasks": cells,
        "capabilities": {"reranking": reranking},
    }
    encoded = json.dumps(basis, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {
        **basis, "generation_id": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
        "available_kinds": [kind for kind in ASSIST_KINDS if cells[kind]["state"] == "green"],
    }

def _assist_projection(manifest: Mapping[str, Any]) -> dict[str, Any]:
    return {**manifest, "tasks": {kind: manifest["tasks"][kind] for kind in ASSIST_KINDS},
            "available_kinds": [kind for kind in ASSIST_KINDS if kind in manifest["available_kinds"]]}

def _select_bounded_assist_route(manifest: Mapping[str, Any], kind: str, *, purpose: str, language: str,
                         input_tokens: int, output_tokens: int, variant: str = "",
                         label_count: int = 0, field_count: int = 0,
                         prompt_contract_id: str = "") -> dict[str, Any] | None:
    """Enforce the complete qualified task envelope, not only an action name."""
    tasks = manifest.get("tasks", {}) if isinstance(manifest, Mapping) else {}
    cell = tasks.get(kind) if isinstance(tasks, Mapping) else None
    if not isinstance(cell, Mapping) or cell.get("state") != "green":
        return None
    if type(input_tokens) is not int or input_tokens < 0 or type(output_tokens) is not int or output_tokens < 1:
        return None
    for route in cell.get("routes", ()):
        if not isinstance(route, Mapping):
            continue
        limits = route.get("limits", {})
        if not isinstance(limits, Mapping):
            continue
        if route.get("purpose") != purpose or route.get("language") not in (language, "*"):
            continue
        if prompt_contract_id and route.get("prompt_contract_id") != prompt_contract_id:
            continue
        if variant and route.get("model") != variant:
            continue
        if input_tokens > _positive_int(limits.get("max_input_tokens")) or output_tokens > _positive_int(limits.get("max_output_tokens")):
            continue
        if kind == "classify" and (type(label_count) is not int or label_count < 1
                                    or label_count > _positive_int(limits.get("max_labels"))):
            continue
        if kind == "extract" and (type(field_count) is not int or field_count < 1
                                   or field_count > _positive_int(limits.get("max_fields"))):
            continue
        return dict(route)
    return None
