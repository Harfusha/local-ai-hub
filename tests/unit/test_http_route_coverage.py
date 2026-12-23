from tools.http_route_coverage import analyze_coverage


def test_fixture_reproduces_247_registered_183_unobserved_65_observed_labels():
    registered = [f"/api/fixture/{index}" for index in range(246)]
    # Current telemetry sanitizer emits this template for trace-id paths.
    registered.append("GET /api/debug-traces/{trace_id}")
    observed = [f"/api/fixture/{index}" for index in range(63)]
    observed.extend(("GET /api/debug-traces/trace-123", "/api/legacy/unknown"))

    result = analyze_coverage(registered, observed)

    assert result["counts"] == {
        "registered_routes": 247,
        "observed_route_labels": 65,
        "observed_registered_routes": 64,
        "ambiguous_registered_routes": 0,
        "unobserved_registered_routes": 183,
        "unknown_observed_routes": 1,
        "dynamic_observations": 1,
        "overlapping_observations": 0,
    }
    assert result["dynamic_routes"][0]["matches"] == ["GET /api/debug-traces/{trace_id}"]
    assert result["unknown_routes"] == ["/api/legacy/unknown"]


def test_current_static_http_registry_paths_are_fixture_compatible():
    from local_ai_hub.http_route_registry import (
        GET_ROUTE_HANDLER_BOUNDARIES,
        POST_ROUTE_REGISTRY,
        TELEMETRY_SAFE_GET_ROUTE_LABELS,
    )

    get_routes = TELEMETRY_SAFE_GET_ROUTE_LABELS | GET_ROUTE_HANDLER_BOUNDARIES.keys()
    registered = [
        {"method": "POST", "path": path, "route_id": rule.route_id}
        for rule in POST_ROUTE_REGISTRY
        for path in rule.paths
    ] + [
        {"method": "GET", "path": path}
        for path in get_routes
    ]
    # Aggregated labels omit route IDs; keep only route name and method here.
    observed = [
        {"method": "POST", "path": path}
        for rule in POST_ROUTE_REGISTRY
        for path in rule.paths
    ] + [
        {"method": "GET", "path": path}
        for path in GET_ROUTE_HANDLER_BOUNDARIES
    ]

    result = analyze_coverage(registered, observed)

    unique_observed = {(route["method"], route["path"]) for route in observed}
    assert result["counts"]["registered_routes"] == len(registered)
    assert result["counts"]["observed_route_labels"] == len(unique_observed)
    assert result["counts"]["overlapping_observations"] == 1
    assert result["counts"]["ambiguous_registered_routes"] == 2
    assert result["counts"]["observed_registered_routes"] == len(unique_observed) - 1
    assert result["counts"]["unknown_observed_routes"] == 0
    assert result["counts"]["dynamic_observations"] == 0
    overlaps = result["overlapping_routes"][0]["matches"]
    assert len(overlaps) == 2
    assert overlaps[0].rsplit(" [", 1)[0] == overlaps[1].rsplit(" [", 1)[0]
    assert overlaps[0].rsplit(" [", 1)[1] != overlaps[1].rsplit(" [", 1)[1]


def test_current_trace_id_template_matches_sanitized_fixture_path():
    result = analyze_coverage(
        ["GET /api/debug-traces/{trace_id}"],
        ["GET /api/debug-traces/fixture-trace"],
    )

    assert result["counts"]["dynamic_observations"] == 1
    assert result["counts"]["observed_registered_routes"] == 1


def test_analyzer_accepts_current_route_rule_objects():
    from local_ai_hub.http_route_registry import POST_ROUTE_REGISTRY

    observed = [path for rule in POST_ROUTE_REGISTRY for path in rule.paths]
    result = analyze_coverage(POST_ROUTE_REGISTRY, observed)

    assert result["counts"]["registered_routes"] == 194
    assert result["counts"]["observed_route_labels"] == 193
    assert result["counts"]["overlapping_observations"] == 1
    assert result["counts"]["ambiguous_registered_routes"] == 2
    assert result["counts"]["unknown_observed_routes"] == 0
    assert result["counts"]["unobserved_registered_routes"] == 0


def test_fixture_separates_dynamic_unknown_and_overlapping_paths():
    result = analyze_coverage(
        [
            "GET /api/jobs/{job_id}",
            "GET /api/items/{item_id}",
            "GET /api/items/{slug}",
            "GET /api/health",
            "POST /api/health",
        ],
        [
            "GET /api/jobs/job-7?token=private",
            "GET /api/items/42",
            "/api/health",
            "/api/missing",
        ],
    )

    assert result["counts"]["dynamic_observations"] == 1
    assert result["counts"]["overlapping_observations"] == 2
    assert result["counts"]["unknown_observed_routes"] == 1
    assert result["counts"]["ambiguous_registered_routes"] == 4
    assert result["unknown_routes"] == ["/api/missing"]
    assert {route for row in result["overlapping_routes"] for route in row["matches"]} == {
        "GET /api/items/{item_id}",
        "GET /api/items/{slug}",
        "GET /api/health",
        "POST /api/health",
    }


def test_static_path_overlapping_dynamic_pattern_is_not_claimed_exact():
    result = analyze_coverage(
        ["GET /api/items/{item_id}", "GET /api/items/fixed"],
        ["GET /api/items/fixed"],
    )

    assert result["counts"]["observed_registered_routes"] == 0
    assert result["counts"]["overlapping_observations"] == 1
    assert result["overlapping_routes"][0]["matches"] == [
        "GET /api/items/fixed",
        "GET /api/items/{item_id}",
    ]


def test_explicit_method_disambiguates_shared_path_registrations():
    result = analyze_coverage(
        ["GET /api/health", "POST /api/health"],
        ["GET /api/health"],
    )

    assert result["counts"]["observed_registered_routes"] == 1
    assert result["counts"]["ambiguous_registered_routes"] == 0
    assert result["unobserved_routes"] == ["POST /api/health"]
