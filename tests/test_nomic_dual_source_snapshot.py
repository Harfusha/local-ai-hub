"""Verify exact original and indexed standalone payloads independently."""
from contextlib import closing
import hashlib
import sqlite3

import pytest

from local_ai_hub.cache import stable_hash
from local_ai_hub.rag_chunking import _fragment_hash
from local_ai_hub.rag_index import RAGIndexMixin
from local_ai_hub.rag_workspaces import _write_original_document_source
from tests.test_nomic_cuda_cutover import (
    CANDIDATE, LEGACY, SPACE, UNIT, WORKSPACE, _cpu_route, _db, _route,
)
from tools.nomic_shadow_coverage import _verify_connections


KEY = (WORKSPACE, "manual:note")
RAW = "  original standalone body\n"
INDEXED = "Title: note\nContent:\noriginal standalone body"


def _install(old, new, device, root_digest="f" * 64):
    for con in (old, new):
        for table in ("chunks", "rag_documents", "project_file_owners", "files"):
            con.execute(f"DELETE FROM {table}")
        _write_original_document_source(
            con, root_path_sha256=root_digest, workspace=WORKSPACE, path=KEY[1],
            raw_content=RAW, indexed_input=INDEXED, title="note", metadata_json="{}")
    receipt = old.execute("SELECT * FROM rag_original_sources").fetchone()
    # Copy the exact same source generation and timestamp into the candidate.
    new.execute("DELETE FROM rag_original_sources")
    new.execute("INSERT INTO rag_original_sources VALUES(" + ",".join("?" for _ in receipt) + ")", receipt)
    source_id, generation, raw_sha, input_sha, size, updated = old.execute(
        """SELECT source_id,generation,raw_content_sha256,indexed_input_sha256,
                  content_bytes,updated_at_ns FROM rag_original_sources"""
    ).fetchone()
    source_hash = hashlib.sha1(INDEXED.encode(), usedforsecurity=False).hexdigest()
    route = _cpu_route if device == "cpu" else _route
    for con, route_id in ((old, "legacy-route"), (new, RAGIndexMixin._document_route_id(route("en")))):
        con.execute("INSERT INTO files VALUES(?,?,?,?,?,?,?)", (
            WORKSPACE, KEY[1], stable_hash({"content_hash": source_hash, "language": "en",
                                            "route_id": route_id}),
            source_hash, "en", route_id, 1))
        con.execute("INSERT INTO rag_documents VALUES(?,?,?,?,?)",
                    (WORKSPACE, KEY[1], source_hash, "en", route_id))
        con.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?)", (
            WORKSPACE, KEY[1], 0, _fragment_hash(INDEXED), INDEXED, SPACE, UNIT))
    new.execute("""CREATE TABLE nomic_shadow_final_source_map(
        candidate_workspace TEXT,candidate_path TEXT,original_workspace TEXT,root_path_sha256 TEXT,
        source_id TEXT,generation INTEGER,raw_content_sha256 TEXT,indexed_input_sha256 TEXT,
        content_bytes INTEGER,updated_at_ns INTEGER,candidate_content_hash TEXT)""")
    new.execute("INSERT INTO nomic_shadow_final_source_map VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (WORKSPACE, KEY[1], WORKSPACE, root_digest, source_id, generation, raw_sha,
                 input_sha, size, updated, input_sha))
    old.commit()
    new.commit()
    return route


def _verify(old, new, route, indexed, original):
    return _verify_connections(
        old, new, legacy_fingerprint=LEGACY, candidate_fingerprint=CANDIDATE,
        space=SPACE, document_route=route, source_snapshot=indexed,
        standalone_snapshot=original, candidate_config={})


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_dual_snapshot_matches_exact_raw_and_indexed_payload(device):
    with closing(_db(False, device)) as old, closing(_db(True, device)) as new:
        route = _install(old, new, device)
        report = _verify(old, new, route, {KEY: INDEXED}, {KEY: RAW})
        assert report["standalone_source_inventory"]["payload_status"] == "matched"
        assert report["standalone_candidate_coverage"]["status"] == "verified"
        assert report["source_chunks_verified"] is True
        assert report["activation_allowed"] is False


