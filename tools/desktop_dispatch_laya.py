"""Local desktop operator access to scoped Laya candidate annotations."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any


def dispatch_laya(control: Any, args: dict[str, Any]) -> dict[str, Any]:
    root = args.get("root")
    if not isinstance(root, str) or not Path(root).is_absolute() or not Path(root).is_dir():
        raise ValueError("An existing absolute project root is required.")
    action = args.get("action")
    operation: dict[str, Any] = {"action": action}
    if action == "list":
        operation["limit"] = 50
        after = args.get("after_candidate_id")
        if after is not None:
            if not isinstance(after, str) or not after or len(after) > 256:
                raise ValueError("Invalid candidate cursor.")
            operation["after_candidate_id"] = after
    elif action in {"get", "annotate_language"}:
        candidate = args.get("candidate_id")
        if not isinstance(candidate, str) or not candidate or len(candidate) > 256:
            raise ValueError("A candidate ID is required.")
        operation["candidate_id"] = candidate
        if action == "annotate_language":
            language, evidence = args.get("language"), args.get("evidence_ids")
            if (args.get("confirmed") is not True or not isinstance(language, str)
                    or not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", language)
                    or language.split("-", 1)[0] in {"und", "mul", "zxx"}
                    or not isinstance(evidence, list) or not evidence
                    or any(not isinstance(item, str) or not item for item in evidence)):
                raise ValueError("Explicit language and captured evidence IDs are required.")
            operation.update(language=language, evidence_ids=evidence)
    else:
        raise ValueError("Unsupported Laya curation action.")
    # This route requires the Hub's canonical local actor and a loopback peer
    # for annotation. Never send annotation through MCP or retry it here.
    client = control._client()
    try:
        if not client._online(timeout=2.0):
            raise RuntimeError("Hub is not reachable.")
        result = client.post("/api/agent-state/tasks", {
            "action": "curate_dataset", "root": root, "laya_operation": operation,
        }, timeout=30.0, requires_heavy_work=False)
        if not isinstance(result, dict):
            raise RuntimeError("Invalid Laya curation response.")
        return {**result, "desktop_laya_curation": True, "desktop_laya_action": action}
    finally:
        client.close()
