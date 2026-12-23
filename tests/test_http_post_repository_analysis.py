"""Post-extraction implementation tests for helper and future route boundaries."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from local_ai_hub.http_post_repository_analysis import handle_post_repository_analysis
from local_ai_hub.http_route_registry import (
    POST_ROUTE_HANDLER_BOUNDARIES,
    select_http_routes,
    select_post_handler,
)


class Handler:
    def __init__(self):
        self.responses = []

    def _send(self, status, body):
        self.responses.append((status, body))


def _app(*, enabled=True, repo_state=None, services=None):
    calls = []

    def record(name, *args, **kwargs):
        calls.append((name, args, kwargs))
        return {"route": name}

    deterministic = SimpleNamespace(git_status=lambda root: record("git_status", root)) if enabled else None
    service_methods = {
        "git_diff": lambda *args, **kwargs: record("git_diff", *args, **kwargs),
        "git_history_search": lambda *args, **kwargs: record("git_history_search", *args, **kwargs),
        "find_hotspots": lambda *args, **kwargs: record("find_hotspots", *args, **kwargs),
        "test_matrix": lambda *args, **kwargs: record("test_matrix", *args, **kwargs),
    }
    if services:
        service_methods.update(services)
    return SimpleNamespace(
        deterministic=deterministic,
        repo_state=repo_state,
        services=SimpleNamespace(**service_methods),
    ), calls


@pytest.mark.parametrize(("path", "expected_id"), [
    ("/api/git/status", "post_git_status_1"),
    ("/api/repo/state", "post_repo_state_1"),
    ("/api/git/diff", "post_git_diff_1"),
    ("/api/git/history_search", "post_git_history_search_1"),
    ("/api/repo/hotspots", "post_hotspots_1"),
    ("/api/test_matrix", "post_test_matrix_1"),
    ("/api/repo/split_changes", "post_repo_split_changes_1"),
])
def test_canonical_routes_keep_exact_single_route_id(path, expected_id):
    assert select_http_routes("POST", path) == (expected_id,)


@pytest.mark.parametrize("path", ["/api/repo_state", "/api/hotspots"])
def test_retired_route_aliases_do_not_select_a_handler(path):
    assert select_http_routes("POST", path) == ()


def test_all_seven_route_ids_resolve_to_one_named_handler():
    route_ids = (
        "post_git_status_1",
        "post_repo_state_1",
        "post_git_diff_1",
        "post_git_history_search_1",
        "post_hotspots_1",
        "post_test_matrix_1",
        "post_repo_split_changes_1",
    )
    assert {route_id: POST_ROUTE_HANDLER_BOUNDARIES[route_id] for route_id in route_ids} == {
        route_id: "_handle_post_repository_analysis" for route_id in route_ids
    }
    assert select_post_handler(("post_git_status_1", "post_test_matrix_1")) == "_handle_post_repository_analysis"


def test_split_changes_route_uses_extracted_repository_handler():
    calls = []
    app, _ = _app(services={
        "split_changes": lambda *args, **kwargs: calls.append((args, kwargs)) or {"success": True},
    })
    handler = Handler()
    route_ids = select_http_routes("POST", "/api/repo/split_changes")
    payload = {
        "root": "r", "changed_paths": ["src/a.py"], "mode": "summary",
        "limit": 4, "offset": 8, "continuation_token": "c" * 32,
    }

    handled = handle_post_repository_analysis(handler, payload, route_ids, app)

    assert handled is True
    assert select_post_handler(route_ids) == "_handle_post_repository_analysis"
    assert handler.responses == [(200, {"success": True})]
    assert calls == [(("r", ["src/a.py"]), {
        "mode": "summary", "limit": 4, "offset": 8, "base": None, "head": "HEAD",
        "task_id": "", "expected_revision": None,
        "current_observed_change_set_id": None, "continuation_revision": None,
        "continuation_token": "c" * 32,
    })]


def test_split_changes_extracted_handler_preserves_disconnect_cancellation():
    calls = []
    app, _ = _app(services={
        "split_changes": lambda *args, **kwargs: calls.append((args, kwargs)) or {"success": True},
    })
    handler = Handler()
    handler.headers = {"X-LocalAI-Cancel-On-Disconnect": "1"}
    handler.connection = object()
    active_delegates = object()
    cancel_event = object()
    invocation = []

    def invoke_cancellable(delegates, operation, payload, *, connection):
        invocation.append((delegates, payload, connection))
        return operation(payload, cancel_event=cancel_event)

    handled = handle_post_repository_analysis(
        handler, {"root": "r"}, ("post_repo_split_changes_1",), app,
        invoke_cancellable_request=invoke_cancellable, active_delegates=active_delegates,
    )

    assert handled is True
    assert invocation == [(active_delegates, {"root": "r"}, handler.connection)]
    assert calls == [(("r", None), {
        "mode": "summary", "limit": 8, "offset": 0, "base": None, "head": "HEAD",
        "task_id": "", "expected_revision": None, "current_observed_change_set_id": None,
        "continuation_revision": None, "continuation_token": None, "cancel_event": cancel_event,
    })]


def test_split_changes_rejects_disconnect_cancellation_without_runtime_support():
    app, calls = _app(services={"split_changes": lambda *args, **kwargs: calls.append((args, kwargs))})
    handler = Handler()
    handler.headers = {"X-LocalAI-Cancel-On-Disconnect": "1"}
    handler.connection = object()

    handled = handle_post_repository_analysis(
        handler, {"root": "r"}, ("post_repo_split_changes_1",), app,
    )

    assert handled is True
    assert calls == []
    assert handler.responses == [(503, {
        "success": False,
        "error": "disconnect cancellation is unavailable",
        "error_code": "disconnect_cancellation_unavailable",
        "terminal": True,
        "retryable": False,
    })]


def test_split_changes_extracted_handler_rejects_non_object_payload():
    app, calls = _app()
    handler = Handler()

    handled = handle_post_repository_analysis(handler, ["not-an-object"], ("post_repo_split_changes_1",), app)

    assert handled is True
    assert calls == []
    assert handler.responses == [(400, {
        "success": False, "error": "split_changes request must be an object",
        "terminal": True, "retryable": False,
    })]


@pytest.mark.parametrize(("route_id", "payload", "expected_call"), [
    ("post_git_status_1", {"root": "r"}, ("git_status", ("r",), {})),
    ("post_git_diff_1", {"root": "r", "path": "a.py", "staged": False, "max_lines": 8},
     ("git_diff", ("r",), {"path": "a.py", "staged": False, "max_lines": 8})),
    ("post_git_history_search_1", {
        "root": "r", "query": "needle", "max_commits": 3,
        "author": "Ada", "since": "2026-01-01", "until": "2026-01-31T23:00:00Z",
        "path": "src/a.py",
    }, ("git_history_search", ("r", "needle"), {
        "max_commits": 3, "author": "Ada", "since": "2026-01-01",
        "until": "2026-01-31T23:00:00Z", "path": "src/a.py",
    })),
    ("post_hotspots_1", {"root": "r", "days": 5, "limit": 2},
     ("find_hotspots", ("r",), {"days": 5, "limit": 2})),
    ("post_test_matrix_1", {"root": "r"}, ("test_matrix", ("r",), {})),
])
def test_deterministic_routes_preserve_arguments_and_response(route_id, payload, expected_call):
    app, calls = _app()
    handler = Handler()
    assert handle_post_repository_analysis(handler, payload, (route_id,), app) is True
    assert calls == [expected_call]
    assert handler.responses == [(200, {"route": expected_call[0]})]


@pytest.mark.parametrize("route_id", [
    "post_git_status_1", "post_git_diff_1", "post_repo_split_changes_1",
])
def test_git_analysis_routes_use_service_http_error_status(route_id):
    error = {
        "success": False, "error": "snapshot is stale", "error_code": "stale_snapshot",
        "status_code": 409, "terminal": True, "retryable": False,
    }
    app, _calls = _app()
    app.deterministic.git_status = lambda _root: error
    app.services.git_diff = lambda *_args, **_kwargs: error
    app.services.split_changes = lambda *_args, **_kwargs: error
    handler = Handler()

    assert handle_post_repository_analysis(handler, {"root": "r"}, (route_id,), app) is True

    assert handler.responses == [(409, error)]


@pytest.mark.parametrize("status_code", [True, 399, 600, "409"])
@pytest.mark.parametrize("route_id", [
    "post_git_status_1", "post_git_diff_1", "post_repo_split_changes_1",
])
def test_git_analysis_routes_ignore_invalid_service_http_status(route_id, status_code):
    result = {"success": False, "error": "service failure", "status_code": status_code}
    app, _calls = _app()
    app.deterministic.git_status = lambda _root: result
    app.services.git_diff = lambda *_args, **_kwargs: result
    app.services.split_changes = lambda *_args, **_kwargs: result
    handler = Handler()

    assert handle_post_repository_analysis(handler, {"root": "r"}, (route_id,), app) is True

    assert handler.responses == [(200, result)]


def test_disabled_engine_returns_explicit_failure_body():
    app, calls = _app(enabled=False)
    handler = Handler()
    handled = handle_post_repository_analysis(handler, {}, ("post_git_diff_1",), app)
    assert handled is True
    assert calls == []
    assert handler.responses == [(200, {"success": False, "error": "deterministic engine disabled"})]


def test_split_changes_http_adapter_defaults_to_summary_mode():
    calls = []
    app, _ = _app(services={
        "split_changes": lambda *args, **kwargs: calls.append((args, kwargs)) or {"success": True},
    })

    handled = handle_post_repository_analysis(
        Handler(), {"root": "r", "changed_paths": ["src/a.py"]},
        ("post_repo_split_changes_1",), app,
    )

    assert handled is True
    assert calls[0][1]["mode"] == "summary"


@pytest.mark.parametrize(("field", "value"), [
    ("days", True), ("days", "5"), ("days", 0), ("days", 3651),
    ("limit", True), ("limit", "2"), ("limit", 0), ("limit", 51),
])
def test_hotspot_route_rejects_noncanonical_bounds_before_service(field, value):
    app, calls = _app()
    handler = Handler()
    assert handle_post_repository_analysis(
        handler, {"root": "r", field: value}, ("post_hotspots_1",), app,
    ) is True
    assert calls == []
    status, body = handler.responses[0]
    assert status == 400
    assert body["success"] is False
    assert field in body["error"]
    assert body["terminal"] is True
    assert body["retryable"] is False


@pytest.mark.parametrize(
    ("result", "expected_status", "retryable"),
    [
        ({"success": False, "error": "request failed", "incomplete_reasons": ["analysis_deadline"]}, 504, True),
        ({"success": False, "error": "git history failed"}, 500, False),
    ],
)
def test_hotspot_route_surfaces_service_failures_as_http_errors(result, expected_status, retryable):
    app, _calls = _app(services={"find_hotspots": lambda *_args, **_kwargs: result})
    handler = Handler()

    assert handle_post_repository_analysis(
        handler, {"root": "r"}, ("post_hotspots_1",), app,
    ) is True

    status, body = handler.responses[0]
    assert status == expected_status
    assert body["status_code"] == expected_status
    assert body["retryable"] is retryable
    assert body["terminal"] is (not retryable)


@pytest.mark.parametrize(("field", "value"), [
    ("max_lines", True), ("max_lines", "many"), ("max_lines", 0), ("max_lines", 10001),
    ("staged", "false"), ("staged", 1),
])
def test_git_diff_route_rejects_noncanonical_types_and_bounds(field, value):
    app, calls = _app()
    handler = Handler()

    assert handle_post_repository_analysis(
        handler, {"root": "r", field: value}, ("post_git_diff_1",), app,
    ) is True

    assert calls == []
    status, body = handler.responses[0]
    assert status == 400
    assert body["success"] is False
    assert field in body["error"]
    assert body["terminal"] is True
    assert body["retryable"] is False


@pytest.mark.parametrize("payload", [
    {"root": "r", "query": 7},
    {"root": "r", "query": "needle", "max_commits": True},
    {"root": "r", "query": "needle", "since": "yesterday"},
])
def test_history_route_rejects_noncanonical_filters_before_service(payload):
    app, calls = _app()
    handler = Handler()
    assert handle_post_repository_analysis(handler, payload, ("post_git_history_search_1",), app) is True
    assert calls == []
    assert handler.responses[0][0] == 400


def test_history_route_allows_empty_query_for_full_commit_log():
    app, calls = _app()
    handler = Handler()
    payload = {"root": "r", "query": "", "max_commits": 2}

    assert handle_post_repository_analysis(
        handler, payload, ("post_git_history_search_1",), app,
    ) is True
    assert calls == [(
        "git_history_search", ("r", ""),
        {"max_commits": 2, "author": None, "since": None, "until": None, "path": None},
    )]
    assert handler.responses == [(200, {"route": "git_history_search"})]


def test_repo_state_fallback_error_and_missing_tracker_bodies():
    class BrokenTracker:
        def fingerprint(self, root):
            raise RuntimeError("hidden by legacy route")

    for tracker, expected in [
        (BrokenTracker(), {"success": False, "error": "repo state unavailable", "error_code": "repo_state_unavailable"}),
        (None, {"success": False, "error": "repo_state tracker unavailable"}),
    ]:
        app, _ = _app(repo_state=tracker)
        handler = Handler()
        assert handle_post_repository_analysis(handler, {"root": "r"}, ("post_repo_state_1",), app)
        assert handler.responses == [(200, expected)]


def test_git_diff_conversion_errors_return_bounded_bad_request():
    app, calls = _app()
    handler = Handler()

    assert handle_post_repository_analysis(
        handler, {"max_lines": "bad"}, ("post_git_diff_1",), app,
    ) is True

    assert calls == []
    status, body = handler.responses[0]
    assert status == 400
    assert body["error"] == "max_lines must be an integer from 1 to 10000"
    assert body["terminal"] is True
    assert body["retryable"] is False


def test_unrelated_route_is_not_consumed_and_family_priority_is_stable():
    app, calls = _app()
    handler = Handler()
    assert not handle_post_repository_analysis(handler, {}, ("post_config_update_1",), app)
    assert handle_post_repository_analysis(
        handler, {}, ("post_test_matrix_1", "post_git_status_1"), app
    )
    assert calls == [("git_status", ("." ,), {})]
    assert handler.responses == [(200, {"route": "git_status"})]


def test_test_matrix_route_forwards_explicit_changed_paths():
    app, calls = _app()
    handler = Handler()
    paths = ["plugins/opencode/local-ai-hub/index.test.js"]

    assert handle_post_repository_analysis(
        handler,
        {"root": "repo", "changed_paths": paths},
        ("post_test_matrix_1",),
        app,
    ) is True

    assert calls == [("test_matrix", ("repo",), {"changed_paths": paths})]
    assert handler.responses == [(200, {"route": "test_matrix"})]


def test_test_matrix_route_rejects_malformed_changed_paths():
    app, calls = _app()
    handler = Handler()

    assert handle_post_repository_analysis(
        handler,
        {"root": "repo", "changed_paths": "tests/test_one.py"},
        ("post_test_matrix_1",),
        app,
    ) is True

    assert calls == []
    assert handler.responses[0][0] == 400
    assert handler.responses[0][1]["terminal"] is True
