"""Reviewed project surface assertions for the opt-in behavioral gate."""

REVIEWED = {
    "HTTP GET::/api/cross_project_graph": ("tests/test_project_surface_behavior.py::test_get_project_graph", "/api/cross_project_graph", "Returns shared route edges."),
    "HTTP POST::/api/cross_project_graph": ("tests/test_project_surface_behavior.py::test_post_project_graph", "/api/cross_project_graph", "Returns shared route edges."),
    "HTTP POST::/api/cross_project_symbols": ("tests/test_project_surface_behavior.py::test_post_project_symbols", "/api/cross_project_symbols", "Returns the indexed project declaration."),
    "HTTP POST::/api/cross_project_impact": ("tests/test_project_surface_behavior.py::test_post_project_impact", "/api/cross_project_impact", "Returns cross-project references and edit order."),
    "MCP action local_ai_repo::cross_project_graph": ("tests/test_project_surface_behavior.py::test_mcp_project_graph", "cross_project_graph", "Returns shared route edges."),
    "MCP action local_ai_repo::cross_project_symbols": ("tests/test_project_surface_behavior.py::test_mcp_project_symbols", "cross_project_symbols", "Returns the indexed project declaration."),
    "MCP action local_ai_repo::cross_project_impact": ("tests/test_project_surface_behavior.py::test_mcp_project_impact", "cross_project_impact", "Returns cross-project references and edit order."),
}
