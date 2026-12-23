from local_ai_hub.features import FeatureSet
from local_ai_hub import model_capability_matrix as matrix


def test_feature_views_share_one_evidence_snapshot(monkeypatch, tmp_path):
    evidence = {"schema_version": matrix.SCHEMA_VERSION}
    reads = []
    views = []

    def read(cfg):
        reads.append(cfg)
        return evidence

    def execution(cfg, *, evidence):
        views.append(("execution", evidence))
        return {}

    def assist(cfg, *, evidence):
        views.append(("assist", evidence))
        return {}

    monkeypatch.setattr(matrix, "load_capability_evidence", read)
    monkeypatch.setattr(matrix, "load_execution_manifest", execution)
    monkeypatch.setattr(matrix, "load_assist_manifest", assist)
    FeatureSet.from_config({"_assist_evidence_path": str(tmp_path / "evidence.json")})
    assert len(reads) == 1
    assert [name for name, _ in views] == ["execution", "assist"]
    assert all(snapshot is evidence for _, snapshot in views)


def test_feature_views_reuse_explicit_manifests(monkeypatch):
    def unexpected(_cfg):
        raise AssertionError("unexpected evidence read")

    monkeypatch.setattr(matrix, "load_capability_evidence", unexpected)
    FeatureSet.from_config({"_assist_evidence_path": "unused", "_assist_manifest": {},
                            "_execution_manifest": {}})
