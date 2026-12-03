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
from typing import Any, Callable

from .host_identity import host_fingerprint as host_instance_fingerprint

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


def _positive_int(value: Any) -> int:
    return value if type(value) is int and value > 0 else 0


def _finite_float(value: Any) -> float | None:
    if type(value) not in (int, float):
        return None
    try:
        result = float(value)
    except (OverflowError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _positive_finite(value: Any) -> float:
    number = _finite_float(value)
    return number if number is not None and number > 0 else 0.0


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
    ram_total = _finite_float(ram_gb)
    if (any(type(value) is not str or not value.strip() for value in (platform, os_name, arch, cpu_name))
            or ram_total is None or ram_total <= 0):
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
        "ram_total_gb": round(ram_total, 1), "gpus": devices("gpus"), "npus": devices("npus"),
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
        left_number, right_number = _finite_float(left), _finite_float(right)
        if (left_number is None or right_number is None
                or not 0 <= left_number <= 1 or not 0 <= right_number <= 1):
            return False, False
        values[key] = (left_number, right_number)
    return True, all(candidate_value >= baseline_value for baseline_value, candidate_value in values.values())


def _reranker_host_status(host: Mapping[str, Any]) -> str:
    p95 = _positive_finite(host.get("p95_total_ms"))
    if (host.get("measured") is not True or not _fresh(host)
            or type(host.get("backend")) is not str or not host["backend"].strip()
            or type(host.get("device")) is not str or not host["device"].strip()
            or not p95 or _positive_int(host.get("peak_memory_bytes")) <= 0
            or _positive_int(host.get("memory_budget_bytes")) <= 0
            or _positive_int(host.get("peak_memory_bytes")) > _positive_int(host.get("memory_budget_bytes"))):
        return "incomplete"
    latency_budget = _positive_finite(host.get("latency_budget_ms"))
    if not latency_budget:
        return "incomplete"
    return "over_budget" if p95 > latency_budget else "eligible"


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
    latency_rejected = False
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
        host_candidates = [
            item for item in host_results if isinstance(item, Mapping)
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
        ]
        host = next((item for item in host_candidates if _reranker_host_status(item) == "eligible"), None)
        if host is None:
            statuses = {_reranker_host_status(item) for item in host_candidates}
            incomplete |= "incomplete" in statuses or not statuses
            latency_rejected |= "over_budget" in statuses
            continue
        matches.append({
            "model": model_name, "model_digest": model["model_digest"],
            "purpose": record["purpose"], "evaluation_id": record["evaluation_id"],
            "runtime_fingerprint": record["runtime_fingerprint"],
            "language_coverage": record["language_coverage"],
            "receipt_id": record["receipt_id"], "dataset_hash": record["dataset_hash"],
            "host_fingerprint": current_host, "backend": host["backend"], "device": host["device"],
            "max_candidates": record["max_candidates"], "max_length": record["max_length"],
            "p95_total_ms": host["p95_total_ms"], "latency_budget_ms": host["latency_budget_ms"],
        })
    if not enabled:
        return {"state": "red", "reason": "tasks_disabled", "routes": []}
    if matches:
        matches.sort(key=lambda route: (float(route["p95_total_ms"]), route["model"], route["receipt_id"]))
        return {"state": "green", "reason": "qualified_and_measured", "routes": matches}
    if incomplete:
        return {"state": "grey", "reason": "insufficient_or_stale_retrieval_evidence", "routes": []}
    if latency_rejected:
        return {"state": "red", "reason": "latency_budget_exceeded", "routes": []}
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
    return _measured_host_status(host, model, receipt, expected_host) == "eligible"


def _measured_host_status(host: Mapping[str, Any], model: Mapping[str, Any],
                          receipt: Mapping[str, Any], expected_host: str) -> str:
    if host.get("measured") is not True or not _fresh(host):
        return "incomplete"
    if not _identity_matches(model, host):
        return "incomplete"
    if not expected_host or host.get("host_fingerprint") != expected_host:
        return "incomplete"
    if host.get("output_schema_id") != receipt.get("output_schema_id"):
        return "incomplete"
    if host.get("prompt_contract_id") != receipt.get("prompt_contract_id"):
        return "incomplete"
    if any(host.get(key) != receipt.get(key) for key in ("task_kind", "purpose", "language")):
        return "incomplete"
    if host.get("qualification_receipt_id") != receipt.get("receipt_id"):
        return "incomplete"
    if _positive_int(host.get("max_context_tokens")) < _positive_int(receipt.get("max_context_tokens")):
        return "incomplete"
    if type(host.get("device")) is not str or not host["device"].strip():
        return "incomplete"
    if host.get("backend_ready") is not True:
        return "incomplete"
    if _positive_int(host.get("max_input_tokens")) < _positive_int(receipt.get("max_input_tokens")):
        return "incomplete"
    if _positive_int(host.get("max_output_tokens")) < _positive_int(receipt.get("max_output_tokens")):
        return "incomplete"
    p95 = _positive_finite(host.get("p95_total_ms"))
    latency_limit = _positive_finite(host.get("latency_budget_ms"))
    if not p95 or not latency_limit:
        return "incomplete"
    if _positive_int(host.get("peak_memory_bytes")) <= 0:
        return "incomplete"
    memory_limit = _positive_int(host.get("memory_budget_bytes"))
    if not memory_limit or _positive_int(host["peak_memory_bytes"]) > memory_limit:
        return "incomplete"
    return "over_budget" if p95 > latency_limit else "eligible"


def _host_status_candidates(host_results: Sequence[Mapping[str, Any]], model: Mapping[str, Any],
                            receipt: Mapping[str, Any], expected_host: str,
                            matches: Callable[[Mapping[str, Any]], bool],
                            status: Callable[[Mapping[str, Any], Mapping[str, Any], Mapping[str, Any], str], str]
                            = _measured_host_status) -> list[tuple[Mapping[str, Any], str]]:
    return [
        (item, status(item, model, receipt, expected_host))
        for item in host_results if isinstance(item, Mapping) and matches(item)
    ]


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
    latency_rejected = False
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
        host_candidates = _host_status_candidates(
            host_results, model, record, current_host,
            lambda item: item.get("model") == model_name
            and item.get("task_kind") == task_kind
            and item.get("purpose") == record.get("purpose")
            and item.get("qualification_receipt_id") == record.get("receipt_id")
            and item.get("dataset_hash") == record.get("dataset_hash")
            and item.get("runtime_fingerprint") == record.get("runtime_fingerprint"),
        )
        host = next((item for item, status in host_candidates if status == "eligible"), None)
        if host is None:
            statuses = {status for _, status in host_candidates}
            incomplete |= "incomplete" in statuses or not statuses
            latency_rejected |= "over_budget" in statuses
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
            "latency_budget_ms": host["latency_budget_ms"],
        })
    if routes:
        routes.sort(key=lambda route: (route["purpose"], route["model"], route["receipt_id"]))
        return {"state": "green", "reason": "qualified_and_measured", "routes": routes}
    if digest_pin_blocked:
        return {"state": "grey", "reason": "backend_digest_pin_unavailable", "routes": []}
    if incomplete:
        return {"state": "grey", "reason": "insufficient_or_stale_semantic_evidence", "routes": []}
    if latency_rejected:
        return {"state": "red", "reason": "latency_budget_exceeded", "routes": []}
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
    latency_rejected = False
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
        host_candidates = _host_status_candidates(
            host_results, model, record, current_host,
            lambda item: item.get("model") == expected_model and item.get("task_kind") == "vision"
            and item.get("purpose") == purpose
            and item.get("qualification_receipt_id") == record.get("receipt_id")
            and item.get("dataset_hash") == record.get("dataset_hash")
            and item.get("runtime_fingerprint") == record.get("runtime_fingerprint"),
        )
        host = next((item for item, status in host_candidates if status == "eligible"), None)
        if host is None:
            statuses = {status for _, status in host_candidates}
            incomplete |= "incomplete" in statuses or not statuses
            latency_rejected |= "over_budget" in statuses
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
            "latency_budget_ms": host["latency_budget_ms"],
        })
    if routes:
        routes.sort(key=lambda route: (route["purpose"], route["model"], route["receipt_id"]))
        return {"state": "green", "reason": "qualified_and_measured", "routes": routes}
    if digest_pin_blocked:
        return {"state": "grey", "reason": "backend_digest_pin_unavailable", "routes": []}
    if incomplete:
        return {"state": "grey", "reason": "insufficient_or_stale_vision_evidence", "routes": []}
    if latency_rejected:
        return {"state": "red", "reason": "latency_budget_exceeded", "routes": []}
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
    return _transcription_host_status(host, model, receipt, current_host) == "eligible"


