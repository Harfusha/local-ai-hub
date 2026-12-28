"""Reviewed Git and change-intelligence behavior through HTTP and MCP."""

REVIEWED = {
    "HTTP GET::/api/git/status": ("tests/test_git_surface_behavior.py::test_http_get_git_status", "/api/git/status", "Reports the modified tracked file."),
    "HTTP POST::/api/git/status": ("tests/test_git_surface_behavior.py::test_http_post_git_status", "/api/git/status", "Reports the modified tracked file."),
    "HTTP GET::/api/git/diff": ("tests/test_git_surface_behavior.py::test_http_get_git_diff", "/api/git/diff", "Returns the changed file and added line."),
    "HTTP POST::/api/git/diff": ("tests/test_git_surface_behavior.py::test_http_post_git_diff", "/api/git/diff", "Returns the changed file and added line."),
    "HTTP GET::/api/git/history_search": ("tests/test_git_surface_behavior.py::test_http_get_git_history", "/api/git/history_search", "Finds the matching committed change."),
    "HTTP POST::/api/git/history_search": ("tests/test_git_surface_behavior.py::test_http_post_git_history", "/api/git/history_search", "Finds the matching committed change."),
    "HTTP POST::/api/repo/git_status": ("tests/test_git_surface_behavior.py::test_http_repo_git_status", "/api/repo/git_status", "Reports the dirty repository and changed path."),
    "HTTP POST::/api/repo/split_changes": ("tests/test_git_surface_behavior.py::test_http_split_changes", "/api/repo/split_changes", "Groups the observed changed file."),
    "MCP action local_ai_repo::git_status": ("tests/test_git_surface_behavior.py::test_mcp_git_status", "git_status", "Reports the modified tracked file."),
    "MCP action local_ai_repo::git_diff": ("tests/test_git_surface_behavior.py::test_mcp_git_diff", "git_diff", "Returns the changed file and added line."),
    "MCP action local_ai_repo::git_history_search": ("tests/test_git_surface_behavior.py::test_mcp_git_history", "git_history_search", "Finds the matching committed change."),
    "MCP action local_ai_repo::git_log": ("tests/test_git_surface_behavior.py::test_mcp_git_log", "git_log", "Returns the committed change in the log."),
    "MCP action local_ai_repo::split_changes": ("tests/test_git_surface_behavior.py::test_mcp_split_changes", "split_changes", "Groups the observed changed file."),
    "MCP action local_ai_repo::review_diff": ("tests/test_git_surface_behavior.py::test_mcp_review_diff", "review_diff", "Reports deterministic diff facts for the changed file."),
    "MCP action local_ai_repo::call_graph_diff": ("tests/test_git_surface_behavior.py::test_mcp_call_graph_diff", "call_graph_diff", "Finds the caller affected by the changed signature."),
    "MCP action local_ai_repo::semantic_diff": ("tests/test_git_surface_behavior.py::test_mcp_semantic_diff", "semantic_diff", "Detects a logic edit without claiming equivalence."),
}
