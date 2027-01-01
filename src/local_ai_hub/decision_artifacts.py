"""Pinned, locally activated artifacts for compact decision classifiers."""

from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import tempfile
import time
from typing import Any, Iterator, Mapping

from .classical_decisions import LinearDecisionModel
from .laya_decisions import DecisionCategory, allowed_decision_options
from .qualification_metrics import decision_promotion_ready

_FORMAT = "local-ai-hub-decision-activation-v1"
DEFAULT_MODEL_STORE_ROOT = Path("C:/AI/models")
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_ACTIVE = Path("models/decision_ml/active.json")
_HISTORY = Path("models/decision_ml/history")
_ROLE_FIELDS = {"artifact_path", "artifact_sha256", "contract_version", "qualification_path",
                "qualification_sha256", "qualification_id", "legal_options", "activated_revision",
                "operator_reason"}


@lru_cache(maxsize=8)
def _cached_model(path: str, artifact_sha256: str) -> LinearDecisionModel:
    # Verify the exact bytes parsed on a cache miss. The caller's earlier
    # digest check alone cannot protect against replacement before this read.
    with Path(path).open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != artifact_sha256:
        raise ValueError("active decision artifact digest changed")
    return LinearDecisionModel.from_dict(json.loads(raw.decode("utf-8")))


@lru_cache(maxsize=32)
def _cached_qualification(path: str, qualification_sha256: str, role: str,
                          artifact_sha256: str, contract_version: str) -> None:
    with Path(path).open("rb") as stream:
        raw = stream.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != qualification_sha256:
        raise ValueError("active decision qualification digest changed")
    report = json.loads(raw)
    if not isinstance(report, dict):
        raise ValueError("qualification report must be an object")
    _qualified(report, role, artifact_sha256, contract_version, allow_legacy=True)


def clear_decision_model_cache() -> None:
    """Release parsed CPU artifacts and qualification checks after maintenance."""
    _cached_model.cache_clear()
    _cached_qualification.cache_clear()


def activate_candidate(state_dir: str | Path, *, role: str, artifact_path: str | Path,
                       qualification_path: str | Path, contract_version: str,
                       operator_reason: str, operator_approved: bool,
                       expected_revision: int,
                       model_store_dir: str | Path | None = None) -> dict[str, Any]:
    """Activate a passing, paired-qualified artifact after local operator approval."""
    options = _registered_options(role)
    if operator_approved is not True or not isinstance(operator_reason, str) or not operator_reason.strip():
        raise PermissionError("explicit operator approval and a reason are required")
    if not isinstance(contract_version, str) or not contract_version.strip() or len(contract_version) > 128:
        raise ValueError("contract_version must be non-empty")
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("expected_revision must be a non-negative integer")
    root = _root(state_dir)
    model_store = _model_store_root(model_store_dir)
    artifact = _file(model_store, artifact_path, 4 * 1024 * 1024)
    qualification = _file(root, qualification_path, 2 * 1024 * 1024)
    artifact_sha, qualification_sha = _digest(artifact), _digest(qualification)
    model = LinearDecisionModel.load(artifact)
    if model.role != role or set(model.options) != set(options):
        raise ValueError("artifact role or options do not match registered contract")
    report = _json(qualification, 2 * 1024 * 1024)
    _qualified(report, role, artifact_sha, contract_version)
    target = root / _ACTIVE
    target.parent.mkdir(parents=True, exist_ok=True)
    _no_links(root, target.parent)
    with _lock(root):
        current = _manifest(root)
        if current["revision"] != expected_revision:
            raise ValueError("active decision manifest revision changed")
        _archive(root, current)
        revision = current["revision"] + 1
        reason = operator_reason.strip()[:1000]
        roles = dict(current["roles"])
        roles[role] = {
            "artifact_path": artifact.relative_to(model_store).as_posix(), "artifact_sha256": artifact_sha,
            "contract_version": contract_version,
            "qualification_path": qualification.relative_to(root).as_posix(),
            "qualification_sha256": qualification_sha, "qualification_id": qualification_sha,
            "legal_options": list(options), "activated_revision": revision, "operator_reason": reason,
        }
        active = {"format": _FORMAT, "revision": revision, "roles": roles,
                  "last_change": {"kind": "activate", "role": role, "reason": reason, "at": time.time()}}
        _atomic(target, active)
    return {"revision": revision, "role": role, "artifact_sha256": artifact_sha,
            "qualification_id": qualification_sha}


