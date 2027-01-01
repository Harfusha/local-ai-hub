"""Disposable storage delegation tests. No runtime, real state or model access."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from local_ai_hub import nomic_shadow_finalizer as finalizer
from local_ai_hub import nomic_shadow_producer as producer
from tests.test_nomic_shadow_finalizer import _SourceStore, _owner_identity
from tests.test_nomic_shadow_producer import Owner, SourceStore, _snapshot


@pytest.mark.parametrize("directory, decoy", [
    ("project#draft", "project"), ("project%23draft", "project#draft"),
])
def test_identity_check_uses_literal_stage_path(tmp_path, directory, decoy):
    stage = tmp_path / directory / "candidate.sqlite3"
    other = tmp_path / decoy
    if "%" in directory:
        other = other / stage.name
    expected = {"id": "expected"}
    for path, identity in ((stage, {"id": "wrong"}), (other, expected)):
        path.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(path)) as con:
            assert con.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
            con.execute("CREATE TABLE rag_meta(key TEXT, value TEXT)")
            con.execute("INSERT INTO rag_meta VALUES (?, ?)",
                        (producer._IDENTITY_META_KEY, json.dumps(identity)))
            con.commit()
    with pytest.raises(RuntimeError, match="identity mismatch"):
        producer._assert_db_identity(stage, expected)
    with closing(sqlite3.connect(other)) as con:
        assert con.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    producer._assert_db_identity(stage, {"id": "wrong"})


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


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal"])
@pytest.mark.parametrize("during_scan", [False, True])
def test_direct_candidate_never_publishes_over_an_occupied_sqlite_family(tmp_path, suffix, during_scan):
    from tests.test_nomic_shadow_producer import _run

    receipt, snapshot = _snapshot("synthetic original")
    reference = _run(tmp_path / "reference", SourceStore(receipt, snapshot), receipt)
    assert reference["success"], reference
    state = tmp_path / "target"
    final = state / Path(reference["index_path"]).relative_to(tmp_path / "reference")
    final.parent.mkdir(parents=True)
    occupied = final.with_name(final.name + suffix)
    if not during_scan:
        occupied.write_bytes(b"other owner")
    scanned = []

    def on_index():
        scanned.append(True)
        if during_scan:
            occupied.write_bytes(b"other owner")

    result = _run(state, SourceStore(receipt, snapshot), receipt, on_index=on_index)
    assert result["success"] is False
    assert result["production_authorized"] is False
    assert occupied.read_bytes() == b"other owner"
    if suffix:
        assert not final.exists()
    assert not list(final.parent.glob(".staging/*"))
    assert scanned == ([True] if during_scan else [])
