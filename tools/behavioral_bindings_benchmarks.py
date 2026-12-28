"""Reviewed benchmark operation bindings for the behavioral surface gate."""

REVIEWED = {
    "HTTP POST::/api/benchmark": (
        "tests/test_http_route_operation_acceptance.py::test_benchmark_http_preserves_confirmed_partial_results",
        "/api/benchmark",
        "Preserves confirmed partial results across configured models.",
    ),
    "HTTP POST::/api/benchmark/run": (
        "tests/test_http_route_operation_acceptance.py::test_http_hardware_benchmark_forwards_execution_budget_to_runner",
        "/api/benchmark/run",
        "Runs the requested model with the supplied execution budget.",
    ),
    "MCP action local_ai_task::benchmark": (
        "tests/test_desktop_mcp_benchmark_dispatch.py::test_mcp_benchmark_reaches_configured_service_runner_without_loading_models",
        "benchmark",
        "Runs configured models and records observations.",
    ),
    "MCP action local_ai_task::hardware_benchmark": (
        "tests/test_desktop_mcp_benchmark_dispatch.py::test_hardware_benchmark_mcp_preserves_preparation_failure",
        "hardware_benchmark",
        "Preserves preparation failure and VRAM admission evidence.",
    ),
}
