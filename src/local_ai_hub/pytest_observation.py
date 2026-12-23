"""Host-side capture for explicitly enabled pytest observations."""
from __future__ import annotations

import json
import hashlib
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from .evidence import _evidence_path_under_root
from .repo_knowledge_assertions import _read_test_source
from .repo_task_handoff import _safe_relative_path

_PLUGIN = "local_ai_hub.pytest_observer"
_STATUSES = {"passed", "failed", "skipped", "xfailed", "xpassed", "unknown"}


def pytest_observation_enabled(tokens: list[str]) -> bool:
    clean = [str(token).strip("\"'") for token in tokens]
    executable = Path(clean[0]).name.lower().removesuffix(".exe") if clean else ""
    return any(clean[i:i + 2] == ["-p", _PLUGIN] for i in range(len(clean) - 1)) and (
        executable in {"pytest", "py.test"} or
        bool(re.fullmatch(r"python(?:[0-9.]+)?|py", executable))
        and any(clean[i:i + 2] == ["-m", "pytest"] for i in range(1, len(clean) - 1))
    )


def _read_report(path: Path, root: Path) -> dict[str, Any] | None:
    try:
        with path.open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            return None
        report = json.loads(raw)
        if (not isinstance(report, dict) or set(report) != {"schema", "truncated", "tests"}
                or report["schema"] != "hub_pytest_observation.v1" or type(report["truncated"]) is not bool
                or not isinstance(report["tests"], list) or len(report["tests"]) > 512):
            return None
        total, checked = 0, {}
        for item in report["tests"]:
            if not isinstance(item, dict) or set(item) != {"path", "symbol", "source_digest", "counts"}:
                return None
            name, symbol, digest, counts = (item[k] for k in ("path", "symbol", "source_digest", "counts"))
            if (not _safe_relative_path(name) or not name.endswith(".py")
                    or not isinstance(symbol, str) or not re.fullmatch(r"(?:[A-Za-z_]\w*\.)?test_\w+", symbol, re.ASCII)
                    or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                    or not isinstance(counts, dict) or not counts or set(counts) - _STATUSES
                    or any(type(n) is not int or n < 1 for n in counts.values())):
                return None
            total += sum(counts.values())
            if total > 512:
                return None
            if name not in checked:
                source = _evidence_path_under_root(str(root), name, strict=True)
                data = _read_test_source(root, name, source) if source and source.is_file() else None
                checked[name] = data["file_sha256"] if data else None
            if checked[name] != digest:
                return None
        # Existing verification artifacts are read through a 50k-character
        # envelope. Leave room for the surrounding command proof.
        bounded = {"schema": report["schema"], "truncated": report["truncated"],
                   "tests": [], "authority": "pytest_process_observation"}
        size = len(json.dumps(bounded, separators=(",", ":")))
        for item in report["tests"]:
            size += len(json.dumps(item, separators=(",", ":"))) + 1
            if size > 16000:
                bounded["truncated"] = True
                break
            bounded["tests"].append(item)
        return bounded
    except (OSError, ValueError, TypeError, UnicodeError):
        return None


def capture_pytest_observation(
    execute: Callable[..., dict[str, Any]], root: str, options: Mapping[str, Any],
) -> dict[str, Any]:
    """Run the already-authorized command with a private report destination."""
    root_path = Path(root).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="hub-pytest-", ignore_cleanup_errors=True) as directory:
        destination = Path(directory) / "report.json"
        opts = dict(options)
        environment = dict(opts.get("environment_overrides") or {})
        environment.update(LOCAL_AI_HUB_PYTEST_REPORT=str(destination), LOCAL_AI_HUB_PYTEST_ROOT=str(root_path))
        opts["environment_overrides"] = environment
        result = execute(**opts)
        if not any(result.get(key) for key in ("timed_out", "cancelled", "outcome_unknown", "cleanup_unconfirmed")):
            report = _read_report(destination, root_path)
            if report is not None:
                result["test_observations"] = report
        return result


def persist_failed_pytest_observation(
    artifacts: Any, result: Mapping[str, Any], *, command_id: str, root: str, revision: str,
) -> str | None:
    """Keep a failed run as a diagnostic artifact, without issuing a passing receipt."""
    report = result.get("test_observations")
    if (not artifacts or not isinstance(report, dict) or type(result.get("exit_code")) is not int
            or result["exit_code"] == 0):
        return None
    try:
        root_digest = hashlib.sha256(str(Path(root).resolve()).encode("utf-8")).hexdigest()
        return artifacts.put_json({
            "schema": "hub_pytest_diagnostic.v1", "command_id": command_id,
            "repository_root_sha256": root_digest, "repository_revision_at_start": revision,
            "exit_code": result["exit_code"], "test_observations": report,
            "verification_receipt": False,
        }, kind="pytest_diagnostic")
    except Exception:
        return None


def resolve_pytest_observation(
    broker: Any, root: Path, task_id: str, command_id: str, targets: list[dict[str, Any]],
) -> dict[str, Any]:
    """Resolve explicit rule targets against a current, server-bound test receipt."""
    from .agent_verification import _receipt_evidence_matches
    from .repo_knowledge_assertions import inspect_verification_target, validate_verification_targets

    unavailable = {"status": "unavailable", "targets": []}
    try:
        validate_verification_targets(targets)
        store = broker.verification_store
        receipt = store.receipt_for_command(task_id, command_id) if store else None
        task = store.task_store.get(task_id) if receipt and store.task_store else None
        if (not receipt or not task or not receipt.passed or receipt.evidence_type != "test"
                or receipt.owner != task.owner or (receipt.expires_at is not None and receipt.expires_at <= time.time())):
            return unavailable
        generation = int((getattr(getattr(task, "checkpoint", None), "state_data", {}) or {}).get("mutation_generation", 0) or 0)
        state = broker.repo_state.fingerprint(str(root), force=True)
        if (state.get("success") is not True or state.get("fingerprint") != receipt.repository_revision
                or generation != receipt.mutation_generation):
            return {"status": "stale", "targets": []}
        if not _receipt_evidence_matches(
            receipt, broker.artifacts, expected_owner=task.owner, require_repository_revision=True,
            command_execution_record_lookup=broker.get_command_execution_record,
            trusted_repository_root=root, require_execution_provenance=True,
        ):
            return unavailable
        artifact = broker.artifacts.get(receipt.evidence_id, max_chars=50000)
        proof = json.loads(artifact["text"])
        report = proof.get("test_observations")
        if not isinstance(report, dict) or report.get("schema") != "hub_pytest_observation.v1":
            return unavailable
        rows = {(row["path"], row["symbol"]): row for row in report.get("tests", [])}
        mapped = []
        for target in targets:
            static = inspect_verification_target(root, target)
            row = rows.get((target["path"], target["symbol"]))
            source = static.get("source", {})
            counts = (row["counts"] if row and row["source_digest"] == source.get("content_digest") else {})
            mapped.append({"path": target["path"], "symbol": target["symbol"], "counts": counts,
                           "status": "observed" if counts else "unknown",
                           "assertion_execution": "unknown"})
        return {"status": "current_receipt", "command_id": command_id, "task_id": task_id,
                "repository_revision": receipt.repository_revision, "truncated": report["truncated"],
                "targets": mapped}
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        return unavailable
