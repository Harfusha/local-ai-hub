"""Local installer console for the exact, stopped-owner Nomic CPU publication.

No HTTP, MCP, general command dispatcher, unattended option or approval file.
The owning local operator supplies the independently reviewed plan digest and
confirms its displayed scope interactively. OS owner access remains the trust
boundary; this is not cryptographic proof of a remote user's consent.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import re
import sys

from .config import load_config
from .install_identity import (
    _directory, _read_regular_bytes, read_install_identity, read_state_owner_identity,
    validate_runtime_identity,
)
from .nomic_cpu_runtime_provisioning import _stock_spec, _verify_file
from .nomic_cpu_runtime_publication import _read_receipt
from .nomic_cpu_runtime_publisher import (
    _ordinary_file, _GH_SIZE, _GH_SHA, _ARCHIVE_NAME, _ARCHIVE_SIZE, _ARCHIVE_SHA,
    _BUNDLE_SIZE, _BUNDLE_SHA,
)
from .nomic_cpu_runtime_publication_plan import _PLAN_SCHEMA, _exists
from .process_utils import process_is_alive, process_owner_state, find_listening_pid

_SHA = re.compile(r"[0-9a-f]{64}")
_CHOICE = "nomic-runtime"


def _need(condition, reason):
    if not condition:
        raise ValueError("nomic_cpu_owner_maintenance_" + reason)


def _state_from_config(cfg):
    value = cfg.get("server", {}).get("state_dir")
    _need(type(value) is str and Path(value).is_absolute(), "explicit_state_required")
    return Path(value)


def _configuration(install_root):
    config_path = install_root / "config.toml"
    layers = tuple(_read_regular_bytes(install_root / name)
                   for name in ("defaults.toml", "config.toml", "config.runtime.toml"))
    _need(layers[0] is not None and layers[1] is not None, "installed_config_required")
    cfg = load_config(config_path, probe_hardware=False, include_capability_evidence=False)
    _need(layers == tuple(_read_regular_bytes(install_root / name)
                         for name in ("defaults.toml", "config.toml", "config.runtime.toml")),
          "installed_config_changed")
    return cfg, layers


def _dead_owner(owner, state, role):
    _need(type(owner) is dict and type(owner.get("pid")) is int and owner["pid"] > 0
          and type(owner.get("executable")) is str and bool(owner["executable"])
          and owner.get("creation_identity") is not None
          and type(owner.get("creation_identity_type")) is str
          and bool(owner["creation_identity_type"])
          and process_is_alive(owner["pid"]) is False
          and process_owner_state(owner, state, role) == "stale", "manager_owner_not_proven_stopped")
    return owner


def _require_stopped_manager(lease, install_root, owner, state):
    """Observe the managed stop boundary while the actual owner lease is held.

    The marker alone, an HTTP failure, or a zero PID is not a stop witness.
    The existing supervisor respects this marker before acquiring its lease;
    retained PID/owner records must be coherent and the recorded PID proven
    gone (unknown access is not gone). No termination or marker writes here.
    """
    _need(lease.require_active(state) == state and
          validate_runtime_identity(lease, install_root) == owner, "state_owner_changed")
    cfg, layers = _configuration(install_root)
    _need(_state_from_config(cfg) == state
          and cfg.get("headless", {}).get("respect_disabled_marker") is True,
          "manager_disable_policy_unverified")
    marker = _read_regular_bytes(state / "service.disabled")
    _need(type(marker) is bytes and re.fullmatch(rb"disabled [0-9]+(?:\.[0-9]+)?\r?\n", marker) is not None,
          "manager_must_be_stopped_first")
    for role in ("supervisor", "hub"):
        pid = _read_regular_bytes(state / (role + ".pid"))
        raw = _read_regular_bytes(state / (role + ".owner.json"))
        if pid is not None or raw is not None:
            _need(pid is not None and raw is not None, "manager_owner_incomplete")
            observed = _dead_owner(json.loads(raw), state, role)
            _need(pid.strip() == str(observed["pid"]).encode("ascii"), "manager_owner_pid_mismatch")
    lock = _read_regular_bytes(state / "supervisor.lock")
    if lock is not None:
        _dead_owner(json.loads(lock), state, "supervisor")
    status = _read_regular_bytes(state / "supervisor.status.json")
    _need(status is not None, "manager_status_unavailable")
    row = json.loads(status)
    _need(type(row) is dict and type(row.get("pid")) is int and row["pid"] > 0,
          "manager_status_invalid")
    for pid_key, owner_key, role in (("pid", "supervisor_owner", "supervisor"),
                                     ("hub_pid", "hub_owner", "hub")):
        pid = row.get(pid_key)
        _need(type(pid) is int and pid >= 0, "manager_status_invalid")
        if pid:
            _need(_dead_owner(row.get(owner_key), state, role)["pid"] == pid,
                  "manager_status_owner_mismatch")
    port = cfg.get("server", {}).get("port")
    # A discovered listener vetoes publication. Its absence is not the
    # independent process-closure proof (the lease and records are above).
    _need(type(port) is int and 0 < port <= 65535
          and find_listening_pid(port) is None, "manager_listener_present_or_invalid")
    _need(_read_regular_bytes(state / "service.disabled") == marker
          and validate_runtime_identity(lease, install_root) == owner,
          "manager_stop_observation_changed")
    return layers, marker


def _read_selected_receipt(path, digest):
    before = _ordinary_file(path)
    _need(0 < before[2] <= 64 * 1024, "receipt_size")
    with path.open("rb") as stream:
        raw = stream.read(64 * 1024 + 1)
    _need(_ordinary_file(path) == before, "receipt_changed")
    return raw, _read_receipt(raw, digest)


def _path(prompt):
    path = Path(input(prompt))
    _need(path.is_absolute(), "absolute_path_required")
    return path


def maybe_run_local_nomic_cpu_maintenance(install_root: Path, config_source: Path, state: Path) -> int | None:
    """Return None for normal setup; return an exit code for the selected operation.

    Only called before ordinary setup's lock/state transaction by the verified,
    explicitly interactive source installer. Never from its unattended bridge.
    """
    if (os.name != "nt" or platform.machine().casefold() not in {"amd64", "x86_64"}
            or not sys.stdin.isatty() or not sys.stdout.isatty()
            or config_source != install_root / "config.toml"):
        return None
    if not (install_root / ".local-ai-hub-install-ownership.json").is_file():
        return None
    candidate = state / "runtime" / ("nomic-cpu-candidate-" + _stock_spec().catalog_roster_sha256)
    if not _exists(candidate):
        return None
    print("A staged Nomic CPU runtime candidate exists for this installation.")
    try:
        choice = input("Enter for ordinary setup, or type nomic-runtime for publication-only maintenance: ")
    except (EOFError, KeyboardInterrupt):
        return 2
    if choice == "":
        return None
    if choice != _CHOICE:
        print("Maintenance not selected; no installation changes.")
        return 2
    try:
        _need(_directory(install_root) == install_root and _directory(state) == state, "invalid_roots")
        owner = read_install_identity(install_root)
        cfg, _ = _configuration(install_root)
        _need(_state_from_config(cfg) == state and read_state_owner_identity(state) == owner,
              "wrong_install_owner")
        # No plan hash computed by the installer can substitute for the
        # independently reviewed digest explicitly given by the operator.
        plan_path = _path("Exact reviewed publication plan file: ")
        plan_sha = input("Independently reviewed plan SHA-256: ")
        _need(_SHA.fullmatch(plan_sha) is not None, "reviewed_plan_digest_required")
        plan_raw, plan = _read_selected_receipt(plan_path, plan_sha)
        managed = state / "runtime" / "llama.cpp-nomic-cpu"
        _need(plan.get("schema") == _PLAN_SCHEMA
              and plan.get("status") == "publication_plan_pending_separate_authorization"
              and plan.get("install_id") == owner.install_id
              and plan.get("install_root") == str(install_root)
              and plan.get("state_dir") == str(state)
              and plan.get("candidate_dir") == str(candidate)
              and plan.get("managed_runtime_path") == str(managed)
              and all(plan.get(key) is False for key in ("publication_authorized",
                  "publication_performed", "runtime_active", "activation_allowed", "qualification_receipt_issued")),
              "plan_scope_mismatch")
        stage_sha, review_sha = plan.get("stage_receipt_sha256"), plan.get("review_receipt_sha256")
        stage_raw, _ = _read_selected_receipt(_path("Exact retained stage receipt file: "), stage_sha)
        review_raw, _ = _read_selected_receipt(_path("Exact retained candidate review file: "), review_sha)
        gh = _path("Independently verified trusted GitHub CLI gh.exe path: ")
        archive = _path("Exact official llama.cpp runtime ZIP path: ")
        bundle = _path("Exact pinned 17,235-byte GitHub attestation bundle path: ")
        scratch = _path("Existing private scratch directory outside installation and state: ")
        _need(_directory(scratch) == scratch and not scratch.is_relative_to(install_root)
              and not scratch.is_relative_to(state), "scratch_must_be_separate")
        for path, name, size, digest in (
            (gh, "gh.exe", _GH_SIZE, _GH_SHA),
            (archive, _ARCHIVE_NAME, _ARCHIVE_SIZE, _ARCHIVE_SHA),
            (bundle, None, _BUNDLE_SIZE, _BUNDLE_SHA),
        ):
            _ordinary_file(path, name)
            _verify_file(path, size, digest)
        # Present exact reviewed scope, not an automatically accepted token.
        print(json.dumps({key: plan[key] for key in (
            "install_id", "install_root", "state_dir", "candidate_dir", "managed_runtime_path",
            "runtime_manifest_sha256", "runtime_closure_sha256", "runtime_member_count", "archive_sha256",
        )}, ensure_ascii=False, indent=2))
        print("Plan SHA-256: " + plan_sha)
        print("Publication only. No configuration, qualification, activation, index change or manager restart.")
        print("The owning operator must have stopped the managed Hub using its supported service stop.")
        print("Only select the independently verified, owner-controlled gh.exe directory.")
        print("Official GitHub/Sigstore trust metadata may be retrieved by the pinned verifier.")
        if input("Type PUBLISH followed by this exact plan SHA-256 to consent: ") != "PUBLISH " + plan_sha:
            print("Publication cancelled; no installation changes.")
            return 2
        from .nomic_cpu_runtime_canonical_publication import _execute_owner_approved_nomic_cpu_runtime_publication
        result = _execute_owner_approved_nomic_cpu_runtime_publication(
            install_root, state, plan_receipt=plan_raw, expected_plan_receipt_sha256=plan_sha,
            owner_approved_plan_sha256=plan_sha, stage_receipt=stage_raw,
            expected_stage_receipt_sha256=stage_sha, review_receipt=review_raw,
            expected_review_receipt_sha256=review_sha, gh=gh, archive=archive, bundle=bundle,
            scratch_root=scratch)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except (OSError, ValueError, RuntimeError, EOFError, KeyError, TypeError, KeyboardInterrupt) as exc:
        # No fallback to ordinary setup and no automatic restart or retry.
        # Only bounded internal reasons, not private path/stderr dumps.
        reason = str(exc)
        if not re.fullmatch(r"nomic_cpu_[a-z0-9_]{1,140}", reason):
            reason = type(exc).__name__
        print(json.dumps({"status": "maintenance_hold", "reason": reason,
                          "activation_allowed": False, "manager_resume_authorized": False}))
        return 2
