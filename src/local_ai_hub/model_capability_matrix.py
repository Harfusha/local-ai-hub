"""Evidence-based eligibility for bounded local semantic assistance.

This module never runs inference, pulls weights, or probes hardware.  It combines
explicit installed-model identity, reproducible task evaluation and measured
host performance.  Missing evidence is unknown, not a model-size guess.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Mapping, Sequence
from typing import Any

ASSIST_KINDS = ("classify", "extract", "summarize")
ASSIST_OUTPUT_SCHEMAS = {
    "classify": "bounded_assist.classify.v1",
    "extract": "bounded_assist.extract.v1",
    "summarize": "bounded_assist.summarize.v1",
}
REPOSITORY_SEARCH_PURPOSE = "repository_search.v1"
ASSIST_PROMPT_CONTRACT_ID = "bounded_assist.prompt.v1"
EVIDENCE_SCHEMA_VERSION = 2
_MIN_EVALUATED_CASES = 20
_RECEIPT_FIELDS = ("receipt_id", "model_digest", "suite_version", "dataset_hash", "run_id", "evaluator_id")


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
    """Hash stable host hardware identity; deferred or incomplete probes stay unknown."""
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

    identity = {
        "platform": platform.strip().lower(), "os": os_name.strip().lower(),
        "arch": arch.strip().lower(), "cpu": " ".join(cpu_name.casefold().split()),
        "logical_cores": _positive_int(cpu.get("logical_cores")),
        "ram_total_gb": round(float(ram_gb), 1), "gpus": devices("gpus"), "npus": devices("npus"),
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _receipt_qualified(receipt: Mapping[str, Any], task_kind: str) -> bool:
    if any(type(receipt.get(field)) is not str or not receipt[field].strip() for field in _RECEIPT_FIELDS):
        return False
    return (
        _fresh(receipt) and receipt.get("passed") is True
        and _positive_int(receipt.get("case_count")) >= _MIN_EVALUATED_CASES
        and receipt.get("critical_failures") == 0
        and _positive_int(receipt.get("max_input_tokens")) > 0
        and _positive_int(receipt.get("max_output_tokens")) > 0
        and _positive_int(receipt.get("max_context_tokens")) > 0
        and type(receipt.get("purpose")) is str and bool(receipt["purpose"].strip())
        and type(receipt.get("language")) is str and bool(receipt["language"].strip())
        and receipt.get("output_schema_id") == ASSIST_OUTPUT_SCHEMAS.get(task_kind)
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


def resolve_assist_manifest(
    config: Mapping[str, Any],
    *,
    installed: Sequence[Mapping[str, Any]],
    qualifications: Sequence[Mapping[str, Any]],
    host_results: Sequence[Mapping[str, Any]],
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
                if (record.get("passed") is False or _positive_int(record.get("critical_failures")) > 0) and _receipt_qualified(
                    {**record, "passed": True, "critical_failures": 0}, kind
                ):
                    rejected = True
                else:
                    incomplete = True
                continue
            if (kind == "summarize" and record.get("purpose") == REPOSITORY_SEARCH_PURPOSE
                    and record.get("prompt_contract_id") != ASSIST_PROMPT_CONTRACT_ID):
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
                 h.get("model") == model_name and _measured_host_eligible(h, model, record, current_host)
                 and not (kind == "summarize" and record.get("purpose") == REPOSITORY_SEARCH_PURPOSE
                          and h.get("prompt_contract_id") != ASSIST_PROMPT_CONTRACT_ID)),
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
            cell = {"state": "green", "reason": "qualified_and_measured", "routes": matches}
        elif incomplete:
            cell = {"state": "grey", "reason": "insufficient_or_stale_evidence", "routes": []}
        elif rejected:
            cell = {"state": "red", "reason": "identity_or_qualification_failed", "routes": []}
        else:
            cell = {"state": "grey", "reason": "insufficient_task_evidence", "routes": []}
        cells[kind] = cell
    # Stable identity represents model/qualification/host evidence, not queue
    # pressure or a temporary residency choice.
    basis = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "profile": (cfg.get("_hardware", {}) if isinstance(cfg.get("_hardware"), Mapping) else
                    cfg.get("hardware", {})).get("profile", "unknown"),
        "tasks": cells,
    }
    encoded = json.dumps(basis, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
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
    if not isinstance(input_tokens, int) or input_tokens < 0:
        return None
    if not isinstance(output_tokens, int) or output_tokens < 1:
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
        if kind == "classify" and (label_count < 1 or label_count > _positive_int(limits.get("max_labels"))):
            continue
        if kind == "extract" and (field_count < 1 or field_count > _positive_int(limits.get("max_fields"))):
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
    )
