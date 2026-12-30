from types import SimpleNamespace

import pytest

import test_status_snapshot_quality as status_tests
from local_ai_hub import app as app_module, preprocess_project_page


@pytest.fixture
def status_executor(monkeypatch):
    executor = app_module._new_status_dependency_executor()
    monkeypatch.setattr(status_tests, "_STATUS_EXECUTOR", executor)
    yield
    executor.shutdown(wait=True, cancel_futures=True)


def test_health_only_skips_inventory_and_keeps_runtime_safety(monkeypatch, status_executor):
    app = status_tests.make_live_app(monkeypatch)
    calls = []

    def forbidden(*args, **kwargs):
        calls.append("inventory")
        raise AssertionError("health-only view must not read preprocessing inventory")

    app.preprocessor = SimpleNamespace(stats=forbidden, live_counters=forbidden)
    monkeypatch.setattr(preprocess_project_page, "bounded_live_preprocessing_status", forbidden)
    monkeypatch.setattr(app.scheduler, "status", lambda: {"gpu_admission_state": "reserved"})
    result = app.realtime_status(light=True, health_only=True)
    assert calls == []
    assert result["health_only"] is True
    assert result["preprocessing"] == {"inventory_included": False, "scope_complete": False}
    assert "preprocessing.status" not in result["dependency_status"]
    assert "preprocessing.stats" not in result["dependency_status"]
    assert result["gpu_admission_state"] == "reserved"
    assert result["scheduler"]["gpu_admission_state"] == "reserved"


def test_health_only_cache_does_not_replace_desktop_inventory(monkeypatch, status_executor):
    app = status_tests.make_live_app(monkeypatch)
    calls = []

    def inventory(*args, **kwargs):
        calls.append("inventory")
        return 200, {"success": True, "scope_complete": True, "projects": [{"root": "C:/project", "status": "running"}]}

    monkeypatch.setattr(preprocess_project_page, "bounded_live_preprocessing_status", inventory)
    app.realtime_status(light=True, health_only=True)
    assert calls == []
    desktop = app.realtime_status(light=True)
    assert calls == ["inventory"]
    assert desktop["preprocessing"]["projects"][0]["root"] == "C:/project"
    assert not desktop.get("health_only", False)
    health = app.realtime_status(light=True, health_only=True)
    assert health["snapshot_cached"] is True
    assert health["preprocessing"]["inventory_included"] is False


def test_health_only_requires_light(monkeypatch, status_executor):
    app = status_tests.make_live_app(monkeypatch)
    with pytest.raises(ValueError, match="health_only requires light"):
        app.realtime_status(health_only=True)


def test_http_health_only_is_explicit_and_rejects_inventory_pages(monkeypatch):
    from local_ai_hub import http_server
    from local_ai_hub.http_admin import HTTPAdminMixin

    calls = []
    responses = []
    fake_app = SimpleNamespace(config={}, realtime_status=lambda **kwargs: calls.append(kwargs) or {"health_only": True})
    monkeypatch.setattr(http_server, "APP", fake_app)
    monkeypatch.setattr(http_server, "detailed_diagnostics_enabled", lambda *args, **kwargs: False)
    handler = HTTPAdminMixin()
    handler.server = object()
    handler._send = lambda code, payload: responses.append((code, payload))
    handler._handle_get_live_status({"light": ["1"], "health_only": ["true"], "scope": ["window"]})
    assert calls == [{"light": True, "scope": "window", "health_only": True}]
    assert responses[-1][0] == 200
    handler._handle_get_live_status({"health_only": ["true"], "active_limit": ["1"]})
    handler._handle_get_live_status({"health_only": ["true", "false"]})
    assert [code for code, _ in responses] == [200, 400, 400]
    assert len(calls) == 1
