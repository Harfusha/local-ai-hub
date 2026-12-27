# Multi-agent coordination

Local AI Hub: Foreground text-model inference is disabled. External cloud agents (Codex, Claude, Gemini, Cursor, Copilot) remain the principal orchestrators.
 Use `local_ai_coord` when work needs tracking, cross-owner coordination, or formal acceptance; ordinary multi-step solo work needs no task lifecycle.


Cross-Agent Coordination Primitives:
- **Resource Semaphores (`semaphore_acquire`, `semaphore_release`, `semaphore_status`)**: Serialize exclusive tools or resources across agents; never busy-loop.
- **Event-Driven Waiting (`wait_for_event`)**: Long-poll topic signals instead of polling in a loop.
- **Project Board (`plan_board_view`)**: Read plan tasks by status using the explicit absolute repository root.
- **Session Briefing (`session_briefing`)**: Use the explicit absolute repository root for plans and active-task context.

Rules:
- Never duplicate the same scope across agents.
- Use `local_ai_coord` leases to guard overlapping files before editing.
- Main agent owns final acceptance and user response. The main agent owns planning, edits, review, validation and final integration.