@pytest.mark.parametrize("wrong_root", [True, False])
def test_public_snapshot_verification_binds_both_read_only_databases(tmp_path, monkeypatch, wrong_root):
    from local_ai_hub.nomic_shadow_finalizer import _root_digest
    from tools import nomic_shadow_coverage as coverage

    root = tmp_path.resolve() / "project"
    root.mkdir()
    legacy = {"server": {"state_dir": str(tmp_path)}}
    proposed = {**legacy, "candidate": True}
    paths = (tmp_path / "rag.sqlite3", tmp_path / coverage.nomic_cpu_index_filename(CANDIDATE))
    with closing(_db(False, "cpu")) as old, closing(_db(True, "cpu")) as new:
        _install(old, new, "cpu", "a" * 64 if wrong_root else _root_digest(root))
        for db, path in zip((old, new), paths):
            db.execute("UPDATE rag_meta SET value=? WHERE key=?", (
                RAGIndexMixin._project_root_identity(root), RAGIndexMixin._workspace_root_identity_key(WORKSPACE)))
            db.commit()
            with closing(sqlite3.connect(path)) as writer:
                db.backup(writer)

    monkeypatch.setattr(coverage, "nomic_cpu_retrieval_declared", lambda cfg: cfg is proposed)
    monkeypatch.setattr(coverage, "rag_index_fingerprint", lambda cfg: CANDIDATE if cfg is proposed else LEGACY)
    monkeypatch.setattr(coverage, "nomic_cpu_retrieval_space_id", lambda cfg: SPACE)
    monkeypatch.setattr(coverage, "qualified_nomic_retrieval_route",
                        lambda cfg, *, operation, language: _cpu_route(language))
    before = [p.read_bytes() for p in paths]

    def verify(raw):
        return coverage.verify_nomic_shadow_coverage(
            legacy, proposed, source_snapshot={KEY: INDEXED}, standalone_snapshot=raw,
            workspace_roots={WORKSPACE: str(root)})

    indexed_only = verify(None)
    assert indexed_only["source_chunks_verified"] is True
    assert indexed_only["standalone_source_inventory"]["payload_status"] == "not_supplied"
    assert indexed_only["standalone_candidate_coverage"]["status"] == "unknown_source_payload_not_reverified"
    if wrong_root:
        with pytest.raises(ValueError, match="original source"):
            verify({KEY: RAW.encode()})
    else:
        report = verify({KEY: RAW.encode()})
        assert report["standalone_candidate_coverage"]["status"] == "verified"
        assert report["activation_allowed"] is report["retrieval_quality_verified"] is False
        with pytest.raises(ValueError):
            verify({KEY: RAW.strip()})

        # Quiescent full project scans can replay the indexed form directly
        # from retained metadata and independently supplied original bytes.
        def scan():
            return coverage.verify_nomic_shadow_coverage(
                legacy, proposed, standalone_snapshot={KEY: RAW.encode()},
                workspace_roots={WORKSPACE: str(root)}, scan_full_projects=True)

        scanned = scan()
        assert scanned["full_scan_project_files"] == 0
        assert scanned["standalone_source_inventory"]["payload_status"] == "matched"
        assert scanned["standalone_candidate_coverage"]["status"] == "verified"
        assert scanned["activation_allowed"] is False
    assert [p.read_bytes() for p in paths] == before

    if not wrong_root:
        # Even a self-consistent fragment hash cannot replace the original
        # partition. Corrupt the disposable candidate after the read-only check.
        replacement = "unrelated fragment"
        with closing(sqlite3.connect(paths[1])) as db:
            db.execute("UPDATE chunks SET text=?,content_hash=?", (replacement, _fragment_hash(replacement)))
            db.commit()
        with pytest.raises(ValueError, match="source"):
            scan()


@pytest.mark.parametrize("fault", ["missing", "extra", "whitespace", "indexed", "candidate_raw"])
def test_dual_snapshot_rejects_mismatched_evidence(fault):
    with closing(_db(False)) as old, closing(_db(True)) as new:
        route = _install(old, new, "cuda:0")
        indexed, original = {KEY: INDEXED}, {KEY: RAW}
        if fault == "missing":
            del original[KEY]
        elif fault == "extra":
            original[(WORKSPACE, "unexpected")] = "extra"
        elif fault == "whitespace":
            original[KEY] = RAW.strip()
        elif fault == "indexed":
            indexed[KEY] = RAW
        else:
            new.execute("UPDATE rag_original_sources SET raw_content=? WHERE workspace=? AND path=?",
                        ("changed candidate payload", *KEY))
        with pytest.raises(ValueError):
            _verify(old, new, route, indexed, original)
