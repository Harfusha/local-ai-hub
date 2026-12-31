"""Advisory, exact paired preprocessing resource receipts.

The existing planner measures one target only. No verified combined
target/draft physical allocation producer or owner-bound admission verifier
exists yet. Even a completely populated reference is not that proof. This
module validates and binds observations without converting samples into a
CUDAFitPlacement, a reservation, or dispatch authority.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import re
from typing import Any

from .preprocessing_speculative_presets import (
    RUNNER_SHA256, short_speculation_options, short_speculation_parameters,
)

SCHEMA = "hub-paired-preprocessing-resources/1"
RUNTIME_REVISION = "30b3543c9438d7a05f3e085a2e232e2b071ad974"
MAX_RECEIPT_BYTES = 64 * 1024
_PROFILE_KEY = "preprocessing_speculative_profile"
_ORDINARY_ROUTE_METADATA = frozenset({"url", "served_model", "model_dir"})
_REFERENCES = (
    "owner_session_receipt", "effective_native_preset_receipt",
    "loaded_runtime_modules_receipt", "combined_allocation_upper_bound_receipt",
    "owner_startup_prefill_resource_receipt",
)
_METRICS = (
    "gpu_device_sampled_peak_mib", "gpu_device_observed_delta_mib",
    "system_ram_observed_delta_mib", "minimum_system_free_ram_mib",
    "minimum_system_free_commit_mib", "minimum_gpu_free_mib",
    "sampled_process_peak_working_set_mib", "sampled_process_private_mib",
)


class PairedResourceEvidenceError(ValueError):
    """Fixed diagnostic codes; never include private paths or receipt content."""


@dataclass(frozen=True, slots=True)
class PairedQwenLifecycleReceipt:
    """In-memory owner observation; conservative bound is not measured allocation."""

    logical: str
    process_generation: tuple[str, int, int]
    target_sha256: str
    draft_sha256: str
    runtime_manifest_sha256: str
    loaded_modules_sha256: str
    lease_owner: str
    lease_id: str
    lease_generation: int
    lease_requested_bytes: int
    combined_bound_bytes: int
    combined_bound_kind: str
    startup_duration_ns: int
    first_load_duration_ns: int
    prefill_token_count: int
    prefill_duration_ns: int
    accepted_draft_tokens: int | None
    rejected_draft_tokens: int | None
    cleanup_process_identity: tuple[int, int] | None
    cleanup_listener_pid: int | None
    cleanup_released_lease_id: str | None

    @property
    def evidence_sha256(self) -> str:
        return _digest(asdict(self))

    @property
    def admission_allowed(self) -> bool:
        # Native paired allocation and draft-load evidence remain unavailable.
        return False

    @property
    def terminal_cleanup_observed(self) -> bool:
        return (self.cleanup_process_identity is None and self.cleanup_listener_pid is None
                and self.cleanup_released_lease_id == self.lease_id)


def owner_qwen_lifecycle_receipt(raw: Any) -> PairedQwenLifecycleReceipt:
    """Validate owner-collected lifecycle facts. Never promotes them to admission."""
    keys = set(PairedQwenLifecycleReceipt.__dataclass_fields__)
    value = _exact(raw, keys, "paired_qwen_owner_receipt_invalid")
    _check(type(value["logical"]) is str and value["logical"].startswith("qwen3.5:"),
           "paired_qwen_owner_receipt_invalid")
    generation = value["process_generation"]
    _check(type(generation) is tuple and len(generation) == 3 and type(generation[0]) is str
           and _int(generation[1], 1, 2**31 - 1) and _int(generation[2], 1, 2**63 - 1),
           "paired_qwen_owner_receipt_invalid")
    for key in ("target_sha256", "draft_sha256", "runtime_manifest_sha256", "loaded_modules_sha256"):
        _check(_sha(value[key]), "paired_qwen_owner_receipt_invalid")
    _check(type(value["lease_owner"]) is str and value["lease_owner"].startswith("preprocess-runtime:")
           and type(value["lease_id"]) is str and bool(value["lease_id"])
           and _int(value["lease_generation"], 1, 2**63 - 1), "paired_qwen_owner_receipt_invalid")
    _check(_int(value["lease_requested_bytes"], 1, 2**63 - 1)
           and _int(value["combined_bound_bytes"], 1, 2**63 - 1)
           and value["combined_bound_bytes"] == value["lease_requested_bytes"]
           and value["combined_bound_kind"] == "conservative_estimate",
           "paired_qwen_owner_receipt_invalid")
    for key in ("startup_duration_ns", "first_load_duration_ns", "prefill_token_count", "prefill_duration_ns"):
        _check(_int(value[key], 1, 2**63 - 1), "paired_qwen_owner_receipt_invalid")
    for key in ("accepted_draft_tokens", "rejected_draft_tokens"):
        _check(value[key] is None or _int(value[key], 0, 2**63 - 1),
               "paired_qwen_owner_receipt_invalid")
    _check(value["cleanup_process_identity"] is None or (
           type(value["cleanup_process_identity"]) is tuple and len(value["cleanup_process_identity"]) == 2
           and _int(value["cleanup_process_identity"][0], 1, 2**31 - 1)
           and _int(value["cleanup_process_identity"][1], 1, 2**63 - 1)),
           "paired_qwen_owner_receipt_invalid")
    _check(value["cleanup_listener_pid"] is None or _int(value["cleanup_listener_pid"], 1, 2**31 - 1),
           "paired_qwen_owner_receipt_invalid")
    _check(value["cleanup_released_lease_id"] is None or type(value["cleanup_released_lease_id"]) is str,
           "paired_qwen_owner_receipt_invalid")
    return PairedQwenLifecycleReceipt(**value)


def _check(condition: bool, code: str) -> None:
    if not condition:
        raise PairedResourceEvidenceError(code)


def _sha(value: Any) -> bool:
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _optional_sha(value: Any) -> bool:
    return value is None or _sha(value)


def _int(value: Any, minimum: int, maximum: int) -> bool:
    return type(value) is int and minimum <= value <= maximum


def _exact(value: Any, keys: set[str], code: str) -> dict[str, Any]:
    _check(type(value) is dict and set(value) == keys, code)
    return value


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise PairedResourceEvidenceError("paired_resource_json_invalid") from None


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        _check(key not in out, "paired_resource_duplicate_key")
        out[key] = value
    return out


@dataclass(frozen=True, slots=True)
class PairedArtifact:
    filename: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class PairedResourceIdentity:
    logical: str
    profile: str
    target: PairedArtifact
    draft: PairedArtifact
    runtime_revision: str
    wrapper_sha256: str
    runtime_package_manifest_sha256: str | None
    host_fingerprint: str | None
    hardware_fingerprint: str | None
    device_fingerprint: str | None
    # Exact declared named profile, not an observed effective native preset.
    settings: tuple[tuple[str, Any], ...]

    @property
    def settings_sha256(self) -> str:
        return _digest(dict(self.settings))

    @property
    def identity_sha256(self) -> str:
        return _digest(asdict(self))


@dataclass(frozen=True, slots=True)
class PairedSampleObservation:
    source_receipt_sha256: str
    arm_index: int
    sample_count: int | None
    observed_input_tokens: int | None
    owned_exit_code: int | None
    metrics: tuple[tuple[str, int | None], ...]
    # CLI/declaration readback from the historical arm, not native proof.
    reported_settings: tuple[tuple[str, Any], ...]


@dataclass(frozen=True, slots=True)
class PairedResourceAssessment:
    receipt_sha256: str
    identity: PairedResourceIdentity
    observation: PairedSampleObservation
    observation_binding_sha256: str
    mismatched: tuple[str, ...]
    missing: tuple[str, ...]
    unverified_references: tuple[str, ...]

    @property
    def reason(self) -> str:
        if self.mismatched:
            return "paired_resource_identity_mismatch"
        if self.missing:
            return "paired_resource_evidence_incomplete"
        return "paired_resource_native_verifier_unavailable"

    @property
    def admission_allowed(self) -> bool:
        return False

    @property
    def gpu_required_bytes(self) -> None:
        return None

    @property
    def host_required_bytes(self) -> None:
        return None


def _named_parameters(logical: Any, profile: Any) -> dict[str, Any]:
    _check(type(logical) is str and type(profile) is str, "paired_resource_preset_invalid")
    try:
        return short_speculation_parameters(logical, profile=profile)
    except ValueError:
        raise PairedResourceEvidenceError("paired_resource_preset_invalid") from None


def _identity(raw: Any) -> PairedResourceIdentity:
    value = _exact(raw, {"logical", "profile", "target", "draft", "runtime_revision", "wrapper_sha256",
                         "runtime_package_manifest_sha256", "host_fingerprint", "hardware_fingerprint",
                         "device_fingerprint", "settings"}, "paired_resource_identity_invalid")
    logical, profile = value["logical"], value["profile"]
    params = _named_parameters(logical, profile)
    settings = _exact(value["settings"], set(params) | {"prompt_cache_mib", "device"},
                      "paired_resource_settings_invalid")
    _check(settings[_PROFILE_KEY] == profile and settings["device"] == "CUDA0"
           and (settings["prompt_cache_mib"] is None
           or _int(settings["prompt_cache_mib"], 0, 8192)), "paired_resource_settings_invalid")
    # Use the same typed named-profile validator as the existing renderer.
    try:
        valid = short_speculation_options(logical, {key: settings[key] for key in params})
    except ValueError:
        valid = None
    _check(valid is not None, "paired_resource_settings_invalid")
    target = _exact(value["target"], {"filename", "sha256", "size_bytes"}, "paired_resource_artifact_invalid")
    draft = _exact(value["draft"], {"filename", "sha256", "size_bytes"}, "paired_resource_artifact_invalid")
    for item, name, sha in (
        (target, params["model_filename"], params["model_sha256"]),
        (draft, params["spec_draft_model_filename"], params["spec_draft_model_sha256"]),
    ):
        _check(item["filename"] == name and item["sha256"] == sha
               and _int(item["size_bytes"], 1, 2**63 - 1), "paired_resource_artifact_invalid")
    _check(value["runtime_revision"] == RUNTIME_REVISION and value["wrapper_sha256"] == RUNNER_SHA256
           and all(_optional_sha(value[key]) for key in ("runtime_package_manifest_sha256",
                   "host_fingerprint", "hardware_fingerprint", "device_fingerprint")),
           "paired_resource_runtime_or_hardware_invalid")
    return PairedResourceIdentity(**{**value, "target": PairedArtifact(**target),
                                      "draft": PairedArtifact(**draft),
                                      "settings": tuple(sorted({**settings, "spec_draft_p_min": float(settings["spec_draft_p_min"])}.items()))})


def expected_paired_resource_identity(
    logical: str, entry: dict[str, Any], *, target_size_bytes: int, draft_size_bytes: int,
    prompt_cache_mib: int | None, runtime_package_manifest_sha256: str | None,
    host_fingerprint: str | None, hardware_fingerprint: str | None, device_fingerprint: str | None,
) -> PairedResourceIdentity:
    """Bind the owner-selected named preset; no model/file/device access here.

    Sizes and hardware/runtime digests must ultimately come from the existing
    verified owner. None encodes unavailable evidence, never a zero reserve.
    Extra runtime controls cannot silently escape the measured profile identity.
    """
    _check(type(entry) is dict, "paired_resource_settings_invalid")
    profile = entry.get(_PROFILE_KEY)
    params = _named_parameters(logical, profile)
    _check(set(entry) <= set(params) | _ORDINARY_ROUTE_METADATA,
           "paired_resource_unbound_route_override")
    try:
        valid = short_speculation_options(logical, entry)
    except ValueError:
        valid = None
    _check(valid is not None, "paired_resource_settings_invalid")
    return _identity({
        "logical": logical, "profile": profile,
        "target": {"filename": params["model_filename"], "sha256": params["model_sha256"],
                   "size_bytes": target_size_bytes},
        "draft": {"filename": params["spec_draft_model_filename"], "sha256": params["spec_draft_model_sha256"],
                  "size_bytes": draft_size_bytes},
        "runtime_revision": RUNTIME_REVISION, "wrapper_sha256": RUNNER_SHA256,
        "runtime_package_manifest_sha256": runtime_package_manifest_sha256,
        "host_fingerprint": host_fingerprint, "hardware_fingerprint": hardware_fingerprint,
        "device_fingerprint": device_fingerprint,
        "settings": {**{key: entry[key] for key in params}, "prompt_cache_mib": prompt_cache_mib, "device": "CUDA0"},
    })


def _observation(raw: Any, settings: dict[str, Any]) -> PairedSampleObservation:
    context = settings["context_length"]
    value = _exact(raw, {"source_receipt_sha256", "arm_index", "measurement_scope", "sample_count",
                         "observed_input_tokens", "owned_exit_code", "metrics", "reported_settings"},
                   "paired_resource_observation_invalid")
    _check(value["measurement_scope"] == "advisory_system_and_process_samples"
           and _sha(value["source_receipt_sha256"]) and _int(value["arm_index"], 0, 1023)
           and (value["sample_count"] is None or _int(value["sample_count"], 1, 10**9))
           and (value["observed_input_tokens"] is None or _int(value["observed_input_tokens"], 1, context))
           and (value["owned_exit_code"] is None or _int(value["owned_exit_code"], -(2**31), 2**32-1)),
           "paired_resource_observation_invalid")
    metrics = _exact(value["metrics"], set(_METRICS), "paired_resource_observation_invalid")
    for key, observed in metrics.items():
        # A system-wide delta may be negative if unrelated activity changes.
        # Neither a delta nor an observed peak is an allocation upper bound.
        low = -(2**32) if key.endswith("_delta_mib") else 0
        _check(observed is None or _int(observed, low, 2**32), "paired_resource_observation_invalid")
    _check(any(observed is not None for observed in metrics.values()),
           "paired_resource_observation_invalid")
    report = value["reported_settings"]
    _check(type(report) is dict and set(report) <= set(settings), "paired_resource_reported_settings_invalid")
    for key, observed in report.items():
        if observed is None:
            continue
        if key == "prompt_cache_mib":
            valid = _int(observed, 0, 8192)
        elif key == "spec_draft_p_min":
            valid = type(observed) in (int, float) and 0 <= observed <= 1
        elif type(settings[key]) is str:
            # Logical identifiers/options/basename only, no raw paths or URI.
            valid = type(observed) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:+-]{0,255}", observed) is not None
        elif type(settings[key]) is int:
            valid = _int(observed, 0, 2**31 - 1)
        else:
            valid = type(observed) is type(settings[key])
        _check(valid, "paired_resource_reported_settings_invalid")
    return PairedSampleObservation(**({k: v for k, v in value.items() if k != "measurement_scope"} |
                                   {"metrics": tuple(sorted(metrics.items())),
                                    "reported_settings": tuple(sorted(report.items()))}))


def assess_paired_resource_candidate(raw: bytes, *, expected_sha256: str,
                                     expected: PairedResourceIdentity) -> PairedResourceAssessment:
    """Return detailed HOLD evidence. Never convert samples/references to fit."""
    _check(_sha(expected_sha256), "paired_resource_digest_required")
    _check(type(raw) is bytes and 0 < len(raw) <= MAX_RECEIPT_BYTES, "paired_resource_size_invalid")
    _check(hashlib.sha256(raw).hexdigest() == expected_sha256, "paired_resource_digest_mismatch")
    try:
        parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    except (ValueError, UnicodeError, RecursionError):
        raise PairedResourceEvidenceError("paired_resource_json_invalid") from None
    _check(_canonical(parsed) == raw, "paired_resource_not_canonical")
    top = _exact(parsed, {"schema", "identity", "observation", "references"}, "paired_resource_shape_invalid")
    _check(top["schema"] == SCHEMA, "paired_resource_schema_invalid")
    ident = _identity(top["identity"])
    observation = _observation(top["observation"], dict(ident.settings))
    observed_binding = _digest({"identity": asdict(ident), "observation": asdict(observation)})
    _check(isinstance(expected, PairedResourceIdentity), "paired_resource_expected_identity_invalid")
    # Revalidate even manually constructed expectation objects. This is still
    # an expected declaration, not proof that the owner verified the bytes.
    _check(type(expected.settings) is tuple
           and all(type(pair) is tuple and len(pair) == 2 and type(pair[0]) is str
                   for pair in expected.settings)
           and len({pair[0] for pair in expected.settings}) == len(expected.settings),
           "paired_resource_expected_identity_invalid")
    try:
        expected_raw = {**asdict(expected), "settings": dict(expected.settings)}
    except (TypeError, ValueError, RecursionError):
        raise PairedResourceEvidenceError("paired_resource_expected_identity_invalid") from None
    expected = _identity(expected_raw)
    missing = ["observation." + name for name in ("sample_count", "observed_input_tokens", "owned_exit_code")
               if getattr(observation, name) is None]
    mismatch = []
    for key in ("logical", "profile", "target", "draft", "runtime_revision", "wrapper_sha256"):
        if getattr(ident, key) != getattr(expected, key):
            mismatch.append(key)
    for key in ("runtime_package_manifest_sha256", "host_fingerprint", "hardware_fingerprint", "device_fingerprint"):
        left, right = getattr(ident, key), getattr(expected, key)
        if left is None:
            missing.append("observation." + key)
        if right is None:
            missing.append("expected." + key)
        if left is not None and right is not None and left != right:
            mismatch.append(key)
    expected_settings, observed_settings = dict(expected.settings), dict(ident.settings)
    for key in sorted(set(expected_settings) | set(observed_settings)):
        left, right = observed_settings.get(key), expected_settings.get(key)
        if key == "prompt_cache_mib":
            if left is None:
                missing.append("observation.prompt_cache_mib")
            if right is None:
                missing.append("expected.prompt_cache_mib")
            if left is None or right is None:
                continue
        if _canonical(left) != _canonical(right):
            mismatch.append("settings." + key)
    reported = dict(observation.reported_settings)
    for key, declared in observed_settings.items():
        observed = reported.get(key)
        if observed is None:
            missing.append("observation.reported_settings." + key)
        elif declared is not None and observed != declared:
            mismatch.append("reported_settings." + key)
    # A receipt reference only says which external proof to verify, never that
    # the proof is true, owned, or current. Bind same observation arm so an
    # unrelated run cannot masquerade as this candidate's receipt.
    refs = _exact(top["references"], set(_REFERENCES), "paired_resource_reference_invalid")
    unverified = []
    for key in _REFERENCES:
        ref = refs[key]
        if ref is None:
            missing.append(key)
            continue
        value = _exact(ref, {"sha256", "observation_binding_sha256"}, "paired_resource_reference_invalid")
        _check(_sha(value["sha256"]) and value["observation_binding_sha256"] == observed_binding,
               "paired_resource_reference_invalid")
        unverified.append(key)
    return PairedResourceAssessment(expected_sha256, ident, observation, observed_binding,
                                    tuple(mismatch), tuple(missing), tuple(unverified))
