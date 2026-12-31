"""Durable storage for portable recipe records with structurally checked receipts.

This module does not authenticate receipt authors and does not provide a benchmark
receipt verifier. A trusted in-process caller must wrap receipts after its own
verification. The store checks receipt structure and identity binding only. It
never installs or activates a model; JSON from an agent is not trusted by itself.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .process_utils import atomic_write_file


_STORE_SCHEMA_VERSION = 1
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MACHINE_KEYS = {
    "computer_name", "device_uuid", "hostname", "machine_id", "serial_number",
}
_TRUSTED_CALLER_TOKEN = object()


class TrustedRecipeEvidence:
    """Receipt envelope created only by trusted in-process integration code.

    This is an in-process trust assertion, not a cryptographic proof. The
    integrated caller must authenticate receipts before calling the private
    constructor. RecipeCandidateStore subsequently performs structural checks.
    """

    __slots__ = ("measurements", "_token")

    def __init__(self, token: object, measurements: Sequence[Mapping[str, Any]]) -> None:
        if token is not _TRUSTED_CALLER_TOKEN:
            raise RecipeCandidateStoreError("recipe_candidate_trusted_caller_required")
        if not isinstance(measurements, Sequence) or isinstance(measurements, (str, bytes)):
            raise RecipeCandidateStoreError("recipe_candidate_trusted_receipt_collection_invalid")
        self.measurements = tuple(measurements)
        self._token = token

    @classmethod
    def _from_trusted_caller(cls, measurements: Sequence[Mapping[str, Any]]) -> "TrustedRecipeEvidence":
        """Wrap receipts only after in-process caller has authenticated them."""
        return cls(_TRUSTED_CALLER_TOKEN, measurements)


class RecipeCandidateStoreError(ValueError):
    """Invalid candidate, receipt, or persisted recipe-candidate record."""


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise RecipeCandidateStoreError("recipe_candidate_not_json_serializable") from exc


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _portable(value: Any) -> bool:
    """Reject host-identity fields recursively; predicates describe hardware facts."""
    if isinstance(value, Mapping):
        for key, child in value.items():
            if not isinstance(key, str) or key.strip().lower() in _MACHINE_KEYS or not _portable(child):
                return False
        return True
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return all(_portable(child) for child in value)
    return value is None or type(value) in (str, int, float, bool) and (not isinstance(value, float) or math.isfinite(value))


def _identity(candidate: Mapping[str, Any]) -> dict[str, Any]:
    model = candidate.get("model_identity")
    runtime = candidate.get("runtime_identity")
    if not isinstance(model, Mapping) or not isinstance(runtime, Mapping):
        raise RecipeCandidateStoreError("recipe_candidate_exact_model_runtime_identity_required")
    if not (_text(model.get("id")) and _text(model.get("revision")) and _SHA256_RE.fullmatch(str(model.get("sha256", "")))):
        raise RecipeCandidateStoreError("recipe_candidate_model_identity_invalid")
    if not (_text(runtime.get("id")) and _text(runtime.get("version")) and _SHA256_RE.fullmatch(str(runtime.get("closure_sha256", "")))):
        raise RecipeCandidateStoreError("recipe_candidate_runtime_identity_invalid")
    return {
        "model": {"id": model["id"], "revision": model["revision"], "sha256": model["sha256"]},
        "runtime": {"id": runtime["id"], "version": runtime["version"], "closure_sha256": runtime["closure_sha256"]},
    }


def _validated_evidence(
    candidate: Mapping[str, Any],
    identity: Mapping[str, Any],
    evidence: TrustedRecipeEvidence,
) -> list[dict[str, Any]]:
    if not isinstance(evidence, TrustedRecipeEvidence) or evidence._token is not _TRUSTED_CALLER_TOKEN:
        raise RecipeCandidateStoreError("recipe_candidate_trusted_measurements_required")
    measurements = evidence.measurements
    if not measurements:
        raise RecipeCandidateStoreError("recipe_candidate_benchmark_evidence_required")
    candidate_id = candidate.get("id")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for measurement in measurements:
        if not isinstance(measurement, Mapping):
            raise RecipeCandidateStoreError("recipe_candidate_measurement_invalid")
        receipt_hash = measurement.get("receipt_sha256")
        measurement_id = measurement.get("measurement_id")
        experiment_id = measurement.get("experiment_id")
        if not (_text(measurement_id) and _text(experiment_id) and _SHA256_RE.fullmatch(str(receipt_hash or ""))):
            raise RecipeCandidateStoreError("recipe_candidate_receipt_identity_invalid")
        if measurement_id in seen:
            raise RecipeCandidateStoreError("recipe_candidate_duplicate_measurement")
        seen.add(measurement_id)
        required_flags = {
            "completed": True,
            "truncated": False,
            "fallback_used": False,
            "synthetic": False,
            "native_execution": True,
            "physical_device_placement": True,
            "cleanup_confirmed": True,
        }
        if any(measurement.get(key) is not value for key, value in required_flags.items()):
            raise RecipeCandidateStoreError("recipe_candidate_measurement_not_qualified")
        if (measurement.get("candidate_id") != candidate_id
                or measurement.get("model_id") != identity["model"]["id"]
                or measurement.get("model_revision") != identity["model"]["revision"]
                or measurement.get("model_sha256") != identity["model"]["sha256"]
                or measurement.get("runtime_id") != identity["runtime"]["id"]
                or measurement.get("runtime_version") != identity["runtime"]["version"]
                or measurement.get("runtime_sha256") != identity["runtime"]["closure_sha256"]):
            raise RecipeCandidateStoreError("recipe_candidate_measurement_identity_mismatch")
        quality = measurement.get("quality_score")
        duration = measurement.get("duration_ms")
        if (type(quality) not in (int, float) or not math.isfinite(quality)
                or type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0):
            raise RecipeCandidateStoreError("recipe_candidate_quality_or_duration_missing")
        result.append({
            "measurement_id": measurement_id,
            "experiment_id": experiment_id,
            "candidate_id": candidate_id,
            "receipt_sha256": receipt_hash,
            "quality_score": quality,
            "duration_ms": duration,
        })
    return sorted(result, key=lambda row: (row["experiment_id"], row["measurement_id"]))


class RecipeCandidateStore:
    """Append-only portable recipe versions under an explicitly supplied Hub state dir."""

    def __init__(self, state_dir: Path | str) -> None:
        self.state_dir = Path(state_dir)
        self._root = self.state_dir / "recipe-candidates"

    def publish(
        self,
        candidate: Mapping[str, Any],
        evidence: TrustedRecipeEvidence,
    ) -> dict[str, Any]:
        """Persist one qualified candidate version after trusted caller verification."""
        if not isinstance(candidate, Mapping) or not _text(candidate.get("id")):
            raise RecipeCandidateStoreError("recipe_candidate_identity_required")
        if candidate.get("qualification_status") != "qualified":
            raise RecipeCandidateStoreError("recipe_candidate_qualification_required")
        if not _text(candidate.get("role")):
            raise RecipeCandidateStoreError("recipe_candidate_role_required")
        predicates = candidate.get("capability_predicates")
        config = candidate.get("recipe")
        if not isinstance(predicates, Mapping) or not predicates or not isinstance(config, Mapping):
            raise RecipeCandidateStoreError("recipe_candidate_predicates_and_config_required")
        if not _portable(predicates) or not _portable(config):
            raise RecipeCandidateStoreError("recipe_candidate_must_not_bind_to_machine_identity")
        identity = _identity(candidate)
        evidence_records = _validated_evidence(candidate, identity, evidence)
        record: dict[str, Any] = {
            "schema_version": _STORE_SCHEMA_VERSION,
            "candidate_id": candidate["id"],
            "role": candidate["role"],
            "model_identity": identity["model"],
            "runtime_identity": identity["runtime"],
            "capability_predicates": dict(predicates),
            "recipe": dict(config),
            "qualification_status": "qualified",
            "benchmark_evidence": evidence_records,
        }
        version = hashlib.sha256(_canonical_json(record).encode("utf-8")).hexdigest()
        record["version"] = version
        _canonical_json(record)

        candidate_key = hashlib.sha256(candidate["id"].encode("utf-8")).hexdigest()
        target_dir = self._root / candidate_key
        target = target_dir / f"{version}.json"
        self._prepare_target(target_dir, target)
        if target.exists():
            existing = self._read_record(target)
            if existing != record:
                raise RecipeCandidateStoreError("recipe_candidate_version_collision")
        else:
            atomic_write_file(target, _canonical_json(record))
        return record

    def list_versions(self, candidate_id: str | None = None) -> list[dict[str, Any]]:
        """Load persisted versions in stable order, optionally for one candidate."""
        if not self._root.exists():
            return []
        if self._root.is_symlink():
            raise RecipeCandidateStoreError("recipe_candidate_store_link_rejected")
        dirs = [self._root / hashlib.sha256(candidate_id.encode("utf-8")).hexdigest()] if candidate_id else sorted(self._root.iterdir())
        records: list[dict[str, Any]] = []
        for directory in dirs:
            if not directory.exists():
                continue
            if directory.is_symlink() or not directory.is_dir():
                raise RecipeCandidateStoreError("recipe_candidate_store_entry_invalid")
            for path in sorted(directory.glob("*.json")):
                if path.is_symlink() or not path.is_file():
                    raise RecipeCandidateStoreError("recipe_candidate_store_entry_invalid")
                record = self._read_record(path)
                if candidate_id is None or record.get("candidate_id") == candidate_id:
                    records.append(record)
        return sorted(records, key=lambda row: (row["candidate_id"], row["version"]))

    def list_persisted_experiment_ids(self) -> list[str]:
        """Return experiment IDs in stored evidence as suppression hints.

        Store versions have content-hash integrity, but this method does not
        authenticate receipt authors. Callers must never treat these IDs as
        verified measurements or qualification proof.
        """
        experiment_ids: set[str] = set()
        for record in self.list_versions():
            evidence_rows = record.get("benchmark_evidence", ())
            if not isinstance(evidence_rows, Sequence) or isinstance(evidence_rows, (str, bytes)):
                continue
            for evidence in evidence_rows:
                if isinstance(evidence, Mapping) and _text(evidence.get("experiment_id")):
                    experiment_ids.add(evidence["experiment_id"])
        return sorted(experiment_ids)

    def _prepare_target(self, target_dir: Path, target: Path) -> None:
        if self.state_dir.is_symlink() or self._root.is_symlink() or target_dir.is_symlink() or target.is_symlink():
            raise RecipeCandidateStoreError("recipe_candidate_store_link_rejected")
        target_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _read_record(path: Path) -> dict[str, Any]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RecipeCandidateStoreError("recipe_candidate_store_record_invalid") from exc
        if not isinstance(value, dict) or value.get("schema_version") != _STORE_SCHEMA_VERSION:
            raise RecipeCandidateStoreError("recipe_candidate_store_schema_invalid")
        version = value.get("version")
        body = dict(value)
        body.pop("version", None)
        if not isinstance(version, str) or hashlib.sha256(_canonical_json(body).encode("utf-8")).hexdigest() != version:
            raise RecipeCandidateStoreError("recipe_candidate_store_version_invalid")
        return value
