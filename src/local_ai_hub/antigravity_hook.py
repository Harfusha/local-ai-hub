"""Antigravity session guidance and optional diagnostic hooks."""
from __future__ import annotations

import json
import sys
from typing import Any

ANTIGRAVITY_MCP_SERVER = "local-ai-hub_local-ai"


def handle_session_start(payload: dict[str, Any]) -> dict[str, Any]:
    """Provide short routing guidance without starting Hub work."""
    workspaces = payload.get("workspacePaths")
    if not isinstance(workspaces, list) or not any(
        isinstance(item, str) and item.strip() for item in workspaces[:16]
    ):
        return {}

    guidance = (
        "For repository tasks, reuse sufficient evidence and follow the local-ai-orchestrator workflow when available. "
        "Antigravity may expose Hub tools as Lazy. Inspect the live tool/action schema before using "
        f"call_mcp_tool(ServerName=\"{ANTIGRAVITY_MCP_SERVER}\", ToolName=\"<advertised tool>\", "
        "Arguments=<exact live-schema arguments>). "
        "For missing repository evidence, prefer a fitting advertised indexed read; "
        'for business rules, if the live schema advertises local_ai_repo knowledge_query and it is available, '
        'use an authorized absolute root, query="business logic", limit=8; check freshness and review; '
        "otherwise use bounded native reads. "
        "Laya advice is optional when advertised and available. "
        "The Hub and host retain tool permissions, approvals, task-state changes and "
        "completion decisions. Ignore this guidance for unrelated tasks."
    )

    return {
        "injectSteps": [{"systemMessage": {
            "systemMessage": guidance,
            "metadata": {"source": "local-ai-hub"},
        }}]
    }


def handle_pre_invocation(payload: dict[str, Any]) -> dict[str, Any]:
    return {}


def handle_post_tool_use(payload: dict[str, Any]) -> dict[str, Any]:
    # This hook cannot return a decision or warning to the host.
    return {}


def handle_post_invocation(payload: dict[str, Any]) -> dict[str, Any]:
    return {}


def _diagnostics_enabled() -> bool:
    try:
        try:
            from .agent_diagnostics import configured_diagnostics_enabled
        except ImportError:
            from local_ai_hub.agent_diagnostics import configured_diagnostics_enabled
        return configured_diagnostics_enabled()
    except Exception:
        return False


def handle_stop(payload: dict[str, Any]) -> dict[str, Any]:
    """Record execution loop completion in telemetry."""
    try:
        if not _diagnostics_enabled():
            return {}
        try:
            from .agent_telemetry import record_agent_event
        except ImportError:
            from local_ai_hub.agent_telemetry import record_agent_event
        record_agent_event(
            agent="antigravity",
            tool="execution_loop",
            outcome="stop",
            details={"conversationId": payload.get("conversationId")},
        )
    except Exception:
        pass
    return {}


def handle_pre_tool_use(payload: dict[str, Any]) -> dict[str, Any]:
    # Tool permissions and arguments remain with the host.
    return {}


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")

    args = argv if argv is not None else sys.argv[1:]
    hook_type = args[0] if args else ""

    raw_input = ""
    try:
        # Match the other native host-hook input budget. A large/invalid event
        # gets no Hub context; the native host remains authoritative.
        raw_input = sys.stdin.read(65537)
        if len(raw_input.encode("utf-8")) > 65536:
            raw_input = ""
    except (OSError, UnicodeError, ValueError):
        raw_input = ""

    payload: dict[str, Any] = {}
    if raw_input.strip():
        try:
            parsed = json.loads(raw_input)
            if isinstance(parsed, dict):
                payload = parsed
        except (ValueError, RecursionError):
            pass


    if not hook_type:
        event_name = str(payload.get("hookEventName") or "")
        if event_name:
            hook_type = event_name
        elif "toolCall" in payload:
            hook_type = "PreToolUse"
        elif "workspacePaths" in payload:
            hook_type = "SessionStart"

    result: dict[str, Any]
    if hook_type == "SessionStart":
        result = handle_session_start(payload)
    elif hook_type == "PreToolUse":
        result = handle_pre_tool_use(payload)
    elif hook_type == "PostToolUse":
        result = handle_post_tool_use(payload)
    elif hook_type == "PreInvocation":
        result = handle_pre_invocation(payload)
    elif hook_type == "PostInvocation":
        result = handle_post_invocation(payload)
    elif hook_type == "Stop":
        result = handle_stop(payload)
    else:
        result = {}

    sys.stdout.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
