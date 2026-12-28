"""Reviewed model lifecycle and benchmark HTTP assertions."""

REVIEWED = {
    "HTTP GET::/api/models/resident": (
        "tests/test_models_resident_benchmark_behavior.py::test_http_resident_inventory_preserves_partial_observation",
        "/api/models/resident",
        "Reports observed resident placement while marking incomplete inventories partial.",
    ),
    "HTTP GET::/api/benchmark/summary": (
        "tests/test_models_resident_benchmark_behavior.py::test_http_benchmark_summary_reports_failed_and_completed_runs",
        "/api/benchmark/summary",
        "Reports the latest benchmark result or failed attempt from stored history.",
    ),
}
