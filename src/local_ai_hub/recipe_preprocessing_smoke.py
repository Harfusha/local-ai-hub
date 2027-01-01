"""Admit a staged CPU recipe through the Hub scheduler and sign its smoke proof."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from .recipe_candidate_store import canonical_experiment_identity
from .recipe_cpu_preprocessing_owner import CpuPreprocessingOwner
from .recipe_installed_pack_evidence import verify_recipe_pack
from .recipe_preprocessing_publication import qualified_preprocessing_candidates
from .recipe_qualification_signatures import _canonical, _key
from .recipe_stock_installation import _read_evidence, _record_evidence, plan_local_qualified_stock_installation
from .selected_pack_installer import compose_portable_stock_pack, parse_stage_receipt, selected_stock_recipe_candidates

_SCHEMA = "hub-preprocessing-native-smoke/1"


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _candidate(state: Path, plan: dict, hardware: dict, keys: tuple[str, ...]) -> dict:
    from .recipe_cuda_preprocessing_owner import _PROFILES
    if plan["profile_id"] not in {"gemma-cpu-short-4k", *_PROFILES}:
        raise ValueError("preprocessing_smoke_profile_unsupported")
    base = next(c for c in selected_stock_recipe_candidates("preprocessing") if c["id"] == plan["profile_id"])
    candidate = qualified_preprocessing_candidates(
        state, [base], hardware, trusted_public_keys=keys, preferred_version=plan["qualified_version"],
    )[0]
    if candidate["recipe"] != plan["recipe"]:
        raise ValueError("preprocessing_smoke_plan_changed")
    return candidate


def run_staged_preprocessing_smoke(
    state: Path, *, expected_plan_sha256: str, stage_receipt_sha256: str,
    model_root: Path, runtime_root: Path, memory_limit_mib: int, scheduler: Any,
    authority_current: Callable[[], bool], smoke_authorized: bool, trusted_public_keys: tuple[str, ...] = (),
    selection_policy: dict | None = None, gpu_identity: str | None = None, gpu_limit_mib: int | None = None,
) -> dict:
    """Run one bounded native check under the caller's live scheduler and authority."""
    if smoke_authorized is not True or not callable(authority_current) or authority_current() is not True:
        raise ValueError("preprocessing_smoke_authorization_required")
    local = plan_local_qualified_stock_installation(state, "preprocessing", trusted_public_keys=trusted_public_keys,
        **({"selection_policy": selection_policy} if selection_policy is not None else {}))
    plan, hardware = local["plan"], local["hardware_evidence"]
    ram = hardware["static_capabilities"]["installed_physical_ram_bytes"]
    if (plan["plan_sha256"] != expected_plan_sha256 or type(memory_limit_mib) is not int
            or not 512 <= memory_limit_mib <= ram // (1024 * 1024)):
        raise ValueError("preprocessing_smoke_plan_or_memory_invalid")
    candidate = _candidate(state, plan, hardware, trusted_public_keys)
    pack = compose_portable_stock_pack(plan["profile_id"])
    raw = _read_evidence(state, "stage", stage_receipt_sha256)
    verify_recipe_pack(candidate, raw, receipt_sha256=stage_receipt_sha256,
                       manifest_bytes=pack.manifest_bytes, model_root=str(model_root), runtime_root=str(runtime_root))
    stage = parse_stage_receipt(raw, expected_sha256=stage_receipt_sha256)
    spec = {"role": "preprocessing", "config": plan["recipe"], "seed": 0,
            "workload": {"suite_id": "qualified-preprocessing-runtime", "data_sha256": expected_plan_sha256},
            "methodology": {"id": "qualified-native-serving/1"}}
    identity = canonical_experiment_identity(candidate, spec)
    hardware_sha = _digest(hardware["static_capabilities"])
    from .recipe_cuda_preprocessing_owner import CudaPreprocessingOwner, _PROFILES
    from .recipe_qualification_gate import cuda_portable_facts
    cuda = plan["profile_id"] in _PROFILES
    device = cuda_portable_facts(hardware) if cuda else None
    if cuda:
        if (device is None or type(gpu_identity) is not str or len(gpu_identity) != 64
                or any(c not in "0123456789abcdef" for c in gpu_identity)
                or type(gpu_limit_mib) is not int or not 1 <= gpu_limit_mib <= device["minimum_dedicated_vram_mib"]):
            raise ValueError("preprocessing_smoke_cuda_limits_invalid")
    elif gpu_identity is not None or gpu_limit_mib is not None:
        raise ValueError("preprocessing_smoke_cuda_limits_invalid")
    owner_type = CudaPreprocessingOwner if cuda else CpuPreprocessingOwner
    owner = owner_type(scheduler=scheduler, stages={identity: stage},
        authorized_ids=frozenset({identity}), hardware_sha256=hardware_sha, memory_limit_mib=memory_limit_mib,
        authority_current=authority_current, startup_timeout=45, request_timeout=30,
        **({"gpu_identity": gpu_identity, "gpu_limit_bytes": gpu_limit_mib * 1024**2} if cuda else {}))
    if cuda and owner.portable_device_matches(device) is not True:
        raise ValueError("preprocessing_smoke_cuda_identity_mismatch")
    try:
        if not owner.admit(candidate, spec, identity):
            raise ValueError("preprocessing_smoke_admission_denied")
        result = owner.execute({"id": "startup-smoke", "language": "en", "phase": "cold",
            "messages": [{"role": "user", "content": "Reply exactly OK."}]}, "candidate", identity)
        expected_identity = {"artifact_sha256": candidate["model_identity"]["sha256"],
            "runtime_sha256": candidate["runtime_identity"]["closure_sha256"],
            "hardware_sha256": hardware_sha, "generation_sha256": _digest(plan["recipe"])}
        if cuda and (owner.portable_device_matches(device) is not True
                     or type(result.get("vram_bytes")) is not int or result["vram_bytes"] <= 0):
            raise ValueError("preprocessing_smoke_cuda_placement_unconfirmed")
        if (result.get("complete") is not True or str(result.get("text", "")).strip() != "OK"
                or result.get("identity") != expected_identity):
            raise ValueError("preprocessing_smoke_result_invalid")
    finally:
        if owner.close() is not True:
            raise ValueError("preprocessing_smoke_cleanup_unconfirmed")
    if authority_current() is not True:
        raise ValueError("preprocessing_smoke_authority_expired")
    body = {"schema": _SCHEMA, "plan_sha256": expected_plan_sha256, "stage_receipt_sha256": stage_receipt_sha256,
            "qualified_version": plan["qualified_version"], "profile_id": plan["profile_id"],
            "manifest_sha256": plan["manifest_sha256"], "recipe_sha256": _digest(plan["recipe"]),
            "hardware_sha256": hardware_sha, "experiment_id": identity, "memory_limit_mib": memory_limit_mib,
            "status": "passed", "cleanup_confirmed": True, "output_sha256": _digest("OK"),
            **({"cuda_device": device, "gpu_limit_mib": gpu_limit_mib} if cuda else {})}
    signature = base64.b64encode(_key(state, create=True).sign(_canonical(body))).decode("ascii")
    envelope = _canonical({"body": body, "signature": signature})
    digest = hashlib.sha256(envelope).hexdigest()
    _record_evidence(state, "install", envelope, digest)
    return {"status": "pending_runtime_verification", "install_receipt_sha256": digest,
            "stage_receipt_sha256": stage_receipt_sha256, "activation_authorized": False}


def verify_preprocessing_smoke(state: Path, raw: bytes, *, plan: dict, hardware: dict) -> dict:
    """Verify locally signed smoke evidence; staged bytes are checked separately at use."""
    from cryptography.exceptions import InvalidSignature

    try:
        envelope = json.loads(raw)
        body = envelope["body"]
        keys = {"schema", "plan_sha256", "stage_receipt_sha256", "qualified_version", "profile_id",
                "manifest_sha256", "recipe_sha256", "hardware_sha256", "experiment_id", "memory_limit_mib",
                "status", "cleanup_confirmed", "output_sha256"}
        import re
        sha = lambda value: type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None
        from .recipe_cuda_preprocessing_owner import _PROFILES
        from .recipe_qualification_gate import cuda_portable_facts
        cuda = plan["profile_id"] in _PROFILES
        if cuda:
            keys |= {"cuda_device", "gpu_limit_mib"}
            device = cuda_portable_facts(hardware)
            if (device is None or body.get("cuda_device") != device or type(body.get("gpu_limit_mib")) is not int
                    or not 1 <= body["gpu_limit_mib"] <= device["minimum_dedicated_vram_mib"]):
                raise ValueError("preprocessing_smoke_cuda_evidence_invalid")
        if (set(envelope) != {"body", "signature"} or raw != _canonical(envelope) or set(body) != keys
                or body["schema"] != _SCHEMA or body["status"] != "passed" or body["cleanup_confirmed"] is not True
                or any(body[k] != plan[k] for k in ("plan_sha256", "qualified_version", "profile_id", "manifest_sha256"))
                or body["recipe_sha256"] != _digest(plan["recipe"])
                or body["hardware_sha256"] != _digest(hardware["static_capabilities"])
                or body["output_sha256"] != _digest("OK")
                or not sha(body["stage_receipt_sha256"]) or not sha(body["experiment_id"])
                or type(body["memory_limit_mib"]) is not int or body["memory_limit_mib"] < 512):
            raise ValueError("preprocessing_smoke_evidence_invalid")
        _key(state, create=False).public_key().verify(base64.b64decode(envelope["signature"], validate=True), _canonical(body))
        return body
    except (KeyError, TypeError, ValueError, InvalidSignature) as exc:
        raise ValueError("preprocessing_smoke_evidence_invalid") from exc
