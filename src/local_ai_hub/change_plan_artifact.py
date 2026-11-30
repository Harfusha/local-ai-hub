"""Explicit publication of bounded change plan metadata into the shared artifact store."""
from __future__ import annotations

import json
import sqlite3
from typing import Any

def publish_change_plan(result: dict[str, Any], store: Any) -> dict[str, Any]:
    if result.get("success") is not True:
        return result
    if store is None:
        return {"success": False, "error": "Artifact store unavailable", "artifact_status": "unavailable"}
    # Exclude task context from globally addressable derived artifacts. Task
    # associations remain available from the authorized live plan interface.
    safe = {k: v for k, v in result.items() if k not in {"clusters", "task_context", "local_ledger", "watcher_context", "broker_transition_context", "indexed_impact"}}
    safe["clusters"] = [
        {k: v for k, v in group.items() if k not in {"task_candidates", "task_candidates_omitted", "local_ledger", "changes", "watcher_candidate_paths", "broker_transition_candidate_paths"}}
        for group in result.get("clusters", [])
    ]
    for group, source in zip(safe["clusters"], result.get("clusters", [])):
        group["changes"] = [
            {**{k: v for k, v in change.items() if k not in {"atoms", "watcher_candidate", "broker_transition_candidate"}}, "atoms": [
                {k: v for k, v in atom.items() if k not in {
                    "local_annotations", "local_annotations_omitted", "provenance", "trusted_instrumentation",
                }}
                for atom in change.get("atoms", [])
            ]}
            for change in source.get("changes", [])
        ]
    safe["commit_ready"] = False
    safe["verification_status"] = "unknown"
    safe["artifact_historical_observation"] = True
    try:
        size = len(json.dumps(safe, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    except (UnicodeError, ValueError, TypeError):
        return {"success": False, "error": "Change plan contains metadata unsupported by the JSON artifact store",
                "artifact_status": "unavailable", "commit_ready": False}
    try:
        artifact_id = store.put_json(safe, kind="git_change_plan")
    except ValueError as exc:
        if getattr(exc, "code", "") == "artifact_too_large":
            return {"success": False, "error": "Change plan metadata exceeds the configured artifact store budget",
                    "artifact_status": "too_large", "commit_ready": False}
        return {"success": False, "error": "Change plan artifact could not be stored", "artifact_status": "unavailable",
                "commit_ready": False}
    except (OSError, sqlite3.Error):
        return {"success": False, "error": "Change plan artifact could not be stored", "artifact_status": "unavailable",
                "commit_ready": False}
    return {
        "success": True, "artifact_id": artifact_id, "artifact_kind": "git_change_plan",
        "artifact_status": "stored", "artifact_bytes": size,
        "observed_change_set_id": result.get("observed_change_set_id"),
        "total_files": result.get("total_files"), "cluster_count": result.get("cluster_count"),
        "git_visible_observation_complete": result.get("git_visible_observation_complete", False),
        "verification_status": "unknown", "commit_ready": False,
        "summary": "Historical metadata artifact; re-observe before any mutation.",
    }
