"""Synthetic migration acceptance and empty-Nomic query regression."""
from contextlib import closing
import sqlite3
import struct
import threading

import pytest

from local_ai_hub.cache import stable_hash
from local_ai_hub.rag_chunking import _fragment_hash
from local_ai_hub.rag_index import RAGIndexMixin
from local_ai_hub.rag_constants import RAG_CHUNKER_VERSION
from local_ai_hub.rag_search import RAGSearchMixin
from local_ai_hub.nomic_retrieval_config import nomic_cpu_index_filename
from tools import nomic_shadow_coverage
from tools.nomic_shadow_coverage import _verify_connections, _unit256

LEGACY = "a" * 64
CANDIDATE = "b" * 64
SPACE = "c" * 64
WORKSPACE = "synthetic"
UNIT = struct.pack("<256f", 1.0, *([0.0] * 255))


def _route(language, device="cuda:0"):
    return {"operation": "document", "language": language, "model": "synthetic-exact",
            "backend": "llama_cpp", "device": device, "model_digest": "d" * 64,
            "embedding_space_id": SPACE}


def _cpu_route(language):
    return {**_route(language), "device": "cpu"}


def _db(candidate, device="cuda:0"):
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE files(workspace TEXT,path TEXT,content_hash TEXT,source_hash TEXT,language TEXT,
            route_id TEXT,chunk_count INTEGER,PRIMARY KEY(workspace,path));
        CREATE TABLE chunks(workspace TEXT,path TEXT,chunk_no INTEGER,content_hash TEXT,text TEXT,
            embedding_space TEXT,embedding BLOB,PRIMARY KEY(workspace,path,chunk_no));
        CREATE TABLE rag_documents(workspace TEXT,path TEXT,content_hash TEXT,language TEXT,
            route_id TEXT,PRIMARY KEY(workspace,path));
        CREATE TABLE project_file_owners(workspace TEXT,root TEXT,path TEXT,
            PRIMARY KEY(workspace,root,path));
    """)
    i = RAGIndexMixin
    meta = {
        "index_fingerprint": CANDIDATE if candidate else LEGACY,
        i._workspace_index_generation_key(WORKSPACE): "5",
        i._workspace_publication_key(WORKSPACE): "5:" + "e" * 32,
        i._workspace_root_identity_key(WORKSPACE): "f" * 64,
        i._workspace_embedding_space_key(WORKSPACE): SPACE if candidate else "0" * 64,
        i._workspace_chunker_version_key(WORKSPACE): RAG_CHUNKER_VERSION,
    }
    if not candidate:
        meta["embedding_reset_version"] = "8.0"
    con.executemany("INSERT INTO rag_meta VALUES(?,?)", meta.items())
    route_id = i._document_route_id(_route("en", device)) if candidate else "legacy-route"
    count = 2 if candidate else 1
    con.executemany("INSERT INTO files VALUES(?,?,?,?,?,?,?)", [
        (WORKSPACE, path, stable_hash({"content_hash": source, "language": "en", "route_id": route_id}),
         source, "en", route_id, n)
        for path, source, n in (("a.py", "1" * 40, count), ("manual:note", "2" * 40, 1))
    ])
    con.execute("INSERT INTO project_file_owners VALUES(?,?,?)", (WORKSPACE, "synthetic-root", "a.py"))
    con.execute("INSERT INTO rag_documents VALUES(?,?,?,?,?)",
                (WORKSPACE, "manual:note", "2" * 40, "en", route_id))
    for path, n in (("a.py", count), ("manual:note", 1)):
        for k in range(n):
            text = f"{path} chunk {k}"
            chunk_hash = _fragment_hash(text)
            if path == "a.py":
                chunk_hash = stable_hash({"chunk_hash": chunk_hash, "language": "en", "route_id": route_id})
            con.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?)",
                        (WORKSPACE, path, k, chunk_hash, text, SPACE if candidate else "0" * 64, UNIT))
    con.commit()
    return con


def _check(old, new, route=_route):
    return _verify_connections(old, new, legacy_fingerprint=LEGACY,
        candidate_fingerprint=CANDIDATE, space=SPACE, document_route=route)


def test_same_sources_allow_different_nomic_chunk_counts_no_activation():
    with closing(_db(False)) as old, closing(_db(True)) as new:
        before = (list(old.iterdump()), list(new.iterdump()))
        out = _check(old, new)
        assert out["coverage_verified"] is True and out["activation_allowed"] is False
        assert out["lexical_rows_verified"] is False
        assert out["retrieval_quality_verified"] is False
        assert (out["workspaces"], out["files"], out["legacy_chunks"],
                out["candidate_chunks"], out["qualified_languages"]) == (1, 2, 2, 3, 1)
        assert before == (list(old.iterdump()), list(new.iterdump()))


def test_shadow_coverage_denies_each_actual_incomplete_contract():
    i = RAGIndexMixin
    changes = [
        ("DELETE FROM files WHERE path='a.py'", ()),
        ("UPDATE files SET source_hash=? WHERE path='a.py'", ("9" * 40,)),
        ("UPDATE files SET language='cs' WHERE path='a.py'", ()),
        ("UPDATE files SET chunk_count=0 WHERE path='a.py'", ()),
        ("DELETE FROM chunks WHERE path='a.py' AND chunk_no=1", ()),
        ("UPDATE files SET route_id='wrong' WHERE path='a.py'", ()),
        ("DELETE FROM project_file_owners", ()),
        ("UPDATE rag_documents SET route_id='wrong'", ()),
        ("UPDATE rag_documents SET content_hash=?", ("9" * 40,)),
        ("UPDATE chunks SET embedding_space='legacy'", ()),
        ("UPDATE chunks SET embedding=?", (bytes(1024),)),
        ("UPDATE chunks SET embedding=?", (bytes(1020),)),
        ("INSERT INTO chunks SELECT workspace,'orphan',0,content_hash,text,embedding_space,embedding FROM chunks LIMIT 1", ()),
        ("DELETE FROM rag_meta WHERE key=?", (i._workspace_publication_key(WORKSPACE),)),
        ("UPDATE rag_meta SET value='4:wrong' WHERE key=?", (i._workspace_publication_key(WORKSPACE),)),
        ("INSERT INTO rag_meta VALUES(?,?)", (i._workspace_read_uncertainty_key(WORKSPACE), '["a.py"]')),
        ("INSERT INTO rag_meta VALUES(?,?)", (i._workspace_reindex_target_key(WORKSPACE), SPACE)),
        ("UPDATE rag_meta SET value='wrong' WHERE key=?", (i._workspace_chunker_version_key(WORKSPACE),)),
        ("UPDATE rag_meta SET value='wrong' WHERE key=?", (i._workspace_embedding_space_key(WORKSPACE),)),
        ("UPDATE rag_meta SET value='wrong' WHERE key=?", (i._workspace_root_identity_key(WORKSPACE),)),
        ("UPDATE rag_meta SET value=? WHERE key='index_fingerprint'", (LEGACY,)),
    ]
    for sql, params in changes:
        with closing(_db(False)) as old, closing(_db(True)) as new:
            new.execute(sql, params)
            before = list(old.iterdump())
            try:
                _check(old, new)
            except ValueError:
                pass
            else:
                raise AssertionError("incomplete coverage accepted: " + sql)
            assert before == list(old.iterdump())
    with closing(_db(False)) as old, closing(_db(True)) as new:
        for route in (lambda _: None, lambda lang: {**_route(lang), "embedding_space_id": LEGACY}):
            try:
                _check(old, new, route)
            except ValueError:
                pass
            else:
                raise AssertionError("unqualified route accepted")



@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
@pytest.mark.parametrize("sql", [
    "UPDATE chunks SET text='tampered' WHERE path='a.py' AND chunk_no=0",
    "UPDATE chunks SET content_hash='tampered' WHERE path='a.py' AND chunk_no=0",
    "UPDATE chunks SET text='tampered' WHERE path='manual:note' AND chunk_no=0",
    "UPDATE chunks SET content_hash='tampered' WHERE path='manual:note' AND chunk_no=0",
    "UPDATE files SET content_hash='tampered' WHERE path='a.py'",
    "UPDATE files SET content_hash='tampered' WHERE path='manual:note'",
])
def test_shadow_coverage_rejects_tampered_content_without_mutation(device, sql):
    with closing(_db(False, device)) as old, closing(_db(True, device)) as new:
        route = _cpu_route if device == "cpu" else _route
        _check(old, new, route)
        new.execute(sql)
        snapshots = (list(old.iterdump()), list(new.iterdump()))
        with pytest.raises(ValueError):
            _check(old, new, route)
        assert snapshots == (list(old.iterdump()), list(new.iterdump()))


def _add_fts(con):
    con.executescript("""
        CREATE VIRTUAL TABLE chunk_fts USING fts5(workspace UNINDEXED, path UNINDEXED, chunk_no UNINDEXED, text);
        CREATE TABLE chunk_fts_path_rows(fts_rowid INTEGER PRIMARY KEY, workspace TEXT, path TEXT);
        INSERT INTO chunk_fts SELECT workspace,path,chunk_no,text FROM chunks;
        INSERT INTO chunk_fts_path_rows SELECT rowid,workspace,path FROM chunk_fts;
        INSERT INTO rag_meta VALUES('chunk_fts_path_rows_version','1');
    """)


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
@pytest.mark.parametrize("damage", [
    "DELETE FROM chunk_fts WHERE path='manual:note'",
    "UPDATE chunk_fts SET text='other' WHERE path='a.py'",
    "UPDATE chunk_fts SET chunk_no=0,text='a.py chunk 0' WHERE path='a.py'",
    "UPDATE chunk_fts_path_rows SET path='elsewhere'",
    "DELETE FROM chunk_fts_path_rows",
    "INSERT INTO chunk_fts_path_rows VALUES(99,'extra','extra')",
    "DELETE FROM rag_meta WHERE key='chunk_fts_path_rows_version'",
    "DROP TABLE chunk_fts",
    "rehashed",
])
def test_shadow_requires_consistent_lexical_rows(device, damage):
    with closing(_db(False, device)) as old, closing(_db(True, device)) as new:
        route = _cpu_route if device == "cpu" else _route
        _add_fts(old)
        _add_fts(new)
        assert _check(old, new, route)["lexical_rows_verified"]
        if damage == "rehashed":
            route_id = RAGIndexMixin._document_route_id(route("en"))
            digest = stable_hash({"chunk_hash": _fragment_hash("replacement"),
                                  "language": "en", "route_id": route_id})
            new.execute("UPDATE chunks SET text=?,content_hash=? WHERE path='a.py' AND chunk_no=0",
                        ("replacement", digest))
        else:
            new.execute(damage)
        old.execute("PRAGMA query_only=ON")
        new.execute("PRAGMA query_only=ON")
        with pytest.raises(ValueError, match="lexical"):
            _check(old, new, route)


def test_shadow_coverage_requires_dense_integer_ordinals_and_canonical_publication():
    i = RAGIndexMixin
    # Candidate a.py has 0,1; retained a.py has 0. Keep row counts
    # and all vectors unchanged while corrupting the exact producer ordinals.
    changes = [
        ("UPDATE chunks SET chunk_no=99 WHERE path='a.py' AND chunk_no=0", ()),
        ("UPDATE chunks SET chunk_no=-1 WHERE path='a.py' AND chunk_no=0", ()),
        ("UPDATE chunks SET chunk_no=0.25 WHERE path='a.py' AND chunk_no=0", ()),
        ("UPDATE chunks SET chunk_no='unknown' WHERE path='a.py' AND chunk_no=0", ()),
    ]
    for candidate in (False, True):
        for sql, params in changes:
            with closing(_db(False)) as old, closing(_db(True)) as new:
                con = new if candidate else old
                con.execute(sql, params)
                snapshots = (list(old.iterdump()), list(new.iterdump()))
                try:
                    _check(old, new)
                except ValueError as exc:
                    assert "incomplete chunk ordinals" in str(exc)
                else:
                    raise AssertionError("invalid chunk ordinal accepted")
                assert snapshots == (list(old.iterdump()), list(new.iterdump()))
        with closing(_db(False)) as old, closing(_db(True)) as new:
            con = new if candidate else old
            con.execute("UPDATE rag_meta SET value='05' WHERE key=?", (i._workspace_index_generation_key(WORKSPACE),))
            con.execute("UPDATE rag_meta SET value=? WHERE key=?",
                        ("05:" + "e" * 32, i._workspace_publication_key(WORKSPACE)))
            snapshots = (list(old.iterdump()), list(new.iterdump()))
            try:
                _check(old, new)
            except ValueError as exc:
                assert "publication is incomplete" in str(exc)
            else:
                raise AssertionError("noncanonical publication accepted")
            assert snapshots == (list(old.iterdump()), list(new.iterdump()))

    # Files with no stored chunks are permitted if both retained and candidate
    # contain the exact same source metadata; existing coverage totals persist.
    with closing(_db(False)) as old, closing(_db(True)) as new:
        for con in (old, new):
            con.execute("INSERT INTO files VALUES(?,?,?,?,?,?,?)",
                        (WORKSPACE, "empty.py", stable_hash({"content_hash": "3" * 40, "language": "en", "route_id": None}),
                         "3" * 40, "en", None, 0))
        out = _check(old, new)
        assert out["files"] == 3 and out["legacy_chunks"] == 2 and out["candidate_chunks"] == 3
        assert out["activation_allowed"] is False

def test_unit_vectors_are_actual_finite_normalized_256_coordinates():
    assert _unit256(UNIT)
    assert _unit256("[1," + ",".join(["0"] * 255) + "]")
    for value in (None, b"", bytes(1024), bytes(1020), struct.pack("<256f", float("nan"), *([0.0] * 255)),
                  struct.pack("<256f", 2.0, *([0.0] * 255)), "[true," + ",".join(["0"] * 255) + "]"):
        assert not _unit256(value)


class _ReachedOrdinarySearch(Exception):
    pass


class _Probe(RAGSearchMixin):
    def __init__(self, *, nomic, generation, publication, chunks):
        self._nomic_namespace_selected = nomic
        self.generation, self.publication, self.chunks = generation, publication, chunks

    def _embedding_retrieval_route(self, *_a, **_kw):
        return None

    def _embedding_route_disabled(self):
        return True

    def _connect(self):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE chunks(workspace TEXT)")
        if self.chunks:
            con.execute("INSERT INTO chunks VALUES(?)", (WORKSPACE,))
            con.commit()
        return con

    def _workspace_index_generation(self, *_a):
        return self.generation

    def _workspace_publication(self, *_a):
        return self.publication

    def _stored_workspace_chunker_version(self, *_a):
        # The existing normal search subpath must only be reached by legacy or
        # a published nonempty Nomic workspace, before embedding/cache dispatch.
        raise _ReachedOrdinarySearch


def test_nomic_pending_search_holds_before_cache_and_native_dispatch():
    for generation, publication, chunks in ((0, None, False), (1, None, True), (1, "a" * 32, False)):
        for mode in ({}, {"semantic_only": True}, {"lexical_only": True}):
            probe = _Probe(nomic=True, generation=generation, publication=publication, chunks=chunks)
            out = probe.search("synthetic", workspace=WORKSPACE, **mode)
            assert out["success"] is False and out["fully_indexed"] is False
            assert out["error_code"] == "nomic_shadow_index_not_ready"
            assert out["operation_not_started"] is True and out["reindex_required"] is True
            assert out["retrieval_execution"]["computations"] == 0
    cancel = threading.Event()
    cancel.set()
    out = _Probe(nomic=True, generation=0, publication=None, chunks=False).search(
        "synthetic", workspace=WORKSPACE, cancel_event=cancel)
    assert out["cancelled"] is True and out["error_code"] == "cancelled"


def test_legacy_and_published_nomic_keep_ordinary_search_path():
    for nomic, generation, publication, chunks in ((False, 0, None, False), (True, 1, "a" * 32, True)):
        try:
            _Probe(nomic=nomic, generation=generation, publication=publication, chunks=chunks).search(
                "synthetic", workspace=WORKSPACE)
        except _ReachedOrdinarySearch:
            pass
        else:
            raise AssertionError("ordinary search path was replaced")


def test_public_shadow_preflight_opens_existing_indexes_read_only(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    old_path, new_path = state / "rag.sqlite3", state / "candidate.sqlite3"
    for path, candidate in ((old_path, False), (new_path, True)):
        con = _db(candidate)
        writer = sqlite3.connect(path)
        try:
            writer.executescript("\n".join(con.iterdump()))
        finally:
            writer.close()
            con.close()

    monkeypatch.setattr(nomic_shadow_coverage, "nomic_cuda_retrieval_declared",
                        lambda config: config.get("nomic") is True)
    monkeypatch.setattr(nomic_shadow_coverage, "rag_index_fingerprint",
                        lambda config: CANDIDATE if config.get("nomic") else LEGACY)
    monkeypatch.setattr(nomic_shadow_coverage, "nomic_cuda_index_filename",
                        lambda _fingerprint: new_path.name)
    monkeypatch.setattr(nomic_shadow_coverage, "nomic_cuda_retrieval_space_id", lambda _config: SPACE)
    monkeypatch.setattr(nomic_shadow_coverage, "qualified_nomic_retrieval_route",
                        lambda _config, *, operation, language: _route(language)
                        if operation == "document" else None)
    real_connect = nomic_shadow_coverage._connect
    open_modes = []

    def observe_connect(path, *, read_only=False):
        open_modes.append(read_only)
        return real_connect(path, read_only=read_only)

    monkeypatch.setattr(nomic_shadow_coverage, "_connect", observe_connect)
    configs = ({"server": {"state_dir": str(state)}, "nomic": False},
               {"server": {"state_dir": str(state)}, "nomic": True})
    before = (old_path.read_bytes(), new_path.read_bytes())
    result = nomic_shadow_coverage.verify_nomic_shadow_coverage(*configs)
    assert result["coverage_verified"] is True and result["activation_allowed"] is False
    assert open_modes == [True, True]
    assert before == (old_path.read_bytes(), new_path.read_bytes())


def test_public_shadow_preflight_accepts_only_separate_qualified_cpu_index(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    old_path = state / "rag.sqlite3"
    new_path = state / "rag-nomic-q5-d256-cpu-candidate.sqlite3"
    for path, candidate in ((old_path, False), (new_path, True)):
        con = _db(candidate, "cpu")
        writer = sqlite3.connect(path)
        try:
            writer.executescript("\n".join(con.iterdump()))
        finally:
            writer.close()
            con.close()

    monkeypatch.setattr(nomic_shadow_coverage, "nomic_cuda_retrieval_declared",
                        lambda config: config.get("nomic_cuda") is True)
    monkeypatch.setattr(nomic_shadow_coverage, "nomic_cpu_retrieval_declared",
                        lambda config: config.get("nomic_cpu") is True)
    monkeypatch.setattr(nomic_shadow_coverage, "rag_index_fingerprint",
                        lambda config: CANDIDATE if config.get("nomic_cpu") else LEGACY)
    monkeypatch.setattr(nomic_shadow_coverage, "nomic_cpu_index_filename",
                        lambda _fingerprint: new_path.name)
    monkeypatch.setattr(nomic_shadow_coverage, "nomic_cpu_retrieval_space_id", lambda _config: SPACE)
    monkeypatch.setattr(nomic_shadow_coverage, "qualified_nomic_retrieval_route",
                        lambda _config, *, operation, language: _cpu_route(language)
                        if operation == "document" else None)
    legacy = {"server": {"state_dir": str(state)}, "nomic_cuda": False, "nomic_cpu": False}
    candidate = {"server": {"state_dir": str(state)}, "nomic_cuda": False, "nomic_cpu": True}

    before = (old_path.read_bytes(), new_path.read_bytes())
    result = nomic_shadow_coverage.verify_nomic_shadow_coverage(legacy, candidate)
    assert result["coverage_verified"] is True and result["activation_allowed"] is False
    assert result["embedding_space_id"] == SPACE
    assert before == (old_path.read_bytes(), new_path.read_bytes())

    ambiguous = {**candidate, "nomic_cuda": True}
    with pytest.raises(ValueError, match="exactly one declared CPU or CUDA candidate"):
        nomic_shadow_coverage.verify_nomic_shadow_coverage(legacy, ambiguous)


def test_cpu_shadow_index_filename_is_distinct_and_fingerprint_bound():
    fingerprint = "a" * 64
    name = nomic_cpu_index_filename(fingerprint)
    assert name == f"rag-nomic-q5-d256-cpu-{fingerprint}.sqlite3"
    assert name != f"rag-nomic-q5-d256-{fingerprint}.sqlite3"
    with pytest.raises(ValueError, match="exact SHA-256"):
        nomic_cpu_index_filename("not-a-fingerprint")
