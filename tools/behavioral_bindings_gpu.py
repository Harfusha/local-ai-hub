"""Reviewed GPU release behavior, exercised through MCP and loopback HTTP."""

REVIEWED = {
    "MCP action local_ai_coord::gpu_reservation_release": (
        "tests/test_gpu_release_surface_behavior.py::test_gpu_reservation_release_requires_consent",
        "gpu_reservation_release", "Rejects reservation release without explicit consent.",
    ),
    "MCP action local_ai_coord::gpu_reservation_release_authorized": (
        "tests/test_gpu_release_surface_behavior.py::test_gpu_authorized_release_requires_consent",
        "gpu_reservation_release_authorized", "Rejects current reservation release without explicit consent.",
    ),
    "MCP action local_ai_coord::gpu_capacity_lease_release": (
        "tests/test_gpu_release_surface_behavior.py::test_gpu_capacity_release_requires_consent",
        "gpu_capacity_lease_release", "Rejects auxiliary capacity release without explicit consent.",
    ),
    "MCP action local_ai_coord::gpu_scheduler_capacity_lease_release": (
        "tests/test_gpu_release_surface_behavior.py::test_gpu_scheduler_capacity_release_requires_consent",
        "gpu_scheduler_capacity_lease_release", "Rejects scheduler capacity release without explicit consent.",
    ),
}
