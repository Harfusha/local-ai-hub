"""Verify a staged stock runtime under host-owned admission. No activation."""
from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable

from .recipe_qualification_signatures import _canonical, _key
from .recipe_stock_installation import (
    _read_evidence, _record_evidence, plan_local_qualified_stock_installation,
    smoke_staged_qualified_stock_pack,
)
from .recipe_installed_pack_evidence import verify_recipe_pack
from .selected_pack_installer import (
    PortablePackError, compose_portable_stock_pack, parse_stage_receipt, selected_stock_recipe_candidates,
)


def _run_variant_smoke(stage, plan, candidate, local, timeout_seconds, cpu_admission, gpu_admission, trusted_public_keys):
    from .recipe_nomic_publication import owned_qualified_stock_candidates
    from .recipe_stock_command import create_recipe_stock_smoke
    from .recipe_candidate_store import canonical_experiment_identity
    from .selected_pack_installer import stock
    from .recipe_cpu_smoke_admission import CpuStockSmokeAdmission
    from .recipe_gpu_smoke_admission import GpuStockSmokeAdmission

    backend = plan["actual_capability"]["backend"]
    gate = cpu_admission if backend == "cpu" else gpu_admission
    expected_gate = CpuStockSmokeAdmission if backend == "cpu" else GpuStockSmokeAdmission
    if (not isinstance(gate, expected_gate) or gate.profile_id != plan["profile_id"]
            or gate.manifest_sha256 != plan["manifest_sha256"]):
        raise PortablePackError("staged_stock_smoke_admission_invalid")
    inventory = {**local["hardware_evidence"], "available_resources": dict(local["hardware_ceiling"])}
    try:
        selected = owned_qualified_stock_candidates(
            local["state_dir"], [candidate], hardware=inventory,
            trusted_public_keys=trusted_public_keys, preferred_version=plan["qualified_version"],
        )
    except (ValueError, KeyError) as exc:
        raise PortablePackError("staged_stock_smoke_candidate_invalid") from exc
    if len(selected) != 1 or selected[0].get("recipe") != plan["recipe"]:
        raise PortablePackError("staged_stock_smoke_candidate_invalid")
    if cpu_admission is not None and cpu_admission.cpu_threads != plan["recipe"].get("threads"):
        raise PortablePackError("staged_stock_smoke_admission_invalid")
    digest = stock._profile(plan["profile_id"])["runtime"]["executable_sha256"]
    executables = [m.destination for m in stage.members if m.kind == "runtime" and m.sha256 == digest]
    if len(executables) != 1:
        raise PortablePackError("qualified_install_executable_invalid")
    spec = {"role": local["role"], "config": plan["recipe"], "seed": 0,
            "workload": {"suite_id": "managed-staged-smoke", "data_sha256": plan["plan_sha256"]},
            "methodology": {"id": "startup-identity-cleanup/1"}}
    identity = canonical_experiment_identity(selected[0], spec)
    runner = create_recipe_stock_smoke(executables[0], selected[0], spec, identity,
                                       authorized_experiment_id=identity)
    return gate.run(runner, stage, timeout_seconds)