def _transcription_host_status(host: Mapping[str, Any], model: Mapping[str, Any],
                               receipt: Mapping[str, Any], current_host: str) -> str:
    base_eligible = (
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
    if not base_eligible:
        return "incomplete"
    p95 = _positive_finite(host.get("p95_total_ms"))
    latency_budget = _positive_finite(host.get("latency_budget_ms"))
    if not p95 or not latency_budget:
        return "incomplete"
    return "over_budget" if p95 > latency_budget else "eligible"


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
    latency_rejected = False
    pin_blocked = False
    for record in qualifications:
        if not isinstance(record, Mapping) or record.get("task_kind") != "transcribe":
            continue
        model_name = record.get("model")
        model = known_models.get(model_name) if isinstance(model_name, str) else None
        language = _transcription_language(record.get("language"))
        metrics = record.get("transcription_metrics")
        word_error_rate = _finite_float(metrics.get("word_error_rate")) if isinstance(metrics, Mapping) else None
        max_word_error_rate = _finite_float(metrics.get("max_word_error_rate")) if isinstance(metrics, Mapping) else None
        metrics_valid = (
            isinstance(metrics, Mapping) and metrics.get("status") == "measured"
            and type(metrics.get("reference_words")) is int and metrics["reference_words"] > 0
            and word_error_rate is not None and 0 <= word_error_rate <= 1
            and max_word_error_rate is not None and 0 <= max_word_error_rate <= 1
            and word_error_rate <= max_word_error_rate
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
        host_candidates = _host_status_candidates(
            host_results, model, record, current_host,
            lambda item: item.get("model") == model_name
            and item.get("task_kind") == "transcribe"
            and item.get("purpose") == TRANSCRIPTION_PURPOSE
            and item.get("language") == language,
            _transcription_host_status,
        )
        host = next((item for item, status in host_candidates if status == "eligible"), None)
        if host is None:
            statuses = {status for _, status in host_candidates}
            incomplete |= "incomplete" in statuses or not statuses
            latency_rejected |= "over_budget" in statuses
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
            "latency_budget_ms": host["latency_budget_ms"],
            "word_error_rate": word_error_rate,
        })
    if routes:
        routes.sort(key=lambda route: (route["model"], route["language"], route["receipt_id"]))
        return {"state": "green", "reason": "qualified_and_measured", "routes": routes}
    if pin_blocked:
        return {"state": "grey", "reason": "whisper_artifact_pin_unavailable", "routes": []}
    if incomplete:
        return {"state": "grey", "reason": "insufficient_or_stale_transcription_evidence", "routes": []}
    if latency_rejected:
        return {"state": "red", "reason": "latency_budget_exceeded", "routes": []}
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
                          host_results: Sequence[Mapping[str, Any]], current_host: str,
                          runtime_identity: Mapping[str, Any] | None = None) -> dict[str, Any]:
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
    runtime_identities = (
        {runtime_identity["model"]: runtime_identity}
        if isinstance(runtime_identity, Mapping) and type(runtime_identity.get("model")) is str
        else runtime_identity if isinstance(runtime_identity, Mapping) else {}
    )

    known_models = {
        item.get("model"): item for item in installed
        if isinstance(item, Mapping) and item.get("installed") is True and item.get("backend_ready") is True
        and _sha256_digest(item.get("model_digest"))
    }
    routes: list[dict[str, Any]] = []
    incomplete = False
    rejected = False
    latency_rejected = False
    unsupported_backend = False
    runtime_unavailable = False
    runtime_closure_unverified = False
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
            if model.get("provider") != "llama.cpp":
                unsupported_backend = True
                incomplete = True
                continue
            active_identity = runtime_identities.get(model_name)
            if (not isinstance(active_identity, Mapping)
                    or active_identity.get("model") != model_name
                    or active_identity.get("provider") != "llama.cpp"
                    or active_identity.get("model_digest") != model.get("model_digest")
                    or not _sha256_digest(active_identity.get("runtime_fingerprint"))
                    or type(active_identity.get("session_id")) is not str
                    or not active_identity["session_id"].strip()):
                runtime_unavailable = True
                incomplete = True
                continue
            if not _sha256_digest(active_identity.get("runtime_closure_sha256")):
                runtime_closure_unverified = True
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
                and _sha256_digest(record.get("runtime_fingerprint"))
                and record.get("runtime_fingerprint") == active_identity.get("runtime_fingerprint")
                and _sha256_digest(record.get("runtime_closure_sha256"))
                and record.get("runtime_closure_sha256") == active_identity.get("runtime_closure_sha256")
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
            host_candidates = _host_status_candidates(
                host_results, model, record, current_host,
                lambda item: item.get("model") == model_name
                and item.get("runtime_fingerprint") == record.get("runtime_fingerprint")
                and _sha256_digest(item.get("runtime_closure_sha256"))
                and item.get("runtime_closure_sha256") == record.get("runtime_closure_sha256"),
            )
            host = next((item for item, status in host_candidates if status == "eligible"), None)
            if host is None:
                statuses = {status for _, status in host_candidates}
                incomplete |= "incomplete" in statuses or not statuses
                latency_rejected |= "over_budget" in statuses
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
                "runtime_fingerprint": record["runtime_fingerprint"],
                "runtime_closure_sha256": record["runtime_closure_sha256"],
                "device": host["device"], "p95_total_ms": host["p95_total_ms"],
                "latency_budget_ms": host["latency_budget_ms"],
            })
    if routes:
        return {"state": "green", "reason": "qualified_and_measured", "routes": routes}
    if incomplete:
        if unsupported_backend:
            return {"state": "grey", "reason": "backend_digest_pin_unavailable", "routes": []}
        if runtime_closure_unverified:
            return {"state": "grey", "reason": "runtime_closure_unverified", "routes": []}
        if runtime_unavailable:
            return {"state": "grey", "reason": "managed_runtime_unavailable", "routes": []}
        return {"state": "grey", "reason": "insufficient_or_stale_code_generation_evidence", "routes": []}
    if latency_rejected:
        return {"state": "red", "reason": "latency_budget_exceeded", "routes": []}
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
    code_generation_runtime_identity: Mapping[str, Any] | None = None,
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
        latency_rejected = False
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
            host_candidates = _host_status_candidates(
                host_results, model, record, current_host,
                lambda host: host.get("model") == model_name,
            )
            matched_host = next((host for host, status in host_candidates if status == "eligible"), None)
            if matched_host is None:
                statuses = {status for _, status in host_candidates}
                incomplete |= "incomplete" in statuses or not statuses
                latency_rejected |= "over_budget" in statuses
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
                "latency_budget_ms": matched_host["latency_budget_ms"],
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
        elif latency_rejected:
            cell = {"state": "red", "reason": "latency_budget_exceeded", "routes": []}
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
        code_generation_runtime_identity,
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
    # Latency updates select routes at request time; they must not churn advertised contracts.
    def stable_identity(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {
                key: stable_identity(item)
                for key, item in value.items()
                if key != "p95_total_ms"
            }
        if isinstance(value, list):
            items = [stable_identity(item) for item in value]
            return sorted(items, key=lambda item: json.dumps(
                item, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            )) if items and all(isinstance(item, Mapping) for item in items) else items
        return value

    encoded = json.dumps(stable_identity(basis), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {
        **basis,
        "generation_id": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
        "available_kinds": [kind for kind in ASSIST_KINDS if cells[kind]["state"] == "green"],
    }


def select_assist_route(
    manifest: Mapping[str, Any], kind: str, *, purpose: str, language: str,
    input_tokens: int, output_tokens: int, variant: str = "", label_count: int = 0,
    field_count: int = 0, prompt_contract_id: str = "",
) -> dict[str, Any] | None:
    """Enforce the complete qualified task envelope, not only an action name."""
    tasks = manifest.get("tasks", {})
    cell = tasks.get(kind) if isinstance(tasks, Mapping) else None
    if not isinstance(cell, Mapping) or cell.get("state") != "green":
        return None
    if type(input_tokens) is not int or input_tokens < 0:
        return None
    if type(output_tokens) is not int or output_tokens < 1:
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
        if (
            input_tokens > _positive_int(limits.get("max_input_tokens"))
            or output_tokens > _positive_int(limits.get("max_output_tokens"))
            or input_tokens + output_tokens > _positive_int(limits.get("max_context_tokens"))
        ):
            continue
        if kind == "classify" and (label_count < 1 or label_count > _positive_int(limits.get("max_labels"))):
            continue
        if kind == "extract" and (field_count < 1 or field_count > _positive_int(limits.get("max_fields"))):
            continue
        return dict(route)
    return None


def select_code_generation_route(
    manifest: Mapping[str, Any], action: str, *, input_tokens: int, output_tokens: int,
    variant: str, model_digest: str, prompt_contract_id: str,
    runtime_identity: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Require the current model, exact code-generation prompt, and measured envelope."""
    capabilities = manifest.get("capabilities", {})
    cell = capabilities.get("code_generation") if isinstance(capabilities, Mapping) else None
    if not isinstance(cell, Mapping) or cell.get("state") != "green":
        return None
    if (action not in CODE_GENERATION_ACTIONS or type(input_tokens) is not int or input_tokens < 0
            or type(output_tokens) is not int or output_tokens < 1
            or not isinstance(runtime_identity, Mapping)
            or runtime_identity.get("model") != variant
            or runtime_identity.get("provider") != "llama.cpp"
            or runtime_identity.get("model_digest") != model_digest
            or not _sha256_digest(runtime_identity.get("runtime_fingerprint"))
            or not _sha256_digest(runtime_identity.get("runtime_closure_sha256"))
            or type(runtime_identity.get("session_id")) is not str
            or not runtime_identity["session_id"].strip()):
        return None
    for route in cell.get("routes", ()):
        if not isinstance(route, Mapping):
            continue
        limits = route.get("limits", {})
        if not isinstance(limits, Mapping):
            continue
        if (route.get("action") != action or route.get("purpose") != CODE_GENERATION_PURPOSES[action]
                or route.get("model") != variant or route.get("model_digest") != model_digest
                or route.get("provider") != runtime_identity.get("provider")
                or route.get("runtime_fingerprint") != runtime_identity.get("runtime_fingerprint")
                or route.get("runtime_closure_sha256") != runtime_identity.get("runtime_closure_sha256")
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


def load_assist_manifest(
    config: Mapping[str, Any], *,
    code_generation_runtime_identity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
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
        code_generation_runtime_identity=code_generation_runtime_identity,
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
    output_tokens: int, prompt_contract_id: str, runtime_identity: Mapping[str, Any] | None = None,
    deadline: float | None = None,
) -> dict[str, Any] | None:
    """Select codegen evidence bound to the active, locked managed runtime session."""
    identity_reader = getattr(runtime, "qualified_model_identity", None)
    try:
        active_identity = identity_reader(model, deadline=deadline) if callable(identity_reader) else None
    except Exception:
        return None
    if (not isinstance(runtime_identity, Mapping)
            or not isinstance(active_identity, Mapping)
            or dict(runtime_identity) != dict(active_identity)
            or runtime_identity.get("model") != model
            or runtime_identity.get("provider") != "llama.cpp"
            or not _sha256_digest(runtime_identity.get("model_digest"))
            or not _sha256_digest(runtime_identity.get("runtime_fingerprint"))
            or not _sha256_digest(runtime_identity.get("runtime_closure_sha256"))
            or type(runtime_identity.get("session_id")) is not str
            or not runtime_identity["session_id"].strip()):
        return None
    return select_code_generation_route(
        load_assist_manifest(config, code_generation_runtime_identity=runtime_identity), action,
        input_tokens=input_tokens, output_tokens=output_tokens,
        variant=model, model_digest=runtime_identity["model_digest"],
        prompt_contract_id=prompt_contract_id, runtime_identity=runtime_identity,
    )
