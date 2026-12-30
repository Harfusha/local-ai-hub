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
