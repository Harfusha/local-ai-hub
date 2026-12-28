"""Server checked inventory for a bounded, read-only repository review scope.

Reuse the existing confined security inventory, with an explicit fixed policy
and limits. The scope excludes the inventory's ignored directories, extensions,
archives and links. This is not a claim about every byte in a checkout.
"""
from __future__ import annotations

from collections.abc import Mapping
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
import tomllib
from typing import Any

from .verified_execution import EXECUTION_KEY, MAX_OBLIGATIONS, MAX_REPOSITORY_RESOURCES, normalize_exclusions


def repository_scope(config: Any) -> bool:
    if not isinstance(config, Mapping):
        return False
    inventory = config.get("inventory")
    return isinstance(inventory, Mapping) and inventory.get("scope") in {"repository", "changes"}


def repository_resources(root: str) -> list[str]:
    from .repo_tools import RepositoryTools

    if not root or not Path(root).is_absolute() or not Path(root).is_dir():
        raise ValueError("repository inventory requires an existing absolute repository root")
    base = Path(root).resolve(strict=True)
    tools = RepositoryTools({"search": {"max_files": MAX_REPOSITORY_RESOURCES}})
    paths, status = tools.security_inventory(str(base), deadline=time.monotonic() + 5.0)
    if status.get("complete") is not True:
        raise ValueError("repository inventory incomplete or exceeds the task limit")
    if status.get("excluded_link_paths", 0):
        raise ValueError("repository inventory contains excluded links; use explicit declared scope")
    result = sorted(path.relative_to(base).as_posix() for path in paths)
    if not result or len(result) != len(set(result)):
        raise ValueError("repository inventory empty or ambiguous")
    return result


