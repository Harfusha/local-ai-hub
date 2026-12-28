"""Reviewed Laya wire behavior selectors for the surface gate."""

REVIEWED = {
    "HTTP POST::/api/laya/decision": (
        "tests/test_hub064_laya_surface_behavior.py::test_laya_evaluation_http_mcp_bind_root",
        "/api/laya/decision",
        "Routes evaluation and context-source requests with the bound root and rejects a different root.",
    ),
    "MCP action local_ai_coord::laya_decision": (
        "tests/test_hub064_laya_surface_behavior.py::test_laya_evaluation_http_mcp_bind_root",
        "laya_decision",
        "Forwards the scoped Laya evaluation operation and returns the service result.",
    ),
    "MCP action local_ai_coord::curate_dataset": (
        "tests/test_hub064_laya_surface_behavior.py::test_laya_learning_http_mcp_forward_scoped_operation",
        "curate_dataset",
        "Forwards scoped review, split and evaluation operations with the expected curation defaults.",
    ),
}