def run_staged_stock_smoke(
    state: Path, role: str, *, expected_plan_sha256: str, stage_receipt_sha256: str,
    model_root: Path, runtime_root: Path, authority_current: Callable[[], bool],
    smoke_authorized: bool, trusted_public_keys: tuple[str, ...] = (),
    selection_policy: dict | None = None, cpu_admission: Any = None, gpu_admission: Any = None,
    timeout_seconds: int = 60,
) -> dict:
    """Check startup and identity only. Quality qualification remains separate.

    The host supplies live scheduler admission, never an admission from a request.
    """
    if (smoke_authorized is not True or not callable(authority_current)
            or authority_current() is not True or role not in {"embedding", "vision"}
            or type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 120):
        raise PortablePackError("staged_stock_smoke_authorization_invalid")
    from .recipe_cpu_smoke_admission import CpuStockSmokeAdmission
    from .recipe_gpu_smoke_admission import GpuStockSmokeAdmission

    admissions = [gate for gate in (cpu_admission, gpu_admission) if gate is not None]
    if (len(admissions) != 1 or not isinstance(admissions[0], (CpuStockSmokeAdmission, GpuStockSmokeAdmission))
            or admissions[0].authority_current is not authority_current):
        raise PortablePackError("staged_stock_smoke_admission_invalid")
    local = plan_local_qualified_stock_installation(
        state, role, trusted_public_keys=trusted_public_keys,
        **({"selection_policy": selection_policy} if selection_policy is not None else {}),
    )
    plan = local["plan"]
    if plan["plan_sha256"] != expected_plan_sha256:
        raise PortablePackError("qualified_install_plan_changed")
    candidates = [c for c in selected_stock_recipe_candidates(role)
                  if c["source_profile_id"] == plan["profile_id"]]
    if len(candidates) != 1:
        raise PortablePackError("staged_stock_smoke_candidate_invalid")
    pack = compose_portable_stock_pack(plan["profile_id"])
    if pack.manifest_sha256 != plan["manifest_sha256"]:
        raise PortablePackError("qualified_install_plan_changed")
    raw = _read_evidence(state, "stage", stage_receipt_sha256)
    verified = verify_recipe_pack(candidates[0], raw, receipt_sha256=stage_receipt_sha256,
                                  manifest_bytes=pack.manifest_bytes, model_root=str(model_root),
                                  runtime_root=str(runtime_root))
    stage = parse_stage_receipt(raw, expected_sha256=stage_receipt_sha256)
    if authority_current() is not True:
        raise PortablePackError("staged_stock_smoke_authority_lost")
    if "recipe" in plan:
        result = _run_variant_smoke(stage, plan, candidates[0], {**local, "state_dir": state, "role": role},
                                    timeout_seconds, cpu_admission, gpu_admission, trusted_public_keys)
    else:
        result = smoke_staged_qualified_stock_pack(stage, timeout_seconds, cpu_admission=cpu_admission,
                                                   gpu_admission=gpu_admission)
    if (not isinstance(result, dict) or result.get("status") != "passed"
            or any(result.get(key) is not True for key in
                   ("health_checked", "model_identity_checked", "process_started", "process_terminated"))
            or result.get("profile_id") != plan["profile_id"]
            or result.get("manifest_sha256") != plan["manifest_sha256"]
            or result.get("physical_qualification") is not False):
        raise PortablePackError("staged_stock_smoke_result_invalid")
    if authority_current() is not True:
        raise PortablePackError("staged_stock_smoke_authority_lost")
    body = {"schema": "hub-staged-stock-smoke/1", "role": role,
            "plan_sha256": expected_plan_sha256, "stage_receipt_sha256": stage_receipt_sha256,
            "qualified_version": plan["qualified_version"], "manifest_sha256": plan["manifest_sha256"],
            "hardware_sha256": hashlib.sha256(_canonical(local["hardware_evidence"]["static_capabilities"])).hexdigest(),
            "pack_evidence": verified, "native_smoke": result, "physical_qualification": False}
    if "recipe" in plan:
        body["schema"] = "hub-staged-stock-smoke/2"
        body["recipe_sha256"] = hashlib.sha256(_canonical(plan["recipe"])).hexdigest()
    signature = base64.b64encode(_key(state, create=True).sign(_canonical(body))).decode("ascii")
    raw_receipt = _canonical({"body": body, "signature": signature})
    digest = hashlib.sha256(raw_receipt).hexdigest()
    _record_evidence(state, "smoke", raw_receipt, digest)
    return {"status": "native_smoke_passed", "smoke_receipt_sha256": digest,
            "physical_qualification": False, "activation_authorized": False}


def verify_staged_stock_smoke(state: Path, receipt_sha256: str, *, plan: dict,
                              role: str, stage_receipt_sha256: str, hardware: dict) -> dict:
    """Verify local smoke evidence against the current plan; never grants activation."""
    from cryptography.exceptions import InvalidSignature

    raw = _read_evidence(state, "smoke", receipt_sha256)
    sha = lambda value: type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None
    try:
        envelope = json.loads(raw)
        body = envelope["body"]
        keys = {"schema", "role", "plan_sha256", "stage_receipt_sha256", "qualified_version",
                "manifest_sha256", "hardware_sha256", "pack_evidence", "native_smoke", "physical_qualification"}
        if "recipe" in plan:
            keys.add("recipe_sha256")
            if (body.get("schema") != "hub-staged-stock-smoke/2"
                    or body.get("recipe_sha256") != hashlib.sha256(_canonical(plan["recipe"])).hexdigest()):
                raise ValueError("invalid smoke recipe")
        native, pack = body["native_smoke"], body["pack_evidence"]
        if (set(envelope) != {"body", "signature"} or raw != _canonical(envelope) or set(body) != keys
                or body["schema"] != ("hub-staged-stock-smoke/2" if "recipe" in plan else "hub-staged-stock-smoke/1")
                or role not in {"embedding", "vision"}
                or body["role"] != role or body["physical_qualification"] is not False
                or any(body[k] != plan[k] for k in ("plan_sha256", "qualified_version", "manifest_sha256"))
                or body["stage_receipt_sha256"] != stage_receipt_sha256 or not sha(stage_receipt_sha256)
                or body["hardware_sha256"] != hashlib.sha256(_canonical(hardware["static_capabilities"])).hexdigest()
                or pack["stage_receipt_sha256"] != stage_receipt_sha256
                or pack["manifest_sha256"] != plan["manifest_sha256"] or pack["profile_id"] != plan["profile_id"]
                or native["profile_id"] != plan["profile_id"] or native["manifest_sha256"] != plan["manifest_sha256"]
                or native["status"] != "passed" or native["physical_qualification"] is not False
                or any(native[k] is not True for k in
                       ("health_checked", "model_identity_checked", "process_started", "process_terminated"))
                or not sha(native["closure_sha256"]) or not sha(native["runtime_executable_sha256"])):
            raise ValueError("invalid smoke evidence")
        _key(state, create=False).public_key().verify(
            base64.b64decode(envelope["signature"], validate=True), _canonical(body))
        return body
    except (KeyError, TypeError, ValueError, InvalidSignature) as exc:
        raise PortablePackError("staged_stock_smoke_evidence_invalid") from exc
