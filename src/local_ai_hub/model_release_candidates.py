"""Immutable *candidate-only* GGUF release metadata.

Version 2 describes CUDA draft pairs, Nomic retrieval deployments and the
explicit stock Gemma plain Arc GGUF candidate that the version 1
CPU/non-spec qualification observer cannot attest.  It neither loads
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
    # Keep direct OpenVINO IR/ONNX/NPU exports distinct. The narrowly
    # supported llama.cpp OpenVINO accelerator below still loads a GGUF.
    _check(value["backend"] == "llama_cpp" and _commit(value["revision"])
           and _sha(value["executable_sha256"])
           and (value["runtime_artifact_sha256"] is None or _sha(value["runtime_artifact_sha256"]))
           and type(value["accelerator"]) is str and type(value["device_kind"]) is str
           and type(value["device"]) is str, "candidate_runtime_invalid")
    accelerator, kind, device = value["accelerator"], value["device_kind"], value["device"]
    patterns = {"cpu": r"cpu:[A-Za-z0-9_-]{1,32}", "cuda": r"cuda:[0-9]{1,2}",
                "sycl": r"sycl:[0-9]{1,2}", "vulkan": r"vulkan:[0-9]{1,2}",
                "openvino": r"openvino:1", "openvino-npu": r"OPENVINO2"}
    _check(accelerator in patterns and re.fullmatch(patterns[accelerator], device) is not None
           and ((accelerator == "cpu" and kind == "cpu")
                or (accelerator == "cuda" and kind == "gpu")
                or (accelerator in {"sycl", "vulkan"} and kind in {"gpu", "unified"})
                or (accelerator == "openvino" and kind == "unified"
                    and value["runtime_artifact_sha256"] is not None)
                or (accelerator == "openvino-npu" and kind == "npu"
                    and value["runtime_artifact_sha256"] is not None)),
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
    """Read immutable metadata, including historical prohibited candidates.

    Parsing preserves the original digest and receipt references for evidence
    readback. Only select_release_candidate may produce a provisioning selection.
    """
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
        if runtime.accelerator == "openvino":
            # This is the exact b13584 plain Gemma Arc GGUF artifact and
            # runtime closure, not any other OpenVINO/IR/MTP route.
            _check(role == "preprocessing" and mode == "none"
                   and draft is None and value["model"] == "gemma4:e2b-it-qat-q4_0"
                   and (target.filename, target.size_bytes, target.sha256,
                        target.repository, target.revision) == (
                       "gemma-4-E2B_q4_0-it.gguf", 3349516256,
                       "fa401b55b07ee70a54c6dae3903c783a6e65064312529ea57175cb5f8dec6634",
                       "google/gemma-4-E2B-it-qat-q4_0-gguf",
                       "675cff42a74c774d6cb76f76d8eacb49b48c9b93")
                   and (runtime.revision, runtime.executable_sha256,
                        runtime.runtime_artifact_sha256) == (
                       "30b3543c9438d7a05f3e085a2e232e2b071ad974",
                       "1a67aa96bbe7d7bf1f3803f8bf754089b3a5bce6d4fa32f297febc4795e31eeb",
                       "b0c54ccbdb5ec2921cca70981c1562b3c5614c431acd1e295f141e67eda375a0"),
                   "candidate_stock_gemma_openvino_mismatch")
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
    # Preserve historical manifest bytes for evidence readback, but do not
    # produce a provisioning selection for a prohibited backend or an explicit
    # fallback to it. Unrelated compatible profiles in the same manifest remain
    # selectable; no fallback is automatically selected here.
    fallback = next((p for p in release.presets if p.preset_id == preset.fallback_preset_id), None)
    _check(preset.runtime.accelerator != "vulkan"
           and (fallback is None or fallback.runtime.accelerator != "vulkan"),
           "candidate_vulkan_forbidden")
    selected = tuple(m for m in release.artifacts
                     if m.filename in (preset.model_filename, preset.draft_filename))
    target = next(member for member in selected if member.kind == "model")
    if any(p.embedding is not None and p.embedding.execution_protocol == NOMIC_DIRECT_PROTOCOL
           for p in release.presets):
        # The direct managed protocol is the exact stock Q5 owner contract.
        # All hardware profiles in this one-target release reuse those bytes.
        from .nomic_managed_preset import NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256
        _check((target.filename, target.sha256) == (NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256),
               "candidate_nomic_stock_artifact_mismatch")
    if preset.role == "preprocessing":
        from .preprocessing_speculative_presets import short_speculation_parameters
        try:
            expected = short_speculation_parameters(preset.model)
        except ValueError:
            expected = None  # Generic/new logical models are separate candidates.
        if expected is not None:
            _check((target.filename, target.sha256) ==
                   (expected["model_filename"], expected["model_sha256"]),
                   "candidate_stock_target_mismatch")
            if preset.speculation != "none":
                draft = next(member for member in selected if member.kind == "draft")
                _check((preset.speculation, draft.filename, draft.sha256) ==
                       (expected["spec_type"], expected["spec_draft_model_filename"],
                        expected["spec_draft_model_sha256"]), "candidate_stock_draft_mismatch")
    if preset.model == "qwen3.5:4b-q4_K_M":
        # The registered stock Qwen4B route refuses CPU and integrated-GPU
        # preprocessing. Its current discrete route is CUDA, not an unproven
        # SYCL alternative. Keep historical declarations readable, but don't
        # offer them as a provisioning selection or explicit fallback.
        _check(all((candidate.runtime.accelerator, candidate.runtime.device_kind) == ("cuda", "gpu")
                   for candidate in (preset, fallback) if candidate is not None),
               "candidate_qwen4b_discrete_cuda_required")
    return CandidateSelection(release.manifest_sha256, preset, selected)


@dataclass(frozen=True, slots=True)
class CandidateDeclarationReceipt:
    """A matching proposed declaration, never installed/native evidence."""
    manifest_sha256: str
    preset_sha256: str
    preset_id: str
    role: str
    model: str
    route_settings_sha256: str
    runtime_artifact_reference_matched: bool
    paired_settings_sha256: str | None
    candidate_state: str
    state: str

    @property
    def runnable(self) -> bool:
        return False

    @property
    def promotion_allowed(self) -> bool:
        return False


def inspect_configured_release_candidate(
    raw: bytes, *, expected_sha256: str, preset_id: str, proposed_config: dict[str, Any],
    expected_runtime_artifact_sha256: str | None = None,
) -> CandidateDeclarationReceipt:
    """Bind V2 metadata to one explicitly proposed CUDA role, without activation.

    The caller supplies its stable, isolated declaration snapshot, not an
    active runtime, a native receipt or a file handle. Hardware is the
    declared inventory fingerprint, not a live resource sample. Optional
    runtime artifact digests are references only; no bytes are inspected.
    """
    from .managed_routes import managed_model_names, loopback_url, valid_managed_alias
    from .model_capability_matrix import current_hardware_fingerprint
    from .model_release_bundle import managed_route_settings_digest
    from .paired_preprocessing_resources import (
        RUNTIME_REVISION, PairedResourceEvidenceError, expected_paired_resource_identity,
    )
    from .preprocessing_speculative_presets import RUNNER_SHA256
    from .nomic_managed_preset import (
        NOMIC_Q5_SHA256, managed_nomic_preset, validate_managed_nomic_space,
    )

    _check(type(proposed_config) is dict and type(proposed_config.get("_hardware")) is dict,
           "candidate_config_invalid")
    selection = select_release_candidate(
        raw, expected_sha256=expected_sha256, preset_id=preset_id,
        hardware_fingerprint=current_hardware_fingerprint(proposed_config),
    )
    hardware = proposed_config["_hardware"]
    # This declaration path pins the existing Windows AMD64 CUDA executable.
    # A matching fingerprint authenticates the proposed inventory bytes, not
    # their compatibility. Preserve historical/generic manifest readback.
    nvidia = [row for row in hardware["gpus"] if isinstance(row, dict)
              and type(row.get("vendor")) is str and row["vendor"].casefold() == "nvidia"]
    _check(hardware.get("platform") == "win32" and type(hardware.get("arch")) is str
           and hardware["arch"].casefold() == "amd64" and len(nvidia) == 1,
           "candidate_config_cuda_device_mismatch")
    gpu = nvidia[0]
    # The canonical nvidia-smi producer omits integrated/shared_memory;
    # Windows VideoController supplies both explicitly. Unknown/malformed
    # flags are not equivalent to false, nor is zero/unknown dedicated RAM.
    _check(type(gpu.get("name")) is str and bool(gpu["name"].strip())
           and type(gpu.get("vram_mb")) is int and gpu["vram_mb"] > 0
           and ("backend" not in gpu or gpu.get("backend") in ("cuda", "windows"))
           and all(gpu.get(key) is False or (key not in gpu and gpu.get("backend") == "cuda")
                   for key in ("integrated", "shared_memory")),
           "candidate_config_cuda_device_mismatch")
    p = selection.preset
    runtime = p.runtime
    _check((runtime.backend, runtime.revision, runtime.executable_sha256,
            runtime.accelerator, runtime.device_kind, runtime.device) ==
           ("llama_cpp", RUNTIME_REVISION, RUNNER_SHA256, "cuda", "gpu", "cuda:0"),
           "candidate_config_runtime_mismatch")
    _check((expected_runtime_artifact_sha256 is None or _sha(expected_runtime_artifact_sha256))
           and runtime.runtime_artifact_sha256 == expected_runtime_artifact_sha256,
           "candidate_config_runtime_artifact_reference_mismatch")
    llama = proposed_config.get("llama_cpp")
    _check(type(llama) is dict and llama.get("mode") == "on"
           and llama.get("backend") == "cuda" and managed_model_names(llama) == (p.model,)
           and llama.get("lazy_load_models") is True
           and type(llama.get("parallel", 1)) is int and llama.get("parallel", 1) == 1
           and llama.get("managed_with_ollama") is False
           and llama.get("fallback_to_ollama") is False
           and llama.get("allow_cpu_fallback") is False, "candidate_config_route_mismatch")
    routes = llama.get("models")
    route = routes.get(p.model) if type(routes) is dict else None
    _check(type(route) is dict and managed_route_settings_digest(route) == p.route_settings_sha256
           and type(route.get("context_length")) is int
           and route["context_length"] == p.scope.max_context_tokens
           and bool(loopback_url(route.get("url")))
           and valid_managed_alias(route.get("served_model", p.model)),
           "candidate_config_route_mismatch")
    target = next(member for member in selection.members if member.kind == "model")
    draft = next((member for member in selection.members if member.kind == "draft"), None)
    _check(route.get("model_filename") == target.filename
           and route.get("model_sha256") == target.sha256, "candidate_config_target_mismatch")
    paired_digest = None
    if p.role == "preprocessing":
        prep = proposed_config.get("preprocessing")
        bg = proposed_config.get("background_gpu", {})
        _check(type(prep) is dict and prep.get("model") == p.model and type(bg) is dict
               and p.speculation in ("draft-dflash2", "draft-mtp") and draft is not None
               and route.get("spec_type") == p.speculation
               and route.get("spec_draft_model_filename") == draft.filename
               and route.get("spec_draft_model_sha256") == draft.sha256,
               "candidate_config_preprocessing_mismatch")
        cache = bg.get("prompt_cache_mib", 512)
        _check(type(cache) is int and 0 <= cache <= 8192, "candidate_config_preprocessing_preset_mismatch")
        try:
            # Reuse the actual isolated renderer declaration's exact named
            # settings and allowed route keys. This is not a fit assessment.
            pair = expected_paired_resource_identity(
                p.model, route, target_size_bytes=target.size_bytes, draft_size_bytes=draft.size_bytes,
                prompt_cache_mib=cache,
                runtime_package_manifest_sha256=None, host_fingerprint=None,
                hardware_fingerprint=p.hardware_fingerprint, device_fingerprint=None,
            )
        except PairedResourceEvidenceError:
            raise BundleError("candidate_config_preprocessing_preset_mismatch") from None
        paired_digest = pair.settings_sha256
        state = "named_preprocessing_public_activation_hold"
    elif p.role == "embedding":
        _check(p.model == NOMIC_V2_MOE_MODEL and target.sha256 == NOMIC_Q5_SHA256
               and p.embedding is not None and p.embedding.execution_protocol == NOMIC_DIRECT_PROTOCOL
               and draft is None and p.speculation == "none"
               and "nomic_candidate_encoding_format" not in route,
               "candidate_config_embedding_mismatch")
        try:
            nomic = managed_nomic_preset(p.model, route, llama)
            _check(nomic is not None, "candidate_config_embedding_mismatch")
            validate_managed_nomic_space(proposed_config, nomic)
        except ValueError:
            raise BundleError("candidate_config_embedding_preset_mismatch") from None
        # The published direct owner has these additional measured controls.
        # Do not accept the optional private Base64 successor in this float lane.
        models = proposed_config["models"]
        _check(models.get("embedding_device") == "cuda:0" and route.get("flash_attention") == "on"
               and all(type(route.get(key)) is int and route[key] == value
                       for key, value in (("threads", 2), ("threads_batch", 2), ("gpu_layers", 99)))
               and all(not isinstance(proposed_config.get(key), dict)
                       for key in ("_preprocessing_igpu", "_preprocessing_cuda", "_preprocessing_cpu")),
               "candidate_config_embedding_owner_mismatch")
        state = "nomic_native_runtime_candidate_only"
    else:
        raise BundleError("candidate_config_role_not_supported")

    return CandidateDeclarationReceipt(
        selection.manifest_sha256, p.preset_sha256, p.preset_id, p.role, p.model,
        p.route_settings_sha256, expected_runtime_artifact_sha256 is not None,
        paired_digest, selection.state, state,
    )
