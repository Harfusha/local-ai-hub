"""Read-only registration preflight for an installed, unqualified Nomic CPU owner.

The authoritative raw runtime manifest is an input. This module neither emits
nor reconstructs it, stages files, writes settings, starts a model, signs a
recipe, grants qualification, nor changes a retrieval namespace.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
from typing import Any

from . import selected_stock_packs as stock
from .install_identity import read_install_identity, read_state_owner_identity, runtime_install_root
from .model_capability_matrix import host_fingerprint
from .model_file_identity import model_file_stat_identity
from .nomic_candidate_measurements import NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA, observe_nomic_cpu_capabilities
from .nomic_managed_owner import _ordinary, observe_nomic_cpu_runtime
from .nomic_managed_preset import NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256
from .nomic_retrieval_config import (
    NOMIC_CPU_HELDOUT_ONLY, _digest, nomic_cpu_pending_intent,
    nomic_cpu_runtime_fingerprint, nomic_shadow_owner_config,
)
from .state_paths import configured_state_dir

_PROFILE = "nomic-notebook-cpu-batch8-t4"
_MAX_MANIFEST = 256 * 1024


def _need(condition: bool, code: str) -> None:
    if not condition:
        raise ValueError("nomic_cpu_candidate_" + code)


def current_candidate_install_identity(config: dict[str, Any], install_root: Path | None = None):
    """Require the actual owned install and state, never infer from a checkout."""
    root = runtime_install_root(install_root)
    _need(root is not None, "install_root_unavailable")
    owner = read_install_identity(root)
    _need(read_state_owner_identity(configured_state_dir(config, create=False)) == owner,
          "state_owner_mismatch")
    return owner


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        _need(key not in value, "manifest_duplicate_key")
        value[key] = item
    return value


def _verified_manifest(raw: bytes, approved_sha256: str, profile: dict[str, Any]) -> dict[str, Any]:
    """Bind independently approved existing manifest bytes to the stock catalog."""
    _need(type(approved_sha256) is str and re.fullmatch(r"[a-f0-9]{64}", approved_sha256) is not None
          and type(raw) is bytes and 0 < len(raw) <= _MAX_MANIFEST
          and hashlib.sha256(raw).hexdigest() == approved_sha256, "manifest_digest_mismatch")
    manifest = json.loads(raw, object_pairs_hook=_unique_pairs)
    runtime = profile["runtime"]
    _need(type(manifest) is dict and set(manifest) == {
        "schema", "backend", "device", "build", "engine", "engine_sha256", "modules"}
        and type(manifest["schema"]) is int and manifest["schema"] == 1
        and manifest["backend"] == "llama_cpp" and manifest["device"] == "cpu"
        and manifest["engine"] == "llama-server.exe"
        and manifest["engine_sha256"] == runtime["executable_sha256"]
        and type(manifest["build"]) is str and re.fullmatch(r"[a-f0-9]{8,40}", manifest["build"]) is not None
        and runtime["revision"].startswith(manifest["build"])
        and type(manifest["modules"]) is list and 1 <= len(manifest["modules"]) <= 128,
        "manifest_profile_mismatch")
    files = {name: sha for name, _, sha in profile["runtime_files"]}
    _need(len(files) == len(profile["runtime_files"]) == len(manifest["modules"]),
          "manifest_catalog_closure_mismatch")
    previous = ""
    engine = False
    for row in manifest["modules"]:
        _need(type(row) is dict and set(row) == {"filename", "sha256"}
              and type(row["filename"]) is str and row["filename"].casefold() > previous
              and row["filename"] in files and row["sha256"] == files[row["filename"]],
              "manifest_module_mismatch")
        previous = row["filename"].casefold()
        if row["filename"] == "llama-server.exe":
            engine = row["sha256"] == manifest["engine_sha256"]
    _need(engine, "manifest_engine_unavailable")
    return manifest


def _read_manifest(path: Path) -> bytes:
    _ordinary(path)
    before = model_file_stat_identity(path)
    with path.open("rb") as stream:
        raw = stream.read(_MAX_MANIFEST + 1)
    _need(len(raw) <= _MAX_MANIFEST and model_file_stat_identity(path) == before,
          "manifest_changed")
    return raw


def preview_nomic_cpu_heldout_registration(
    config: dict[str, Any], *, install_root: Path, model_dir: str, url: str,
    approved_runtime_manifest_sha256: str,
) -> dict[str, Any]:
    """Verify local existing bytes and return only a pending held-out target.

    The caller must independently obtain the raw manifest digest from the
    authorized installed-runtime owner. The portable roster is a different
    identity. The normal registered-owner execution path rechecks these
    files, the current install, the resource lease and cleanup at execution.
    """
    _need(isinstance(config, dict) and nomic_cpu_pending_intent(config), "pending_intent_required")
    owner = current_candidate_install_identity(config, install_root)
    state = configured_state_dir(config, create=False)
    runtime_root = state / "runtime" / "llama.cpp-nomic-cpu"
    model_root = Path(model_dir)
    _need(type(model_dir) is str and PureWindowsPath(model_dir).is_relative_to(PureWindowsPath("C:/AI/models")),
          "model_root_required")
    _ordinary(model_root, directory=True)
    _ordinary(runtime_root, directory=True)
    manifest_path = runtime_root / "runtime-manifest.json"
    raw = _read_manifest(manifest_path)
    profile = stock._profile(_PROFILE)
    manifest = _verified_manifest(raw, approved_runtime_manifest_sha256, profile)
    host = host_fingerprint(config.get("_hardware", {}))
    _need(type(host) is str and re.fullmatch(r"[a-f0-9]{64}", host) is not None, "host_unavailable")

    # Use the existing exact catalog verifier, including every pinned stock
    # runtime file and the Q5 model. No local self-signing or runtime activation.
    pack, pack_sha = stock.compose_local_stock_pack(_PROFILE, hardware_fingerprint=host)
    locations = {row["sha256"]: str(model_root / row["filename"]) for row in profile["artifacts"]}
    _need(locations == {NOMIC_Q5_SHA256: str(model_root / NOMIC_Q5_FILENAME)}, "model_profile_mismatch")
    verified = stock.inspect_local_stock_pack(
        pack, expected_sha256=pack_sha, profile_id=_PROFILE, hardware_fingerprint=host,
        locations=locations, runtime_root=str(runtime_root))
    _need(verified.execution_ready is False and verified.promotion_allowed is False
          and verified.profile_id == _PROFILE and verified.manifest_sha256 == pack_sha
          and verified.member_count == 1 and verified.runtime_file_count == len(profile["runtime_files"]),
          "local_pack_mismatch")

    _, cpu_sha = observe_nomic_cpu_capabilities(runtime_manifest_sha256=NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA)
    runtime_fp = nomic_cpu_runtime_fingerprint(
        manifest["engine_sha256"], manifest["build"], _digest(manifest["modules"]),
        approved_runtime_manifest_sha256)
    section = {"enabled": True, "purpose": NOMIC_CPU_HELDOUT_ONLY, "device": "cpu",
               "model_dir": model_dir, "url": url, "runtime_fingerprint": runtime_fp,
               "cpu_capabilities_sha256": cpu_sha,
               "runtime_manifest_sha256": approved_runtime_manifest_sha256}
    # Avoid silently replacing a conflicting candidate profile.
    prior = config.get("nomic_shadow")
    _need(prior is None or prior == section or (type(prior) is dict and prior.get("enabled") is False),
          "existing_candidate_conflict")
    projected = nomic_shadow_owner_config({**config, "nomic_shadow": section}, allow_heldout_only=True)
    _need(projected is not None, "projection_unavailable")
    native = observe_nomic_cpu_runtime(projected)
    _need(type(native) is dict and native.get("host_fingerprint") == host
          and native.get("runtime_fingerprint") == runtime_fp
          and native.get("runtime_manifest_sha256") == approved_runtime_manifest_sha256
          and native.get("runtime_roster_sha256") == NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA
          and native.get("cpu_capabilities_sha256") == cpu_sha
          and _read_manifest(manifest_path) == raw
          and current_candidate_install_identity(config, install_root) == owner,
          "runtime_or_owner_changed")
    return {"schema": "nomic_cpu_heldout_registration_preview.v1", "status": "candidate_preflight_passed",
            "candidate_only": True, "production_authorized": False, "qualified": False,
            "activation_allowed": False, "settings_written": False, "runtime_started": False,
            "local_pack_sha256": pack_sha, "runtime_manifest_sha256": approved_runtime_manifest_sha256,
            "runtime_roster_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
            "desired_sections": {"nomic_shadow": section}}