def resolve_active_decision(state_dir: str | Path, *, role: str, contract_version: str,
                            legal_options: list[str] | tuple[str, ...],
                            model_store_dir: str | Path | None = None) -> tuple[LinearDecisionModel, int] | None:
    """Resolve an active model only when pinned files and contracts still match."""
    registered = _registered_options(role)
    if (not isinstance(contract_version, str) or not contract_version.strip()
            or type(legal_options) not in (list, tuple) or not legal_options
            or any(not isinstance(item, str) or item not in registered for item in legal_options)
            or len(set(legal_options)) != len(legal_options)):
        raise ValueError("runtime decision contract or legal options are invalid")
    root = _root(state_dir)
    model_store = _model_store_root(model_store_dir)
    path = root / _ACTIVE
    _no_links(root, path)
    if not path.exists():
        return None
    manifest = _manifest(root)
    record = manifest["roles"].get(role)
    if record is None:
        return None
    _validate_record(record)
    if record["contract_version"] != contract_version or record["legal_options"] != list(registered):
        return None
    artifact = _relative_file(model_store, record["artifact_path"], 4 * 1024 * 1024)
    qualification = _relative_file(root, record["qualification_path"], 2 * 1024 * 1024)
    if (_digest(artifact) != record["artifact_sha256"] or _digest(qualification) != record["qualification_sha256"]
            or record["qualification_id"] != record["qualification_sha256"]):
        raise ValueError("active decision digest changed")
    _cached_qualification(str(qualification), record["qualification_sha256"], role,
                          record["artifact_sha256"], contract_version)
    model = _cached_model(str(artifact), record["artifact_sha256"])
    if model.role != role or set(model.options) != set(registered):
        raise ValueError("active decision artifact no longer matches registered contract")
    return model, manifest["revision"]


def decision_artifact_status(state_dir: str | Path, *,
                             model_store_dir: str | Path | None = None) -> dict[str, Any]:
    """Report pinned artifact integrity without exposing paths or running inference."""
    root = _root(state_dir)
    model_store = _model_store_root(model_store_dir)
    manifest = _manifest(root)
    roles = {}
    for role, record in manifest["roles"].items():
        entry = {"contract_version": record["contract_version"],
                 "artifact_sha256": record["artifact_sha256"],
                 "qualification_id": record["qualification_id"],
                 "activated_revision": record["activated_revision"]}
        try:
            if (record["legal_options"] != list(_registered_options(role))
                    or record["activated_revision"] > manifest["revision"]
                    or record["qualification_id"] != record["qualification_sha256"]):
                raise ValueError("invalid active contract")
            artifact = _relative_file(model_store, record["artifact_path"], 4 * 1024 * 1024)
            qualification = _relative_file(root, record["qualification_path"], 2 * 1024 * 1024)
            if (_digest(artifact) != record["artifact_sha256"]
                    or _digest(qualification) != record["qualification_sha256"]):
                raise ValueError("active digest changed")
            _cached_qualification(str(qualification), record["qualification_sha256"], role,
                                  record["artifact_sha256"], record["contract_version"])
            entry["status"] = "files_verified"
        except (OSError, ValueError, TypeError, KeyError) as exc:
            entry.update(status="unverified", error_type=type(exc).__name__)
        roles[role] = entry
    return {"status": "available", "revision": manifest["revision"],
            "roles": roles, "runtime_execution": "not_assessed"}


def active_manifest_revision(state_dir: str | Path) -> int:
    """Return the validated global revision for short-lived cache identity."""
    return _manifest(_root(state_dir))["revision"]


