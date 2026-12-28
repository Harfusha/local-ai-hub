from types import SimpleNamespace

from local_ai_hub.app_status import _status_capability_projections
from local_ai_hub import model_capability_matrix


def test_status_cache_ignores_derived_projections_but_tracks_inputs(tmp_path, monkeypatch):
    owner = SimpleNamespace(config={
        "server": {"state_dir": str(tmp_path)}, "models": {"general": "first"},
        "_execution_manifest": {"derived": [1]}, "_assist_manifest": {},
    })
    calls = []
    monkeypatch.setattr(model_capability_matrix, "load_capability_evidence", lambda _config, *, captured_bytes: {})

    def projections(config, *, evidence):
        calls.append(config["models"]["general"])
        return {"model": calls[-1]}, {}

    monkeypatch.setattr(model_capability_matrix, "load_capability_projections", projections)
    assert _status_capability_projections(owner, light=False)[0]["model"] == "first"
    owner.config["_execution_manifest"]["derived"].append(2)
    owner.config["_assist_manifest"] = {"updated": True}
    assert _status_capability_projections(owner, light=True)[0]["model"] == "first"
    owner.config["models"]["general"] = "second"
    assert _status_capability_projections(owner, light=False)[0]["model"] == "second"
    assert calls == ["first", "second"]
