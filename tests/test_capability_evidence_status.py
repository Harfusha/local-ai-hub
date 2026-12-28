from local_ai_hub.features import FeatureSet


def test_historical_evaluation_does_not_report_current_availability():
    features = FeatureSet({"models": {"general": "test-model"}})
    features.semantic_capability = {"state": "red", "reason": "evaluation_failed"}
    features.semantic_qualified_actions = ()
    features.execution_manifest = {}
    status = features.capability_status()["semantic_analysis"]
    assert status["available"] is True
    assert status["state"] == "red"
    assert status["reason"] is None
    assert status["evidence_reason"] == "evaluation_failed"
    assert status["provider_readiness"] == "not_checked"


def test_historical_green_does_not_prove_current_provider_readiness():
    features = FeatureSet({"models": {"general": "test-model"}})
    features.semantic_capability = {"state": "green"}
    features.semantic_qualified_actions = ("local_ai_repo:delegate",)
    features.execution_manifest = {}
    status = features.capability_status()["semantic_analysis"]
    assert status["available"] is True
    assert status["state"] == "green"
    assert status["provider_readiness"] == "not_checked"


def test_runtime_reranker_projection_keeps_config_and_readiness_distinct():
    from types import SimpleNamespace
    from local_ai_hub.features import project_runtime_capabilities

    def project(backend, enabled=True):
        fs = FeatureSet({})
        fs.reranking_enabled = enabled
        return project_runtime_capabilities(fs.capability_status(), backend)["reranking"]

    missing = project(None)
    assert missing["available"] is False
    assert missing["operational_state"] == "backend_unavailable"
    assert missing["provider_readiness"] == "unavailable"
    backend = SimpleNamespace(is_enabled=lambda: True, is_loaded=lambda: True)
    ready = project(backend)
    assert ready["available"] is True
    assert ready["provider_readiness"] == "loaded"
    disabled = project(backend, enabled=False)
    assert disabled["available"] is False
    assert disabled["operational_state"] == "feature_disabled"


