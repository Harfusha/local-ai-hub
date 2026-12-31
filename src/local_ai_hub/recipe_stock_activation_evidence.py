"""Reconstruct a pending Nomic CPU projection from independently checked owners.

This is an explicit, read-only preview. It never writes settings or starts a
runtime. Local receipt hashes alone cannot establish qualification provenance.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

from .recipe_stock_installation import _read_evidence, plan_local_qualified_stock_installation
from .selected_pack_installer import (
    ManagedInstallReceipt, compose_portable_stock_pack, parse_stage_receipt,
    selected_stock_recipe_candidates, serialize_managed_install_receipt,
)


def _require(ok: bool, code: str) -> None:
    if not ok:
        raise ValueError("stock_activation_evidence_" + code)


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _observation(state: Path, digest: str) -> dict:
    _require(type(digest) is str and re.fullmatch(r"[a-f0-9]{64}", digest) is not None, "digest")
    root = state / "recipe-candidates" / "observations"
    path = root / (digest + ".json")
    _require(state.is_absolute() and state.resolve() == state and path.resolve() == path
             and path.is_file(), "observation_path")
    with path.open("rb") as stream:
        raw = stream.read(2 * 1024 * 1024 + 1)
    _require(len(raw) <= 2 * 1024 * 1024 and hashlib.sha256(raw).hexdigest() == digest,
             "observation_digest")
    row = json.loads(raw)
    _require(type(row) is dict and _digest(row) == digest, "observation_canonical")
    return row


def _owned_nomic_cpu_projection_inputs(
    config_path: Path, state: Path, *, qualified_version: str, install_receipt_sha256: str,
    expected_plan_sha256: str, url: str, trusted_public_keys: tuple[str, ...] = (),
) -> dict:
    """Preview only from a signed version, its observations and current local files.

    The installation and runtime must already exist. Full pinned pack content
    is verified before the projection can be returned. No caller-supplied
    runtime receipt or capability claims are accepted.
    """
    from .config import load_config, runtime_override_revision
    from .nomic_managed_owner import observe_nomic_cpu_runtime
    from .nomic_retrieval_config import parse_nomic_cpu_runtime_receipt
    from .recipe_candidate_store import RecipeCandidateStore
    from .recipe_installed_pack_evidence import verify_recipe_pack
    from .recipe_nomic_review import review_recorded_nomic_observations
    from .recipe_qualification_signatures import verify_recipe_record
    from .recipe_stock_activation import project_qualified_nomic_cpu_config
    from .state_paths import configured_state_dir

    _require(config_path.is_absolute() and config_path.is_file() and config_path.resolve() == config_path,
             "config_path")
    from urllib.parse import urlsplit
    _require(type(url) is str, "url")
    address = urlsplit(url)
    _require(address.scheme == "http" and address.hostname in {"127.0.0.1", "localhost"}
             and address.port is not None and address.username is None and address.password is None
             and address.path in {"", "/"} and not address.query and not address.fragment, "url")
    revision = runtime_override_revision(config_path)
    config = load_config(config_path, probe_hardware=False, include_capability_evidence=False)
    live_config = load_config(config_path, probe_hardware=True, include_capability_evidence=False)
    _require(runtime_override_revision(config_path) == revision, "config_changed")
    _require(configured_state_dir(config, create=False) == state, "state_mismatch")
    records = [r for r in RecipeCandidateStore(state).list_versions() if r.get("version") == qualified_version]
    _require(len(records) == 1 and verify_recipe_record(state, records[0], trusted_public_keys=trusted_public_keys),
             "signature")
    record = records[0]
    review = record.get("qualification_review")
    _require(type(review) is dict and review.get("status") == "eligible_for_review", "review")
    policy = review.get("policy")
    hashes = review.get("observation_sha256")
    _require(type(policy) is dict and type(hashes) is list and len(hashes) == 3, "review")
    rereview = review_recorded_nomic_observations(state, hashes, **policy)
    _require(rereview == review, "review_mismatch")
    rows = [_observation(state, digest) for digest in hashes]
    receipts = [row["terminal"]["cpu_runtime_receipt"] for row in rows]
    parsed = [parse_nomic_cpu_runtime_receipt(receipt) for receipt in receipts]
    binding = lambda r: (r.runtime_fingerprint, r.runtime_manifest_sha256, r.host_fingerprint,
                         r.cpu_capabilities_sha256, r.engine_sha256, r.loaded_modules)
    _require(all(binding(r) == binding(parsed[0]) for r in parsed), "runtime_comparison")

    raw = _read_evidence(state, "install", install_receipt_sha256)
    install = ManagedInstallReceipt(**json.loads(raw))
    canonical, digest = serialize_managed_install_receipt(install)
    _require(canonical == raw and digest == install_receipt_sha256, "install_receipt")
    stage_raw = _read_evidence(state, "stage", install.stage_receipt_sha256)
    stage = parse_stage_receipt(stage_raw, expected_sha256=install.stage_receipt_sha256)
    _require(stage.profile_id == install.profile_id == "nomic-notebook-cpu-batch8-t4"
             and record.get("candidate_id") == stage.profile_id, "profile")
    projected_config = {**config, "_hardware": live_config.get("_hardware", {}), "nomic_cpu_retrieval": {
        "runtime_fingerprint": parsed[0].runtime_fingerprint,
        "cpu_capabilities_sha256": parsed[0].cpu_capabilities_sha256,
    }}
    native = observe_nomic_cpu_runtime(projected_config)
    _require(native is not None and native["host_fingerprint"] == parsed[0].host_fingerprint
             and native["runtime_manifest_sha256"] == parsed[0].runtime_manifest_sha256
             and native["runtime_fingerprint"] == parsed[0].runtime_fingerprint
             and native["cpu_capabilities_sha256"] == parsed[0].cpu_capabilities_sha256,
             "native_runtime")
    roots = {kind: {Path(m.destination).parent for m in stage.members if m.kind == kind}
             for kind in ("model", "runtime")}
    _require(all(len(paths) == 1 for paths in roots.values()), "stage_roots")
    model_root, runtime_root = next(iter(roots["model"])), next(iter(roots["runtime"]))
    _require(runtime_root == native["root"], "runtime_root")
    pack = compose_portable_stock_pack(stage.profile_id)
    candidate = next(c for c in selected_stock_recipe_candidates("embedding") if c["id"] == stage.profile_id)
    verify_recipe_pack(candidate, stage_raw, receipt_sha256=install.stage_receipt_sha256,
                       manifest_bytes=pack.manifest_bytes, model_root=str(model_root), runtime_root=str(runtime_root))

    local = plan_local_qualified_stock_installation(state, "embedding", trusted_public_keys=trusted_public_keys)
    plan, hardware = local["plan"], local["hardware_evidence"]
    _require(plan["plan_sha256"] == expected_plan_sha256 and plan["qualified_version"] == qualified_version,
             "plan_mismatch")
    ram = hardware["static_capabilities"]["installed_physical_ram_bytes"]
    _require(type(ram) is int and ram > 0, "ram")
    inputs = dict(
        state_dir=state,
        hardware=hardware, hardware_ceiling={"ram_mib": ram // (1024 * 1024)},
        actual_capabilities=[plan["actual_capability"]], trusted_public_keys=trusted_public_keys,
        expected_plan_sha256=expected_plan_sha256, stage_receipt=stage, install_receipt=install,
        cpu_runtime_receipt=receipts[0], cpu_capabilities=native["cpu_capabilities"],
        expected_host_fingerprint=native["host_fingerprint"],
        expected_runtime_manifest_sha256=native["runtime_manifest_sha256"], url=url,
    )
    return project_qualified_nomic_cpu_config(config=config, config_revision=revision, **inputs), inputs


def preview_owned_nomic_cpu_config(config_path: Path, state: Path, **request: Any) -> dict:
    projection, _ = _owned_nomic_cpu_projection_inputs(config_path, state, **request)
    return projection


def apply_owned_nomic_cpu_config(
    config_path: Path, state: Path, *, expected_projection_sha256: str,
    settings_write_authorized: bool, **request: Any,
) -> dict:
    """Revalidate evidence before the existing revision-fenced settings write.

    This writes desired configuration only. Runtime reload remains separate.
    """
    _require(settings_write_authorized is True, "authorization")
    _, inputs = _owned_nomic_cpu_projection_inputs(config_path, state, **request)
    from .recipe_stock_activation import apply_qualified_nomic_cpu_config

    return apply_qualified_nomic_cpu_config(
        config_path, expected_projection_sha256=expected_projection_sha256,
        settings_write_authorized=True, **inputs,
    )