def rollback_role(state_dir: str | Path, *, role: str, target_revision: int,
                  expected_revision: int, operator_reason: str) -> dict[str, Any]:
    """Restore one prior role as a new manifest revision; keep history immutable."""
    _registered_options(role)
    if any(type(n) is not int or n < 0 for n in (target_revision, expected_revision)):
        raise ValueError("manifest revisions must be non-negative integers")
    if not isinstance(operator_reason, str) or not operator_reason.strip():
        raise ValueError("rollback reason is required")
    root = _root(state_dir)
    with _lock(root):
        current = _manifest(root)
        if current["revision"] != expected_revision:
            raise ValueError("active decision manifest revision changed")
        if target_revision >= current["revision"]:
            raise ValueError("rollback target must be an earlier revision")
        prior_path = root / _HISTORY / f"{target_revision:08d}.json"
        if not prior_path.exists():
            raise ValueError("rollback target is not retained")
        _no_links(root, prior_path)
        prior = _json(prior_path, 1024 * 1024)
        _validate_manifest(prior)
        roles = dict(current["roles"])
        previous = prior["roles"].get(role)
        if previous is None:
            roles.pop(role, None)
        else:
            roles[role] = previous
        _archive(root, current)
        revision = current["revision"] + 1
        reason = operator_reason.strip()[:1000]
        _atomic(root / _ACTIVE, {"format": _FORMAT, "revision": revision, "roles": roles,
                                 "last_change": {"kind": "rollback", "role": role,
                                                 "reason": reason, "at": time.time()}})
    return {"revision": revision, "role": role, "restored_revision": target_revision,
            "active": previous is not None}


def _registered_options(role: str) -> tuple[str, ...]:
    try:
        return tuple(sorted(allowed_decision_options(DecisionCategory(role))))
    except (TypeError, ValueError) as exc:
        raise ValueError("unsupported decision role") from exc


def _model_store_root(value: str | Path | None) -> Path:
    return _root(DEFAULT_MODEL_STORE_ROOT if value is None else value)


