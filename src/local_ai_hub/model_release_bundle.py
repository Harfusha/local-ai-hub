"""Immutable release metadata and local managed-model qualification handoff.

This is not a new provider, downloader or config writer. A trusted release
digest is supplied by the existing release/operator owner. Local execution
evidence comes from Hub, never from a bundle file. The result is a candidate
receipt, not a loaded model, scheduler admission, or authority to mutate.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import stat
from typing import Any, Mapping

from .config import GenerationConfigSourceReceipt, verify_generation_config_source
from .model_capability_matrix import (
    EXECUTION_IDENTITY_FIELDS, SCHEMA_VERSION, TASK_KINDS, current_hardware_fingerprint,
    current_host_identity, execution_identity, load_execution_manifest,
)
from .model_file_identity import model_file_stat_identity
from .trained_models import verified_hash_manifest_receipt

SCHEMA = "hub-model-bundle/2"
_LEGACY_SCHEMA = "hub-model-bundle/1"
_SUPPORTED_SCHEMAS = (SCHEMA, _LEGACY_SCHEMA)
MAX_MANIFEST_BYTES = 256 * 1024
_MAX_MEMBERS = 64
_MAX_PRESETS = 64
_ROLES = frozenset({
    "preprocessing", "embedding", "vision", "primary", "background_code", "draft_code", "fast_code",
    "heavy_code", "reasoning", "general", "opencode", "max",
})
_WINDOWS_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL",
                              *(f"COM{i}" for i in range(1, 10)),
                              *(f"LPT{i}" for i in range(1, 10))})


class BundleError(ValueError):
    """Fixed diagnostic codes; never include private paths or config values."""


def _check(condition: bool, code: str) -> None:
    if not condition:
        raise BundleError(code)


def _sha(value: Any) -> bool:
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _commit(value: Any) -> bool:
    return type(value) is str and re.fullmatch(r"[a-f0-9]{40}", value) is not None


def _name(value: Any) -> bool:
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:+/-]{0,159}", value) is not None


def _repository(value: Any) -> bool:
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}", value) is not None


def _filename(value: Any) -> bool:
    return (
        type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,150}\.gguf", value, re.I) is not None
        and value.split(".", 1)[0].upper() not in _WINDOWS_RESERVED
    )


def _exact(value: Any, keys: set[str], code: str) -> dict[str, Any]:
    _check(type(value) is dict and set(value) == keys, code)
    return value


def _bounded_int(value: Any, maximum: int) -> bool:
    return type(value) is int and 0 < value <= maximum


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise BundleError("bundle_json_invalid") from None


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        _check(key not in result, "bundle_duplicate_key")
        result[key] = value
    return result


@dataclass(frozen=True, slots=True)
class BundleMember:
    filename: str
    sha256: str
    size_bytes: int
    kind: str
    repository: str
    revision: str


@dataclass(frozen=True, slots=True)
class BundlePreset:
    preset_id: str
    role: str
    model: str
    model_filename: str
    draft_filename: str | None
    hardware_fingerprint: str
    runtime_version: str
    device: str
    route_settings_sha256: str
    identity: tuple[tuple[str, str], ...]
    task_kind: str
    purpose: str
    language: str
    domain: str
    modality: str
    receipt_id: str
    dataset_sha256: str
    max_input_tokens: int
    max_output_tokens: int
    max_context_tokens: int


@dataclass(frozen=True, slots=True)
class ModelReleaseBundle:
    manifest_sha256: str
    release: str
    provenance: tuple[tuple[str, str | None], ...]
    members: tuple[BundleMember, ...]
    presets: tuple[BundlePreset, ...]


def load_model_release_bundle(raw: bytes, *, expected_sha256: str) -> ModelReleaseBundle:
    """Parse exactly the owner-pinned canonical bytes; do not fetch any member."""
    _check(_sha(expected_sha256), "bundle_digest_required")
    _check(type(raw) is bytes and 0 < len(raw) <= MAX_MANIFEST_BYTES, "bundle_size_invalid")
    _check(hashlib.sha256(raw).hexdigest() == expected_sha256, "bundle_digest_mismatch")
    try:
        parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    except (ValueError, UnicodeError, RecursionError):
        raise BundleError("bundle_json_invalid") from None
    _check(_canonical(parsed) == raw, "bundle_not_canonical")
    top = _exact(parsed, {"schema", "release", "provenance", "artifacts", "presets"}, "bundle_shape_invalid")
    _check(top["schema"] in _SUPPORTED_SCHEMAS and _name(top["release"]), "bundle_schema_invalid")
    base_provenance_keys = {
        "base_repository", "base_revision", "adapter_sha256", "conversion_sha256",
        "evaluation_sha256", "license",
    }
    training_provenance_keys = {"training_kind", "training_manifest_sha256"}
    provenance = top["provenance"]
    _check(type(provenance) is dict
           and set(provenance) in (base_provenance_keys, base_provenance_keys | training_provenance_keys)
           and (top["schema"] == _LEGACY_SCHEMA or set(provenance) == base_provenance_keys | training_provenance_keys),
           "bundle_provenance_invalid")
    _check(_repository(provenance["base_repository"]) and _commit(provenance["base_revision"])
           and (provenance["adapter_sha256"] is None or _sha(provenance["adapter_sha256"]))
           and _sha(provenance["conversion_sha256"]) and _sha(provenance["evaluation_sha256"])
           and _name(provenance["license"]), "bundle_provenance_invalid")
    if set(provenance) == base_provenance_keys | training_provenance_keys:
        training_kind = provenance["training_kind"]
        training_manifest_sha256 = provenance["training_manifest_sha256"]
        _check(training_kind in ("base", "fine_tuned")
               and ((training_kind == "base" and training_manifest_sha256 is None)
                    or (training_kind == "fine_tuned" and _sha(training_manifest_sha256))),
               "bundle_provenance_invalid")
    _check(type(top["artifacts"]) is list and 0 < len(top["artifacts"]) <= _MAX_MEMBERS,
           "bundle_members_invalid")
    members = []
    filenames: set[str] = set()
    digests: set[str] = set()
    for raw_member in top["artifacts"]:
        member = _exact(raw_member, {"filename", "sha256", "size_bytes", "kind", "repository", "revision"},
                        "bundle_member_invalid")
        filename, digest = member["filename"], member["sha256"]
        _check(_filename(filename) and _sha(digest) and _bounded_int(member["size_bytes"], 2**63 - 1)
               and member["kind"] in ("model", "draft") and _repository(member["repository"])
               and _commit(member["revision"]), "bundle_member_invalid")
        _check(filename.casefold() not in filenames and digest not in digests, "bundle_member_duplicate")
        filenames.add(filename.casefold())
        digests.add(digest)
        members.append(BundleMember(**member))
    by_name = {item.filename: item for item in members}
    _check(type(top["presets"]) is list and 0 < len(top["presets"]) <= _MAX_PRESETS,
           "bundle_presets_invalid")
    presets = []
    ids: set[str] = set()
    used_members: set[str] = set()
    for raw_preset in top["presets"]:
        preset = _exact(raw_preset, {
            "preset_id", "role", "model", "model_filename", "draft_filename", "hardware_fingerprint",
            "runtime_version", "device", "route_settings_sha256", "identity",
            "task_kind", "purpose", "language", "domain", "modality", "receipt_id", "dataset_sha256",
            "max_input_tokens", "max_output_tokens", "max_context_tokens",
        }, "bundle_preset_invalid")
        model_file, draft_file = preset["model_filename"], preset["draft_filename"]
        _check(_name(preset["preset_id"]) and _name(preset["model"]) and type(preset["role"]) is str
               and preset["role"] in _ROLES and _filename(model_file)
               and model_file in by_name and by_name[model_file].kind == "model"
               and (draft_file is None or (_filename(draft_file) and draft_file in by_name
                    and by_name[draft_file].kind == "draft"))
               and _sha(preset["hardware_fingerprint"]) and _sha(preset["route_settings_sha256"])
               and _name(preset["device"]) and type(preset["runtime_version"]) is str
               and len(preset["runtime_version"]) <= 256
               and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._:+/()-]{0,160}:sha256:[a-f0-9]{64}",
                                preset["runtime_version"]) is not None, "bundle_preset_invalid")
        identity = _exact(preset["identity"], set(EXECUTION_IDENTITY_FIELDS), "bundle_identity_invalid")
        _check(execution_identity(identity) == identity
               and identity["model_digest"] == by_name[model_file].sha256
               and all(_sha(identity[k]) for k in ("model_digest", "tokenizer_digest", "template_digest",
                                                    "execution_settings_hash"))
               and all(_name(identity[k]) for k in EXECUTION_IDENTITY_FIELDS), "bundle_identity_invalid")
        _check(type(preset["task_kind"]) is str and preset["task_kind"] in TASK_KINDS
               and preset["task_kind"] not in ("embedding", "laya_advice", "vision", "transcription")
               and preset["modality"] == "text"
               and all(_name(preset[k]) for k in ("purpose", "language", "domain", "receipt_id"))
               and _sha(preset["dataset_sha256"])
               and all(_bounded_int(preset[k], 2**31 - 1) for k in (
                   "max_input_tokens", "max_output_tokens", "max_context_tokens"))
               and preset["max_input_tokens"] + preset["max_output_tokens"] <= preset["max_context_tokens"]
               and (preset["role"] != "preprocessing" or
                    (preset["task_kind"] == "preprocess" and preset["purpose"] == "file_card"
                     and preset["domain"] == "code")), "bundle_scope_invalid")
        _check(preset["preset_id"] not in ids, "bundle_preset_duplicate")
        ids.add(preset["preset_id"])
        used_members.add(model_file)
        if draft_file is not None:
            used_members.add(draft_file)
        presets.append(BundlePreset(**{**preset, "identity": tuple(sorted(identity.items()))}))
    _check(used_members == set(by_name), "bundle_unused_member")
    return ModelReleaseBundle(expected_sha256, top["release"], tuple(sorted(provenance.items())),
                              tuple(members), tuple(presets))


def select_bundle_members(bundle: ModelReleaseBundle, *, preset_id: str,
                          hardware_fingerprint: str) -> tuple[BundlePreset, tuple[BundleMember, ...]]:
    """Select exact wanted members for the existing provisioning owner."""
    _check(isinstance(bundle, ModelReleaseBundle) and _sha(hardware_fingerprint), "bundle_hardware_mismatch")
    preset = next((p for p in bundle.presets if p.preset_id == preset_id), None)
    _check(preset is not None, "bundle_preset_missing")
    _check(preset.hardware_fingerprint == hardware_fingerprint, "bundle_hardware_mismatch")
    selected = tuple(item for item in bundle.members
                     if item.filename in (preset.model_filename, preset.draft_filename))
    return preset, selected


def managed_route_settings_digest(route: Mapping[str, Any]) -> str:
    """Hash the actual selected route settings; location is host-local."""
    _check(isinstance(route, Mapping), "bundle_route_invalid")
    return hashlib.sha256(_canonical({key: value for key, value in route.items()
                                      if key != "model_dir"})).hexdigest()


def _member_observation(root: Path, member: BundleMember) -> tuple[str, str, tuple[int, ...]]:
    path = root / member.filename
    info = path.lstat()
    _check(stat.S_ISREG(info.st_mode) and not path.is_symlink()
           and not getattr(info, "st_file_attributes", 0) & 0x400
           and info.st_size == member.size_bytes and path.resolve(strict=True).parent == root,
           "bundle_member_identity_invalid")
    return (member.filename, str(path.resolve(strict=True)), model_file_stat_identity(path))


def _verify_members(root: Path, members: tuple[BundleMember, ...], identity: tuple[str, ...]) -> None:
    """Use the existing verification cache on an owner-controlled ordinary root."""
    try:
        directory = root.lstat()
        _check(stat.S_ISDIR(directory.st_mode) and not root.is_symlink()
               and not getattr(directory, "st_file_attributes", 0) & 0x400
               and root.resolve(strict=True) == root, "bundle_root_invalid")
        before = tuple(_member_observation(root, item) for item in members)
        hashes = {item.filename: item.sha256 for item in members}
        verified, observed = verified_hash_manifest_receipt(root, hashes, identity=identity)
        after = tuple(_member_observation(root, item) for item in members)
        final_dir = root.lstat()
        _check((directory.st_dev, directory.st_ino) == (final_dir.st_dev, final_dir.st_ino)
               and stat.S_ISDIR(final_dir.st_mode) and not getattr(final_dir, "st_file_attributes", 0) & 0x400
               and verified == hashes and observed is not None
               and tuple(sorted(observed)) == tuple(sorted(before)) == tuple(sorted(after)),
               "bundle_member_observation_changed")
    except BundleError:
        raise
    except (OSError, ValueError, RuntimeError):
        raise BundleError("bundle_members_unverified") from None


@dataclass(frozen=True, slots=True)
class QualifiedBundleCandidate:
    manifest_sha256: str
    preset_id: str
    runtime_revision: str
    capability_generation_id: str
    qualification_id: str
    host_id: str
    hardware_fingerprint: str
    # Deliberately no active/activated flag: this is readback evidence only.


def _bound_managed_route(
    runtime: Any, config: Mapping[str, Any], config_source: GenerationConfigSourceReceipt,
    preset: BundlePreset,
) -> Mapping[str, Any]:
    """Pure current config check; callers retain the serialized config owner."""
    llama = config.get("llama_cpp")
    _check(runtime.config is config and isinstance(llama, Mapping)
           and runtime.llama_config is llama
           and config.get("_config_path") == str(config_source.paths[1]),
           "bundle_config_source_invalid")
    roles = config.get("preprocessing" if preset.role == "preprocessing" else "models")
    _check(isinstance(roles, Mapping)
           and roles.get("model" if preset.role == "preprocessing" else preset.role) == preset.model,
           "bundle_role_mismatch")
    routes = llama.get("models", {})
    route = routes.get(preset.model) if isinstance(routes, Mapping) else None
    _check(isinstance(route, Mapping) and llama.get("mode") == "on"
           and managed_route_settings_digest(route) == preset.route_settings_sha256,
           "bundle_config_route_mismatch")
    identity = dict(preset.identity)
    _check(route.get("model_filename") == preset.model_filename
           and route.get("model_sha256") == identity["model_digest"]
           and type(route.get("context_length")) is int
           and route["context_length"] == preset.max_context_tokens, "bundle_config_route_mismatch")
    _check(current_hardware_fingerprint(config) == preset.hardware_fingerprint, "bundle_hardware_mismatch")
    return route


def inspect_managed_gguf_bundle(
    raw: bytes, *, expected_sha256: str, preset_id: str, runtime: Any,
    config_source: GenerationConfigSourceReceipt, expected_runtime_revision: str,
    observed_execution: Mapping[str, Any], observed_owner_identity: tuple[int, int],
) -> QualifiedBundleCandidate:
    """Trusted internal caller only; no downloads, loads, config writes or admission.

    The owner supplies the existing managed-runtime instance and current native
    execution observation (not external JSON). Caller must retain the existing
    serialized config owner for the entire inspection and any subsequent
    action, and recheck all evidence before activation. No new lock is created.
    Only a locally configured and independently qualified preset can be returned.
    """
    bundle = load_model_release_bundle(raw, expected_sha256=expected_sha256)
    _check(_sha(expected_runtime_revision), "bundle_config_revision_invalid")
    config = runtime.config
    _check(isinstance(config, Mapping) and isinstance(config_source, GenerationConfigSourceReceipt)
           and config.get("_config_path") == str(config_source.paths[1])
           and runtime.llama_config is config.get("llama_cpp"), "bundle_config_source_invalid")
    verify_generation_config_source(config_source, expected_revision=expected_runtime_revision)
    preset, selected = select_bundle_members(bundle, preset_id=preset_id,
                                             hardware_fingerprint=current_hardware_fingerprint(config))
    llama = runtime.llama_config
    route = _bound_managed_route(runtime, config, config_source, preset)
    # The portable digest excludes the host-local model directory. Bind that
    # value (and the exact current route) separately for this readback.
    route_snapshot = _canonical(dict(route))
    identity = dict(preset.identity)
    by_name = {item.filename: item for item in selected}
    target = by_name[preset.model_filename]
    draft = by_name.get(preset.draft_filename) if preset.draft_filename else None
    _check((draft is None and route.get("spec_draft_model_filename") is None
            and route.get("spec_draft_model_sha256") is None)
           or (draft is not None and route.get("spec_draft_model_filename") == draft.filename
               and route.get("spec_draft_model_sha256") == draft.sha256), "bundle_draft_mismatch")
    _check(not route.get("mmproj_filename"), "bundle_unsupported_projector")
    # The existing live GGUF qualification adapter attests CPU/non-spec only.
    # Other variants remain selectable metadata, not qualified native routes.
    _check(draft is None, "bundle_draft_native_qualification_unavailable")
    _check(identity["provider"] == "llama.cpp-cpu", "bundle_native_qualification_unavailable")
    # The existing native CPU load plan requires device none and zero GPU
    # layers. The preset writer defaults to zero on that owned device when
    # the layer override is absent/None. No speculative execution is proven.
    layers = route.get("gpu_layers")
    spec_type = route.get("spec_type", "none")
    _check(type(spec_type) is str and spec_type == "none", "bundle_native_qualification_unavailable")
    _check(layers is None or type(layers) is int and layers == 0,
           "bundle_native_qualification_unavailable")
    _check(type(observed_owner_identity) is tuple and len(observed_owner_identity) == 2
           and all(type(value) is int and value > 0 for value in observed_owner_identity)
           and runtime.process_identity() == observed_owner_identity
           and runtime.current_device() == "none"
           and runtime.launched_model_digest(preset.model) == target.sha256, "bundle_native_identity_mismatch")
    try:
        root = runtime._route_model_dir(dict(route))
    except (OSError, ValueError, RuntimeError):
        raise BundleError("bundle_root_invalid") from None
    _verify_members(root, (target,), ("model-release-bundle",))
    _check(isinstance(observed_execution, Mapping) and execution_identity(observed_execution) == identity and observed_execution.get("model") == preset.model
           and observed_execution.get("runtime_version") == preset.runtime_version
           and observed_execution.get("device") == preset.device
           and observed_execution.get("identity_source") == "native_props_owned_process_and_hashed_gguf"
           and type(observed_execution.get("max_context_tokens")) is int
           and observed_execution.get("max_context_tokens") == preset.max_context_tokens
           and observed_execution.get("model_path") == str(root / target.filename),
           "bundle_native_identity_mismatch")
    host = current_host_identity(config)
    manifest = load_execution_manifest(config)
    cell = manifest.get("tasks", {}).get(preset.task_kind, {})
    _check(manifest.get("schema_version") == SCHEMA_VERSION and manifest.get("host_id") == host
           and _sha(manifest.get("generation_id")) and cell.get("state") == "green",
           "bundle_host_qualification_missing")
    matching = []
    for row in cell.get("routes", ()):
        if not isinstance(row, Mapping):
            continue
        limits = row.get("limits", {})
        if (row.get("model") == preset.model and execution_identity(row) == identity
                and row.get("host_id") == host and row.get("hardware_fingerprint") == preset.hardware_fingerprint
                and row.get("runtime_version") == preset.runtime_version and row.get("device") == preset.device
                and row.get("receipt_id") == preset.receipt_id and row.get("dataset_hash") == preset.dataset_sha256
                and _sha(row.get("qualification_id"))
                and all(row.get(k) == getattr(preset, k) for k in ("task_kind", "purpose", "language", "domain", "modality"))
                and isinstance(limits, Mapping)
                and all(type(limits.get(k)) is int and limits[k] >= getattr(preset, k) for k in (
                    "max_input_tokens", "max_output_tokens", "max_context_tokens"))):
            matching.append(row)
    _check(len(matching) == 1, "bundle_host_qualification_missing")
    # Revalidate owner/evidence first, then the on-disk generation and pure
    # current config. A callback must not supersede the route or revision
    # after its last check. This assumes the existing config owner is held,
    # not an atomic snapshot against an unrelated external writer.
    _check(load_execution_manifest(config).get("generation_id") == manifest["generation_id"]
           and runtime.process_identity() == observed_owner_identity
           and runtime.current_device() == "none"
           and runtime.launched_model_digest(preset.model) == target.sha256,
           "bundle_qualification_changed")
    verify_generation_config_source(config_source, expected_revision=expected_runtime_revision)
    final_route = _bound_managed_route(runtime, config, config_source, preset)
    _check(runtime.llama_config is llama and final_route is route
           and _canonical(dict(final_route)) == route_snapshot
           and current_host_identity(config) == host, "bundle_qualification_changed")
    return QualifiedBundleCandidate(bundle.manifest_sha256, preset.preset_id, expected_runtime_revision,
                                    manifest["generation_id"], matching[0]["qualification_id"], host,
                                    preset.hardware_fingerprint)


@dataclass(frozen=True, slots=True)
class BundleActivationFence:
    """Owner-held revision identities, not configuration bytes or write permission."""
    activation_id: str
    manifest_sha256: str
    before_revision: str
    attempted_revision: str


def rollback_revision(
    fence: BundleActivationFence, *, current_revision: str, current_manifest_sha256: str,
    terminal_receipt: Mapping[str, Any],
) -> str:
    """Return exact previous revision only after the owner proves a terminal failure.

    The caller must retain its prior exact config, recheck CAS ownership and use
    the existing serialized config writer. Never apply a partial inverse patch
    (which cannot restore absent keys). This helper performs no rollback/write.
    """
    _check(isinstance(fence, BundleActivationFence)
           and all(_sha(getattr(fence, field)) for field in ("activation_id", "manifest_sha256",
                                                            "before_revision", "attempted_revision"))
           and fence.before_revision != fence.attempted_revision
           and current_revision == fence.attempted_revision
           and current_manifest_sha256 == fence.manifest_sha256,
           "bundle_rollback_revision_conflict")
    _check(isinstance(terminal_receipt, Mapping)
           and terminal_receipt.get("activation_id") == fence.activation_id
           and terminal_receipt.get("manifest_sha256") == fence.manifest_sha256
           and terminal_receipt.get("runtime_revision") == fence.attempted_revision
           and terminal_receipt.get("status") == "failed"
           and terminal_receipt.get("owned") is True
           and terminal_receipt.get("settled") is True
           and terminal_receipt.get("outcome_unknown") is False
           and terminal_receipt.get("generation_dispatched") is False,
           "bundle_rollback_outcome_unproven")
    return fence.before_revision


def stage_model_release_bundle_members(
    raw: bytes, *, expected_sha256: str, source_locations: Mapping[str, str], artifact_store: Any,
) -> dict[str, Any]:
    """Verify a pinned release bundle and import its exact model/draft members into the shared CAS.

    This is content staging only. Local preset qualification and any runtime
    admission or activation remain separate owner-controlled steps.
    """
    bundle = load_model_release_bundle(raw, expected_sha256=expected_sha256)
    expected_names = {member.filename for member in bundle.members}
    _check(isinstance(source_locations, Mapping) and set(source_locations) == expected_names,
           "bundle_source_roster_invalid")
    import_file = getattr(artifact_store, "import_file", None)
    preflight_capacity = getattr(artifact_store, "preflight_capacity", None)
    _check(callable(import_file) and callable(preflight_capacity), "bundle_artifact_store_invalid")
    try:
        preflight_capacity([
            (member.filename, member.sha256, member.size_bytes) for member in bundle.members
        ])
    except (OSError, RuntimeError, TypeError, ValueError):
        raise BundleError("bundle_member_stage_preflight_failed") from None
    staged = []
    try:
        for member in bundle.members:
            artifact = import_file(
                source_locations[member.filename], member.filename,
                expected_sha256=member.sha256, size_bytes=member.size_bytes,
            )
            _check(artifact.sha256 == member.sha256 and artifact.size_bytes == member.size_bytes,
                   "bundle_stage_identity_mismatch")
            staged.append({"filename": member.filename, "sha256": member.sha256,
                           "size_bytes": member.size_bytes})
    except BundleError:
        raise
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        raise BundleError("bundle_member_stage_failed") from None
    return {"manifest_sha256": bundle.manifest_sha256, "release": bundle.release,
            "artifacts": staged, "status": "content_verified_pending_local_qualification",
            "qualification_verified": False, "activation_allowed": False}
