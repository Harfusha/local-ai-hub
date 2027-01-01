"""Disposable storage delegation tests. No runtime, real state or model access."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import nomic_shadow_finalizer as finalizer
from local_ai_hub import nomic_shadow_producer as producer
from tests.test_nomic_shadow_finalizer import _SourceStore, _owner_identity
from tests.test_nomic_shadow_producer import Owner, SourceStore, _snapshot


def test_storage_without_stage_support_cannot_open_retained_path(tmp_path, monkeypatch):
    attempted = []

    def legacy_init(self, config, services):
        self.config = config
        self.db_path = Path(config["server"]["state_dir"]) / "rag.sqlite3"
        attempted.append(self.db_path)

    monkeypatch.setattr(producer.RAGStore, "__init__", legacy_init)
    stage = tmp_path / "rag-nomic-shadow" / "cpu" / ".staging" / ("final-" + "0" * 32 + ".sqlite3")
    stage.parent.mkdir(parents=True)
    stage.touch()
    config = {"server": {"state_dir": str(tmp_path)}, "nomic_candidate_shadow": {
        "identity": _owner_identity(), "staging_db_path": str(stage),
        "candidate_only": True, "production_authorized": False}}
    with pytest.raises(RuntimeError, match="staging path"):
        producer._CandidateRAGStore(config, services=object())
    assert attempted == []


def test_occupied_materialization_directory_survives_failed_candidate(tmp_path, monkeypatch):
    stage_dir = tmp_path / "rag-nomic-shadow" / "cpu" / ".staging"
    occupied = stage_dir / ("source-" + "b" * 32)
    occupied.mkdir(parents=True)
    marker = occupied / "other.txt"
    marker.write_bytes(b"other owner")
    monkeypatch.setattr(producer, "secrets", SimpleNamespace(token_hex=lambda n: "b" * (2 * n)))
    receipt, snapshot = _snapshot("synthetic original")
    result = producer.produce_nomic_shadow_index(
        {"server": {"state_dir": str(tmp_path)}, "models": {}, "rag": {}},
        SourceStore(receipt, snapshot), [receipt], owner=Owner(), deadline=123.0,
        store_factory=lambda *a, **k: pytest.fail("occupied directory used"))
    assert result["success"] is False
    assert marker.read_bytes() == b"other owner"
    assert list(stage_dir.iterdir()) == [occupied]


@pytest.mark.parametrize("final", [False, True])
@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal"])
def test_failed_stage_never_reuses_or_cleans_foreign_files(tmp_path, monkeypatch, final, suffix):
    stage_dir = tmp_path / "rag-nomic-shadow" / "cpu" / ".staging"
    stage_dir.mkdir(parents=True)
    name = ("final-" if final else "") + "a" * 32 + ".sqlite3"
    other = stage_dir / (name + suffix)
    other.write_bytes(b"other owner")
    # Pin only this producer's candidate name, never the global random source.
    fixed = SimpleNamespace(token_hex=lambda n: "a" * (2 * n))
    monkeypatch.setattr(producer, "secrets", fixed)
    monkeypatch.setattr(finalizer, "secrets", fixed, raising=False)
    calls = []

    def factory(*args, **kwargs):
        calls.append(True)
        raise AssertionError("an occupied staging namespace cannot be used")

    config = {"server": {"state_dir": str(tmp_path)}, "models": {}, "rag": {}}
    if final:
        root = tmp_path / "repo"
        root.mkdir()
        result = finalizer.build_final_nomic_candidate_index(
            config=config, root=str(root), workspace="default",
            source_store=_SourceStore(tmp_path / "retained.sqlite3", None, workspace="default"),
            source_snapshots=[], owner_identity=_owner_identity(),
            services=object(), store_factory=factory)
    else:
        receipt, snapshot = _snapshot("synthetic original")
        result = producer.produce_nomic_shadow_index(
            config, SourceStore(receipt, snapshot), [receipt],
            owner=Owner(), deadline=123.0, store_factory=factory)
    assert result["success"] is False
    assert other.read_bytes() == b"other owner"
    assert not calls
    assert list(stage_dir.iterdir()) == [other]
