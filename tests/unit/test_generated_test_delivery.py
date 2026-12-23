import threading
from types import SimpleNamespace

from local_ai_hub.service_code_assist import generate_tests


def test_generated_tests_use_adaptive_implicit_output():
    calls = []

    def generate(*args, **kwargs):
        calls.append(kwargs)
        return {"success": True, "text": "def test_value():\n    assert 1 == 1"}

    service = SimpleNamespace(config={"models": {"fast_code": "fixture"}}, _generate=generate)
    result = generate_tests(service, {"code": "def value(): return 1", "symbol": "value"})
    assert result["success"] is True
    assert calls[0]["adaptive_output"] is True


def test_generated_tests_preserve_unknown_physical_outcome_on_cancel():
    cancel = threading.Event()

    def generate(*args, **kwargs):
        cancel.set()
        return {"success": False, "outcome_unknown": True, "cleanup_unconfirmed": True, "job_id": "job"}

    service = SimpleNamespace(config={"models": {}}, _generate=generate)
    result = generate_tests(service, {"code": "def value(): return 1"}, cancel_event=cancel)
    assert result["outcome_unknown"] is True
    assert result["job_id"] == "job"
    assert result["retryable"] is False


def test_generated_tests_never_mark_partial_code_complete():
    service = SimpleNamespace(config={"models": {}}, _generate=lambda *a, **k: {
        "success": True, "partial": True, "text": "def test_value():\n    assert True",
    })
    result = generate_tests(service, {"code": "def value(): return 1"})
    assert result["success"] is False
    assert result["complete"] is False
    assert result["partial"] is True

def test_diff_generation_survives_unavailable_local_analysis(monkeypatch):
    import sqlite3
    from local_ai_hub import service_code_assist

    def busy(*args):
        raise sqlite3.OperationalError("database is locked")

    services = SimpleNamespace(deterministic=object(), deterministic_operation=busy)
    monkeypatch.setattr(service_code_assist, "generate_tests",
                        lambda *args, **kwargs: {"success": True, "test_code": "def test_ok(): pass"})
    result = service_code_assist.generate_tests_for_diff(services, "fixture", diff="+change")
    assert result["success"] and result["complete"]
    assert result["analysis_degraded"]
    assert result["test_skeleton"] == "def test_ok(): pass"
