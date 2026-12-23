from local_ai_hub.features import FeatureSet


def test_service_construction_reuses_loaded_execution_snapshot(monkeypatch):
    import pytest
    from local_ai_hub import model_capability_matrix, services

    snapshot = {"generation_id": "existing"}
    config = {"_execution_manifest": snapshot, "_capability_evidence_path": "synthetic.json"}
    monkeypatch.setattr(model_capability_matrix, "load_execution_manifest",
                        lambda _config: pytest.fail("duplicate manifest resolution"))

    def stop_after_snapshot(**_kwargs):
        raise RuntimeError("initialization boundary")

    monkeypatch.setattr(services, "RuffDaemonPool", stop_after_snapshot)
    with pytest.raises(RuntimeError, match="initialization boundary"):
        services.LocalAIServices(config, None, None, None, None, None, None, repo_state=object())
    assert config["_execution_manifest"] is snapshot


def test_feature_snapshot_reused_until_explicit_refresh(monkeypatch):
    from local_ai_hub import model_capability_matrix

    old = {"generation_id": "old"}
    new = {"generation_id": "new"}
    config = {"_assist_evidence_path": "synthetic.json", "_execution_manifest": old}
    calls = []

    def load(cfg, *, evidence):
        calls.append(cfg)
        return new

    monkeypatch.setattr(model_capability_matrix, "load_execution_manifest", load)
    assert FeatureSet.from_config(config).capability_generation == "old"
    assert not calls
    assert FeatureSet.from_config(config, refresh_execution_manifest=True).capability_generation == "new"
    assert len(calls) == 1
    assert config["_execution_manifest"] is old

def test_capability_projections_preserve_distinct_contracts(monkeypatch):
    from local_ai_hub import model_capability_matrix as matrix

    evidence = {"schema_version": matrix.SCHEMA_VERSION}
    execution = {"generation_id": "execution"}
    assist = {"generation_id": "bounded-assist"}
    calls = []

    def read(_config):
        calls.append("read")
        return evidence

    def load_execution(_config, *, evidence):
        calls.append(("execution", evidence))
        return execution

    def load_assist(_config, *, evidence):
        calls.append(("assist", evidence))
        return assist

    monkeypatch.setattr(matrix, "load_capability_evidence", read)
    monkeypatch.setattr(matrix, "load_execution_manifest", load_execution)
    monkeypatch.setattr(matrix, "load_assist_manifest", load_assist)
    full, bounded = matrix.load_capability_projections({})
    assert full is execution and bounded is assist
    assert calls == ["read", ("execution", evidence), ("assist", evidence)]
    calls.clear()
    features = FeatureSet.from_config({"_assist_evidence_path": "synthetic.json"})
    assert features.capability_generation == "execution"
    assert calls == ["read", ("execution", evidence), ("assist", evidence)]
