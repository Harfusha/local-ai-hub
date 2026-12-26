"""Run named focused checks against an unchanged Git-visible candidate.

Results are local observations. They do not establish hosted CI or installation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

if __package__:
    from .release_check import ROOT, candidate_identity
else:
    from release_check import ROOT, candidate_identity


CHECKS = {
    "ollama_native_identity": (
        "tests/test_ollama_execution_identity.py",
        "tests/unit/test_http_ollama_compat.py",
        "tests/unit/test_ollama_transport_deadline.py",
        "tests/test_proxy_execution_admission.py",
    ),
    "all_projects_wire": (
        "tests/test_registered_catalog_wire.py",
        "tests/test_registered_operations_wire.py",
        "tests/test_registered_operation_real_store.py",
        "tests/unit/test_registered_plan_catalog.py",
    ),
    "projection_watch": (
        "tests/test_iocp_file_watcher.py",
        "tests/test_cold_task_reads.py::test_projection_watch_does_not_cache_before_first_arm",
        "tests/test_cold_task_reads.py::test_projection_watch_caches_warm_inventory_and_invalidates_direct_edit",
        "tests/test_cold_task_reads.py::test_projection_watch_rescans_if_direct_edit_arrives_during_generation_scan",
        "tests/test_cold_task_reads.py::test_scoped_task_pages_reuse_warm_projection_generation",
    ),
    "business_record_pages": ("tests/test_business_logic_record_pages.py", "tests/test_business_page_dependencies.py"),
    "registered_lifecycle": ("tests/test_preprocess_registered_lifecycle.py",
                             "tests/test_preprocess_deleted_source_lifecycle.py",
                             "tests/test_preprocess_retry_projection.py",
                             "tests/test_preprocess_slot_checkout_hint.py",
                             "tests/unit/test_preprocess_checkout_slots.py",
                             "tests/test_preprocess_watch_admission.py",
                             "tests/unit/test_preprocess_lifecycle_isolated.py::test_watch_events_during_admission_pause_are_reconciled"),
    "business_flow_review": ("tests/test_business_logic_acceptance.py", "tests/test_business_logic_query_projection.py"),
    "registered_wire": ("tests/test_registered_catalog_wire.py", "tests/test_registered_operations_wire.py",
                        "tests/test_registered_inventory_budget.py"),
    "business_links": (
        "tests/test_business_logic_python_graph.py", "tests/test_business_logic_sql_graph.py",
        "tests/test_business_logic_js_graph.py", "tests/test_business_logic_csharp_graph.py",
        "tests/test_business_logic_rust_graph.py", "tests/test_module_link_cache.py",
        "tests/test_business_logic_go_graph.py",
        "tests/test_business_logic_export.py", "tests/test_t10_treesitter_parser_thread_safety.py",
        "tests/unit/test_treesitter_native_parser.py",
    ),
    "project_status": ("tests/test_preprocess_status_scaling.py",),
    "recovery_journal": (
        "tests/test_recovery_journal_contract.py", "tests/unit/test_recovery_journal_write_behind.py",
        "tests/unit/test_single_owner_request_journal.py", "tests/test_t19_recovery_journal_schema.py",
        "tests/unit/test_response_protocol_edge_cases.py", "tests/test_response_budget_failure_identity.py",
        "tests/test_mcp_response_budget.py",
    ),
    "package_native": (
        "tests/test_native_kernels.py", "tests/test_packaging_assets.py", "tests/test_t19_packaging_contract.py",
    ),
    "transport_reranker": (
        "tests/test_client_transport.py", "tests/unit/test_fast_reranker_output_integrity.py",
        "tests/test_async_jobs.py",
    ),
    "agent_reads": (
        "tests/test_cold_task_reads.py", "tests/test_review_claim_grounding.py",
        "tests/test_semantic_quality.py", "tests/unit/test_semantic_quality_and_services_edge_cases.py",
        "tests/test_auxiliary_action_policy.py",
    ),
    "qualification": ("tests/test_task_qualification.py", "tests/test_qualification_harness_integration.py"),
    "laya": ("tests/test_laya_candidates.py", "tests/test_laya_mcp_contract.py",
             "tests/test_laya_evaluation_policy.py"),
    "execution_budget": ("tests/test_request_budget.py", "tests/test_generation_execution_policy.py",
                         "tests/test_review_claim_grounding.py"),
    "diagnostics": ("tests/test_diagnostics_http_roundtrip.py", "tests/test_desktop_diagnostics_roundtrip.py",
                    "tests/test_desktop_archive_receipts.py"),
    "migration": ("tests/test_state_migration_registry.py", "tests/test_state_migration_composition.py"),
    "execution": (
        "tests/test_git_first_verified_execution.py", "tests/unit/test_verified_execution.py",
        "tests/test_verified_execution_handoff.py", "tests/unit/test_verified_execution_host_stop.py",
        "tests/test_git_change_intelligence.py",
    ),
    "knowledge": (
        "tests/test_repo_knowledge_answer.py", "tests/test_repo_knowledge_business_generation.py",
        "tests/test_source_business_sql.py", "tests/test_source_business_guards.py",
        "tests/test_source_business_sequences.py", "tests/test_source_business_documents.py",
        "tests/test_business_source_quality_matrix.py",
        "tests/test_business_logic_acceptance.py", "tests/test_repo_knowledge_discovery.py",
        "tests/test_business_logic_export.py", "tests/test_desktop_business_logic_export.py",
        "tests/test_business_logic_sql_graph.py",
        "tests/test_business_logic_query_projection.py", "tests/test_business_logic_record_pages.py",
        "tests/test_preprocessing_enrichment.py",
    ),
}

MAX_CHANGED_PATHS = 20
MAX_RECEIPT_BYTES = 65536


def _identity_error(exc: Exception, root: Path) -> dict[str, str]:
    result = {"type": type(exc).__name__}
    known_reasons = {
        "candidate file changed before hashing", "candidate file changed during hashing",
        "candidate Git state changed during fingerprinting", "candidate root must be the Git checkout root",
        "candidate path escapes checkout", "candidate contains an unsupported file type",
        "candidate directory link changed during hashing",
    }
    if isinstance(exc, ValueError) and str(exc) in known_reasons:
        result["reason"] = str(exc)
    if isinstance(exc, ValueError) and str(exc).startswith("candidate file link is unsupported: "):
        result["reason"] = "candidate file link is unsupported"
    if isinstance(exc, OSError) and isinstance(exc.filename, str):
        path = Path(exc.filename)
        if path.is_absolute():
            try:
                path = path.relative_to(root)
            except ValueError:
                return result
        if ".." not in path.parts and len(path.as_posix()) <= 240 and not any(ord(c) < 32 for c in path.as_posix()):
            result["path"] = path.as_posix()
    return result


def _changed_paths(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    before_files = before.get("file_fingerprints", {})
    after_files = after.get("file_fingerprints", {})
    before_index = before.get("index_entries", {})
    after_index = after.get("index_entries", {})
    names = {
        name for name in set(before_files) | set(after_files)
        if before_files.get(name) != after_files.get(name)
    }
    names.update(
        name for name in set(before_index) | set(after_index)
        if before_index.get(name) != after_index.get(name)
    )
    return sorted(names)


def _failure_locations(tail: bytes, paths: tuple[str, ...]) -> list[str]:
    """Keep only selected pytest paths and identifiers, never parameters or messages."""
    locations: list[str] = []
    for line in tail.decode("utf-8", errors="replace").splitlines():
        if not line.startswith(("FAILED ", "ERROR ")):
            continue
        location = line.partition(" ")[2].partition("[")[0].partition(" ")[0].replace("\\", "/")
        path, *names = location.split("::")
        if path not in paths or any(not re.fullmatch(r"[A-Za-z_]\w{0,127}", name) for name in names):
            continue
        if len(location) <= 320 and location not in locations:
            locations.append(location)
            if len(locations) == 20:
                break
    return locations


def run_candidate_checks(root: Path, names: list[str]) -> dict[str, Any]:
    if not names or len(set(names)) != len(names) or any(name not in CHECKS for name in names):
        raise ValueError("Select distinct known checks")
    root = root.resolve()
    before = candidate_identity(root, include_file_fingerprints=True)
    results = []
    for name in names:
        command = [sys.executable, "-m", "pytest", "-q", "-n", "0", *CHECKS[name]]
        started = time.monotonic()
        with tempfile.TemporaryFile() as output:
            try:
                process = subprocess.run(command, cwd=root, stdout=output, stderr=subprocess.STDOUT, timeout=600)
                code, status = process.returncode, "passed" if process.returncode == 0 else "failed"
            except subprocess.TimeoutExpired:
                code, status = None, "timed_out"
            except OSError:
                code, status = None, "launch_failed"
            output.seek(0)
            digest = hashlib.sha256()
            while chunk := output.read(65536):
                digest.update(chunk)
            size = output.tell()
            locations = []
            if status == "failed":
                output.seek(max(0, size - 65536))
                locations = _failure_locations(output.read(65536), CHECKS[name])
        results.append({"check": name, "status": status, "exit_code": code,
                        **({"failure_locations": locations} if locations else {}),
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                        "output_sha256": digest.hexdigest(), "output_bytes": size})
    identity_error = None
    try:
        after = candidate_identity(root, include_file_fingerprints=True)
        unchanged = after == before
        changed_paths = _changed_paths(before, after) if not unchanged else []
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        after = None
        unchanged = False
        changed_paths = None
        identity_error = _identity_error(exc, root)
    candidate = {key: value for key, value in before.items() if key not in {"file_fingerprints", "index_entries"}}
    candidate_after = None
    if after is not None:
        candidate_after = {key: value for key, value in after.items() if key not in {"file_fingerprints", "index_entries"}}
    return {"success": unchanged and all(item["status"] == "passed" for item in results),
            "candidate": {**candidate, "unchanged": unchanged, "scope": "git-index-and-physical-visible-content"},
            "candidate_after": candidate_after,
            **({"candidate_after_error": identity_error} if identity_error else {}),
            "changed_path_count": len(changed_paths) if changed_paths is not None else None,
            "changed_paths": changed_paths[:MAX_CHANGED_PATHS] if changed_paths is not None else None,
            "changed_paths_truncated": bool(changed_paths and len(changed_paths) > MAX_CHANGED_PATHS),
            "evidence_scope": "local_focused_checks", "checks": results}


def _receipt_destination(path: Path, root: Path) -> Path:
    destination = path.expanduser()
    if not destination.is_absolute():
        raise ValueError("Receipt path must be absolute")
    if destination.name in {"", ".", ".."} or destination.is_symlink():
        raise ValueError("Receipt must be a regular file path")
    destination = destination.parent.resolve(strict=True) / destination.name
    if destination.is_relative_to(root.resolve()) or not destination.parent.is_dir():
        raise ValueError("Receipt must be outside the checkout")
    return destination


def write_candidate_receipt(path: Path, root: Path, result: dict[str, Any]) -> None:
    """Publish a local receipt only for a successful, unchanged candidate."""
    destination = _receipt_destination(path, root)
    if result.get("success") is not True:
        raise ValueError("Cannot issue a receipt for a failed check")
    validate_candidate_receipt({"schema_version": 1, "result": result})
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                         delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({"schema_version": 1, "result": result}, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def validate_candidate_receipt(receipt: Any) -> dict[str, Any]:
    if not isinstance(receipt, dict) or type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 1:
        raise ValueError("Unsupported candidate receipt")
    result = receipt.get("result")
    if not isinstance(result, dict) or result.get("success") is not True:
        raise ValueError("Receipt does not contain a successful check")
    candidate, after, checks = result.get("candidate"), result.get("candidate_after"), result.get("checks")
    if (not isinstance(candidate, dict) or candidate.get("unchanged") is not True
            or candidate.get("scope") != "git-index-and-physical-visible-content"
            or not isinstance(after, dict) or set(after) != {"head", "sha256"}
            or candidate.get("head") != after.get("head") or candidate.get("sha256") != after.get("sha256")
            or not isinstance(after.get("head"), str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", after["head"])
            or not isinstance(after.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", after["sha256"])
            or type(result.get("changed_path_count")) is not int or result["changed_path_count"] != 0
            or result.get("changed_paths") != [] or result.get("changed_paths_truncated") is not False
            or result.get("evidence_scope") != "local_focused_checks"
            or not isinstance(checks, list) or not checks or len(checks) > len(CHECKS)):
        raise ValueError("Invalid candidate receipt")
    names = set()
    for check in checks:
        if (not isinstance(check, dict) or not isinstance(check.get("check"), str) or check["check"] not in CHECKS
                or check["check"] in names or check.get("status") != "passed"
                or type(check.get("exit_code")) is not int or check["exit_code"] != 0
                or not isinstance(check.get("output_sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", check["output_sha256"])
                or type(check.get("output_bytes")) is not int or check["output_bytes"] < 0):
            raise ValueError("Invalid candidate check receipt")
        names.add(check["check"])
    return result


def verify_candidate_receipt(path: Path, root: Path, required_checks: tuple[str, ...] = ()) -> dict[str, Any]:
    """Check local receipt shape and current identity. This does not authenticate its author."""
    source = _receipt_destination(path, root)
    with source.open("rb") as stream:
        raw = stream.read(MAX_RECEIPT_BYTES + 1)
    if len(raw) > MAX_RECEIPT_BYTES:
        raise ValueError("Candidate receipt exceeds size limit")
    result = validate_candidate_receipt(json.loads(raw))
    current = candidate_identity(root.resolve())
    checks = [item["check"] for item in result["checks"]]
    if len(set(required_checks)) != len(required_checks) or any(name not in CHECKS for name in required_checks):
        raise ValueError("Select distinct known required checks")
    missing = sorted(set(required_checks) - set(checks))
    return {"success": current == result["candidate_after"] and not missing, "candidate": current,
            "receipt_candidate": result["candidate_after"],
            "checks": checks, "missing_checks": missing,
            "evidence_scope": "local_focused_checks", "authenticated": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="append", choices=sorted(CHECKS))
    mode.add_argument("--verify-receipt", type=Path)
    parser.add_argument("--receipt", type=Path, help="Publish a new local receipt outside the checkout after success")
    parser.add_argument("--require-check", action="append", choices=sorted(CHECKS),
                        help="Require a named check in the verified receipt")
    args = parser.parse_args()
    if args.verify_receipt and args.receipt:
        parser.error("--receipt requires --check")
    if args.require_check and not args.verify_receipt:
        parser.error("--require-check requires --verify-receipt")
    try:
        if args.verify_receipt:
            result = verify_candidate_receipt(args.verify_receipt, ROOT, tuple(args.require_check or ()))
        else:
            if args.receipt:
                if _receipt_destination(args.receipt, ROOT).exists():
                    raise FileExistsError("Receipt already exists")
            result = run_candidate_checks(ROOT, args.check)
            if args.receipt and result["success"]:
                write_candidate_receipt(args.receipt, ROOT, result)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result = {"success": False, "error": type(exc).__name__}
    print(json.dumps(result, indent=2))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
