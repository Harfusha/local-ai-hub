"""Validate paired model qualification evidence without activating artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import tempfile
import time
from typing import Any, Callable, Iterable

from .artifact_identity import artifact_bundle_sha256, artifact_sha256_map, sha256_file

_SPLITS = ("train", "dev", "test")
_CASE_FIELDS = frozenset({"id", "expected", "prediction", "confidence", "abstained", "latency_ms"})


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_number} is invalid JSON") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_number} must be an object")
            rows.append(row)
    if not rows:
        raise ValueError(f"{path} is empty")
    return rows


def _identity(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value


def bind_artifact_identity(manifest: dict[str, Any], artifact_dir: Path, training_run_path: Path,
                           *, evidence_class: str = "unverified") -> dict[str, Any]:
    """Bind paired qualification evidence to exact weights and training receipt."""
    training = _read_json(training_run_path)
    base_model = _identity(training.get("base_model"), "training base_model")
    base_revision = _identity(
        training.get("resolved_model_revision") or training.get("base_revision"),
        "training base revision",
    )
    candidate = manifest.get("candidate")
    candidate_model = candidate.get("model") if isinstance(candidate, dict) else None
    candidate_digest = candidate_model.get("artifact_sha256") if isinstance(candidate_model, dict) else None
    if not isinstance(candidate_digest, str) or len(candidate_digest) != 64 or any(
        character not in "0123456789abcdefABCDEF" for character in candidate_digest
    ):
        raise ValueError("candidate qualification report needs exact artifact_sha256")
    candidate_digest = candidate_digest.lower()
    artifacts = artifact_sha256_map(artifact_dir)
    bundle_digest = artifact_bundle_sha256(artifacts)
    if candidate_digest not in artifacts.values() and candidate_digest != bundle_digest:
        raise ValueError("candidate report artifact_sha256 does not match bound model files")
    if evidence_class not in {"unverified", "operator-reviewed-local", "synthetic-fixture"}:
        raise ValueError("unsupported evidence_class")
    provenance = manifest.get("provenance")
    if not isinstance(provenance, dict):
        raise ValueError("qualification evidence provenance is missing")
    provenance_hashes = {}
    for key in ("baseline_report_sha256", "candidate_report_sha256"):
        digest = provenance.get(key)
        if not isinstance(digest, str) or len(digest) != 64 or any(
                character not in "0123456789abcdefABCDEF" for character in digest
            ):
            raise ValueError(f"qualification provenance needs exact {key}")
        provenance_hashes[key] = digest.lower()
    declared_artifacts = manifest.get("candidate_artifacts")
    if declared_artifacts is not None and declared_artifacts != artifacts:
        raise ValueError("qualification candidate_artifacts do not match bound model files")
    training_run_sha256 = sha256_file(training_run_path)
    bound = dict(manifest)
    bound["candidate_artifacts"] = artifacts
    bound["candidate_artifact_bundle_sha256"] = bundle_digest
    bound["training_run_sha256"] = training_run_sha256
    bound["base_model"] = base_model
    bound["base_revision"] = base_revision
    bound["provenance"] = {
        "training_run_sha256": training_run_sha256,
        "candidate_artifact_bundle_sha256": bundle_digest,
        "baseline_report_sha256": provenance_hashes["baseline_report_sha256"],
        "candidate_report_sha256": provenance_hashes["candidate_report_sha256"],
        "base_model": base_model,
        "base_revision": base_revision,
        "evidence_class": evidence_class,
    }
    # Content binding detects mutations; it does not authenticate the producer
    # or validate the truth of caller-provided measurements.
    bound["activation_eligible"] = bool(
        evidence_class == "operator-reviewed-local"
        and training.get("status") == "succeeded"
        and manifest.get("decision_contract", {}).get("version")
        and manifest.get("decision_contract", {}).get("legal_options")
    )
    canonical = json.dumps(bound, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    bound["qualification_id"] = hashlib.sha256(canonical).hexdigest()
    return bound


def validate_splits(splits: dict[str, str | Path]) -> dict[str, Any]:
    """Hash split files and reject ID, group, or source leakage across them."""
    if set(splits) != set(_SPLITS):
        raise ValueError("dataset splits must declare exactly train, dev, and test")
    rows_by_split: dict[str, list[dict[str, Any]]] = {}
    hashes: dict[str, str] = {}
    for name in _SPLITS:
        path = Path(splits[name]).resolve(strict=True)
        if not path.is_file():
            raise ValueError(f"{name} split must be a file")
        rows = _read_jsonl(path)
        seen_ids: set[str] = set()
        for index, row in enumerate(rows, 1):
            _identity(row.get("id"), f"{name} row {index} id")
            _identity(row.get("group_id"), f"{name} row {index} group_id")
            if row["id"] in seen_ids:
                raise ValueError(f"duplicate id inside {name} split: {row['id']}")
            seen_ids.add(row["id"])
        rows_by_split[name] = rows
        hashes[name] = _sha256(path)
    for left_index, left in enumerate(_SPLITS):
        for right in _SPLITS[left_index + 1:]:
            left_rows, right_rows = rows_by_split[left], rows_by_split[right]
            for key in ("id", "group_id"):
                overlap = {row[key] for row in left_rows} & {row[key] for row in right_rows}
                if overlap:
                    raise ValueError(f"{key} leakage across {left}/{right}: {sorted(overlap)[:5]}")
            left_hashes = {row.get("source_sha256") for row in left_rows if row.get("source_sha256")}
            right_hashes = {row.get("source_sha256") for row in right_rows if row.get("source_sha256")}
            if left_hashes & right_hashes:
                raise ValueError(f"source_sha256 leakage across {left}/{right}")
    return {
        "sha256": hashlib.sha256("".join(f"{name}:{hashes[name]}\n" for name in _SPLITS).encode()).hexdigest(),
        "splits": {
            name: {"sha256": hashes[name], "row_count": len(rows_by_split[name]),
                   "group_count": len({row["group_id"] for row in rows_by_split[name]})}
            for name in _SPLITS
        },
    }


def _validate_report(report: dict[str, Any], *, label: str, dataset_sha256: str) -> dict[str, Any]:
    model = report.get("model")
    if not isinstance(model, dict):
        raise ValueError(f"{label} report needs model provenance")
    identity = {
        "name": _identity(model.get("name"), f"{label} model.name"),
        "revision": _identity(model.get("revision"), f"{label} model.revision"),
        "artifact_sha256": _identity(model.get("artifact_sha256"), f"{label} model.artifact_sha256").lower(),
    }
    if len(identity["artifact_sha256"]) != 64 or any(c not in "0123456789abcdef" for c in identity["artifact_sha256"]):
        raise ValueError(f"{label} model.artifact_sha256 must be a SHA-256 digest")
    if report.get("dataset_sha256") != dataset_sha256:
        raise ValueError(f"{label} report does not match the verified dataset split manifest")
    cases = report.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"{label} report needs per-case paired results")
    by_id = {}
    for index, case in enumerate(cases, 1):
        if not isinstance(case, dict):
            raise ValueError(f"{label} case {index} must be an object")
        if set(case) - _CASE_FIELDS:
            raise ValueError(f"{label} case {index} contains unsupported fields")
        case_id = _identity(case.get("id"), f"{label} case {index} id")
        if case_id in by_id:
            raise ValueError(f"duplicate {label} case id: {case_id}")
        if "expected" not in case or "prediction" not in case:
            raise ValueError(f"{label} case {case_id} needs expected and prediction")
        confidence = case.get("confidence")
        if confidence is not None and (isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not math.isfinite(confidence) or not 0 <= confidence <= 1):
            raise ValueError(f"{label} case {case_id} confidence must be in [0, 1]")
        latency = case.get("latency_ms")
        if latency is not None and (isinstance(latency, bool) or not isinstance(latency, (int, float)) or not math.isfinite(latency) or latency < 0):
            raise ValueError(f"{label} case {case_id} latency_ms must be finite and non-negative")
        if not isinstance(case.get("abstained", False), bool):
            raise ValueError(f"{label} case {case_id} abstained must be boolean")
        by_id[case_id] = case
    return {"model": identity, "cases": by_id}


def _metrics(cases: dict[str, dict[str, Any]]) -> dict[str, float | int]:
    total = len(cases)
    accepted = [case for case in cases.values() if not case.get("abstained", False)]
    correct = sum(case["prediction"] == case["expected"] for case in accepted)
    classes = sorted({case["expected"] for case in cases.values()})
    f1_values = []
    def effective_prediction(case):
        return "ABSTAIN" if case.get("abstained", False) else case["prediction"]

    for category in classes:
        tp = sum(effective_prediction(c) == category and c["expected"] == category for c in cases.values())
        fp = sum(effective_prediction(c) == category and c["expected"] != category for c in cases.values())
        fn = sum(c["expected"] == category and effective_prediction(c) != category for c in cases.values())
        denom = 2 * tp + fp + fn
        f1_values.append((2 * tp / denom) if denom else 0.0)
    confidence_rows = [c for c in accepted if c.get("confidence") is not None]
    latencies = [float(c["latency_ms"]) for c in cases.values() if c.get("latency_ms") is not None]
    result: dict[str, float | int] = {
        "cases": total,
        "coverage": len(accepted) / total,
        "accuracy": correct / len(accepted) if accepted else 0.0,
        "macro_f1": statistics.mean(f1_values) if f1_values else 0.0,
        "false_accepts": sum(not c.get("abstained", False) and c["prediction"] != c["expected"] for c in cases.values()),
    }
    abstention_cases = [case for case in cases.values() if case["expected"] == "ABSTAIN"]
    if abstention_cases:
        result["abstention_recall"] = sum(bool(case.get("abstained")) for case in abstention_cases) / len(abstention_cases)
        result["false_acceptance_rate"] = sum(not case.get("abstained", False) for case in abstention_cases) / len(abstention_cases)
    # Require complete measurements before exposing a thresholdable metric.
    if confidence_rows and len(confidence_rows) == len(accepted):
        bins: list[list[dict[str, Any]]] = [[] for _ in range(10)]
        for case in confidence_rows:
            bins[min(9, int(float(case["confidence"]) * 10))].append(case)
        result["ece_10"] = sum(
            abs(sum(float(c["confidence"]) for c in bucket)
                - sum(c["prediction"] == c["expected"] for c in bucket))
            for bucket in bins
        ) / len(confidence_rows)
    if latencies and len(latencies) == total:
        ordered = sorted(latencies)
        result["p50_latency_ms"] = statistics.median(ordered)
        result["p95_latency_ms"] = ordered[max(0, math.ceil(.95 * len(ordered)) - 1)]
    return result


def qualify_candidate(*, role: str, splits: dict[str, str | Path], baseline_report: dict[str, Any],
                      candidate_report: dict[str, Any], thresholds: dict[str, Any],
                      contract_version: str | None = None,
                      legal_options: list[str] | tuple[str, ...] | None = None) -> dict[str, Any]:
    """Produce evidence-backed shadow qualification; never activates a model."""
    _identity(role, "role")
    if not isinstance(thresholds, dict) or not thresholds:
        raise ValueError("qualification thresholds are required")
    dataset = validate_splits(splits)
    baseline = _validate_report(baseline_report, label="baseline", dataset_sha256=dataset["sha256"])
    candidate = _validate_report(candidate_report, label="candidate", dataset_sha256=dataset["sha256"])
    test_path = Path(splits["test"])
    test_rows = _read_jsonl(test_path)
    if _sha256(test_path) != dataset["splits"]["test"]["sha256"]:
        raise ValueError("test split changed during qualification")
    expected_by_id = {row["id"]: row.get("label", row.get("expected")) for row in test_rows}
    if set(baseline["cases"]) != set(expected_by_id) or set(candidate["cases"]) != set(expected_by_id):
        raise ValueError("reports must cover identical test case IDs from the verified split")
    for case_id, expected in expected_by_id.items():
        if expected is None or baseline["cases"][case_id]["expected"] != expected or candidate["cases"][case_id]["expected"] != expected:
            raise ValueError(f"report expected label does not match test split for {case_id}")
    baseline_metrics, candidate_metrics = _metrics(baseline["cases"]), _metrics(candidate["cases"])
    checks = {}
    for metric, minimum in thresholds.items():
        if isinstance(minimum, bool) or not isinstance(minimum, (int, float)) or not math.isfinite(minimum):
            raise ValueError(f"threshold {metric} must be finite numeric")
        if metric.endswith("_delta_min"):
            metric_name = metric.removesuffix("_delta_min")
            value, base = candidate_metrics.get(metric_name), baseline_metrics.get(metric_name)
            if value is None or base is None:
                raise ValueError(f"unsupported delta threshold: {metric}")
            checks[metric] = value - base >= minimum
        else:
            value = candidate_metrics.get(metric)
            if value is None:
                raise ValueError(f"unsupported threshold: {metric}")
            checks[metric] = value >= minimum if metric in {"coverage", "accuracy", "macro_f1", "abstention_recall"} else value <= minimum
    baseline_cases = [baseline["cases"][case_id] for case_id in sorted(baseline["cases"])]
    candidate_cases = [candidate["cases"][case_id] for case_id in sorted(candidate["cases"])]
    if contract_version is not None and (not isinstance(contract_version, str) or not contract_version.strip()):
        raise ValueError("contract_version must be non-empty")
    if legal_options is not None and (not isinstance(legal_options, (list, tuple)) or
                                      any(not isinstance(item, str) or not item for item in legal_options) or
                                      len(set(legal_options)) != len(legal_options)):
        raise ValueError("legal_options must be unique non-empty strings")
    baseline_digest = hashlib.sha256(json.dumps(baseline_report, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    candidate_digest = hashlib.sha256(json.dumps(candidate_report, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    return {
        "schema": "local-ai-hub-decision-qualification",
        "schema_version": 2,
        "trust_class": "local-content-bound-not-cryptographically-authenticated",
        "decision_contract": {"role": role, "version": contract_version,
                              "legal_options": list(legal_options) if legal_options is not None else None},
        "dataset": dataset,
        "baseline": {"model": baseline["model"], "metrics": baseline_metrics, "cases": baseline_cases},
        "candidate": {"model": candidate["model"], "metrics": candidate_metrics, "cases": candidate_cases},
        "thresholds": thresholds,
        "checks": checks,
        "recommendation": "shadow_candidate" if all(checks.values()) else "retain_baseline",
        "activation": "not_performed",
        "provenance": {"baseline_report_sha256": baseline_digest,
                       "candidate_report_sha256": candidate_digest},
        "activation_eligible": False,
    }


def measure_cpu_inference(predict: Callable[[Any], Any], samples: Iterable[Any], *, warmups: int = 2) -> dict[str, Any]:
    """Measure caller-supplied CPU inference; report process peak RSS when supported."""
    if type(warmups) is not int or not 0 <= warmups <= 10:
        raise ValueError("warmups must be an integer from 0 to 10")
    values = list(samples)
    if not values:
        raise ValueError("samples must not be empty")
    for sample in values[:warmups]:
        predict(sample)
    latencies = []
    for sample in values:
        started = time.perf_counter()
        predict(sample)
        latencies.append((time.perf_counter() - started) * 1000)
    memory: dict[str, Any] = {"available": False}
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

            get_process = ctypes.windll.kernel32.GetCurrentProcess
            get_process.restype = wintypes.HANDLE
            get_memory = ctypes.windll.psapi.GetProcessMemoryInfo
            get_memory.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
            get_memory.restype = wintypes.BOOL
            counters = Counters()
            counters.cb = ctypes.sizeof(counters)
            if get_memory(get_process(), ctypes.byref(counters), counters.cb):
                memory = {"available": True, "peak_working_set_bytes": int(counters.PeakWorkingSetSize)}
        else:
            import resource

            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            memory = {"available": True, "peak_working_set_bytes": int(peak * (1024 if os.name != "darwin" else 1))}
    except (ImportError, OSError, AttributeError):
        pass
    ordered = sorted(latencies)
    return {"device": "cpu", "samples": len(ordered), "warmups": warmups,
            "p50_latency_ms": statistics.median(ordered),
            "p95_latency_ms": ordered[max(0, math.ceil(.95 * len(ordered)) - 1)], "memory": memory}


def write_manifest(path: str | Path, manifest: dict[str, Any]) -> None:
    """Atomically create a new qualification manifest; never overwrite one."""
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"qualification manifest already exists: {output}")
    payload = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temporary_name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=output.parent, delete=False) as stream:
            temporary_name = stream.name
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary_name, output)
        except FileExistsError as exc:
            raise FileExistsError(f"qualification manifest already exists: {output}") from exc
    finally:
        if temporary_name and os.path.exists(temporary_name):
            os.unlink(temporary_name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    config = _read_json(args.input)
    base = args.input.parent
    reports = {}
    for name in ("baseline", "candidate"):
        value = config.get(name)
        reports[name] = _read_json((base / value).resolve()) if isinstance(value, str) else value
    raw_splits = config.get("splits")
    if not isinstance(raw_splits, dict):
        raise ValueError("input needs splits")
    split_paths = {name: (base / value).resolve() if isinstance(value, str) else Path(value) for name, value in raw_splits.items()}
    manifest = qualify_candidate(role=config.get("role"), splits=split_paths,
                                 baseline_report=reports["baseline"], candidate_report=reports["candidate"],
                                 thresholds=config.get("thresholds"),
                                 contract_version=config.get("contract_version"),
                                 legal_options=config.get("legal_options"))
    artifact_dir_value, training_run_value = config.get("candidate_artifact_dir"), config.get("training_run")
    if artifact_dir_value is not None or training_run_value is not None:
        if not isinstance(artifact_dir_value, str) or not isinstance(training_run_value, str):
            raise ValueError("artifact-bound qualification needs candidate_artifact_dir and training_run paths")
        artifact_dir = (base / artifact_dir_value).resolve()
        training_run_path = (base / training_run_value).resolve()
        manifest = bind_artifact_identity(manifest, artifact_dir, training_run_path,
                                          evidence_class=config.get("evidence_class", "unverified"))
    write_manifest(args.output, manifest)
    print(json.dumps({"recommendation": manifest["recommendation"], "manifest": str(args.output.resolve())}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
