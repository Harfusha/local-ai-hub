from types import SimpleNamespace

from local_ai_hub.features import FeatureSet, project_runtime_capabilities


def test_readiness_probe_failure_does_not_break_status():
    def failed_probe():
        raise RuntimeError("private backend details")

    status = project_runtime_capabilities(
        FeatureSet({}).capability_status(),
        SimpleNamespace(is_enabled=lambda: True, is_loaded=failed_probe),
    )["reranking"]
    assert status["available"] is True
    assert status["provider_readiness"] == "unknown"
    assert "private backend details" not in repr(status)


def test_enablement_probe_failure_is_unknown_not_disabled():
    def failed_probe():
        raise RuntimeError("private backend details")

    status = project_runtime_capabilities(
        FeatureSet({}).capability_status(), SimpleNamespace(is_enabled=failed_probe),
    )["reranking"]
    assert status["available"] is False
    assert status["operational_state"] == "runtime_not_ready"
    assert status["provider_readiness"] == "unknown"
    assert status["reason"] == "reranker_probe_failed"
    assert "private backend details" not in repr(status)
