"""Antigravity session guidance and stream parsing."""
from __future__ import annotations

from ..base import BaseClientAdapter, ClientCapabilities, HookSupport, InstructionTarget
from ..registry import register_adapter


class AntigravityAdapter(BaseClientAdapter):
    client_id = "antigravity"
    capabilities = ClientCapabilities(
        client_id="antigravity",
        display_name="Google Antigravity",
        hook_support=HookSupport.SESSION_START,
        hook_events=("SessionStart",),
        instruction_targets=(InstructionTarget.GEMINI_MD, InstructionTarget.AGENTS_MD),
        has_token_tracking=True,
        has_reasoning_tokens=True,
        has_shadow_events=True,
        has_goal_system=False,
        mcp_surface="stdio",
        compact_mcp_schemas=True,
    )

    # Raw events lack the Hub-owned identity required by the dedicated parsers.
    # Inherit the fail-closed default until that identity is available.

    def mutate_tool_description(self, tool_name: str, description: str) -> str:
        if tool_name == "local_ai_task":
            return description + " (Antigravity note: call directly from planner turn; do not poll in loops)."
        return description


register_adapter("antigravity", AntigravityAdapter)
register_adapter("gemini_antigravity", AntigravityAdapter)
