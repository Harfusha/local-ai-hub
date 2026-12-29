"""Immutable *candidate-only* GGUF release metadata.

Version 2 describes CUDA draft pairs and Nomic retrieval deployments that the
version 1 CPU/non-spec qualification observer cannot attest.  It neither loads
nor qualifies a backend.  A receipt reference is not receipt verification.  The
existing owner must independently verify a genuine native receipt and current
admission before any promotion; no function here returns runnable authority.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import re
from typing import Any

from .model_release_bundle import (
    BundleError, BundleMember, MAX_MANIFEST_BYTES, _ROLES, _bounded_int, _canonical,
    _check, _commit, _exact, _filename, _name, _repository, _sha, _unique_pairs,
)
from .model_capability_matrix import TASK_KINDS, EMBEDDING_RETRIEVAL_PURPOSES
from .nomic_contract import (
    NOMIC_V2_MOE_MODEL, NOMIC_V2_MOE_BASE_DIMENSION, NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
    NOMIC_V2_MOE_MAX_SEQ_LENGTH, nomic_input_protocol_id, is_nomic_v2_moe_model,
)

SCHEMA = "hub-model-bundle/2"
NOMIC_DIRECT_PROTOCOL = "llama-cpp-managed-nomic-q5-direct-v1"
_MAX_PRESETS = 64


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


@dataclass(frozen=True, slots=True)
class CandidateRuntime:
    backend: str
    revision: str
    executable_sha256: str
    runtime_artifact_sha256: str | None
    accelerator: str
    device_kind: str
    device: str


@dataclass(frozen=True, slots=True)
class CandidateScope:
    task_kind: str
    purpose: str
    language: str
    domain: str
    modality: str
    max_input_tokens: int
    max_output_tokens: int
    max_context_tokens: int


@dataclass(frozen=True, slots=True)
class CandidateEmbedding:
    input_protocol: str
    execution_protocol: str | None
    raw_dimensions: int
    dimensions: int
    pooling: str
    normalization: str
    truncate: bool


@dataclass(frozen=True, slots=True)
class NativeReceiptReference:
    """An unverified external reference, never a native observation."""
    receipt_sha256: str
    preset_sha256: str
    host_fingerprint: str


@dataclass(frozen=True, slots=True)
class CandidatePreset:
    preset_id: str
    role: str
    model: str
    model_filename: str
    draft_filename: str | None
    speculation: str
    hardware_fingerprint: str
    runtime: CandidateRuntime
    route_settings_sha256: str
    scope: CandidateScope
    embedding: CandidateEmbedding | None
    fallback_preset_id: str | None
    preset_sha256: str
    native_receipt: NativeReceiptReference | None


@dataclass(frozen=True, slots=True)
class CandidateRelease:
    manifest_sha256: str
    release: str
    provenance: tuple[tuple[str, str | None], ...]
    artifacts: tuple[BundleMember, ...]
    presets: tuple[CandidatePreset, ...]


@dataclass(frozen=True, slots=True)
class CandidateSelection:
    """Provisioning metadata only. No fallback is automatically selected."""
    manifest_sha256: str
    preset: CandidatePreset
    members: tuple[BundleMember, ...]

    @property
    def state(self) -> str:
        return ("native_receipt_reference_unverified" if self.preset.native_receipt is not None
                else "awaiting_native_receipt")

    @property
    def runnable(self) -> bool:
        return False

    @property
    def promotion_allowed(self) -> bool:
        return False


def _runtime(raw: Any) -> CandidateRuntime:
    value = _exact(raw, {"backend", "revision", "executable_sha256", "runtime_artifact_sha256",
                         "accelerator", "device_kind", "device"}, "candidate_runtime_invalid")
    # This schema is only for GGUF. OpenVINO/ONNX/NPU is a different export
    # format; never claim it can load the same GGUF bytes.
    _check(value["backend"] == "llama_cpp" and _commit(value["revision"])
           and _sha(value["executable_sha256"])
           and (value["runtime_artifact_sha256"] is None or _sha(value["runtime_artifact_sha256"]))
           and type(value["accelerator"]) is str and type(value["device_kind"]) is str
           and type(value["device"]) is str, "candidate_runtime_invalid")
    accelerator, kind, device = value["accelerator"], value["device_kind"], value["device"]
    patterns = {"cpu": r"cpu:[A-Za-z0-9_-]{1,32}", "cuda": r"cuda:[0-9]{1,2}",
                "sycl": r"sycl:[0-9]{1,2}", "vulkan": r"vulkan:[0-9]{1,2}"}
    _check(accelerator in patterns and re.fullmatch(patterns[accelerator], device) is not None
           and ((accelerator == "cpu" and kind == "cpu")
                or (accelerator == "cuda" and kind == "gpu")
                or (accelerator in {"sycl", "vulkan"} and kind in {"gpu", "unified"})),
           "candidate_runtime_invalid")
    return CandidateRuntime(**value)


def _scope(raw: Any, *, role: str) -> CandidateScope:
    value = _exact(raw, {"task_kind", "purpose", "language", "domain", "modality",
                         "max_input_tokens", "max_output_tokens", "max_context_tokens"},
                   "candidate_scope_invalid")
    _check(type(value["task_kind"]) is str and value["task_kind"] in TASK_KINDS
           and all(_name(value[key]) for key in ("purpose", "language", "domain"))
           and _bounded_int(value["max_input_tokens"], 2**31 - 1)
           and _bounded_int(value["max_context_tokens"], 2**31 - 1)
           and type(value["max_output_tokens"]) is int and value["max_output_tokens"] >= 0
           and value["max_input_tokens"] + value["max_output_tokens"] <= value["max_context_tokens"],
           "candidate_scope_invalid")
    if role == "embedding":
        _check(value["task_kind"] == "embedding" and value["modality"] == "embedding"
               and value["purpose"] in EMBEDDING_RETRIEVAL_PURPOSES.values()
               and value["max_output_tokens"] == 0
               and value["max_context_tokens"] == NOMIC_V2_MOE_MAX_SEQ_LENGTH,
               "candidate_scope_invalid")
    else:
        _check(value["task_kind"] not in ("embedding", "laya_advice", "vision", "transcription")
               and value["modality"] == "text" and value["max_output_tokens"] > 0
               and ((role == "preprocessing") == (value["task_kind"] == "preprocess"))
               and (role != "preprocessing" or
                    (value["purpose"] == "file_card" and value["domain"] == "code")), "candidate_scope_invalid")
    return CandidateScope(**value)


def _embedding(raw: Any, *, runtime: CandidateRuntime, target: BundleMember,
               model: str, provenance: dict[str, Any]) -> CandidateEmbedding:
    value = _exact(raw, {"input_protocol", "execution_protocol", "raw_dimensions", "dimensions",
                         "pooling", "normalization", "truncate"}, "candidate_embedding_invalid")
    dim = NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM
    _check(provenance["base_repository"] == NOMIC_V2_MOE_MODEL
           and is_nomic_v2_moe_model(model) and is_nomic_v2_moe_model(target.filename)
           and target.filename.lower().endswith(".q5_k_m.gguf")
           and value["input_protocol"] == nomic_input_protocol_id(dim)
           and type(value["raw_dimensions"]) is int
           and value["raw_dimensions"] == NOMIC_V2_MOE_BASE_DIMENSION
           and type(value["dimensions"]) is int and value["dimensions"] == dim
           and value["pooling"] == "mean" and value["normalization"] == "slice_l2"
           and value["truncate"] is False
           and (value["execution_protocol"] is None or
                (value["execution_protocol"] == NOMIC_DIRECT_PROTOCOL
                 and runtime.accelerator == "cuda" and runtime.device == "cuda:0")),
           "candidate_embedding_invalid")
    # None describes an as-yet-unimplemented/unqualified hardware candidate.
    # This is not the actual cache/index identity; that belongs to the owner.
    return CandidateEmbedding(**value)


def load_release_candidate(raw: bytes, *, expected_sha256: str) -> CandidateRelease:
    """Parse exact owner-pinned canonical bytes; never inspect local files."""
    _check(_sha(expected_sha256), "bundle_digest_required")
    _check(type(raw) is bytes and 0 < len(raw) <= MAX_MANIFEST_BYTES, "bundle_size_invalid")
    _check(hashlib.sha256(raw).hexdigest() == expected_sha256, "bundle_digest_mismatch")
    try:
        parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    except (ValueError, UnicodeError, RecursionError):
        raise BundleError("bundle_json_invalid") from None
    _check(_canonical(parsed) == raw, "bundle_not_canonical")
    top = _exact(parsed, {"schema", "release", "provenance", "artifacts", "presets"},
                 "candidate_shape_invalid")
    _check(top["schema"] == SCHEMA and _name(top["release"]), "candidate_schema_invalid")
    provenance = _exact(top["provenance"], {"base_repository", "base_revision", "adapter_sha256",
                        "conversion_sha256", "evaluation_sha256", "license"}, "candidate_provenance_invalid")
    _check(_repository(provenance["base_repository"]) and _commit(provenance["base_revision"])
           and _name(provenance["license"])
           and all(provenance[key] is None or _sha(provenance[key])
                   for key in ("adapter_sha256", "conversion_sha256", "evaluation_sha256")),
           "candidate_provenance_invalid")
    # One family/target and optional matching draft. Do not copy target bytes
    # per hardware preset, and never accept extra/mixed-family artifact rows.
    _check(type(top["artifacts"]) is list and 1 <= len(top["artifacts"]) <= 2,
           "candidate_members_invalid")
    members = []
    for item in top["artifacts"]:
        value = _exact(item, {"filename", "sha256", "size_bytes", "kind", "repository", "revision"},
                       "bundle_member_invalid")
        _check(_filename(value["filename"]) and _sha(value["sha256"])
               and _bounded_int(value["size_bytes"], 2**63 - 1)
               and value["kind"] in ("model", "draft") and _repository(value["repository"])
               and _commit(value["revision"]), "bundle_member_invalid")
        members.append(BundleMember(**value))
    _check(sum(m.kind == "model" for m in members) == 1
           and len({m.filename.casefold() for m in members}) == len(members)
           and len({m.sha256 for m in members}) == len(members), "candidate_members_invalid")
    target = next(m for m in members if m.kind == "model")
    draft = next((m for m in members if m.kind == "draft"), None)
    _check(type(top["presets"]) is list and 0 < len(top["presets"]) <= _MAX_PRESETS,
           "candidate_presets_invalid")
    presets = []
    used_draft = False
    for item in top["presets"]:
        value = _exact(item, {"preset_id", "role", "model", "model_filename", "draft_filename",
                              "speculation", "hardware_fingerprint", "runtime", "route_settings_sha256",
                              "scope", "embedding", "fallback_preset_id", "native_receipt"},
                       "candidate_preset_invalid")
        role, mode = value["role"], value["speculation"]
        _check(_name(value["preset_id"]) and _name(value["model"]) and type(role) is str
               and role in (_ROLES | {"embedding"}) and value["model_filename"] == target.filename
               and _sha(value["hardware_fingerprint"]) and _sha(value["route_settings_sha256"])
               and (value["fallback_preset_id"] is None or _name(value["fallback_preset_id"])),
               "candidate_preset_invalid")
        runtime = _runtime(value["runtime"])
        _check((mode == "none" and value["draft_filename"] is None)
               or (mode in ("draft-dflash2", "draft-mtp") and role != "embedding"
                   and draft is not None and value["draft_filename"] == draft.filename
                   and runtime.accelerator == "cuda"), "candidate_draft_invalid")
        chosen_draft = draft if mode != "none" else None
        used_draft |= chosen_draft is not None
        scope = _scope(value["scope"], role=role)
        if role == "embedding":
            _check(value["fallback_preset_id"] is None, "candidate_fallback_invalid")
            embedding = _embedding(value["embedding"], runtime=runtime, target=target,
                                   model=value["model"], provenance=provenance)
        else:
            _check(value["embedding"] is None and provenance["base_repository"] != NOMIC_V2_MOE_MODEL
                   and not is_nomic_v2_moe_model(target.filename) and not is_nomic_v2_moe_model(value["model"]),
                   "candidate_embedding_invalid")
            embedding = None
        # The reference cannot authenticate itself. Bind it to the exact
        # selected model/draft provenance + hardware/runtime/settings/scope
        # declaration without circularly hashing the receipt reference.
        preset_digest = _digest({"schema": SCHEMA, "release": top["release"],
                                 "provenance": provenance, "target": asdict(target),
                                 "draft": asdict(chosen_draft) if chosen_draft else None,
                                 "preset": {k: v for k, v in value.items() if k != "native_receipt"}})
        ref = value["native_receipt"]
        if ref is not None:
            ref = _exact(ref, {"receipt_sha256", "preset_sha256", "host_fingerprint"},
                         "candidate_receipt_invalid")
            _check(_sha(ref["receipt_sha256"]) and ref["preset_sha256"] == preset_digest
                   and _sha(ref["host_fingerprint"]), "candidate_receipt_invalid")
            ref = NativeReceiptReference(**ref)
        presets.append(CandidatePreset(**{**value, "runtime": runtime, "scope": scope,
                        "embedding": embedding, "native_receipt": ref, "preset_sha256": preset_digest}))
    _check(draft is None or used_draft, "candidate_unused_draft")
    by_id = {p.preset_id: p for p in presets}
    _check(len(by_id) == len(presets), "bundle_preset_duplicate")
    _check(len({p.model for p in presets}) == 1, "candidate_model_mismatch")
    for preset in presets:
        if preset.fallback_preset_id is None:
            continue
        fallback = by_id.get(preset.fallback_preset_id)
        # Explicit text-only target-only alternative on the same hardware;
        # no self-reference/chains, no silent role/limit/model changes.
        _check(fallback is not None and fallback is not preset and preset.speculation != "none"
               and fallback.speculation == "none" and fallback.fallback_preset_id is None
               and fallback.hardware_fingerprint == preset.hardware_fingerprint
               and fallback.role == preset.role and fallback.model == preset.model
               and fallback.scope == preset.scope, "candidate_fallback_invalid")
    return CandidateRelease(expected_sha256, top["release"], tuple(sorted(provenance.items())),
                            tuple(members), tuple(presets))


def select_release_candidate(raw: bytes, *, expected_sha256: str, preset_id: str,
                             hardware_fingerprint: str) -> CandidateSelection:
    """Select exact declared members, never silently select a fallback route."""
    release = load_release_candidate(raw, expected_sha256=expected_sha256)
    _check(_name(preset_id) and _sha(hardware_fingerprint), "bundle_hardware_mismatch")
    preset = next((p for p in release.presets if p.preset_id == preset_id), None)
    _check(preset is not None, "bundle_preset_missing")
    _check(preset.hardware_fingerprint == hardware_fingerprint, "bundle_hardware_mismatch")
    selected = tuple(m for m in release.artifacts
                     if m.filename in (preset.model_filename, preset.draft_filename))
    return CandidateSelection(release.manifest_sha256, preset, selected)
