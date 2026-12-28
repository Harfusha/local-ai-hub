"""Reviewed update and installation-control HTTP behavior selectors."""

REVIEWED = {
    "HTTP GET::/api/updates": (
        "tests/test_install_update_surface_behavior.py::test_http_get_desktop_update_reports_reviewed_candidate",
        "/api/updates", "Returns the checked desktop candidate without launching an update.",
    ),
    "HTTP POST::/api/updates": (
        "tests/test_install_update_surface_behavior.py::test_http_post_desktop_update_requires_exact_candidate",
        "/api/updates", "Rejects a stale candidate and queues only the reviewed desktop revision.",
    ),
    "HTTP GET::/api/managed-updates": (
        "tests/test_install_update_surface_behavior.py::test_http_get_managed_update_reports_reviewed_candidate",
        "/api/managed-updates", "Returns the checked managed candidate without launching an update.",
    ),
    "HTTP POST::/api/managed-updates": (
        "tests/test_install_update_surface_behavior.py::test_http_post_managed_update_requires_exact_candidate",
        "/api/managed-updates", "Rejects a stale candidate and queues only the reviewed managed revision.",
    ),
}