def test_capabilities_returns_runtime_reranker_projection(monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub.app_runtime import AppRuntimeMixin
    import local_ai_hub.model_capability_matrix as matrix
    import local_ai_hub.execution_admission as admission

    manifest = {"generation_id": "test", "tasks": {}}
    monkeypatch.setattr(matrix, "load_capability_projections", lambda config, **_kwargs: (manifest, {}))
    monkeypatch.setattr(admission, "capability_snapshot", lambda config, manifest: {})
    from local_ai_hub.features import FeatureSet
    fs = FeatureSet({})
    fs.assist_manifest = {"capabilities": {"reranking": {"routes": []}}}
    monkeypatch.setattr(FeatureSet, "from_config", lambda *args, **kwargs: fs)
    app = object.__new__(AppRuntimeMixin)
    app.config = {}
    app.external_tools = SimpleNamespace(status=lambda: {})
    app.reranker = None
    status = app.capabilities()
    assert status["capabilities"]["reranking"]["operational_state"] == "backend_unavailable"
    assert status["model_capabilities"]["capabilities"]["reranking"]["operational_state"] == "backend_unavailable"
    app.reranker = SimpleNamespace(is_enabled=lambda: True, is_loaded=lambda: True)
    assert app.capabilities()["capabilities"]["reranking"]["provider_readiness"] == "loaded"

def test_capabilities_uses_assist_projection_from_same_refresh(monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub.app_runtime import AppRuntimeMixin
    import local_ai_hub.model_capability_matrix as matrix
    import local_ai_hub.execution_admission as admission

    execution = {"generation_id": "new", "tasks": {}}
    assist = {"capabilities": {
        "embedding_retrieval": {"state": "green", "routes": [{"model": "new-embedder"}]},
        "reranking": {"routes": []},
    }}
    calls = []
    monkeypatch.setattr(matrix, "load_capability_projections",
                        lambda config, **_kwargs: calls.append(config) or (execution, assist))
    monkeypatch.setattr(admission, "capability_snapshot", lambda config, manifest: {})
    app = object.__new__(AppRuntimeMixin)
    app.config = {"_assist_manifest": {"capabilities": {}}}
    app.external_tools = SimpleNamespace(status=lambda: {})
    app.reranker = None
    status = app.capabilities()
    assert len(calls) == 1
    assert status["model_capabilities"]["generation_id"] == "new"
    assert status["model_capabilities"]["capabilities"]["embedding_retrieval"]["routes"][0]["model"] == "new-embedder"
    embedding = status["model_capabilities"]["capabilities"]["embedding_retrieval"]
    assert embedding["state"] == status["capabilities"]["embedding_retrieval"]["state"] == "green"
    assert embedding["available"] is True and embedding["reason"] is None
    assert embedding["provider_readiness"] == "not_checked"
    assert app.config["_assist_manifest"] == {"capabilities": {}}


def test_retrieval_and_work_evidence_survives_projection_without_gating_dispatch():
    features = FeatureSet({
        "models": {"fast_code": "fixture"},
        "_hardware": {"profile": "balanced", "inventory_deferred": True},
        "_assist_manifest": {"capabilities": {
            "embedding_retrieval": {"state": "red", "reason": "retrieval_evaluation_failed"},
            "reranking": {"state": "green", "reason": "installed_and_measured"},
        }},
        "_execution_manifest": {"tasks": {
            "bounded_local_work": {"state": "red", "reason": "latency_budget_exceeded"},
        }},
    })
    status = features.capability_status()
    for kind, state, reason in (
        ("embedding_retrieval", "red", "retrieval_evaluation_failed"),
        ("reranking", "green", None),
        ("bounded_local_work", "red", "latency_budget_exceeded"),
    ):
        cell = status[kind]
        assert cell["state"] == state and cell["evidence_reason"] == reason
        assert cell["available"] is True and cell["reason"] is None
        assert cell["provider_readiness"] == "not_checked"


def test_malformed_optional_summary_routes_do_not_disable_search():
    fs = FeatureSet({"models": {"general": "test-model"},
                     "_assist_manifest": {"tasks": {"summarize": {"state": "green", "routes": None}}}})
    assert fs.repository_search_summary_qualified is False
    assert fs.capability_status()["search_summaries"]["available"] is True


def test_retrieval_status_identifies_the_actual_disabled_setting_without_probing_backend():
    from types import SimpleNamespace
    from local_ai_hub.features import project_runtime_capabilities

    def unexpected_probe():
        raise AssertionError("disabled reranker was probed")

    backend = SimpleNamespace(is_enabled=unexpected_probe, is_loaded=unexpected_probe)
    for config, embedding_reason, reranking_reason in (
        ({"features": {"rag": False}}, "rag_disabled", "rag_disabled"),
        ({"features": {"local_models": False}}, "local_models_disabled", "local_models_disabled"),
        ({"features": {"reranker": False}}, None, "reranker_disabled"),
        ({"models": {"embedding": "", "reranker": ""}}, "embedding_model_unconfigured", "reranker_model_unconfigured"),
    ):
        status = project_runtime_capabilities(FeatureSet(config).capability_status(), backend)
        assert status["embedding_retrieval"]["reason"] == embedding_reason
        assert status["embedding_retrieval"]["available"] is (embedding_reason is None)
        assert status["reranking"]["reason"] == reranking_reason
        assert status["reranking"]["available"] is False
        assert status["reranking"]["provider_readiness"] == "disabled"


def test_incomplete_evaluation_lists_leave_capabilities_usable(monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub.app_runtime import AppRuntimeMixin
    import local_ai_hub.app_status as app_status

    tasks = {"summarize": {"state": "grey", "reason": "unavailable", "routes": None}}
    execution = {"generation_id": "test", "schema_version": 2, "profile": "cpu",
                 "tasks": tasks, "available_kinds": []}
    assist = {"tasks": tasks, "capabilities": {
        "embedding_retrieval": {"routes": None}, "reranking": {"routes": [None]},
    }}
    monkeypatch.setattr(app_status, "_status_capability_projections",
                        lambda *_a, **_kw: (execution, assist, "test"))
    app = object.__new__(AppRuntimeMixin)
    app.config = {}
    app.reranker = SimpleNamespace(is_enabled=lambda: True)
    app.external_tools = SimpleNamespace(status=lambda: {})
    status = app.capabilities()
    for kind in ("embedding_retrieval", "reranking"):
        cell = status["model_capabilities"]["capabilities"][kind]
        assert cell["available"] is True and cell["routes"] == []
        assert cell["state"] == "grey"
    assert status["model_capabilities"]["tasks"]["summarize"]["routes"] == []
    assert status["execution_capabilities"]["tasks"]["summarize"]["route_count"] == 0
    assert tasks["summarize"]["routes"] is None


def test_status_refreshes_same_size_evidence_with_restored_mtime(tmp_path, monkeypatch):
    import os
    from types import SimpleNamespace
    from local_ai_hub import app_status, model_capability_matrix as matrix

    evidence = tmp_path / "evidence.json"
    evidence.write_text("first", encoding="utf-8")
    monkeypatch.setattr(matrix, "capability_evidence_path", lambda config: evidence)
    monkeypatch.setattr(matrix, "load_capability_evidence", lambda config, *, captured_bytes: {})
    monkeypatch.setattr(matrix, "load_capability_projections",
                        lambda config, **kw: ({"value": evidence.read_text(encoding="utf-8")}, {}))
    owner = SimpleNamespace(config={})
    assert app_status._status_capability_projections(owner, light=False)[0]["value"] == "first"
    stamp = evidence.stat()
    evidence.write_text("other", encoding="utf-8")
    os.utime(evidence, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert app_status._status_capability_projections(owner, light=False)[0]["value"] == "other"


def test_status_does_not_cache_when_change_identity_unavailable(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import app_status, model_capability_matrix as matrix, model_file_identity

    evidence = tmp_path / "evidence.json"
    evidence.write_text("test", encoding="utf-8")
    monkeypatch.setattr(matrix, "capability_evidence_path", lambda config: evidence)
    monkeypatch.setattr(matrix, "load_capability_evidence", lambda config, *, captured_bytes: {})
    calls = []
    monkeypatch.setattr(matrix, "load_capability_projections",
                        lambda config, **kw: (calls.append(True) or {}, {}))
    def unavailable(path):
        raise OSError("change identity unavailable")
    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", unavailable)
    owner = SimpleNamespace(config={})
    app_status._status_capability_projections(owner, light=False)
    app_status._status_capability_projections(owner, light=False)
    assert len(calls) == 2
