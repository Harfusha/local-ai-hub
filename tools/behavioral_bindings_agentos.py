"""Reviewed Agent OS planner and coordination behavior selectors."""

REVIEWED = {
    "HTTP POST::/api/agent-state/incidents": ("tests/test_agentos_behavioral_bindings.py::test_http_incident_record_and_find_are_scoped", "/api/agent-state/incidents", "Records and retrieves the scoped incident."),
    "HTTP POST::/api/agent-state/blackboard": ("tests/test_agentos_behavioral_bindings.py::test_http_blackboard_rejects_stale_version", "/api/agent-state/blackboard", "Persists the board and rejects a stale version."),
    "HTTP GET::/api/agent-state/events": ("tests/test_agentos_behavioral_bindings.py::test_http_event_page_returns_task_events", "/api/agent-state/events", "Returns the requested task event page."),
    "MCP action local_ai_coord::task_get": ("tests/test_agentos_behavioral_bindings.py::test_mcp_task_get_returns_persisted_state", "task_get", "Returns the persisted task state and binding revision."),
    "MCP action local_ai_coord::task_list": ("tests/test_agentos_behavioral_bindings.py::test_mcp_task_list_filters_persisted_contract", "task_list", "Lists the matching persisted task."),
    "MCP action local_ai_coord::worktree_lease": ("tests/test_agentos_behavioral_bindings.py::test_mcp_worktree_lease_rejects_non_repository", "worktree_lease", "Rejects a non-repository without starting a mutation."),
    "MCP action local_ai_coord::worktree_release": ("tests/test_agentos_behavioral_bindings.py::test_mcp_worktree_release_rejects_unavailable_checkout", "worktree_release", "Rejects an unavailable checkout without creating it."),
    "MCP action local_ai_coord::task_cleanup_worktree": ("tests/test_agentos_behavioral_bindings.py::test_mcp_task_cleanup_rejects_unbound_session", "task_cleanup_worktree", "Rejects an unbound session without mutating the task."),
    "MCP action local_ai_coord::plan_create": ("tests/test_agentos_behavioral_bindings.py::test_mcp_plan_create_persists_task", "plan_create", "Creates a plan with the persisted task."),
    "MCP action local_ai_coord::plan_get": ("tests/test_agentos_behavioral_bindings.py::test_mcp_plan_get_returns_created_task", "plan_get", "Returns the created plan's task."),
    "MCP action local_ai_coord::plan_list": ("tests/test_agentos_behavioral_bindings.py::test_mcp_plan_list_filters_created_plan", "plan_list", "Lists the matching created plan."),
    "MCP action local_ai_coord::plan_board_view": ("tests/test_agentos_behavioral_bindings.py::test_mcp_plan_board_view_returns_task", "plan_board_view", "Returns the plan task on the board."),
    "MCP action local_ai_coord::plan_task_edit": ("tests/test_agentos_behavioral_bindings.py::test_mcp_plan_task_edit_advances_revision", "plan_task_edit", "Persists the task edit and advances the revision."),
    "MCP action local_ai_coord::plan_update": ("tests/test_agentos_behavioral_bindings.py::test_mcp_plan_update_persists_title", "plan_update", "Persists the updated plan title."),
    "MCP action local_ai_coord::pubsub_publish": ("tests/test_agentos_behavioral_bindings.py::test_mcp_pubsub_publish_persists_message", "pubsub_publish", "Publishes a message retrievable by a subscriber."),
    "MCP action local_ai_coord::pubsub_poll": ("tests/test_agentos_behavioral_bindings.py::test_mcp_pubsub_poll_returns_published_message", "pubsub_poll", "Returns the published message."),
    "HTTP POST::/api/coord/plan_create": ("tests/test_agentos_behavioral_bindings.py::test_http_plan_create_persists_task", "/api/coord/plan_create", "Creates a plan with the persisted task."),
    "HTTP POST::/api/coord/plan_board_view": ("tests/test_agentos_behavioral_bindings.py::test_http_plan_board_view_returns_task", "/api/coord/plan_board_view", "Returns the plan task on the board."),
    "HTTP POST::/api/coord/pubsub_publish": ("tests/test_agentos_behavioral_bindings.py::test_http_pubsub_publish_persists_message", "/api/coord/pubsub_publish", "Publishes a message retrievable by a subscriber."),
    "HTTP POST::/api/coord/pubsub_poll": ("tests/test_agentos_behavioral_bindings.py::test_http_pubsub_poll_returns_published_message", "/api/coord/pubsub_poll", "Returns the published message."),
}
