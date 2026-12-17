"""One evidence-derived capability manifest for installed semantic routes.

Resolution is deterministic and performs no inference, provisioning or network
probe. Task quality and host feasibility are deliberately separate. A model tag,
parameter count, profile or operator feature flag never supplies missing evidence.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import platform
from typing import Any

from .model_policy import ModelExecutionPolicy
from .model_quality import quality_floor_failures
from .operation_contracts import CAPABILITY_REGISTRY
from .host_identity import host_fingerprint as host_instance_fingerprint
from .preprocess_contract import FILE_CARD_OUTPUT_SCHEMA_ID, FILE_CARD_PROMPT_VERSION

SCHEMA_VERSION = 2
EVIDENCE_SCHEMA_VERSION = SCHEMA_VERSION
REPOSITORY_SEARCH_PURPOSE = "repository_search.v1"
ASSIST_PROMPT_CONTRACT_ID = "bounded_assist.prompt.v1"
ASSIST_KINDS = ("classify", "extract", "summarize")
ASSIST_OUTPUT_SCHEMAS = {
    "classify": "bounded_assist.classify.v1",
    "extract": "bounded_assist.extract.v1",
    "summarize": "bounded_assist.summarize.v1",
}
EMBEDDING_RETRIEVAL_PURPOSES = {
    "query": "embedding_retrieval.query.v1",
    "document": "embedding_retrieval.document.v1",
}
AUXILIARY_KINDS = ("embedding", "reranking", "laya_advice")
_AUXILIARY_COUNT = {"embedding": "items", "reranking": "candidates", "laya_advice": "payload_bytes"}
# These are projections of the existing operation registry, not another router.
_CAPABILITY_KINDS = {
    "semantic_analysis": "task.semantic_analysis",
    "repository_review": "repo.diff_review",
    "cross_file_design": "repo.solve",
    "code_generation": "task.code_generation",
    "advisory_text": "task.advisory_text",
    "speculative_lint": "task.speculative_lint",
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
TASK_ACTIONS.update({kind: (("local_ai_task", "assist"),) for kind in ASSIST_KINDS})
TASK_ACTIONS["semantic_analysis"] = tuple(
    operation for operation in TASK_ACTIONS["semantic_analysis"]
    if operation not in TASK_ACTIONS["repository_review"]
)
TASK_ACTIONS.update({
    "compress": (("local_ai_task", "compress"),), "preprocess": (), "embedding": (),
    "transcription": (("local_ai_task", "transcribe"),), "laya_advice": (),
})
TASK_KINDS = tuple(TASK_ACTIONS)
EXECUTION_IDENTITY_FIELDS = (
    "model_digest", "provider", "quantization", "tokenizer_digest",
    "template_digest", "prompt_contract", "recipe_version", "stop_contract",
    "execution_settings_hash",
)
RERANKER_PURPOSE = "rag_search.reranking.v1"
RERANKER_EVALUATION_ID = "rag_reranker.source_anchored.v1"
ONNX_ARTIFACT_DIGEST_FIELD = "onnx_artifact_sha256"
ONNX_EXPORT_CONTRACT_FIELD = "onnx_export_contract"
_MAX_ONNX_EXPORT_CONTRACT_BYTES = 16 * 1024
_EXISTING_TRAINED_EMBEDDING_PINS = {
    (
        "Harfusha/local-ai-hub-bge-small-en-v1-5-code",
        "7bdcdf89c776fadc557b189c42b754d89d7832d1",
        "1498c33b81574971cbbd14fb29a6a4936db2a87729fb417744055ea33ea79851",
    ): ("cs", "en"),
}
_MIN_EVALUATED_CASES = 20
_MAX_RECORDS = 512
_MAX_EVIDENCE_BYTES = 4 * 1024 * 1024
_RECEIPT_FIELDS = (
    "receipt_id", "suite_version", "dataset_hash", "run_id", "evaluator_id",
    "evidence_artifact_id", "purpose", "language", "domain", "modality",
)


def _text(value: Any) -> bool:
    return type(value) is str and bool(value.strip()) and value == value.strip() and "\0" not in value


def _existing_trained_embedding_languages(models: Mapping[str, Any]) -> tuple[str, ...] | None:
    model = models.get("embedding")
    revision = models.get("embedding_revision")
    sha256 = models.get("embedding_sha256")
    if not (_text(model) and _text(revision) and _sha256_digest(sha256)):
        return None
    return _EXISTING_TRAINED_EMBEDDING_PINS.get((model, revision, sha256))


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


def _nonnegative_int(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _positive_finite(value: Any) -> float:
    number = _finite_float(value)
    return number if number is not None and number > 0 else 0.0


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def execution_identity(record: Mapping[str, Any]) -> dict[str, str] | None:
    """Return the complete material execution identity, or no identity at all."""
    if not isinstance(record, Mapping) or any(not _text(record.get(k)) for k in EXECUTION_IDENTITY_FIELDS):
        return None
    return {key: record[key] for key in EXECUTION_IDENTITY_FIELDS}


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


def current_hardware_fingerprint(config: Mapping[str, Any] | None = None) -> str | None:
    """Fingerprint stable physical inventory without transient free-memory data."""
    hardware = config.get("_hardware", {}) if isinstance(config, Mapping) else {}
    if not isinstance(hardware, Mapping):
        return None
    ram = hardware.get("ram", {})
    ram = ram if isinstance(ram, Mapping) else {}
    gpus = hardware.get("gpus")
    cpu = hardware.get("cpu")
    if not isinstance(gpus, list) or not _positive_finite(ram.get("total_gb")) or not isinstance(cpu, Mapping):
        return None
    snapshot = {key: hardware[key] for key in ("platform", "os", "arch", "cpu", "gpus", "npus") if key in hardware}
    snapshot["ram"] = {"total_gb": ram.get("total_gb")}
    snapshot["gpus"] = [dict(gpu) if isinstance(gpu, Mapping) else gpu for gpu in gpus]
    for gpu in snapshot["gpus"]:
        if isinstance(gpu, dict):
            gpu.pop("vram_free_mb", None)
    try:
        return _digest(snapshot)
    except (TypeError, ValueError):
        return None


def _identity_matches(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    identity = execution_identity(left)
    return identity is not None and identity == execution_identity(right)


def _fresh(record: Mapping[str, Any]) -> bool:
    value = record.get("valid_until")
    if type(value) is not str:
        return False
    try:
        expiry = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return expiry.tzinfo is not None and expiry > datetime.now(timezone.utc)
    except (ValueError, OverflowError):
        return False


def _assist_identity_matches(model: Mapping[str, Any], receipt: Mapping[str, Any]) -> bool:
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
        return sorted(result, key=lambda item: json.dumps(
            item, sort_keys=True, default=str, separators=(",", ":"),
        ))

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


def _onnx_export_identity(record: Mapping[str, Any], host: Mapping[str, Any]) -> dict[str, Any] | None:
    """Require qualification and host measurement to bind one ONNX output."""
    artifact_digest = record.get(ONNX_ARTIFACT_DIGEST_FIELD)
    if not _sha256_digest(artifact_digest) or host.get(ONNX_ARTIFACT_DIGEST_FIELD) != artifact_digest:
        return None

    def contract_identity(value: Any) -> tuple[str, str, dict[str, Any]] | None:
        if (not isinstance(value, Mapping)
                or set(value) != {"contract_id", "parameters"}
                or not _text(value.get("contract_id"))
                or not isinstance(value.get("parameters"), Mapping)
                or not value.get("parameters")):
            return None
        try:
            encoded = json.dumps(
                value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
            ).encode("utf-8")
        except (TypeError, ValueError, OverflowError):
            return None
        if len(encoded) > _MAX_ONNX_EXPORT_CONTRACT_BYTES:
            return None
        normalized = json.loads(encoded)
        return value["contract_id"], hashlib.sha256(encoded).hexdigest(), normalized

    receipt_contract = contract_identity(record.get(ONNX_EXPORT_CONTRACT_FIELD))
    host_contract = contract_identity(host.get(ONNX_EXPORT_CONTRACT_FIELD))
    if (receipt_contract is None or host_contract is None
            or receipt_contract[:2] != host_contract[:2]):
        return None
    return {
        ONNX_ARTIFACT_DIGEST_FIELD: artifact_digest,
        "onnx_export_contract_id": receipt_contract[0],
        "onnx_export_contract_sha256": receipt_contract[1],
        ONNX_EXPORT_CONTRACT_FIELD: receipt_contract[2],
    }


def _is_onnx_backend(backend: Any) -> bool:
    return type(backend) is str and (
        backend.casefold() == "onnx" or backend.casefold().startswith("onnx-")
    )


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
    onnx_runtime_unbound = False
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
        host_candidates = [item for item in host_results if isinstance(item, Mapping)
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
                     and item.get("max_length") == record.get("max_length")]
        eligible_hosts: list[Mapping[str, Any]] = []
        for item in host_candidates:
            if _reranker_host_status(item) != "eligible":
                continue
            if _is_onnx_backend(item.get("backend")):
                if _onnx_export_identity(record, item) is None:
                    incomplete = True
                    continue
                # The current CrossEncoder loader cannot prove which ONNX
                # bytes its runtime session opened. Do not advertise a route
                # that the admission guard must reject.
                onnx_runtime_unbound = True
                continue
            eligible_hosts.append(item)
        host = eligible_hosts[0] if eligible_hosts else None
        if host is None:
            statuses = {_reranker_host_status(item) for item in host_candidates}
            incomplete |= "incomplete" in statuses or not statuses
            latency_rejected |= "over_budget" in statuses
            continue
        route = {
            "model": model_name, "model_digest": model["model_digest"],
            "purpose": record["purpose"], "evaluation_id": record["evaluation_id"],
            "runtime_fingerprint": record["runtime_fingerprint"],
            "language_coverage": record["language_coverage"],
            "receipt_id": record["receipt_id"], "dataset_hash": record["dataset_hash"],
            "host_fingerprint": current_host, "backend": host["backend"], "device": host["device"],
            "max_candidates": record["max_candidates"], "max_length": record["max_length"],
            "p95_total_ms": host["p95_total_ms"], "latency_budget_ms": host["latency_budget_ms"],
        }
        matches.append(route)
    if not enabled:
        return {"state": "red", "reason": "tasks_disabled", "routes": []}
    if matches:
        matches.sort(key=lambda route: (float(route["p95_total_ms"]), route["model"], route["receipt_id"]))
        return {"state": "green", "reason": "qualified_and_measured", "routes": matches}
    if onnx_runtime_unbound:
        return {"state": "grey", "reason": "onnx_runtime_artifact_unbound", "routes": []}
    if incomplete:
        return {"state": "grey", "reason": "insufficient_or_stale_retrieval_evidence", "routes": []}
    if latency_rejected:
        return {"state": "red", "reason": "latency_budget_exceeded", "routes": []}
    if rejected:
        return {"state": "red", "reason": "retrieval_evaluation_failed", "routes": []}
    return {"state": "grey", "reason": "insufficient_or_stale_retrieval_evidence" if incomplete else "no_retrieval_qualification", "routes": []}


def _receipt_qualified(receipt: Mapping[str, Any], task_kind: str) -> bool:
    required = ("receipt_id", "suite_version", "dataset_hash", "run_id", "evaluator_id", "evidence_artifact_id")
    if any(type(receipt.get(field)) is not str or not receipt[field].strip() for field in required):
        return False
    return (
        receipt.get("revoked") is not True and _fresh(receipt) and receipt.get("passed") is True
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
    if not _assist_identity_matches(model, host):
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
    if not p95:
        return "incomplete"
    if _positive_int(host.get("peak_memory_bytes")) <= 0:
        return "incomplete"
    memory_limit = _positive_int(host.get("memory_budget_bytes"))
    if not memory_limit or _positive_int(host["peak_memory_bytes"]) > memory_limit:
        return "incomplete"
    latency_budget = _positive_finite(host.get("latency_budget_ms"))
    if not latency_budget:
        return "incomplete"
    return "over_budget" if p95 > latency_budget else "eligible"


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
    if not _text(receipt.get("output_schema_id")):
        return "output_schema_missing"
    expected_schema = ASSIST_OUTPUT_SCHEMAS.get(str(receipt.get("task_kind")))
    if expected_schema and receipt.get("output_schema_id") != expected_schema:
        return "output_schema_mismatch"
    if receipt.get("task_kind") == "preprocess":
        if receipt.get("output_schema_id") != FILE_CARD_OUTPUT_SCHEMA_ID:
            return "output_schema_mismatch"
        if receipt.get("prompt_contract_id") != FILE_CARD_PROMPT_VERSION:
            return "prompt_contract_mismatch"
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
                 host_fingerprint_id: str, hardware_fingerprint_id: str | None) -> str | None:
    if not _identity_matches(model, host) or host.get("host_id") != host_id:
        return "host_identity_mismatch"
    if "host_fingerprint" in host and (
        not host_fingerprint_id or host.get("host_fingerprint") != host_fingerprint_id
    ):
        return "host_identity_mismatch"
    if not hardware_fingerprint_id or host.get("hardware_fingerprint") != hardware_fingerprint_id:
        return "host_hardware_changed_or_unknown"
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
    p95_total = _positive_finite(host.get("p95_total_ms"))
    if not p95_total:
        return "host_latency_unknown"
    latency_budget = _positive_finite(host.get("latency_budget_ms"))
    if not latency_budget:
        return "host_latency_budget_unknown"
    if p95_total > latency_budget:
        return "host_latency_budget_exceeded"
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


def _host_task_matches(host: Mapping[str, Any], receipt: Mapping[str, Any]) -> bool:
    return all(host.get(key) == receipt.get(key) for key in (
        "task_kind", "purpose", "language", "output_schema_id", "receipt_id",
    ))


def _embedding_retrieval_cell(
    config: Mapping[str, Any], qualifications: Sequence[Mapping[str, Any]] = (),
    host_results: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Resolve reviewed retrieval evidence for the configured model and host."""
    features = config.get("features", {})
    features = features if isinstance(features, Mapping) else {}
    if features.get("rag", True) is not True:
        return {"state": "red", "reason": "rag_disabled", "routes": []}
    if features.get("local_models", True) is not True:
        return {"state": "grey", "reason": "local_models_disabled", "routes": []}
    models = config.get("models", {})
    models = models if isinstance(models, Mapping) else {}
    expected_model = models.get("embedding")
    current_host = host_fingerprint(config.get("_hardware", config.get("hardware", {})))
    if not _text(expected_model) or not current_host:
        return {"state": "grey", "reason": "host_or_model_identity_unavailable", "routes": []}

    model_revision = models.get("embedding_revision")
    weight_sha256 = models.get("embedding_sha256")
    trained_model = any(expected_model == pin[0] for pin in _EXISTING_TRAINED_EMBEDDING_PINS)

    routes: list[dict[str, Any]] = []
    incomplete = False
    rejected = False
    latency_rejected = False
    for record in _safe_records(qualifications):
        purpose = record.get("purpose")
        language = record.get("language")
        if record.get("model") != expected_model or purpose not in EMBEDDING_RETRIEVAL_PURPOSES.values():
            continue
        if (not _sha256_digest(record.get("model_digest"))
                or not _sha256_digest(record.get("dataset_hash"))
                or not _sha256_digest(record.get("runtime_fingerprint"))
                or not _text(record.get("receipt_id")) or not _text(language)
                or record.get("evaluation_kind") != "held_out"
                or record.get("operator_reviewed") is not True
                or not _text(record.get("reviewer_id")) or not _fresh(record)):
            incomplete = True
            continue
        artifact = record.get("artifact_attestation")
        if (not isinstance(artifact, Mapping)
                or artifact.get("artifact_digest") != record.get("model_digest")
                or artifact.get("pin_mode") != "immutable_digest"
                or not _text(artifact.get("attestation_id"))):
            incomplete = True
            continue
        # The immutable snapshot tree digest and the configured weight digest
        # identify different bytes. Bind the reviewed tree to the configured pin.
        if trained_model and (
            not _text(model_revision) or not _sha256_digest(weight_sha256)
            or artifact.get("source_revision") != model_revision
            or artifact.get("source_weight_sha256") != weight_sha256
        ):
            incomplete = True
            continue
        if record.get("passed") is not True:
            rejected = True
            continue
        backend, device = record.get("backend"), record.get("device")
        if not _text(backend) or not _text(device):
            incomplete = True
            continue
        candidates = [host for host in _safe_records(host_results)
                      if host.get("model") == expected_model
                      and host.get("model_digest") == record.get("model_digest")
                      and host.get("qualification_receipt_id") == record.get("receipt_id")
                      and host.get("backend") == backend and host.get("device") == device
                      and host.get("runtime_fingerprint") == record.get("runtime_fingerprint")
                      and host.get("host_fingerprint") == current_host]
        host = next((item for item in candidates if item.get("measured") is True
                     and item.get("measurement_kind") == "live" and _fresh(item)
                     and _positive_int(item.get("sample_count")) >= 20
                     and _positive_finite(item.get("p95_total_ms"))
                     and _positive_finite(item.get("latency_budget_ms"))
                     and _positive_finite(item.get("peak_memory_bytes"))
                     and _positive_finite(item.get("memory_budget_bytes"))
                     and item["p95_total_ms"] <= item["latency_budget_ms"]
                     and item["peak_memory_bytes"] <= item["memory_budget_bytes"]), None)
        if host is None:
            incomplete |= not any(
                _positive_finite(item.get("p95_total_ms"))
                and _positive_finite(item.get("latency_budget_ms"))
                and item["p95_total_ms"] > item["latency_budget_ms"]
                for item in candidates if isinstance(item, Mapping)
            )
            latency_rejected |= any(
                _positive_finite(item.get("p95_total_ms"))
                and _positive_finite(item.get("latency_budget_ms"))
                and item["p95_total_ms"] > item["latency_budget_ms"]
                for item in candidates if isinstance(item, Mapping)
            )
            continue
        routes.append({
            "model": expected_model, "model_digest": record["model_digest"],
            "purpose": purpose, "language": language, "backend": backend, "device": device,
            "runtime_fingerprint": record["runtime_fingerprint"],
            "artifact_attestation": dict(artifact), "receipt_id": record["receipt_id"],
            "host_fingerprint": current_host,
            "p95_total_ms": host["p95_total_ms"], "latency_budget_ms": host["latency_budget_ms"],
            "peak_memory_bytes": host["peak_memory_bytes"], "memory_budget_bytes": host["memory_budget_bytes"],
        })
    if routes:
        routes.sort(key=lambda route: (route["purpose"], route["language"], route["backend"], route["device"]))
        return {"state": "green", "reason": "qualified_and_measured", "routes": routes}
    if latency_rejected:
        return {"state": "red", "reason": "latency_budget_exceeded", "routes": []}
    if rejected:
        return {"state": "red", "reason": "retrieval_evaluation_failed", "routes": []}
    return {"state": "grey", "reason": "insufficient_or_stale_retrieval_evidence" if incomplete else "embedding_retrieval_evidence_unavailable", "routes": []}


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
    embedding_retrieval_qualifications: Sequence[Mapping[str, Any]] = (),
    embedding_retrieval_host_results: Sequence[Mapping[str, Any]] = (),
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
    hardware_fingerprint_id = current_hardware_fingerprint(cfg)
    inventory, receipts, measurements = map(_safe_records, (installed, qualifications, host_results))
    revoked_ids = {row.get("receipt_id") for row in receipts
                   if row.get("revoked") is True and _text(row.get("receipt_id"))}
    cells: dict[str, dict[str, Any]] = {}
    for kind in TASK_KINDS:
        routes: list[dict[str, Any]] = []
        diagnostics: list[dict[str, str]] = []
        quality_eligible = False
        blocked = False
        latency_rejected = False
        host_incomplete = False
        for record in receipts:
            if record.get("task_kind") != kind:
                continue
            reason = "qualification_revoked" if record.get("receipt_id") in revoked_ids else _qualification_reason(record)
            if reason:
                blocked = blocked or reason in {"task_quality_failed", "qualification_revoked"}
                diagnostics.append({"receipt_id": str(record.get("receipt_id", "")), "reason": reason})
                continue
            model = next((item for item in inventory if item.get("model") == record.get("model")
                          and _identity_matches(item, record)), None)
            quality_eligible = True
            if model is None:
                host_incomplete = True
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
            candidates = [host for host in measurements if host.get("model") == model.get("model")]
            matching = [host for host in candidates
                        if _host_task_matches(host, record)
                        and _host_reason(host, model, host_id, hardware_fingerprint, hardware_fingerprint_id) is None]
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
                                             "hardware_fingerprint": hardware_fingerprint_id,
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
                    "hardware_fingerprint": hardware_fingerprint_id,
                    "output_schema_id": record.get("output_schema_id"),
                    "prompt_contract_id": record.get("prompt_contract_id"),
                    "limits": limits, "receipt_id": record["receipt_id"],
                    "dataset_hash": record["dataset_hash"], "suite_version": record["suite_version"],
                    "evidence_artifact_id": record["evidence_artifact_id"],
                    "qualification_id": qualification_id, "host_id": host_id,
                    "device": host["device"], "device_kind": host["device_kind"],
                    "runtime_version": host["runtime_version"],
                    "p95_total_ms": p95, "latency_budget_ms": host["latency_budget_ms"],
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
                            route["execution_parameters"] = json.loads(json.dumps(
                                normalized_parameters, allow_nan=False, separators=(",", ":"),
                            ))
                    except (TypeError, ValueError, OverflowError):
                        pass
                routes.append(route)
                admitted = True
            if not admitted:
                reasons = [_host_reason(host, model, host_id, hardware_fingerprint, hardware_fingerprint_id) for host in candidates]
                if reasons and all(reason == "host_latency_budget_exceeded" for reason in reasons):
                    latency_rejected = True
                else:
                    host_incomplete = True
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
        elif latency_rejected and not host_incomplete:
            state, reason, routes = "red", "latency_budget_exceeded", []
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
    result["capabilities"]["embedding_retrieval"] = _embedding_retrieval_cell(
        cfg, embedding_retrieval_qualifications, embedding_retrieval_host_results,
    )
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
        if execution is not None and not _identity_matches(route, execution):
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


