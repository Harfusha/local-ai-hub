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
import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .process_utils import atomic_write_file


_STORE_SCHEMA_VERSION = 1
_EXPERIMENT_SCHEMA_VERSION = 1
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MACHINE_KEYS = {
    "computer_name", "device_uuid", "host", "host_name", "hostname", "machine_id",
    "machine_name", "serial_number",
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
    if not (_text(model.get("id")) and _text(model.get("revision"))
            and type(model.get("sha256")) is str and _SHA256_RE.fullmatch(model["sha256"])):
        raise RecipeCandidateStoreError("recipe_candidate_model_identity_invalid")
    if not (_text(runtime.get("id")) and _text(runtime.get("version"))
            and type(runtime.get("closure_sha256")) is str and _SHA256_RE.fullmatch(runtime["closure_sha256"])):
        raise RecipeCandidateStoreError("recipe_candidate_runtime_identity_invalid")
    return {
        "model": {"id": model["id"], "revision": model["revision"], "sha256": model["sha256"]},
        "runtime": {"id": runtime["id"], "version": runtime["version"], "closure_sha256": runtime["closure_sha256"]},
    }


def _training_provenance(candidate: Mapping[str, Any], model_identity: Mapping[str, Any]) -> dict[str, Any] | None:
    """Preserve a portable training-manifest claim bound to exact output weights.

    This is metadata persistence only. Candidate publication does not authenticate
    training lineage; distribution must verify the referenced manifest separately.
    """
    raw = candidate.get("training_provenance")
    if raw is None:
        return None
    required = {
        "schema", "manifest_sha256", "run_id", "base_model_identity", "dataset_sha256",
        "training_recipe_sha256", "training_code_revision", "output_model_sha256",
    }
    if type(raw) is not dict or set(raw) != required or raw.get("schema") != "hub-model-training-provenance/1":
        raise RecipeCandidateStoreError("recipe_candidate_training_provenance_invalid")
    base = raw.get("base_model_identity")
    if (type(base) is not dict or set(base) != {"id", "revision", "sha256"}
            or not _text(base.get("id")) or not _text(base.get("revision"))
            or type(base.get("sha256")) is not str or not _SHA256_RE.fullmatch(base["sha256"])):
        raise RecipeCandidateStoreError("recipe_candidate_training_provenance_invalid")
    code_revision = raw.get("training_code_revision")
    if (not _text(raw.get("run_id"))
            or any(type(raw.get(key)) is not str or not _SHA256_RE.fullmatch(raw[key])
                   for key in ("manifest_sha256", "dataset_sha256", "training_recipe_sha256", "output_model_sha256"))
            or type(code_revision) is not str or re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", code_revision) is None
            or raw["output_model_sha256"] != model_identity.get("sha256")
            or not _portable(raw)):
        raise RecipeCandidateStoreError("recipe_candidate_training_provenance_invalid")
    return json.loads(_canonical_json(raw))


def _strip_machine_identity(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: _strip_machine_identity(child)
            for key, child in value.items()
            if isinstance(key, str) and key.strip().lower() not in _MACHINE_KEYS
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_strip_machine_identity(child) for child in value]
    if value is None or type(value) in (str, int, float, bool):
        if isinstance(value, float) and not math.isfinite(value):
            raise RecipeCandidateStoreError("recipe_experiment_spec_not_finite")
        return value
    raise RecipeCandidateStoreError("recipe_experiment_spec_not_json_serializable")


def _resolve_experiment_role(candidate: Mapping[str, Any], spec: Mapping[str, Any]) -> str:
    requested = spec.get("role")
    candidate_role = candidate.get("role")
    supported = candidate.get("roles")
    roles: list[str] | None = None
    if supported is not None:
        if (not isinstance(supported, Sequence) or isinstance(supported, (str, bytes))
                or not supported or not all(_text(role) for role in supported)):
            raise RecipeCandidateStoreError("recipe_experiment_supported_roles_invalid")
        roles = list(supported)
    if requested is not None and not _text(requested):
        raise RecipeCandidateStoreError("recipe_experiment_role_invalid")
    role = requested if requested is not None else candidate_role
    if role is None and roles is not None and len(roles) == 1:
        role = roles[0]
    if not _text(role):
        raise RecipeCandidateStoreError("recipe_experiment_role_required_or_ambiguous")
    if roles is not None and role not in roles:
        raise RecipeCandidateStoreError("recipe_experiment_role_not_supported")
    if roles is None and candidate_role is not None and role != candidate_role:
        raise RecipeCandidateStoreError("recipe_experiment_role_not_supported")
    return role


def _experiment_identity_payload(candidate: Mapping[str, Any], spec: Mapping[str, Any]) -> dict[str, Any]:
    if (not isinstance(candidate, Mapping)
            or candidate.get("qualification_status") not in {"candidate", "qualified", "active"}):
        raise RecipeCandidateStoreError("recipe_experiment_eligible_candidate_required")
    if not isinstance(spec, Mapping):
        raise RecipeCandidateStoreError("recipe_experiment_spec_required")
    workload = spec.get("workload")
    method = spec.get("methodology")
    overrides = spec.get("config", {})
    if not isinstance(workload, Mapping) or not isinstance(method, Mapping) or not isinstance(overrides, Mapping):
        raise RecipeCandidateStoreError("recipe_experiment_workload_method_config_required")
    if not (_text(workload.get("suite_id")) and type(workload.get("data_sha256")) is str
            and _SHA256_RE.fullmatch(workload["data_sha256"])):
        raise RecipeCandidateStoreError("recipe_experiment_workload_identity_invalid")
    seed = spec.get("seed")
    if seed is None or type(seed) not in (str, int) or (isinstance(seed, str) and not seed.strip()):
        raise RecipeCandidateStoreError("recipe_experiment_seed_required")
    if not _text(method.get("id")):
        raise RecipeCandidateStoreError("recipe_experiment_methodology_identity_required")
    role = _resolve_experiment_role(candidate, spec)
    base_config = candidate.get("recipe")
    predicates = candidate.get("capability_predicates")
    if not isinstance(base_config, Mapping) or not isinstance(predicates, Mapping):
        raise RecipeCandidateStoreError("recipe_experiment_recipe_identity_required")
    config = dict(base_config)
    config.update(overrides)
    payload = {
        "schema_version": _EXPERIMENT_SCHEMA_VERSION,
        "model_identity": _identity(candidate)["model"],
        "runtime_identity": _identity(candidate)["runtime"],
        "role": role,
        "capability_predicates": _strip_machine_identity(predicates),
        "config": _strip_machine_identity(config),
        "workload": _strip_machine_identity(workload),
        "seed": seed,
        "methodology": _strip_machine_identity(method),
    }
    if not _portable(payload):
        raise RecipeCandidateStoreError("recipe_experiment_identity_not_portable")
    return payload


def canonical_experiment_identity(candidate: Mapping[str, Any], spec: Mapping[str, Any]) -> str:
    """Return portable SHA-256 identity for exact recipe, workload, seed, and method."""
    payload = _experiment_identity_payload(candidate, spec)
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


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
    seen_receipts: set[str] = set()
    for measurement in measurements:
        if not isinstance(measurement, Mapping):
            raise RecipeCandidateStoreError("recipe_candidate_measurement_invalid")
        receipt_hash = measurement.get("receipt_sha256")
        measurement_id = measurement.get("measurement_id")
        experiment_id = measurement.get("experiment_id")
        if not (_text(measurement_id) and _text(experiment_id) and type(receipt_hash) is str
                and _SHA256_RE.fullmatch(receipt_hash)):
            raise RecipeCandidateStoreError("recipe_candidate_receipt_identity_invalid")
        if measurement_id in seen or receipt_hash in seen_receipts:
            raise RecipeCandidateStoreError("recipe_candidate_duplicate_measurement")
        seen.add(measurement_id)
        seen_receipts.add(receipt_hash)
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
        if (type(quality) not in (int, float) or not math.isfinite(quality) or not 0 <= quality <= 1
                or type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0):
            raise RecipeCandidateStoreError("recipe_candidate_quality_or_duration_missing")
        optional_metrics = {}
        retrieval = measurement.get("retrieval_quality")
        if retrieval is not None:
            if (not isinstance(retrieval, Mapping) or retrieval.get("complete") is not True
                    or type(retrieval.get("dataset_sha256")) is not str
                    or not _SHA256_RE.fullmatch(retrieval["dataset_sha256"])
                    or type(retrieval.get("metric")) is not str
                    or retrieval["metric"] not in {"recall_at_k", "ndcg_at_k", "mean_reciprocal_rank"}
                    or type(retrieval.get("k")) is not int or not 1 <= retrieval["k"] <= 128
                    or type(retrieval.get("query_count")) is not int or retrieval["query_count"] < 1
                    or type(retrieval.get("score")) not in (int, float)
                    or not math.isclose(retrieval["score"], quality, rel_tol=0, abs_tol=1e-12)
                    or not 0 <= quality <= 1):
                raise RecipeCandidateStoreError("recipe_candidate_retrieval_quality_invalid")
            optional_metrics["retrieval_quality"] = {key: retrieval[key] for key in
                ("dataset_sha256", "metric", "k", "query_count", "complete", "score")}
        for key in ("energy_j", "peak_memory_mib", "peak_vram_mib", "ttft_ms", "throughput_per_second",
                    "cold_start_ms", "warm_start_ms"):
            value = measurement.get(key)
            if value is None:
                continue
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise RecipeCandidateStoreError("recipe_candidate_optional_metric_invalid")
            optional_metrics[key] = value
        result.append({
            "measurement_id": measurement_id,
            "experiment_id": experiment_id,
            "candidate_id": candidate_id,
            "receipt_sha256": receipt_hash,
            "quality_score": quality,
            "duration_ms": duration,
            **optional_metrics,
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
        *, qualification_review: Mapping[str, Any] | None = None,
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
        training_provenance = _training_provenance(candidate, identity["model"])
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
        if training_provenance is not None:
            record["training_provenance"] = training_provenance
            record["training_provenance_status"] = "unverified_claim"
        if candidate.get("portable_discovery") is True:
            if qualification_review is None:
                raise RecipeCandidateStoreError("recipe_portable_review_required")
            from .recipe_release_catalog import portable_discovery_declaration
            record["discovery_declaration"] = portable_discovery_declaration(candidate)
        if qualification_review is not None:
            if not isinstance(qualification_review, Mapping):
                raise RecipeCandidateStoreError("recipe_qualification_review_invalid")
            review = dict(qualification_review)
            review_digest = review.pop("review_sha256", None)
            nomic = (review.get("schema") == "hub-nomic-recipe-review/1"
                     and review.get("status") == "eligible_for_review"
                     and review.get("observation_sha256") == sorted(row["receipt_sha256"] for row in evidence_records))
            baseline_receipts = review.get("baseline_receipt_sha256")
            baseline_id, candidate_id = review.get("baseline_experiment_id"), review.get("candidate_experiment_id")
            generic = (review.get("schema") == "hub-recipe-qualification-review/1"
                       and review.get("status") == "promotion_ready"
                       and isinstance(baseline_id, str) and _SHA256_RE.fullmatch(baseline_id)
                       and isinstance(candidate_id, str) and _SHA256_RE.fullmatch(candidate_id)
                       and baseline_id != candidate_id
                       and isinstance(baseline_receipts, list) and len(baseline_receipts) >= 2
                       and all(isinstance(value, str) and _SHA256_RE.fullmatch(value) for value in baseline_receipts)
                       and len(set(baseline_receipts)) == len(baseline_receipts)
                       and review.get("candidate_receipt_sha256") == sorted(row["receipt_sha256"] for row in evidence_records)
                       and all(row["experiment_id"] == candidate_id for row in evidence_records)
                       and not set(baseline_receipts).intersection(row["receipt_sha256"] for row in evidence_records)
                       and isinstance(review.get("thresholds"), Mapping) and _portable(review["thresholds"]))
            if (not (nomic or generic) or review.get("activation_authorized") is not False
                    or not isinstance(review_digest, str) or not _SHA256_RE.fullmatch(review_digest)
                    or hashlib.sha256(_canonical_json(review).encode("utf-8")).hexdigest() != review_digest):
                raise RecipeCandidateStoreError("recipe_qualification_review_invalid")
            record["qualification_review"] = {**review, "review_sha256": review_digest}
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

    def record_experiment(
        self,
        candidate: Mapping[str, Any],
        spec: Mapping[str, Any],
        *,
        outcome: Mapping[str, Any] | None = None,
        evidence: TrustedRecipeEvidence | Any | None = None,
    ) -> dict[str, Any]:
        """Persist experiment outcome provenance; untrusted attempts never suppress reruns."""
        identity_payload = _experiment_identity_payload(candidate, spec)
        experiment_id = hashlib.sha256(_canonical_json(identity_payload).encode("utf-8")).hexdigest()
        identity = _identity(candidate)
        verified_records: list[dict[str, Any]] = []
        trusted = isinstance(evidence, TrustedRecipeEvidence) and evidence._token is _TRUSTED_CALLER_TOKEN
        if trusted:
            verified_records = _validated_evidence(candidate, identity, evidence)
            if any(row["experiment_id"] != experiment_id for row in verified_records):
                raise RecipeCandidateStoreError("recipe_experiment_receipt_identity_mismatch")
        elif isinstance(evidence, TrustedRecipeEvidence):
            raise RecipeCandidateStoreError("recipe_candidate_trusted_measurements_required")

        claimed_outcome = _strip_machine_identity(outcome) if outcome is not None else None
        if claimed_outcome is not None and not _portable(claimed_outcome):
            raise RecipeCandidateStoreError("recipe_experiment_outcome_not_portable")
        status = "verified_result" if trusted else "unverified_attempt"
        record: dict[str, Any] = {
            "schema_version": _EXPERIMENT_SCHEMA_VERSION,
            "experiment_id": experiment_id,
            "identity": identity_payload,
            "candidate_id": candidate["id"],
            "status": status,
            "outcome_claim": claimed_outcome,
            "evidence_provenance": {
                "trust": "trusted_in_process_caller" if trusted else "unverified_external_or_missing",
                "receipt_sha256": sorted(row["receipt_sha256"] for row in verified_records),
                "measurement_ids": sorted(row["measurement_id"] for row in verified_records),
            },
            "verified_measurements": verified_records,
        }
        record_id = hashlib.sha256(_canonical_json(record).encode("utf-8")).hexdigest()
        record["record_id"] = record_id
        experiment_dir = self._root / "experiments" / experiment_id
        target = experiment_dir / f"{record_id}.json"
        self._prepare_target(experiment_dir, target)
        if target.exists():
            existing = self._read_experiment_record(target)
            if existing != record:
                raise RecipeCandidateStoreError("recipe_experiment_record_collision")
        else:
            atomic_write_file(target, _canonical_json(record))
        return record

    def find_experiment(self, experiment_id: str, *, observation_sha256: str | None = None) -> dict[str, Any] | None:
        """Return verified result when present, otherwise newest unverified attempt."""
        if not isinstance(experiment_id, str) or not _SHA256_RE.fullmatch(experiment_id):
            raise RecipeCandidateStoreError("recipe_experiment_identity_invalid")
        experiment_dir = self._root / "experiments" / experiment_id
        if not experiment_dir.exists():
            return None
        if experiment_dir.is_symlink() or not experiment_dir.is_dir():
            raise RecipeCandidateStoreError("recipe_experiment_store_entry_invalid")
        records: list[dict[str, Any]] = []
        for path in sorted(experiment_dir.glob("*.json")):
            if path.is_symlink() or not path.is_file():
                raise RecipeCandidateStoreError("recipe_experiment_store_entry_invalid")
            records.append(self._read_experiment_record(path))
        if observation_sha256 is not None:
            if not isinstance(observation_sha256, str) or not _SHA256_RE.fullmatch(observation_sha256):
                raise RecipeCandidateStoreError("recipe_observation_identity_invalid")
            records = [row for row in records if isinstance(row.get("outcome_claim"), Mapping)
                       and row["outcome_claim"].get("observation_sha256") == observation_sha256
                       and row["outcome_claim"].get("status") == "observed_unreviewed"]
        verified = [row for row in records if row.get("status") == "verified_result"]
        if verified:
            return sorted(verified, key=lambda row: row["record_id"])[-1]
        if records:
            return sorted(records, key=lambda row: row["record_id"])[-1]
        return None

    def list_verified_experiment_ids(self) -> list[str]:
        """List canonical identities with at least one structurally valid trusted result."""
        experiments_root = self._root / "experiments"
        if not experiments_root.exists():
            return []
        if self._root.is_symlink() or experiments_root.is_symlink() or not experiments_root.is_dir():
            raise RecipeCandidateStoreError("recipe_experiment_store_path_invalid")
        verified_ids: set[str] = set()
        for directory in sorted(experiments_root.iterdir()):
            if (directory.is_symlink() or not directory.is_dir()
                    or not _SHA256_RE.fullmatch(directory.name)):
                raise RecipeCandidateStoreError("recipe_experiment_store_path_invalid")
            for path in sorted(directory.iterdir()):
                if path.is_symlink() or not path.is_file() or path.suffix != ".json":
                    raise RecipeCandidateStoreError("recipe_experiment_store_path_invalid")
                record = self._read_experiment_record(path)
                if record.get("experiment_id") != directory.name:
                    raise RecipeCandidateStoreError("recipe_experiment_record_directory_mismatch")
                if record.get("status") == "verified_result":
                    verified_ids.add(directory.name)
        return sorted(verified_ids)

    def has_execution_claim(self, experiment_id: str) -> bool:
        if not isinstance(experiment_id, str) or not _SHA256_RE.fullmatch(experiment_id):
            raise RecipeCandidateStoreError("recipe_experiment_identity_invalid")
        directory = self._root / "execution-claims"
        path = directory / (experiment_id + ".claim")
        if self.state_dir.is_symlink() or self._root.is_symlink() or directory.is_symlink() or path.is_symlink():
            raise RecipeCandidateStoreError("recipe_candidate_store_link_rejected")
        return path.exists()

    def claim_experiment(self, candidate: Mapping[str, Any], spec: Mapping[str, Any]) -> bool:
        """Claim once before native execution. Uncertain claims require operator review."""
        identity = canonical_experiment_identity(candidate, spec)
        if self.find_experiment(identity) is not None:
            return False
        directory = self._root / "execution-claims"
        path = directory / (identity + ".claim")
        self._prepare_target(directory, path)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            stream.write(identity + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        self.record_experiment(candidate, spec, outcome={"status": "execution_claimed"})
        return True

    def should_run_experiment(self, experiment_id: str) -> bool:
        """Suppress only exact identities with at least one trusted completed result."""
        result = self.find_experiment(experiment_id)
        return result is None or result.get("status") != "verified_result"

    def list_versions(self, candidate_id: str | None = None) -> list[dict[str, Any]]:
        """Load persisted versions in stable order, optionally for one candidate."""
        if not self._root.exists():
            return []
        if self._root.is_symlink():
            raise RecipeCandidateStoreError("recipe_candidate_store_link_rejected")
        if candidate_id:
            dirs = [self._root / hashlib.sha256(candidate_id.encode("utf-8")).hexdigest()]
        else:
            dirs = [entry for entry in sorted(self._root.iterdir())
                    if entry.name not in {"experiments", "execution-claims", "observations"}]
            if any(not _SHA256_RE.fullmatch(entry.name) for entry in dirs):
                raise RecipeCandidateStoreError("recipe_candidate_store_entry_invalid")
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

    @staticmethod
    def _read_experiment_record(path: Path) -> dict[str, Any]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RecipeCandidateStoreError("recipe_experiment_record_invalid") from exc
        if not isinstance(value, dict) or value.get("schema_version") != _EXPERIMENT_SCHEMA_VERSION:
            raise RecipeCandidateStoreError("recipe_experiment_record_schema_invalid")
        record_id = value.get("record_id")
        body = dict(value)
        body.pop("record_id", None)
        if not isinstance(record_id, str) or hashlib.sha256(_canonical_json(body).encode("utf-8")).hexdigest() != record_id:
            raise RecipeCandidateStoreError("recipe_experiment_record_identity_invalid")
        if value.get("status") not in {"verified_result", "unverified_attempt"}:
            raise RecipeCandidateStoreError("recipe_experiment_record_status_invalid")
        return value
