import pytest

from local_ai_hub import http_route_registry as routes


def test_index_matches_registry_for_every_post_path():
    paths = {path for rule in routes.POST_ROUTE_REGISTRY for path in rule.paths}
    assert paths
    for path in paths:
        expected = tuple(rule.route_id for rule in routes.POST_ROUTE_REGISTRY if path in rule.paths)
        assert routes.select_http_routes("POST", path) == expected
        assert routes.select_http_routes("post", path) == expected
        assert routes.select_http_routes("GET", path) == ()
    assert routes.select_http_routes("POST", "/not-registered") == ()


def test_index_preserves_overlapping_rule_order(monkeypatch):
    monkeypatch.setattr(routes, "POST_ROUTE_REGISTRY", (
        routes.RouteRule("first", frozenset({"/shared", "/other"})),
        routes.RouteRule("second", frozenset({"/shared"})),
    ))
    index = routes._post_routes_by_path()
    assert index["/shared"] == ("first", "second")
    assert index["/other"] == ("first",)
    with pytest.raises(TypeError):
        index["/shared"] = ()
