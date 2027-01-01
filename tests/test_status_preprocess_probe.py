from types import SimpleNamespace

import pytest

import test_status_snapshot_quality as status_tests
from local_ai_hub import preprocess_project_page
from local_ai_hub import app as app_module


@pytest.fixture
def status_executor(monkeypatch):
    executor = app_module._new_status_dependency_executor()
    monkeypatch.setattr(status_tests, "_STATUS_EXECUTOR", executor)
    yield
    executor.shutdown(wait=True, cancel_futures=True)


@pytest.mark.parametrize("security", [{}, {"allowed_roots": []}])
def test_light_status_does_not_query_global_preprocessing_stats(monkeypatch, security, status_executor):
    app = status_tests.make_live_app(monkeypatch)
    app.config["security"] = security
    calls = []

    def forbidden_stats():
        calls.append("stats")
        raise AssertionError("light status must not query global SQLite counts")

    def counters():
        calls.append("counters")
        return {"scope": "process_local_since_hub_start", "sampled_at": 1,
                "counters": {"steps": 7}}

    def bounded(preprocessor, config, *, deadline):
        calls.append("bounded")
        return 200, {"success": True, "projects": [], "scope_complete": True}

    app.preprocessor = SimpleNamespace(stats=forbidden_stats, live_counters=counters)
    monkeypatch.setattr(preprocess_project_page, "bounded_live_preprocessing_status", bounded)
    result = app.realtime_status(light=True)
    assert result["dependency_status"]["preprocessing.stats"]["degraded"] is False
    assert result["dependency_status"]["preprocessing.status"]["degraded"] is False
    assert "stats" not in calls
    assert "bounded" in calls
    assert ("counters" in calls) is ("allowed_roots" not in security)


@pytest.mark.parametrize(("light", "health_only"), [(True, False), (True, True), (False, False)])
def test_live_status_reads_background_worker_without_artifact_discovery(
        monkeypatch, status_executor, light, health_only):
    app = status_tests.make_live_app(monkeypatch)
    calls = []

    def observe():
        calls.append("observe")
        return {"ready": False, "enabled": False}

    def refresh():
        calls.append("refresh")
        raise AssertionError("live polling must not adopt a newly installed runtime")

    app.background_gpu = SimpleNamespace(status=refresh, live_status=observe)
    monkeypatch.setattr(preprocess_project_page, "bounded_live_preprocessing_status",
                        lambda *a, **kw: (200, {"success": True, "projects": [],
                                                "preprocessing_route_error": "registered_preprocessing_cpu_route_unavailable"}))
    result = app.realtime_status(light=light, health_only=health_only)
    if not health_only:
        assert result["preprocessing"]["preprocessing_route_error"] == "registered_preprocessing_cpu_route_unavailable"
    assert calls == ["observe"]
    assert result["background_gpu"]["ready"] is False
    assert result["dependency_status"]["background_gpu"]["degraded"] is False


def test_light_status_preserves_unverified_recorded_progress(monkeypatch, status_executor):
    app = status_tests.make_live_app(monkeypatch)
    app.config["security"] = {}
    app.preprocessor = SimpleNamespace(live_counters=lambda: {})
    item = {"root": "C:/example", "status": "unavailable", "root_available": None,
            "content_ready": False, "filesystem_identity_state": "deferred",
            "recorded_status": "running", "recorded_phase": "modules",
            "recorded_overall_progress_pct": 42, "recorded_phase_progress_pct": 60,
            "recorded_phase_progress_counts": {"done": 3, "total": 5}}
    monkeypatch.setattr(preprocess_project_page, "bounded_live_preprocessing_status",
                        lambda *args, **kwargs: (200, {"success": True, "projects": [item], "scope_complete": True}))
    row = app.realtime_status(light=True)["preprocessing"]["projects"][0]
    for key in ("filesystem_identity_state", "recorded_status", "recorded_phase",
                "recorded_overall_progress_pct", "recorded_phase_progress_pct", "recorded_phase_progress_counts"):
        assert row[key] == item[key]
    assert row["root_available"] is None and row["content_ready"] is False
