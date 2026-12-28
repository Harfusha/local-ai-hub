"""Reviewed preprocessing and code-navigation operation behavior bindings."""

_NAVIGATION = "tests/test_http_route_operation_acceptance.py::test_mcp_repository_navigation_reaches_real_index"
_REFERENCES = "tests/test_http_reference_freshness.py::test_http_scoped_symbols_follow_explicit_reindex"

REVIEWED = {
    "HTTP POST::/api/preprocess": ("tests/test_preprocess_http_lifecycle_behavior.py::test_http_preprocess_lifecycle_and_project_projections", "/api/preprocess", "Registers, pauses, resumes and unregisters a project."),
    "HTTP GET::/api/preprocess/status": ("tests/test_preprocess_http_lifecycle_behavior.py::test_http_preprocess_lifecycle_and_project_projections", "/api/preprocess/status", "Reports scoped pause and resume state."),
    "HTTP GET::/api/preprocess/projects": ("tests/test_preprocess_http_lifecycle_behavior.py::test_http_preprocess_lifecycle_and_project_projections", "/api/preprocess/projects", "Returns the registered project with its paused state."),
    "MCP action local_ai_repo::find_files": (_NAVIGATION, "find_files", "Finds the requested source file."),
    "MCP action local_ai_repo::callees": (_NAVIGATION, "callees", "Finds the called symbol in the source."),
    "MCP action local_ai_repo::declaration": (_NAVIGATION, "declaration", "Finds the declaration's source file."),
    "MCP action local_ai_repo::callers": (_NAVIGATION, "callers", "Finds the consumer of the symbol."),
    "MCP action local_ai_repo::resolve_imports": (_NAVIGATION, "resolve_imports", "Returns the matching import statement."),
    "MCP action local_ai_repo::test_matrix": (_NAVIGATION, "test_matrix", "Returns the selected test and scoped coverage."),
    "MCP action local_ai_repo::affected_tests": (_NAVIGATION, "affected_tests", "Finds the test referencing the changed source."),
    "MCP action local_ai_repo::code_invariants": (_NAVIGATION, "code_invariants", "Checks the selected file and reports violation count."),
    "MCP action local_ai_repo::ast_outline": (_NAVIGATION, "ast_outline", "Returns the selected file's function outline."),
    "MCP action local_ai_repo::context_budget": (_NAVIGATION, "context_budget", "Reports token usage for the selected file."),
    "MCP action local_ai_repo::dependency_slice": (_NAVIGATION, "dependency_slice", "Returns the depth-bounded dependency chain and rejects excessive depth."),
    "HTTP GET::/api/code/find_referencing_symbols": (_REFERENCES, "/api/code/find_referencing_symbols", "Reports reference counts before and after explicit reindex."),
    "HTTP POST::/api/code/find_referencing_symbols": (_REFERENCES, "/api/code/find_referencing_symbols", "Reports reference counts and rejects stale source."),
    "HTTP GET::/api/code/symbols_overview": (_REFERENCES, "/api/code/symbols_overview", "Rejects stale source and succeeds after explicit reindex."),
    "HTTP GET::/api/code/find_symbol": (_REFERENCES, "/api/code/find_symbol", "Rejects stale indexed source rather than returning stale symbols."),
}
