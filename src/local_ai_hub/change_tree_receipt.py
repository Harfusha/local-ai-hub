"""Canonical identities for ordered exact-tree command evidence."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

_SHA = re.compile(r"[0-9a-f]{64}")
_SCHEMA = "git-tree-command-evidence-v2"


def command_fingerprint(argv: list[str]) -> str:
    return hashlib.sha256(json.dumps(argv, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def tree_commands_digest(command_hashes: list[str], config_digest: str) -> str:
    if (type(config_digest) is not str or not _SHA.fullmatch(config_digest)
            or type(command_hashes) is not list or not 1 <= len(command_hashes) <= 4
            or any(type(value) is not str or not _SHA.fullmatch(value) for value in command_hashes)):
        raise ValueError("Invalid exact-tree command identity")
    payload = {"schema": _SCHEMA, "commands": command_hashes, "project_config_digest": config_digest}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=True,
                                     separators=(",", ":")).encode()).hexdigest()


def validate_tree_check_payload(payload: Any, command_id: str) -> bool:
    if (type(payload) is not dict or set(payload) != {"schema", "config_digest", "checks"}
            or payload["schema"] != _SCHEMA or type(payload["checks"]) is not list
            or not 1 <= len(payload["checks"]) <= 4):
        return False
    checks = payload["checks"]
    fields = {"command_sha256", "exit_code", "output_complete", "stdout_sha256", "stderr_sha256"}
    if any(type(check) is not dict or set(check) != fields or type(check["exit_code"]) is not int
           or check["exit_code"] != 0 or check["output_complete"] is not True
           or any(type(check[key]) is not str or not _SHA.fullmatch(check[key])
                  for key in ("command_sha256", "stdout_sha256", "stderr_sha256")) for check in checks):
        return False
    try:
        return tree_commands_digest([check["command_sha256"] for check in checks], payload["config_digest"]) == command_id
    except ValueError:
        return False


def tree_check_payload(checks: list[dict[str, Any]], config_digest: str) -> dict[str, Any]:
    return {"schema": _SCHEMA, "config_digest": config_digest, "checks": checks}
