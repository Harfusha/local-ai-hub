"""Handle previously registered Windsurf hooks without duplicating host policy."""
from __future__ import annotations

import json
import sys
from typing import Any


MAX_INPUT_BYTES = 65536
MAX_COMMAND_BYTES = 16000
MAX_PATH_BYTES = 4096


def _policy_decision(payload: Any) -> dict[str, str]:
    if not isinstance(payload, dict) or len(payload) > 64:
        raise ValueError("invalid Windsurf hook payload")
    event = payload.get("agent_action_name")
    info = payload.get("tool_info")
    if event not in {
        "pre_run_command", "pre_read_code", "pre_mcp_tool_use", "post_write_code",
    } or not isinstance(info, dict):
        raise ValueError("unsupported Windsurf hook event")
    if event == "pre_run_command":
        command = info.get("command_line")
        if not isinstance(command, str) or len(command.encode("utf-8")) > MAX_COMMAND_BYTES:
            raise ValueError("invalid Windsurf command payload")
        return {}

    if event == "pre_mcp_tool_use":
        # The MCP server validates its own live schema and permissions.
        return {}

    file_path = info.get("file_path")
    if not isinstance(file_path, str) or len(file_path.encode("utf-8")) > MAX_PATH_BYTES:
        raise ValueError("invalid Windsurf file payload")
    if event == "post_write_code":
        # Previously installed hooks may still send this event.
        return {}
    return {}


def main() -> int:
    try:
        raw = sys.stdin.read(MAX_INPUT_BYTES + 1)
        if len(raw.encode("utf-8")) > MAX_INPUT_BYTES:
            raise ValueError("Windsurf hook payload exceeds its limit")
        payload = json.loads(raw)
        decision = _policy_decision(payload)
    except (ValueError, TypeError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"Local AI Hub: Windsurf hook could not evaluate this request: {exc}", file=sys.stderr)
        return 2
    if decision.get("decision") == "deny":
        print(str(decision.get("reason") or "Blocked by Local AI Hub policy."), file=sys.stderr)
        return 2
    if decision.get("decision") == "warn":
        print(str(decision.get("warning") or "Local AI Hub static check reported a warning."), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
