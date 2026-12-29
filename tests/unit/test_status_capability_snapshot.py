from types import SimpleNamespace

from local_ai_hub.app_status import _status_capability_projections
from local_ai_hub import model_capability_matrix as matrix


def test_light_status_reuses_snapshot_until_evidence_or_config_changes(tmp_path, monkeypatch):
    evidence = tmp_path / "model-capability-evidence.json"
    evidence.write_text("first", encoding="utf-8")
    owner = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}, "models": {"fast": "a"}})
    calls = []

    def load(config, *, evidence):
        calls.append(1)
        return {"generation": len(calls)}, {"generation": len(calls)}

    monkeypatch.setattr(matrix, "load_capability_projections", load)
    first = _status_capability_projections(owner, light=True)
    assert first[2] == "refreshed"
    assert _status_capability_projections(owner, light=True)[2] == "loaded_snapshot"
    assert len(calls) == 1
    evidence.write_text("second snapshot", encoding="utf-8")
    assert _status_capability_projections(owner, light=True)[0]["generation"] == 2
    owner.config["models"]["fast"] = "b"
    assert _status_capability_projections(owner, light=True)[0]["generation"] == 3
    assert _status_capability_projections(owner, light=False)[0]["generation"] == 3
    assert _status_capability_projections(owner, light=True)[0]["generation"] == 3
    evidence.write_text("third snapshot changed", encoding="utf-8")
    assert _status_capability_projections(owner, light=False)[0]["generation"] == 4
    assert _status_capability_projections(owner, light=False)[2] == "loaded_snapshot"


def test_light_status_respects_provided_snapshot(monkeypatch):
    owner = SimpleNamespace(config={"_execution_manifest": {"generation": 1}, "_assist_manifest": {}})

    def unexpected(_config):
        raise AssertionError("unexpected evidence refresh")

    monkeypatch.setattr(matrix, "load_capability_projections", unexpected)
    assert _status_capability_projections(owner, light=True) == ({"generation": 1}, {}, "loaded_snapshot")


def test_light_status_refreshes_when_evidence_expires(monkeypatch):
    import time
    from datetime import datetime, timezone

    clock = [1000.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    expiry = datetime.fromtimestamp(1001, timezone.utc).isoformat()
    evidence = {"qualifications": [{"valid_until": expiry}]}
    monkeypatch.setattr(matrix, "load_capability_evidence", lambda _config, *, captured_bytes: evidence)
    calls = []

    def load(_config, *, evidence):
        calls.append(1)
        return {"generation": len(calls)}, {}

    monkeypatch.setattr(matrix, "load_capability_projections", load)
    owner = SimpleNamespace(config={})
    assert _status_capability_projections(owner, light=True)[0]["generation"] == 1
    assert _status_capability_projections(owner, light=True)[0]["generation"] == 1
    clock[0] = 1002.0
    assert _status_capability_projections(owner, light=True)[0]["generation"] == 2


def test_reranking_status_tracks_search_mode_without_evaluation_evidence():
    from local_ai_hub.execution_admission import capability_snapshot

    config = {
        "features": {"rag": True, "local_models": True, "reranker": True},
        "models": {"embedding": "embed", "reranker": "rank"},
    }
    enabled = capability_snapshot(config)
    assert "reranking" in enabled["available_kinds"]
    assert enabled["tasks"]["reranking"]["configured"] is True
    assert enabled["tasks"]["reranking"]["quality"] == "unknown"
    assert enabled["provider_readiness"] == "not_checked"

    config["features"]["reranker"] = False
    disabled = capability_snapshot(config)
    assert "reranking" not in disabled["available_kinds"]
    assert disabled["tasks"]["reranking"]["configured"] is False


def test_loaded_status_tracks_evidence_changes_and_expiry(tmp_path, monkeypatch):
    import time
    from datetime import datetime, timezone

    clock = [1000.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    path = tmp_path / "model-capability-evidence.json"
    path.write_text("first", encoding="utf-8")
    owner = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)},
                                    "_execution_manifest": {"generation": 0}})
    evidence = {"qualifications": [{"valid_until": datetime.fromtimestamp(1001, timezone.utc).isoformat()}]}
    monkeypatch.setattr(matrix, "load_capability_evidence", lambda _config, *, captured_bytes: evidence)
    calls = []

    def load(_config, *, evidence):
        calls.append(1)
        return {"generation": len(calls)}, {}

    monkeypatch.setattr(matrix, "load_capability_projections", load)
    assert _status_capability_projections(owner, light=True)[0]["generation"] == 1
    assert _status_capability_projections(owner, light=False)[0]["generation"] == 1
    path.write_text("changed evidence", encoding="utf-8")
    assert _status_capability_projections(owner, light=True)[0]["generation"] == 2
    clock[0] = 1002.0
    assert _status_capability_projections(owner, light=False)[0]["generation"] == 3


def test_capabilities_and_status_share_evidence_snapshot(tmp_path, monkeypatch):
    from local_ai_hub.app_runtime import AppRuntimeMixin

    owner = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}})
    owner.external_tools = SimpleNamespace(status=lambda: {})
    calls = []
    monkeypatch.setattr(matrix, "load_capability_evidence", lambda config, *, captured_bytes: calls.append(config) or {})
    first = AppRuntimeMixin.capabilities(owner)
    second = AppRuntimeMixin.capabilities(owner)
    assert first["capability_generation"] == second["capability_generation"]
    assert _status_capability_projections(owner, light=False)[2] == "loaded_snapshot"
    assert len(calls) == 1
