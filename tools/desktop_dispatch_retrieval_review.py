"""Private local review. Only this named desktop pipe returns explicit excerpts."""
from __future__ import annotations

import math
import os
from typing import Any


def _hex_id(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and not set(value) - set("0123456789abcdef")


def _validate(args: dict[str, Any]) -> bool:
    action = args.get("action")
    fields = {
        "scopes": (set(), set()), "page": ({"root", "status"}, {"limit", "cursor"}),
        "open": ({"root", "candidate_id", "revision"}, set()),
        "label": ({"root", "candidate_id", "revision", "judgments"}, {"query_override"}),
        "reject": ({"root", "candidate_id", "revision"}, set()),
        "delete": ({"root", "candidate_id", "revision"}, set()),
        "export": ({"root"}, set()),
    }
    if not isinstance(action, str) or action not in fields:
        return False
    required, optional = fields[action]
    actual = set(args) - {"action"}
    if not required <= actual <= required | optional:
        return False
    if "root" in required and (not isinstance(args["root"], str) or not 1 <= len(args["root"]) <= 4096 or "\0" in args["root"]):
        return False
    if "candidate_id" in required and not (_hex_id(args["candidate_id"]) and _hex_id(args["revision"])):
        return False
    if action == "page":
        limit, cursor = args.get("limit", 25), args.get("cursor")
        if args["status"] not in ("pending", "reviewed", "rejected") or type(limit) is not int or not 1 <= limit <= 100:
            return False
        if cursor is not None and (not isinstance(cursor, dict) or set(cursor) != {"created_at", "candidate_id"}
                or type(cursor["created_at"]) not in (int, float) or not 0 < cursor["created_at"] <= 253402300800
                or not math.isfinite(cursor["created_at"]) or not _hex_id(cursor["candidate_id"])):
            return False
    if action == "label":
        labels = args["judgments"]
        if (not isinstance(labels, dict) or not 1 <= len(labels) <= 128
                or any(not _hex_id(k) or v not in ("relevant", "nonrelevant", "unknown") for k, v in labels.items())):
            return False
        if "query_override" in args:
            from local_ai_hub.laya_training_collector import _safe_capture_query
            if not _safe_capture_query(args["query_override"]):
                return False
    return True


def dispatch_review(control: Any, args: dict[str, Any]) -> dict[str, Any]:
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.config import load_config
    from local_ai_hub.laya_training_collector import LayaTrainingCollector
    from local_ai_hub.retrieval_candidates import RetrievalCandidateStore, ReviewConflictError, ReviewSourceChanged, ReviewStaleError
    from local_ai_hub.state_paths import configured_state_dir

    if not _validate(args):
        return {"state": "invalid_request"}
    try:
        config = load_config(control.config, probe_hardware=False, include_capability_evidence=False)
        capture = config.get("training_capture", {})
        # Same explicit retained-data policy as the existing local review CLI.
        # Do not bind a writer or activate collection.
        policy = LayaTrainingCollector(enabled=True, mode=capture.get("mode", "metadata"),
            personal_roots=capture.get("personal_roots", []), personal_code_roots=capture.get("personal_code_roots", []))
        enabled = bool(config.get("agent_state", {}).get("enabled", False))
        state = ("state_disabled" if not enabled else "metadata" if policy.mode == "metadata"
                 else "no_scope" if not policy.personal_roots else "ready")
        if args["action"] == "scopes":
            counts = None
            if state == "ready":
                store = RetrievalCandidateStore(AgentStateStore(
                    configured_state_dir(config, create=False) / "agent_state.sqlite", enabled=enabled,
                ))
                counts = store.pending_scope_counts(policy)
            return {"state": state, "capture_enabled": bool(capture.get("enabled", False)),
                    "roots": sorted(policy.personal_roots) if state == "ready" else [],
                    "pending_counts": {"total": sum(counts.values()), "by_root": counts} if counts is not None else None}
        if state != "ready":
            return {"state": state}
        root = os.path.normcase(args["root"])
        if root not in policy.personal_roots:
            return {"state": "scope_unavailable"}
        store = RetrievalCandidateStore(AgentStateStore(configured_state_dir(config, create=False) / "agent_state.sqlite", enabled=enabled))
        action = args["action"]
        if action == "page":
            cursor = args.get("cursor")
            return store.review_page(policy, root, status=args["status"], limit=args.get("limit", 25),
                                     cursor=(cursor["created_at"], cursor["candidate_id"]) if cursor else None)
        if action == "export":
            result = store.export_train(policy, root)
            return {"state": "ok", "rows": result["rows"], "stale_candidates": result["stale_candidates"]}
        candidate_id, revision = args["candidate_id"], args["revision"]
        if action == "open":
            candidate = store.get(policy, root, candidate_id, expected_revision=revision, include_collection_scope=True)
            scope = candidate.pop("collection_scope")
            # Keep the existing six-field nested candidate contract. Older
            # desktop clients can safely ignore this neutral envelope sibling.
            return {"state": "ok", "candidate": candidate, "collection_scope": scope}
        if action == "label":
            store.label(policy, root, candidate_id, args["judgments"], query_override=args.get("query_override"), expected_revision=revision)
        elif action == "reject":
            store.reject(policy, root, candidate_id, expected_revision=revision)
        elif action == "delete":
            store.delete(policy, root, candidate_id, expected_revision=revision)
        return {"state": "ok"}
    except ReviewConflictError:
        return {"state": "conflicting_labels"}
    except ReviewStaleError:
        return {"state": "stale"}
    except ReviewSourceChanged:
        return {"state": "source_changed"}
    except ValueError:
        # Do not reveal private paths, excerpts or error arguments to telemetry.
        return {"state": "review_invalid"}
    except Exception:
        return {"state": "unavailable"}