def capability_evidence_path(config: Mapping[str, Any]) -> Path | None:
    server = config.get("server", {})
    server = server if isinstance(server, Mapping) else {}
    state_dir = server.get("state_dir")
    if not _text(state_dir):
        return None
    try:
        return Path(state_dir).expanduser() / "model-capability-evidence.json"
    except (OSError, ValueError):
        return None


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


def load_execution_manifest(config: Mapping[str, Any], *, evidence: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Revalidate bounded source evidence; ignore all precomputed green flags."""
    if evidence is None:
        evidence = load_capability_evidence(config)
    return resolve_execution_manifest(config, installed=_safe_records(evidence.get("installed", [])),
                                      qualifications=_safe_records(evidence.get("qualifications", [])),
                                      host_results=_safe_records(evidence.get("host_results", [])),
                                      reranker_qualifications=_safe_records(evidence.get("reranker_qualifications", [])),
                                      reranker_host_results=_safe_records(evidence.get("reranker_host_results", [])),
                                      embedding_retrieval_qualifications=_safe_records(evidence.get("embedding_retrieval_qualifications", [])),
                                      embedding_retrieval_host_results=_safe_records(evidence.get("embedding_retrieval_host_results", [])))


def resolve_bounded_assist_manifest(config: Mapping[str, Any], *, installed: Sequence[Mapping[str, Any]],
                                     qualifications: Sequence[Mapping[str, Any]],
                                      host_results: Sequence[Mapping[str, Any]],
                                      reranker_qualifications: Sequence[Mapping[str, Any]] = (),
                                      reranker_host_results: Sequence[Mapping[str, Any]] = (),
                                      embedding_retrieval_qualifications: Sequence[Mapping[str, Any]] = (),
                                      embedding_retrieval_host_results: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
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
        latency_rejected = False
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
            host_candidates = [item for item in host_results if isinstance(item, Mapping)
                               and item.get("model") == model_name]
            host = next((item for item in host_candidates
                         if _measured_host_eligible(item, model, record, current_host)), None)
            if host is None:
                statuses = {_measured_host_status(item, model, record, current_host)
                            for item in host_candidates}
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
            routes.append({
                "model": model_name, "model_digest": model["model_digest"],
                "provider": model["provider"], "quantization": model["quantization"],
                "task_kind": kind, "purpose": record["purpose"], "language": record["language"],
                "domain": "general", "modality": "text",
                "output_schema_id": record["output_schema_id"],
                "prompt_contract_id": record["prompt_contract_id"],
                "limits": limits, "receipt_id": record["receipt_id"],
                "host_fingerprint": current_host, "device": host["device"],
                "p95_total_ms": host["p95_total_ms"], "latency_budget_ms": host["latency_budget_ms"],
            })
        if not enabled:
            cell = {"state": "red", "reason": "tasks_disabled", "routes": []}
        elif routes:
            routes.sort(key=lambda route: (float(route["p95_total_ms"]), route["model"], route["purpose"], route["language"]))
            cell = {"state": "green", "reason": "qualified_and_measured", "routes": routes}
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
        cfg, installed, _safe_records(reranker_qualifications), _safe_records(reranker_host_results), current_host,
    )
    embedding_retrieval = _embedding_retrieval_cell(
        cfg, embedding_retrieval_qualifications, embedding_retrieval_host_results,
    )
    basis = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "profile": (cfg.get("_hardware", {}) if isinstance(cfg.get("_hardware"), Mapping)
                    else cfg.get("hardware", {})).get("profile", "unknown"),
        "tasks": cells,
        "capabilities": {"reranking": reranking, "embedding_retrieval": embedding_retrieval},
    }
    # Measurement changes rerank routes at request time, not schema identity.
    def stable_identity(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {key: stable_identity(item) for key, item in value.items() if key != "p95_total_ms"}
        if isinstance(value, list):
            items = [stable_identity(item) for item in value]
            return sorted(items, key=lambda item: json.dumps(
                item, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            )) if items and all(isinstance(item, Mapping) for item in items) else items
        return value

    encoded = json.dumps(stable_identity(basis), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {
        **basis, "generation_id": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
        "available_kinds": [kind for kind in ASSIST_KINDS if cells[kind]["state"] == "green"],
    }


def _assist_projection(manifest: Mapping[str, Any]) -> dict[str, Any]:
    return {**manifest, "tasks": {kind: manifest["tasks"][kind] for kind in ASSIST_KINDS},
            "available_kinds": [kind for kind in ASSIST_KINDS if kind in manifest["available_kinds"]]}


def resolve_assist_manifest(config: Mapping[str, Any], *, installed: Sequence[Mapping[str, Any]],
                            qualifications: Sequence[Mapping[str, Any]],
                            host_results: Sequence[Mapping[str, Any]],
                            reranker_qualifications: Sequence[Mapping[str, Any]] = (),
                            reranker_host_results: Sequence[Mapping[str, Any]] = (),
                            embedding_retrieval_qualifications: Sequence[Mapping[str, Any]] = (),
                            embedding_retrieval_host_results: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Project assist tasks from the complete execution identity matrix."""
    projection = _assist_projection(resolve_execution_manifest(
        config, installed=installed, qualifications=qualifications, host_results=host_results,
        reranker_qualifications=reranker_qualifications, reranker_host_results=reranker_host_results,
        embedding_retrieval_qualifications=embedding_retrieval_qualifications,
        embedding_retrieval_host_results=embedding_retrieval_host_results,
    ))
    return projection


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
        if (
            input_tokens > _positive_int(limits.get("max_input_tokens"))
            or output_tokens > _positive_int(limits.get("max_output_tokens"))
            or input_tokens + output_tokens > _positive_int(limits.get("max_context_tokens"))
        ):
            continue
        if kind == "classify" and (type(label_count) is not int or label_count < 1
                                    or label_count > _positive_int(limits.get("max_labels"))):
            continue
        if kind == "extract" and (type(field_count) is not int or field_count < 1
                                   or field_count > _positive_int(limits.get("max_fields"))):
            continue
        return dict(route)
    return None


def select_assist_route(manifest: Mapping[str, Any], kind: str, *, purpose: str, language: str,
                        input_tokens: int, output_tokens: int, variant: str = "",
                        label_count: int = 0, field_count: int = 0,
                        prompt_contract_id: str = "") -> dict[str, Any] | None:
    """Select from either the full execution matrix or strict bounded-assist manifest."""
    if isinstance(manifest, Mapping) and "host_id" in manifest:
        route = select_task_route(
            manifest, kind, purpose=purpose, language=language, input_tokens=input_tokens,
            output_tokens=output_tokens, variant=variant, label_count=label_count,
            field_count=field_count,
        )
        if route is not None and prompt_contract_id and route.get("prompt_contract_id") != prompt_contract_id:
            return None
        return route
    return _select_bounded_assist_route(
        manifest, kind, purpose=purpose, language=language, input_tokens=input_tokens,
        output_tokens=output_tokens, variant=variant, label_count=label_count,
        field_count=field_count, prompt_contract_id=prompt_contract_id,
    )


def select_embedding_retrieval_route(
    manifest: Mapping[str, Any], *, operation: str, model: str, backend: str,
    device: str, language: str | None = None,
) -> dict[str, Any] | None:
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
    unresolved = {"default", "unknown", "unspecified", "none"}
    if backend.strip().casefold() in unresolved or device.strip().casefold() in unresolved:
        return None
    if backend.strip().casefold() == "ollama":
        return None
    matches = []
    for route in cell.get("routes", ()):
        if not isinstance(route, Mapping):
            continue
        if (route.get("purpose") != purpose or route.get("model") != model
                or (backend.casefold() != "auto" and route.get("backend") != backend)
                or (device.casefold() != "auto" and route.get("device") != device)
                or route.get("language") != language):
            continue
        artifact = route.get("artifact_attestation")
        if not isinstance(artifact, Mapping):
            continue
        if (artifact.get("artifact_digest") != route.get("model_digest")
                or artifact.get("pin_mode") != "immutable_digest"
                or not _text(artifact.get("attestation_id"))):
            continue
        if (not _sha256_digest(route.get("model_digest"))
                or not _text(route.get("host_fingerprint"))
                or not _text(route.get("receipt_id"))
                or not _sha256_digest(route.get("runtime_fingerprint"))):
            continue
        matches.append(route)
    return dict(matches[0]) if len(matches) == 1 else None


def current_embedding_retrieval_route(
    config: Mapping[str, Any], *, operation: str, language: str | None = None,
) -> dict[str, Any] | None:
    """Return the configured embedding route; evaluation receipts are advisory."""
    if operation not in {"query", "document"}:
        return None
    features = config.get("features", {})
    features = features if isinstance(features, Mapping) else {}
    if features.get("rag", True) is False or features.get("local_models", True) is False:
        return None
    models = config.get("models", {})
    models = models if isinstance(models, Mapping) else {}
    model_value = models.get("embedding")
    model = model_value.strip() if isinstance(model_value, str) else ""
    if not model:
        model = "qwen3-embedding:0.6b"
    if not model or "\0" in model:
        return None
    backend_value = models.get("embedding_backend")
    device_value = models.get("embedding_device")
    backend = backend_value.strip().casefold() if isinstance(backend_value, str) and backend_value.strip() else "auto"
    device = device_value.strip().casefold() if isinstance(device_value, str) and device_value.strip() else "auto"
    language_value = language.strip().casefold() if isinstance(language, str) and language.strip() else None
    route: dict[str, Any] = {
        "operation": operation,
        "model": model,
        "backend": backend,
        "device": device,
        "language": language_value,
    }
    digest_value = models.get("embedding_digest") or models.get("embedding_sha256")
    revision_value = models.get("embedding_revision")
    if isinstance(digest_value, str) and digest_value.strip():
        route["model_digest"] = digest_value.strip()
    if isinstance(revision_value, str) and revision_value.strip():
        route["model_revision"] = revision_value.strip()
    return route


def load_capability_projections(config: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build both views from the same bounded evidence read."""
    evidence = load_capability_evidence(config)
    return (load_execution_manifest(config, evidence=evidence),
            load_assist_manifest(config, evidence=evidence))


def load_assist_manifest(config: Mapping[str, Any], *, evidence: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Read bounded reviewed evidence, not a pre-computed, writable green flag."""
    if evidence is None:
        evidence = load_capability_evidence(config)
    return resolve_bounded_assist_manifest(
        config,
        installed=_safe_records(evidence.get("installed", [])),
        qualifications=_safe_records(evidence.get("qualifications", [])),
        host_results=_safe_records(evidence.get("host_results", [])),
        reranker_qualifications=_safe_records(evidence.get("reranker_qualifications", [])),
        reranker_host_results=_safe_records(evidence.get("reranker_host_results", [])),
        embedding_retrieval_qualifications=_safe_records(evidence.get("embedding_retrieval_qualifications", [])),
        embedding_retrieval_host_results=_safe_records(evidence.get("embedding_retrieval_host_results", [])),
    )
