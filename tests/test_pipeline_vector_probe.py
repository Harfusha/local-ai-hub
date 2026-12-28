import pytest

from tools.pipeline_vector_probe import make_vector_store, verify_vectors
from tools.pipeline_performance_probe import run_probe


@pytest.fixture(autouse=True)
def stable_probe_headroom(monkeypatch):
    from types import SimpleNamespace
    from tools import pipeline_performance_probe as probe

    # These tests cover the real SQLite/vector path, independently of host load.
    monkeypatch.setattr(probe, "_system_commit_headroom", lambda: {
        "status": "available", "headroom_bytes": 16 * 1024**3,
    })
    monkeypatch.setattr(probe.psutil, "virtual_memory",
                        lambda: SimpleNamespace(available=16 * 1024**3))


def test_probe_overrides_low_default_inventory_cap(monkeypatch):
    from tools import pipeline_performance_probe as probe

    real_tools = probe.RepositoryTools
    observed = []

    def low_default_tools(config):
        search = config.setdefault("search", {})
        observed.append(search.get("max_files"))
        search.setdefault("max_files", 1)
        return real_tools(config)

    monkeypatch.setattr(probe, "RepositoryTools", low_default_tools)
    result = probe.run_probe(2, timeout=30)
    assert observed == [3]
    assert result["success"], result
    for phase in ("cold", "warm"):
        assert result["phases"][phase]["rag_chunked_files"] == 2


def test_synthetic_vectors_persist_and_warm_index_reuses(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    for i in range(4):
        (root / f"module_{i}.py").write_text(f"def symbol_{i}():\n    return {i}\n", encoding="utf-8")
    store, encoder = make_vector_store({"server": {"state_dir": str(tmp_path / "state")},
                                        "features": {}, "rag": {}})
    workspace = store.workspace_id(str(root))
    cold = store.index(str(root), workspace=workspace)
    assert cold["success"], cold
    calls = encoder.calls
    warm = store.index(str(root), workspace=workspace)
    assert warm["success"] and encoder.calls == calls, warm
    evidence = verify_vectors(store, encoder, workspace, 4)
    assert evidence["embedded_chunks"] == 4
    assert evidence["top1_hits"] == evidence["sampled_queries"] == 3


def test_synthetic_encoder_rejects_unknown_input():
    from tools.pipeline_vector_probe import SyntheticSymbolEmbeddings

    assert not SyntheticSymbolEmbeddings().embed(["no fixture symbol"])["success"]


def test_guarded_pipeline_opt_in_vectors(monkeypatch):
    from itertools import chain, repeat
    from tools import pipeline_performance_probe as probe

    headrooms = chain([8 * 1024**3], repeat(16 * 1024**3))
    monkeypatch.setattr(probe, "_system_commit_headroom", lambda: {
        "status": "available", "headroom_bytes": next(headrooms),
    })
    result = run_probe(2, timeout=30, synthetic_vectors=True)
    assert result["success"], result
    assert result["synthetic_vectors"] is True
    resources = result["resources"]
    assert resources["sample_count"] > 1
    assert resources["sampled_max_rss_bytes"] >= resources["rss_bytes"]
    assert resources["sampled_min_available_bytes"] <= resources["available_bytes"]
    assert resources["sampled_min_commit_headroom_bytes"] == 8 * 1024**3
    assert resources["system_commit"]["headroom_bytes"] == 16 * 1024**3
    for phase in ("cold", "warm"):
        metrics = result["phases"][phase]["step_metrics"]
        assert sum(item["attempts"] for item in metrics.values()) == result["phases"][phase]["steps"]
        assert all(item["total_seconds"] >= item["max_seconds"] >= 0 for item in metrics.values())
        evidence = result["phases"][phase]["synthetic_vectors"]
        assert evidence["embedded_chunks"] == evidence["indexed_paths"] == 2
        assert evidence["top1_hits"] == evidence["sampled_queries"] == 2
    assert result["phases"]["cold"]["synthetic_vectors"]["texts_embedded"] == result["phases"]["warm"]["synthetic_vectors"]["texts_embedded"]


def test_probe_records_failed_step_timing(monkeypatch):
    from tools import pipeline_performance_probe as probe

    def fail_step(self, row):
        raise RuntimeError("synthetic step failure")

    monkeypatch.setattr(probe.ProjectPreprocessor, "_step", fail_step)
    result = probe.run_probe(1, timeout=30)
    assert result["success"] is False
    assert result["error"]["message"] == "synthetic step failure"
    assert sum(item["attempts"] for item in result["partial"]["step_metrics"].values()) == 1


def test_cli_rejects_changed_candidate(monkeypatch, capsys):
    from tools import pipeline_performance_probe as probe
    import json

    identities = iter([{"revision": "before"}, {"revision": "after"}])
    monkeypatch.setattr(probe, "candidate_identity", lambda _: next(identities))
    monkeypatch.setattr(probe, "run_probe", lambda *args, **kwargs: {"success": True})
    monkeypatch.setattr(probe.sys, "argv", ["probe", "--files", "2", "--synthetic-vectors"])
    assert probe.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["candidate_unchanged"] is False and result["success"] is False