def _root(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("state_dir must be absolute")
    _no_links(path, path)
    root = path.resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError("state_dir must be a directory")
    return root


def _no_links(root: Path, target: Path) -> None:
    root = root.resolve(strict=True)
    try:
        target.absolute().relative_to(root)
    except ValueError as exc:
        raise ValueError("decision path escapes state_dir") from exc
    current = Path(target.anchor)
    for part in target.parts[1:] if target.anchor else target.parts:
        current /= part
        if current.exists() or current.is_symlink():
            if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
                raise ValueError("decision paths cannot contain symlinks or junctions")


def _relative(value: str | Path) -> str:
    raw = str(value)
    path = Path(raw)
    if (not raw or "\x00" in raw or path.is_absolute() or PureWindowsPath(raw).drive
            or ".." in path.parts or ".." in PureWindowsPath(raw).parts):
        raise ValueError("decision file path must be confined within state_dir")
    return path.as_posix()


def _file(root: Path, value: str | Path, max_bytes: int) -> Path:
    supplied = Path(value).expanduser()
    if supplied.is_absolute():
        _no_links(root, supplied)
        try:
            relative = supplied.resolve(strict=True).relative_to(root).as_posix()
        except (OSError, ValueError) as exc:
            raise ValueError("decision file escapes state_dir") from exc
    else:
        relative = _relative(supplied)
    return _relative_file(root, relative, max_bytes)


def _relative_file(root: Path, value: str, max_bytes: int) -> Path:
    path = root / _relative(value)
    _no_links(root, path)
    resolved = path.resolve(strict=True)
    if not resolved.is_file() or resolved.stat().st_size > max_bytes:
        raise ValueError("decision file is missing or exceeds its size limit")
    return resolved


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json(path: Path, max_bytes: int) -> dict[str, Any]:
    if path.stat().st_size > max_bytes:
        raise ValueError("decision JSON exceeds its size limit")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("decision JSON must be an object")
    return value


def _valid_qualification_provenance(value: Any, *, allow_legacy: bool = False) -> bool:
    if not isinstance(value, Mapping) or value.get("evidence_class") != "operator-reviewed-local":
        return False
    hashes = {"training_run_sha256", "candidate_artifact_bundle_sha256",
              "baseline_report_sha256", "candidate_report_sha256"}
    classical_keys = hashes | {"trainer", "dataset_manifest_sha256", "evidence_class"}
    if set(value) in (classical_keys, classical_keys | {"teacher_evidence_identity"}):
        hashes.add("dataset_manifest_sha256")
        identity_ok = value["trainer"] == "decision_classical"
        if "teacher_evidence_identity" in value:
            from .teacher_evidence_identity import validate_teacher_evidence_identity
            try:
                validate_teacher_evidence_identity(value["teacher_evidence_identity"], value["evidence_class"])
            except ValueError:
                return False
        elif not allow_legacy:
            return False
    elif set(value) == hashes | {"base_model", "base_revision", "evidence_class"}:
        identity_ok = all(isinstance(value[key], str) and value[key].strip()
                          for key in ("base_model", "base_revision"))
    else:
        return False
    return bool(identity_ok and all(isinstance(value[key], str) and _SHA.fullmatch(value[key]) for key in hashes))


def _qualified(report: Mapping[str, Any], role: str, artifact_sha: str, contract_version: str, *, allow_legacy: bool = False) -> None:
    """Check a complete content-bound receipt; this is not a signature check.

    A local SHA-256 receipt detects accidental or post-qualification changes. It
    cannot prove who produced the JSON or that caller-provided measurements are
    truthful. Missing evidence and receipts explicitly marked synthetic fail
    closed.
    """
    contract = report.get("decision_contract")
    dataset, baseline, candidate = report.get("dataset"), report.get("baseline"), report.get("candidate")
    provenance, thresholds, checks = report.get("provenance"), report.get("thresholds"), report.get("checks")
    model = candidate.get("model") if isinstance(candidate, Mapping) else None
    if (set(report) != {"schema", "schema_version", "trust_class", "decision_contract", "dataset",
                       "baseline", "candidate", "thresholds", "checks", "recommendation", "activation",
                       "provenance", "qualification_id", "activation_eligible"}
            or report.get("schema") != "local-ai-hub-decision-qualification"
            or report.get("schema_version") != 2
            or report.get("trust_class") != "local-content-bound-not-cryptographically-authenticated"
            or report.get("activation_eligible") is not True
            or report.get("role") is not None
            or report.get("recommendation") != "shadow_candidate"
            or report.get("activation") != "not_performed"
            or not isinstance(contract, Mapping)
            or set(contract) != {"role", "version", "legal_options"}
            or contract.get("role") != role
            or contract.get("version") != contract_version
            or contract.get("legal_options") != list(_registered_options(role))
            or not isinstance(dataset, Mapping)
            or set(dataset) != {"sha256", "splits"}
            or not isinstance(dataset.get("sha256"), str) or _SHA.fullmatch(dataset["sha256"]) is None
            or not isinstance(dataset.get("splits"), Mapping)
            or set(dataset["splits"]) != {"train", "dev", "test"}
            or not isinstance(baseline, Mapping) or set(baseline) != {"model", "metrics", "cases"}
            or not isinstance(candidate, Mapping) or set(candidate) != {"model", "metrics", "cases"}
            or not isinstance(model, Mapping) or model.get("artifact_sha256") != artifact_sha
            or not isinstance(thresholds, Mapping) or not thresholds
            or not isinstance(checks, Mapping) or set(checks) != set(thresholds)
            or any(value is not True for value in checks.values())
            or not _valid_qualification_provenance(provenance, allow_legacy=allow_legacy)
            or not decision_promotion_ready(report)
            or not _paired_case_receipt(baseline, candidate, dataset)
            or not _receipt_metrics_match(baseline)
            or not _receipt_metrics_match(candidate)
            or not _receipt_checks_match(baseline, candidate, thresholds, checks)
            or not _valid_qualification_id(report)):
        raise ValueError("qualification report does not verify this artifact and contract")


def _valid_qualification_id(report: Mapping[str, Any]) -> bool:
    supplied = report.get("qualification_id")
    if not isinstance(supplied, str) or _SHA.fullmatch(supplied) is None:
        return False
    unsigned = {key: value for key, value in report.items() if key != "qualification_id"}
    encoded = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest() == supplied


def _paired_case_receipt(baseline: Mapping[str, Any], candidate: Mapping[str, Any], dataset: Mapping[str, Any]) -> bool:
    left, right = baseline.get("cases"), candidate.get("cases")
    if not isinstance(left, list) or not isinstance(right, list) or not left or len(left) != len(right):
        return False
    allowed_case_fields = {"id", "expected", "prediction", "confidence", "abstained", "latency_ms"}
    required_case_fields = {"id", "expected", "prediction"}
    if any(not isinstance(item, Mapping) or set(item) - allowed_case_fields
           or not required_case_fields <= set(item) for item in left + right):
        return False
    if not isinstance(baseline.get("metrics"), Mapping) or not isinstance(candidate.get("metrics"), Mapping):
        return False
    ids_left = [item.get("id") for item in left if isinstance(item, Mapping)]
    ids_right = [item.get("id") for item in right if isinstance(item, Mapping)]
    test_count = dataset["splits"]["test"].get("row_count") if isinstance(dataset["splits"]["test"], Mapping) else None
    return (len(ids_left) == len(left) and ids_left == ids_right and len(set(ids_left)) == len(ids_left)
            and all(a.get("expected") == b.get("expected") for a, b in zip(left, right))
            and type(test_count) is int and test_count == len(left))


def _receipt_metrics_match(result: Mapping[str, Any]) -> bool:
    cases = result.get("cases")
    metrics = result.get("metrics")
    if not isinstance(cases, list) or not isinstance(metrics, Mapping):
        return False
    if any(not isinstance(item, Mapping) or not isinstance(item.get("abstained", False), bool)
           or "expected" not in item or "prediction" not in item for item in cases):
        return False
    accepted = [item for item in cases if item.get("abstained", False) is False]
    total = len(cases)
    accuracy = sum(item.get("prediction") == item.get("expected") for item in accepted) / len(accepted) if accepted else 0.0
    false_accepts = sum(item.get("prediction") != item.get("expected") for item in accepted)
    classes = sorted({item["expected"] for item in cases})
    f1_values = []
    def effective_prediction(case):
        return "ABSTAIN" if case.get("abstained", False) else case["prediction"]

    for category in classes:
        tp = sum(effective_prediction(c) == category and c["expected"] == category for c in cases)
        fp = sum(effective_prediction(c) == category and c["expected"] != category for c in cases)
        fn = sum(c["expected"] == category and effective_prediction(c) != category for c in cases)
        denominator = 2 * tp + fp + fn
        f1_values.append(2 * tp / denominator if denominator else 0.0)
    from statistics import mean
    macro_f1 = mean(f1_values) if f1_values else 0.0
    from .qualification_metrics import optional_metrics
    optional = optional_metrics(cases)
    base_keys = {"cases", "coverage", "accuracy", "false_accepts", "macro_f1"}
    if set(metrics) - base_keys != set(optional) or any(metrics[key] != value for key, value in optional.items()):
        return False
    return (metrics.get("cases") == total and metrics.get("coverage") == len(accepted) / total
            and metrics.get("accuracy") == accuracy and metrics.get("false_accepts") == false_accepts
            and metrics.get("macro_f1") == macro_f1)


def _receipt_checks_match(baseline: Mapping[str, Any], candidate: Mapping[str, Any],
                          thresholds: Mapping[str, Any], checks: Mapping[str, Any]) -> bool:
    for metric, threshold in thresholds.items():
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
            return False
        if metric.endswith("_delta_min"):
            name = metric.removesuffix("_delta_min")
            value, base = candidate["metrics"].get(name), baseline["metrics"].get(name)
            passed = isinstance(value, (int, float)) and isinstance(base, (int, float)) and value - base >= threshold
        else:
            value = candidate["metrics"].get(metric)
            if not isinstance(value, (int, float)):
                return False
            passed = value >= threshold if metric in {"coverage", "accuracy", "macro_f1", "abstention_recall"} else value <= threshold
        if checks.get(metric) is not passed:
            return False
    return True


def _validate_record(record: Any) -> None:
    if not isinstance(record, dict) or set(record) != _ROLE_FIELDS:
        raise ValueError("active decision role record has invalid fields")
    for key in ("artifact_sha256", "qualification_sha256", "qualification_id"):
        if not isinstance(record[key], str) or _SHA.fullmatch(record[key]) is None:
            raise ValueError("active decision digest is invalid")
    for key in ("artifact_path", "qualification_path"):
        _relative(record[key])
    options = record["legal_options"]
    if (not isinstance(options, list) or len(options) < 2
            or any(not isinstance(item, str) or not item for item in options)
            or len(set(options)) != len(options)
            or not isinstance(record["contract_version"], str) or not record["contract_version"]
            or type(record["activated_revision"]) is not int or record["activated_revision"] < 1
            or not isinstance(record["operator_reason"], str) or not record["operator_reason"].strip()):
        raise ValueError("active decision role record is invalid")


def _validate_manifest(value: Any) -> None:
    if (not isinstance(value, dict) or set(value) != {"format", "revision", "roles", "last_change"}
            or value["format"] != _FORMAT or type(value["revision"]) is not int
            or value["revision"] < 0 or not isinstance(value["roles"], dict)):
        raise ValueError("active decision manifest is invalid")
    for role, record in value["roles"].items():
        _registered_options(role)
        _validate_record(record)
    change = value["last_change"]
    if (not isinstance(change, dict) or set(change) != {"kind", "role", "reason", "at"}
            or change["kind"] not in {"activate", "rollback"}
            or not isinstance(change["reason"], str) or not change["reason"].strip()
            or isinstance(change["at"], bool) or not isinstance(change["at"], (int, float))):
        raise ValueError("active decision change record is invalid")


def _manifest(root: Path) -> dict[str, Any]:
    path = root / _ACTIVE
    _no_links(root, path)
    if not path.exists():
        return {"format": _FORMAT, "revision": 0, "roles": {},
                "last_change": {"kind": "activate", "role": "bootstrap", "reason": "empty", "at": 0.0}}
    _no_links(root, path)
    value = _json(path, 1024 * 1024)
    _validate_manifest(value)
    return value


def _encoded(value: Mapping[str, Any]) -> bytes:
    return (json.dumps(dict(value), ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _archive(root: Path, manifest: Mapping[str, Any]) -> None:
    history = root / _HISTORY
    history.mkdir(parents=True, exist_ok=True)
    _no_links(root, history)
    target = history / f"{manifest['revision']:08d}.json"
    data = _encoded(manifest)
    if target.exists():
        _no_links(root, target)
        if target.read_bytes() != data:
            raise ValueError("retained activation revision conflicts with current state")
        return
    _atomic_create(target, data)


@contextmanager
def _lock(root: Path) -> Iterator[None]:
    target = root / "models/decision_ml/active.lock"
    target.parent.mkdir(parents=True, exist_ok=True)
    _no_links(root, target.parent)
    try:
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise RuntimeError("decision activation is in progress or needs lock recovery") from exc
    try:
        os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        os.fsync(fd)
        yield
    finally:
        os.close(fd)
        try:
            _no_links(root, target)
            target.unlink()
        except FileNotFoundError:
            pass


def _atomic_create(target: Path, data: bytes) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, target)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _atomic(target: Path, value: Mapping[str, Any]) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(_encoded(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