def execution_exclusion_signing_payload(root: str, *, path: str, reason: str, reviewer_id: str) -> bytes:
    """Canonical Ed25519 payload for a repository-scoped exclusion approval."""
    exclusion = normalize_exclusions([{"path": path, "reason": reason}])[0]
    if not isinstance(reviewer_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", reviewer_id):
        raise ValueError("invalid exclusion reviewer id")
    base = Path(root).resolve(strict=True)
    from .process_utils import hidden_run_kwargs, run_hidden

    remote = run_hidden(
        ["git", "-C", str(base), "config", "--get", "remote.origin.url"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=3.0, check=False, max_output_bytes=8_000, **hidden_run_kwargs(),
    )
    if (remote.returncode not in (0, 1) or getattr(remote, "stdout_truncated", False)
            or getattr(remote, "stderr_truncated", False)):
        raise ValueError("repository identity is unavailable")
    remote_url = remote.stdout.decode("utf-8", errors="strict").strip() if remote.returncode == 0 else None
    from .agent_identity import RepositoryIdentity

    repository_id = RepositoryIdentity.derive(base, remote_url=remote_url).repo_id
    return json.dumps({
        "domain": "local-ai-hub.verified-execution-exclusion.v1",
        "repository_id": repository_id,
        "path": exclusion["path"],
        "reason": exclusion["reason"],
        "reviewer_id": reviewer_id,
    }, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def change_resources(root: str, base_revision: str = "") -> list[str]:
    """Enumerate tracked, staged, deleted and untracked Git paths, not file contents.

    Optional pinned base includes committed changes as well as the worktree.
    No Git ref expression or caller-supplied command is accepted.
    """
    from .process_utils import hidden_run_kwargs, run_hidden
    from .repo_state import RepoStateTracker

    if not root or not Path(root).is_absolute() or not Path(root).is_dir():
        raise ValueError("change inventory requires an existing absolute repository root")
    base = Path(root).resolve(strict=True)

    def git(*args: str) -> bytes:
        result = run_hidden(
            ["git", "-C", str(base), *args], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5.0, max_output_bytes=8_000_000,
            check=False, **hidden_run_kwargs(),
        )
        if result.returncode or getattr(result, "stdout_truncated", False):
            raise ValueError("Git change inventory unavailable or exceeds byte limit")
        if not isinstance(result.stdout, bytes):
            raise ValueError("Git change inventory did not return bytes")
        return result.stdout

    actual_root = Path(git("rev-parse", "--show-toplevel").decode("utf-8").rstrip("\r\n")).resolve()
    if actual_root != base:
        raise ValueError("change inventory requires the Git checkout root")
    if not isinstance(base_revision, str):
        raise ValueError("base_revision must be a string")
    if base_revision:
        if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", base_revision):
            raise ValueError("base_revision must be a full lowercase Git commit ID")
        if git("rev-parse", "--verify", base_revision + "^{commit}").decode("ascii").strip() != base_revision:
            raise ValueError("base_revision is not a commit")
    status = git("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    resources = set(RepoStateTracker._parse_porcelain_v1(status))
    if base_revision:
        resources.update(path.decode("utf-8", errors="strict") for path in
                         git("diff", "--no-renames", "--name-only", "-z", base_revision, "HEAD", "--").split(b"\0") if path)
    if not resources or len(resources) > MAX_REPOSITORY_RESOURCES:
        raise ValueError("Git change inventory empty or exceeds resource limit")
    for path in resources:
        if (not path or path != path.strip() or len(path) > 360 or "\\" in path
                or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in path)
                or any(part in {"", ".", ".."} for part in path.split("/"))):
            raise ValueError("Git change inventory contains an unsupported path")
    return sorted(resources)


def _semantic_impact_manifest(
    root: str, changed_paths: list[str], *, available_resources: list[str], code_index: Any = None,
) -> dict[str, Any]:
    available = set(available_resources)
    links: dict[tuple[str, str], dict[str, Any]] = {}
    analysis: dict[str, Any] = {
        "status": "unavailable", "coverage_complete": False,
        "dependency_graph_complete": False, "truncated": False, "confidence": 0.0,
        "freshness": {
            "status": "not_checked", "checked_paths": 0,
            "verified_count": 0, "stale_count": 0, "unknown_count": 0,
        },
    }
    if code_index is not None:
        try:
            result = code_index.impact(root, changed_paths, max_dependents=500)
            if isinstance(result, dict) and result.get("root") == str(Path(root).resolve(strict=True)):
                coverage = result.get("coverage")
                coverage = coverage if isinstance(coverage, dict) else {}
                confidence = result.get("confidence")
                if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
                    confidence = 0.0
                analysis = {
                    "status": "candidate_scan" if result.get("success") is True else "unavailable",
                    "coverage_complete": coverage.get("complete") is True,
                    "dependency_graph_complete": result.get("dependency_graph_complete") is True,
                    "truncated": result.get("truncated") is True,
                    "confidence": float(confidence),
                    "freshness": {
                        "status": "not_checked", "checked_paths": 0,
                        "verified_count": 0, "stale_count": 0, "unknown_count": 0,
                    },
                }
                verify_freshness = getattr(code_index, "verify_impact_freshness", None)
                if analysis["status"] == "candidate_scan" and callable(verify_freshness):
                    expected_paths = set(changed_paths)
                    for field in ("likely_dependents", "suggested_tests"):
                        rows = result.get(field)
                        if isinstance(rows, list):
                            expected_paths.update(
                                row["path"] for row in rows
                                if isinstance(row, Mapping) and type(row.get("path")) is str
                                and row["path"] in available
                            )
                    try:
                        checked = verify_freshness(root, changed_paths, result)
                    except (OSError, RuntimeError, TypeError, ValueError):
                        checked = None
                    expected = {"status", "checked_paths", "verified_count", "stale_count", "unknown_count"}
                    if (type(checked) is dict and set(checked) == expected
                            and checked.get("status") in {
                                "verified_current", "stale", "unknown", "not_checked",
                                "verification_incomplete", "verification_budget_exceeded",
                            }
                            and all(type(checked.get(key)) is int and checked[key] >= 0
                                    for key in expected - {"status"})
                            and checked["checked_paths"] == checked["verified_count"] + checked["stale_count"]
                            and checked["verified_count"] + checked["stale_count"] + checked["unknown_count"]
                            == len(expected_paths)
                            and (
                                checked["status"] == "stale" and checked["stale_count"] > 0
                                or checked["status"] == "unknown" and checked["unknown_count"] > 0
                                and checked["stale_count"] == 0
                                or checked["status"] == "verified_current" and checked["verified_count"] > 0
                                and checked["stale_count"] == 0 and checked["unknown_count"] == 0
                                or checked["status"] == "not_checked" and not any(
                                    checked[key] for key in expected - {"status"}
                                )
                                or checked["status"] == "verification_budget_exceeded"
                                and checked["checked_paths"] == 0 and checked["unknown_count"] > 0
                                or checked["status"] == "verification_incomplete" and checked["unknown_count"] > 0
                            )):
                        analysis["freshness"] = checked
                    else:
                        analysis["freshness"] = {
                            "status": "verification_incomplete", "checked_paths": 0,
                            "verified_count": 0, "stale_count": 0, "unknown_count": 1,
                        }
                for relation, field, count_field in (
                    ("likely_dependent", "likely_dependents", "mentions"),
                    ("suggested_test", "suggested_tests", "score"),
                ):
                    if (analysis["status"] != "candidate_scan"
                            or analysis["freshness"].get("status") != "verified_current"):
                        break
                    items = result.get(field)
                    if not isinstance(items, list):
                        continue
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        path = item.get("path")
                        if not isinstance(path, str) or path not in available or path in changed_paths:
                            continue
                        raw_symbols = item.get("symbols", [])
                        symbols = tuple(sorted({
                            name for name in raw_symbols
                            if isinstance(name, str) and name and len(name) <= 128
                        })) if isinstance(raw_symbols, list) else ()
                        raw_count = item.get(count_field, 0)
                        count = raw_count if type(raw_count) is int and raw_count >= 0 else 0
                        raw_edge_kinds = item.get("edge_kinds", []) if relation == "likely_dependent" else []
                        edge_kinds = sorted({
                            kind for kind in raw_edge_kinds
                            if isinstance(kind, str) and kind in {"calls", "imports", "inherits", "implements"}
                        })[:8] if isinstance(raw_edge_kinds, list) else []
                        raw_evidence = item.get("edge_evidence", []) if relation == "likely_dependent" else []
                        evidence: set[tuple[str, str, str, int]] = set()
                        if isinstance(raw_evidence, list):
                            for record in raw_evidence[:8]:
                                if type(record) is not dict or set(record) != {"kind", "source", "target", "line"}:
                                    continue
                                kind, source, target, line = (
                                    record.get("kind"), record.get("source"),
                                    record.get("target"), record.get("line"),
                                )
                                if (kind not in edge_kinds or type(source) is not str or not source or len(source) > 128
                                        or type(target) is not str or not target or len(target) > 128
                                        or type(line) is not int or line < 1):
                                    continue
                                evidence.add((kind, source, target, line))
                        identity = (path, relation)
                        links[identity] = {
                            "path": path, "relation": relation, "symbols": list(symbols), "count": count,
                            "edge_kinds": edge_kinds,
                            "edge_evidence": [
                                {"kind": kind, "source": source, "target": target, "line": line}
                                for kind, source, target, line in sorted(evidence)
                            ],
                        }
        except (OSError, RuntimeError, ValueError, TypeError):
            pass
    return {
        "status": "conservative_full_repository",
        "candidate_paths": sorted({path for path, _ in links}),
        "candidate_links": [links[key] for key in sorted(links)],
        "analysis": analysis,
    }


def _full_resources(inventory: dict[str, Any], root: str, code_index: Any = None) -> list[str]:
    if inventory.get("scope") != "changes":
        if ("include_mapped_tests" in inventory or "policy_sha256" in inventory
                or "include_semantic_impact" in inventory):
            raise ValueError("impact expansion requires Git changes scope")
        return repository_resources(root)
    resources = change_resources(root, inventory.get("base_revision", ""))
    mapped = inventory.get("include_mapped_tests", False)
    if type(mapped) is not bool or ("policy_sha256" in inventory and not mapped):
        raise ValueError("invalid mapped test inventory policy")
    python_imports = inventory.get("include_python_imports", False)
    if type(python_imports) is not bool:
        raise ValueError("invalid Python import impact policy")
    language_imports = inventory.get("include_language_imports", False)
    if type(language_imports) is not bool:
        raise ValueError("invalid language import impact policy")
    semantic_impact = inventory.get("include_semantic_impact", False)
    if type(semantic_impact) is not bool:
        raise ValueError("invalid semantic impact policy")
    all_paths = repository_resources(root) if python_imports or language_imports else None
    deadline = time.monotonic() + 5.0
    from .execution_imports import (
        expand_import_dependents, language_import_dependents, python_import_dependents,
    )

    reverse: dict[str, set[str]] = {}
    language_reverse: dict[str, set[str]] = {}
    if python_imports:

        assert all_paths is not None
        try:
            reverse = python_import_dependents(root, all_paths, resources, deadline=deadline)
            resources = sorted(expand_import_dependents(resources, reverse))
        except ValueError:
            inventory["python_import_impact"] = {"status": "conservative_full_repository"}
            return repository_resources(root)
        if len(resources) > MAX_REPOSITORY_RESOURCES or time.monotonic() >= deadline:
            inventory["python_import_impact"] = {"status": "conservative_full_repository"}
            return repository_resources(root)
    if language_imports:
        assert all_paths is not None
        try:
            language_reverse = language_import_dependents(
                root, all_paths, resources, deadline=deadline,
            )
            resources = sorted(expand_import_dependents(resources, language_reverse))
        except ValueError:
            # Unresolved syntax or an incomplete graph cannot prove selective
            # impact. Require whole-repository receipts for this change set.
            inventory["language_import_impact"] = {"status": "conservative_full_repository"}
            return repository_resources(root)
        if len(resources) > MAX_REPOSITORY_RESOURCES or time.monotonic() >= deadline:
            inventory["language_import_impact"] = {"status": "conservative_full_repository"}
            return repository_resources(root)
    if not mapped:
        if semantic_impact:
            all_resources = repository_resources(root)
            inventory["semantic_impact"] = _semantic_impact_manifest(
                root, sorted(change_resources(root, inventory.get("base_revision", ""))),
                available_resources=all_resources, code_index=code_index,
            )
            return all_resources
        return resources

    from .project_config import path_is_allowed, path_matches_pattern, resolve_project_config

    policy = resolve_project_config(root)
    if policy.error_codes:
        raise ValueError("project impact policy is unavailable")
    if "policy_sha256" in inventory and inventory["policy_sha256"] != policy.config_digest:
        raise ValueError("project impact policy changed")
    inventory["policy_sha256"] = policy.config_digest
    # Resolve transitive, project-declared impact edges to a fixed point.
    # Process each source rule only once; cycles terminate and every newly
    # impacted path can activate another rule.
    rules = policy.settings.affected_tests_mapping
    pending = set(rules)
    impacted = set(resources)
    allowed: list[str] | None = None
    while pending:
        if time.monotonic() >= deadline:
            raise ValueError("project impact expansion exceeded deadline")
        active = sorted(source for source in pending
                        if any(path_matches_pattern(path, source) for path in impacted))
        if not active:
            break
        if allowed is None:
            allowed = [
                path for path in (all_paths if all_paths is not None else repository_resources(root))
                if path_is_allowed(root, path, policy.settings, phase="test")
            ]
        pending.difference_update(active)
        for source in active:
            for pattern in rules[source]:
                if time.monotonic() >= deadline:
                    raise ValueError("project impact expansion exceeded deadline")
                matched = {path for path in allowed if path_matches_pattern(path, pattern)}
                if not matched:
                    raise ValueError("configured affected test pattern has no allowed inventory match")
                impacted.update(matched)
                if python_imports:
                    impacted = expand_import_dependents(impacted, reverse)
                if language_imports:
                    impacted = expand_import_dependents(impacted, language_reverse)
                if len(impacted) > MAX_REPOSITORY_RESOURCES:
                    raise ValueError("Git impact inventory exceeds resource limit")
    if time.monotonic() >= deadline:
        raise ValueError("project impact expansion exceeded deadline")
    if semantic_impact:
        # CodeIndex provides useful cross-language candidates, but its current
        # contract explicitly says the dependency graph is incomplete. Preserve
        # the estimate for review and conservatively include the whole tree.
        all_resources = repository_resources(root)
        inventory["semantic_impact"] = _semantic_impact_manifest(
            root, sorted(change_resources(root, inventory.get("base_revision", ""))),
            available_resources=all_resources, code_index=code_index,
        )
        return all_resources
    return sorted(impacted)


def _resources(
    inventory: dict[str, Any], root: str, code_index: Any = None, *,
    reviewer_public_keys: Any = None, requester_id: str = "",
) -> list[str]:
    resources = _full_resources(inventory, root, code_index)
    exclusions = normalize_exclusions(inventory.get("exclusions", []))
    paths = {item["path"] for item in exclusions}
    if exclusions:
        from .project_config import resolve_project_config
        from .process_utils import hidden_run_kwargs, run_hidden

        base = Path(root).resolve(strict=True)
        policy_path = base / ".local-ai.toml"
        if not policy_path.is_file() or policy_path.is_symlink():
            raise ValueError("inventory exclusions require committed project policy")
        try:
            tracked = run_hidden(
                ["git", "-C", str(base), "ls-files", "--error-unmatch", "--", ".local-ai.toml"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=3.0, check=False, max_output_bytes=8_000, **hidden_run_kwargs(),
            )
            status = run_hidden(
                ["git", "-C", str(base), "status", "--porcelain=v1", "-z", "--", ".local-ai.toml", ".local-ai.worktree.toml"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=3.0, check=False, max_output_bytes=8_000, **hidden_run_kwargs(),
            )
            project_policy = tomllib.loads(policy_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, subprocess.TimeoutExpired, tomllib.TOMLDecodeError) as exc:
            raise ValueError("inventory exclusion project policy is unavailable") from exc
        if (tracked.returncode or status.returncode or status.stdout
                or getattr(tracked, "stdout_truncated", False)
                or getattr(status, "stdout_truncated", False)):
            raise ValueError("inventory exclusion project policy must be committed and unchanged")
        approved = project_policy.get("verified_execution_exclusions", [])
        if isinstance(approved, list) and any(
            type(item) is dict and set(item) == {"path", "reason"} for item in approved
        ):
            raise ValueError("inventory exclusion project policy requires signed reviewer approval")
        if (not isinstance(approved, list) or any(
            type(item) is not dict or set(item) != {"path", "reason", "approved_by", "signature"}
            or any(type(item.get(key)) is not str for key in ("path", "reason", "approved_by", "signature"))
            for item in approved
        )):
            raise ValueError("inventory exclusion project policy is invalid")
        approved_by_path = {item["path"]: item for item in approved}
        if not requester_id or type(reviewer_public_keys) is not dict:
            raise ValueError("inventory exclusion requires an authenticated independent reviewer")
        for exclusion in exclusions:
            approval = approved_by_path.get(exclusion["path"])
            if not isinstance(approval, dict) or approval["reason"] != exclusion["reason"]:
                raise ValueError("inventory exclusion is not independently approved by project policy")
            reviewer_id = approval["approved_by"]
            if reviewer_id == requester_id:
                raise ValueError("inventory exclusion reviewer must differ from task requester")
            key_text = reviewer_public_keys.get(reviewer_id)
            if not isinstance(key_text, str):
                raise ValueError("inventory exclusion reviewer is not configured")
            try:
                from cryptography.exceptions import InvalidSignature
                from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
                public_key = base64.b64decode(key_text, validate=True)
                signature = base64.b64decode(approval["signature"], validate=True)
                payload = execution_exclusion_signing_payload(
                    str(base), path=exclusion["path"], reason=exclusion["reason"], reviewer_id=reviewer_id,
                )
                if len(public_key) != 32 or len(signature) != 64:
                    raise ValueError("invalid Ed25519 reviewer key or signature")
                Ed25519PublicKey.from_public_bytes(public_key).verify(signature, payload)
            except (UnicodeError, ValueError, InvalidSignature) as exc:
                raise ValueError("inventory exclusion reviewer signature is invalid") from exc
        resolution = resolve_project_config(str(base))
        if resolution.error_codes:
            raise ValueError("inventory exclusion project policy is invalid")
        resolved_approved = [dict(item) for item in resolution.settings.verified_execution_exclusions]
        if resolved_approved != approved:
            raise ValueError("inventory exclusion must come from the committed project policy")
        if paths & {".local-ai.toml", ".local-ai.worktree.toml", "info/local-ai.toml"}:
            raise ValueError("inventory exclusions cannot remove project policy files")
        policy_digest = resolution.config_digest
        supplied_digest = inventory.get("exclusion_policy_sha256")
        if supplied_digest and supplied_digest != policy_digest:
            raise ValueError("inventory exclusion project policy changed")
        inventory["exclusion_policy_sha256"] = policy_digest
    elif "exclusion_policy_sha256" in inventory:
        raise ValueError("unexpected inventory exclusion policy digest")
    if paths - set(resources):
        raise ValueError("inventory exclusion does not match the current server scope")
    included = [path for path in resources if path not in paths]
    if not included:
        raise ValueError("inventory exclusions remove every resource")
    if exclusions:
        inventory["exclusions"] = exclusions
    return included


def select_partition(resources: list[str], raw: Any) -> tuple[list[str], dict[str, Any]]:
    """Stable complete manifest and deterministic nonoverlapping slices."""
    if type(raw) is not dict or not {"index", "size"}.issubset(raw) or set(raw) - {
        "index", "size", "total", "resource_count", "manifest_sha256",
    }:
        raise ValueError("partition requires index and size")
    index, size = raw["index"], raw["size"]
    if type(index) is not int or type(size) is not int or not 1 <= size <= MAX_OBLIGATIONS:
        raise ValueError("invalid partition index or size")
    total = (len(resources) + size - 1) // size
    if not 0 <= index < total:
        raise ValueError("partition index outside inventory")
    digest = hashlib.sha256(
        json.dumps(resources, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    result = {
        "index": index, "size": size, "total": total,
        "resource_count": len(resources), "manifest_sha256": digest,
    }
    if any(key in raw and raw[key] != value for key, value in result.items()):
        raise ValueError("repository partition manifest changed")
    return resources[index * size:(index + 1) * size], result


def compile_repository_contract(
    contract: Mapping[str, Any], root: str, *, code_index: Any = None,
    reviewer_public_keys: Any = None, requester_id: str = "",
) -> dict[str, Any]:
    """Compile an explicit repository scope before GoalContract normalization."""
    profile = contract.get("slo_profile")
    config = profile.get(EXECUTION_KEY) if isinstance(profile, Mapping) else None
    if not repository_scope(config):
        return dict(contract)
    if not isinstance(profile, Mapping) or not isinstance(config, Mapping):
        raise ValueError("invalid repository execution profile")
    inventory = dict(config["inventory"])
    resources = _resources(
        inventory, root, code_index,
        reviewer_public_keys=reviewer_public_keys, requester_id=requester_id,
    )
    if "partition" in inventory:
        resources, partition = select_partition(resources, inventory["partition"])
        inventory["partition"] = partition
    if "resources" in inventory:
        supplied = inventory["resources"]
        if (type(supplied) is not list or any(type(item) is not str for item in supplied)
                or sorted(supplied) != resources):
            raise ValueError("declared resources differ from the server repository inventory")
    return {
        **contract,
        "slo_profile": {
            **profile,
            EXECUTION_KEY: {**config, "inventory": {**inventory, "resources": resources}},
        },
    }


def check_repository_scope(
    config: Any, root: str, *, code_index: Any = None,
    reviewer_public_keys: Any = None, requester_id: str = "",
) -> dict[str, Any]:
    """Recheck the same bounded inventory; never accept client coverage assertions."""
    if not repository_scope(config):
        return {}
    expected = set(config["inventory"]["resources"])
    try:
        live_inventory = dict(config["inventory"])
        resources = _resources(
            live_inventory, root, code_index,
            reviewer_public_keys=reviewer_public_keys, requester_id=requester_id,
        )
        if live_inventory.get("semantic_impact") != config["inventory"].get("semantic_impact"):
            return {"complete": False, "status": "semantic_impact_changed"}
        partition = config["inventory"].get("partition")
        if partition is not None:
            try:
                resources, _ = select_partition(resources, partition)
            except ValueError:
                return {"complete": False, "status": "partition_manifest_changed"}
        actual = set(resources)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return {"complete": False, "status": "inventory_unavailable"}
    added, removed = sorted(actual - expected), sorted(expected - actual)
    return {
        "complete": not added and not removed,
        "status": "matched" if not added and not removed else "scope_changed",
        "expected_count": len(expected), "current_count": len(actual),
        "added_count": len(added), "removed_count": len(removed),
        "added_preview": added[:12], "removed_preview": removed[:12],
    }
