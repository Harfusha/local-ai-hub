"""Synthetic migration acceptance and empty-Nomic query regression."""
from contextlib import closing
import hashlib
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
from tests.test_audit_round3_rag import fixture_store  # noqa: F401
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


def _install_final_standalone_map(old, new):
    from local_ai_hub.rag_workspaces import _original_document_source_id

    path = "manual:note"
    root_digest = "f" * 64
    raw = "original standalone body"
    indexed = b"Title: note\nContent:\noriginal standalone body"
    source_id = _original_document_source_id(root_digest, WORKSPACE, path)
    raw_digest = hashlib.sha256(raw.encode()).hexdigest()
    input_digest = hashlib.sha256(indexed).hexdigest()
    updated_ns = 123456789
    for con, route_id in ((old, "legacy-route"), (new, RAGIndexMixin._document_route_id(_route("en")))):
        source_hash = hashlib.sha1(indexed, usedforsecurity=False).hexdigest()
        content_hash = _fragment_hash(indexed.decode())
        con.execute("UPDATE files SET source_hash=?,content_hash=? WHERE workspace=? AND path=?",
                    (source_hash, stable_hash({"content_hash": source_hash, "language": "en",
                                               "route_id": route_id}), WORKSPACE, path))
        con.execute("UPDATE rag_documents SET content_hash=?,route_id=? WHERE workspace=? AND path=?",
                    (content_hash, route_id, WORKSPACE, path))
    old.execute("""CREATE TABLE rag_original_sources(
        workspace TEXT,path TEXT,root_path_sha256 TEXT,source_id TEXT,generation INTEGER,
        raw_content_sha256 TEXT,indexed_input_sha256 TEXT,title TEXT,metadata_json TEXT,
        raw_content TEXT,content_bytes INTEGER,updated_at_ns INTEGER)""")
    old.execute("INSERT INTO rag_original_sources VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (WORKSPACE, path, root_digest, source_id, 4, raw_digest, input_digest, "note",
                 "{}", raw, len(raw.encode()), updated_ns))
    new.execute("""CREATE TABLE nomic_shadow_final_source_map(
        candidate_workspace TEXT,candidate_path TEXT,original_workspace TEXT,root_path_sha256 TEXT,
        source_id TEXT,generation INTEGER,raw_content_sha256 TEXT,indexed_input_sha256 TEXT,
        content_bytes INTEGER,updated_at_ns INTEGER,candidate_content_hash TEXT)""")
    new.execute("INSERT INTO nomic_shadow_final_source_map VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (WORKSPACE, path, WORKSPACE, root_digest, source_id, 4, raw_digest,
                 input_digest, len(raw.encode()), updated_ns, input_digest))
    old.commit()
    new.commit()
    return {(WORKSPACE, path): raw}


def test_final_source_map_accepts_original_standalone_path():
    with closing(_db(False)) as old, closing(_db(True)) as new:
        source_snapshot = _install_final_standalone_map(old, new)
        result = nomic_shadow_coverage._standalone_candidate_coverage(old, new, source_snapshot)
        assert result == {"status": "verified", "source_count": 1, "candidate_count": 1}
        full = _check(old, new)
        assert full["coverage_verified"] is True
        assert full["activation_allowed"] is False


def test_final_source_map_rejects_unmapped_document_in_other_workspace():
    with closing(_db(False)) as old, closing(_db(True)) as new:
        source_snapshot = _install_final_standalone_map(old, new)
        workspace, path = "residual-workspace", "extra.py"
        source_hash = "3" * 40
        route_id = RAGIndexMixin._document_route_id(_route("en"))
        content_hash = stable_hash({"content_hash": source_hash, "language": "en", "route_id": route_id})
        new.execute("INSERT INTO project_file_owners VALUES(?,?,?)",
                    (workspace, "synthetic-other-root", path))
        new.execute("INSERT INTO files VALUES(?,?,?,?,?,?,?)",
                    (workspace, path, content_hash, source_hash, "en", route_id, 1))
        new.execute("INSERT INTO rag_documents VALUES(?,?,?,?,?)",
                    (workspace, path, _fragment_hash("extra document"), "en", route_id))
        new.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?)",
                    (workspace, path, 0, stable_hash({"chunk_hash": _fragment_hash("extra document"),
                                                     "language": "en", "route_id": route_id}),
                     "extra document", SPACE, UNIT))
        new.commit()

        result = nomic_shadow_coverage._standalone_candidate_coverage(old, new, source_snapshot)
        assert result == {"status": "mismatch", "source_count": 1, "candidate_count": 1}


def test_final_source_map_accepts_standalone_alongside_project_owned_documents():
    with closing(_db(False)) as old, closing(_db(True)) as new:
        source_snapshot = _install_final_standalone_map(old, new)
        old.execute("INSERT INTO rag_documents VALUES(?,?,?,?,?)",
                    (WORKSPACE, "a.py", "1" * 40, "en", "legacy-route"))
        new.execute("INSERT INTO rag_documents VALUES(?,?,?,?,?)",
                    (WORKSPACE, "a.py", "1" * 40, "en",
                     RAGIndexMixin._document_route_id(_route("en"))))
        new.commit()
        old.commit()
        result = nomic_shadow_coverage._standalone_candidate_coverage(old, new, source_snapshot)
        assert result == {"status": "verified", "source_count": 1, "candidate_count": 1}
        # A project-owned row must not be counted as an unmapped standalone;
        # the unchanged full verifier still rejects this deliberately invalid
        # overlap between `rag_documents` and `project_file_owners`.
        with pytest.raises(ValueError):
            _check(old, new)


def test_final_source_map_rejects_relabelled_path_and_extra_map_row():
    with closing(_db(False)) as old, closing(_db(True)) as new:
        source_snapshot = _install_final_standalone_map(old, new)
        new.execute("UPDATE nomic_shadow_final_source_map SET candidate_path='manual:other'")
        new.commit()
        result = nomic_shadow_coverage._standalone_candidate_coverage(old, new, source_snapshot)
        assert result["status"] == "mismatch"

    with closing(_db(False)) as old, closing(_db(True)) as new:
        source_snapshot = _install_final_standalone_map(old, new)
        new.execute("""INSERT INTO nomic_shadow_final_source_map
            SELECT candidate_workspace,'doc:unmapped',original_workspace,root_path_sha256,
                   'ragdoc:' || ?,generation,raw_content_sha256,indexed_input_sha256,
                   content_bytes,updated_at_ns,candidate_content_hash
              FROM nomic_shadow_final_source_map LIMIT 1""", ("9" * 64,))
        new.commit()
        result = nomic_shadow_coverage._standalone_candidate_coverage(old, new, source_snapshot)
        assert result["status"] == "mismatch"


def test_same_sources_allow_different_nomic_chunk_counts_no_activation():
    with closing(_db(False)) as old, closing(_db(True)) as new:
        before = (list(old.iterdump()), list(new.iterdump()))
        out = _check(old, new)
        assert out["coverage_verified"] is True and out["activation_allowed"] is False
        assert out["lexical_rows_verified"] is False
        assert out["source_chunks_verified"] is False
        assert out["retrieval_quality_verified"] is False
        assert (out["workspaces"], out["files"], out["legacy_chunks"],
                out["candidate_chunks"], out["qualified_languages"]) == (1, 2, 2, 3, 1)
        assert before == (list(old.iterdump()), list(new.iterdump()))


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
@pytest.mark.parametrize("root_identity", [None, "", " ", "malformed", "g" * 64, "F" * 64, " " + "f" * 64, "f" * 64 + " "])
def test_shadow_coverage_rejects_matching_invalid_root_binding(device, root_identity):
    route = _cpu_route if device == "cpu" else _route
    key = RAGIndexMixin._workspace_root_identity_key(WORKSPACE)
    with closing(_db(False, device)) as old, closing(_db(True, device)) as new:
        for con in (old, new):
            if root_identity is None:
                con.execute("DELETE FROM rag_meta WHERE key=?", (key,))
            else:
                con.execute("UPDATE rag_meta SET value=? WHERE key=?", (root_identity, key))
        snapshots = (list(old.iterdump()), list(new.iterdump()))
        with pytest.raises(ValueError, match="root binding"):
            _check(old, new, route)
        assert snapshots == (list(old.iterdump()), list(new.iterdump()))


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_shadow_coverage_accepts_matching_lowercase_root_binding_without_mutation(device):
    route = _cpu_route if device == "cpu" else _route
    with closing(_db(False, device)) as old, closing(_db(True, device)) as new:
        snapshots = (list(old.iterdump()), list(new.iterdump()))
        assert _check(old, new, route)["coverage_verified"] is True
        assert snapshots == (list(old.iterdump()), list(new.iterdump()))


@pytest.mark.parametrize("candidate", [False, True])
@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
@pytest.mark.parametrize("pending", ["unreadable", "reindex"])
def test_shadow_rejects_pending_workspace_without_files(candidate, device, pending):
    route = _cpu_route if device == "cpu" else _route
    workspace = "first-scan"
    with closing(_db(False, device)) as old, closing(_db(True, device)) as new:
        con = new if candidate else old
        if pending == "unreadable":
            index = object.__new__(RAGIndexMixin)
            index._update_workspace_read_uncertainty(con, workspace, uncertain_paths={"first.py"})
        else:
            con.execute("INSERT INTO rag_meta VALUES(?,?)",
                        (RAGIndexMixin._workspace_reindex_target_key(workspace), SPACE))
        before = list(con.iterdump())
        with pytest.raises(ValueError, match="publication is incomplete"):
            _check(old, new, route)
        assert before == list(con.iterdump())
        if pending == "unreadable":
            index._update_workspace_read_uncertainty(con, workspace, clear_paths={"first.py"})
            assert _check(old, new, route)["coverage_verified"] is True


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


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_shadow_source_snapshot_checks_exact_seed_partitions(device):
    route = _cpu_route if device == "cpu" else _route
    project = (WORKSPACE, "a.py")
    note = (WORKSPACE, "manual:note")
    snapshot = {project: b"alpha beta", note: "manual:note chunk 0"}
    with closing(_db(False, device)) as old, closing(_db(True, device)) as new:
        for con in (old, new):
            for key, raw in snapshot.items():
                digest = (_fragment_hash(raw) if isinstance(raw, str)
                          else hashlib.sha1(raw, usedforsecurity=False).hexdigest())
                route_id = con.execute("SELECT route_id FROM files WHERE workspace=? AND path=?", key).fetchone()[0]
                identity = stable_hash({"content_hash": digest, "language": "en", "route_id": route_id})
                con.execute("UPDATE files SET source_hash=?,content_hash=? WHERE workspace=? AND path=?",
                            (digest, identity, *key))
                con.execute("UPDATE rag_documents SET content_hash=? WHERE workspace=? AND path=?", (digest, *key))

        def set_parts(parts):
            for i, part in enumerate(parts):
                digest = stable_hash({"chunk_hash": _fragment_hash(part), "language": "en",
                                      "route_id": RAGIndexMixin._document_route_id(route("en"))})
                new.execute("UPDATE chunks SET text=?,content_hash=? WHERE path='a.py' AND chunk_no=?",
                            (part, digest, i))

        def verify(inputs):
            return _verify_connections(old, new, legacy_fingerprint=LEGACY, candidate_fingerprint=CANDIDATE,
                                       space=SPACE, document_route=route, source_snapshot=inputs, candidate_config={})

        set_parts(["alpha ", "beta"])
        assert verify(snapshot)["source_chunks_verified"] is True
        for bad in ({project: snapshot[project]}, {**snapshot, project: b"changed"},
                    {**snapshot, note: "changed"}, {**snapshot, (WORKSPACE, "extra"): b"extra"}):
            with pytest.raises(ValueError, match="source"):
                verify(bad)
        for parts in (["replacement", "beta"], ["beta", "alpha "], ["alpha", " beta"]):
            set_parts(parts)
            assert _check(old, new, route)["coverage_verified"]
            with pytest.raises(ValueError, match="source"):
                verify(snapshot)


@pytest.mark.parametrize("path", ["a.md", "a.txt", "a.py", "doc:note"])
def test_source_replay_preserves_overlapping_seeds_and_unicode(path):
    from local_ai_hub.rag_text import decode_rag_text

    cfg = {"rag": {"chunk_chars": 100, "chunk_overlap_chars": 16}}
    chunker = nomic_shadow_coverage._SourceChunker(cfg)
    text = "Title: note\nContent:\n" + "# Heading\r\nPříliš žluťoučký kůň\t   \n" * 60
    with closing(sqlite3.connect(":memory:")) as con:
        con.executescript("""
            CREATE TABLE files(workspace,path,source_hash);
            CREATE TABLE rag_documents(workspace,path);
            CREATE TABLE chunks(workspace,path,chunk_no,text);
        """)
        if path.startswith("doc:"):
            raw = text
            digest = _fragment_hash(text)
            con.execute("INSERT INTO rag_documents VALUES('w',?)", (path,))
            seeds = chunker._text_chunks(text, 1000, 100)
        else:
            raw = text.encode("utf-16")
            digest = hashlib.sha1(raw, usedforsecurity=False).hexdigest()
            seeds = chunker._chunks(decode_rag_text(raw), path=path)
        con.execute("INSERT INTO files VALUES('w',?,?)", (path, digest))
        parts = [s for s in chunker._split_chunks_by_fit(seeds, lambda p: len(p) <= 23, require_fit=True)
                 if s.strip()]
        assert len(parts) > len(seeds) > 1
        con.executemany("INSERT INTO chunks VALUES('w',?,?,?)", [(path, i, s) for i, s in enumerate(parts)])
        nomic_shadow_coverage._verify_source_chunks(con, cfg, {("w", path): raw})
        con.execute("DELETE FROM chunks WHERE chunk_no=1")
        with pytest.raises(ValueError, match="source"):
            nomic_shadow_coverage._verify_source_chunks(con, cfg, {("w", path): raw})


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


@pytest.mark.parametrize("published,has_chunks", [(True, False), (False, True), (False, False), (True, True)])
def test_nomic_search_retries_only_published_nonempty_replacement(published, has_chunks):
    class ChangingProbe(_Probe):
        calls = 0

        def _stored_workspace_chunker_version(self, *_a):
            return RAG_CHUNKER_VERSION

        def _workspace_chunker_index_is_current(self, *_a):
            return True

        def _revision_from_connection(self, *_a):
            return str(self.generation)

        def _search_uncached(self, *_a, **_kw):
            self.calls += 1
            self.generation = 2
            self.publication = "b" * 32 if published else None
            self.chunks = has_chunks
            return {"success": True, "results": [{"path": "old.py" if self.calls == 1 else "new.py"}]}

    probe = ChangingProbe(nomic=True, generation=1, publication="a" * 32, chunks=True)
    result = probe.search("synthetic", workspace=WORKSPACE)
    if published and has_chunks:
        assert result["success"] is True and result["results"] == [{"path": "new.py"}]
        assert probe.calls == result["retrieval_execution"]["computations"] == 2
        return
    assert result["success"] is False and result["results"] == []
    assert result["error_code"] == "nomic_shadow_index_not_ready"
    assert result["fully_indexed"] is False and result["reindex_required"] is True
    assert "operation_not_started" not in result
    assert probe.calls == result["retrieval_execution"]["computations"] == 1


def test_legacy_and_published_nomic_keep_ordinary_search_path():
    for nomic, generation, publication, chunks in ((False, 0, None, False), (True, 1, "a" * 32, True)):
        try:
            _Probe(nomic=nomic, generation=generation, publication=publication, chunks=chunks).search(
                "synthetic", workspace=WORKSPACE)
        except _ReachedOrdinarySearch:
            pass
        else:
            raise AssertionError("ordinary search path was replaced")


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
@pytest.mark.parametrize("mutation", ["missing", "foreign", "extra", "standalone"])
def test_shadow_rejects_matching_unbound_file_owners(tmp_path, device, mutation):
    route = _cpu_route if device == "cpu" else _route
    root = str(tmp_path.resolve())
    with closing(_db(False, device)) as old, closing(_db(True, device)) as new:
        for con in (old, new):
            con.execute("UPDATE rag_meta SET value=? WHERE key=?", (
                RAGIndexMixin._project_root_identity(tmp_path), RAGIndexMixin._workspace_root_identity_key(WORKSPACE)))
            con.execute("UPDATE project_file_owners SET root=?", (root,))
            if mutation == "missing":
                con.execute("DELETE FROM project_file_owners")
            elif mutation == "foreign":
                con.execute("UPDATE project_file_owners SET root='untrusted'")
            elif mutation == "extra":
                con.execute("INSERT INTO project_file_owners VALUES(?, 'other', 'a.py')", (WORKSPACE,))
            else:
                con.execute("INSERT INTO project_file_owners VALUES(?, ?, 'manual:note')", (WORKSPACE, root))
        with pytest.raises(ValueError, match="file owner"):
            _verify_connections(old, new, legacy_fingerprint=LEGACY, candidate_fingerprint=CANDIDATE,
                                space=SPACE, document_route=route, workspace_roots={WORKSPACE: root})


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_full_scan_compares_project_inventory_outside_both_databases(tmp_path, device, monkeypatch):
    import os

    root = tmp_path.resolve()
    project = root / "a.py"
    project.write_bytes(b"alpha beta")
    source_hash = hashlib.sha1(project.read_bytes(), usedforsecurity=False).hexdigest()
    config = {"server": {"state_dir": str(root / "state")},
              "rag": {"extensions": [".py"], "ignore_dirs": ["ignored"]}}
    route = _cpu_route if device == "cpu" else _route
    (root / "ignored").mkdir()
    (root / "ignored" / "other.py").write_bytes(b"not indexed")
    (root / "other.bin").write_bytes(b"excluded")
    with closing(_db(False, device)) as old, closing(_db(True, device)) as new:
        for con in (old, new):
            con.execute("UPDATE project_file_owners SET root=?", (str(root),))
            con.execute("UPDATE rag_meta SET value=? WHERE key=?", (
                RAGIndexMixin._project_root_identity(root), RAGIndexMixin._workspace_root_identity_key(WORKSPACE)))
            route_id = con.execute("SELECT route_id FROM files WHERE path='a.py'").fetchone()[0]
            identity = stable_hash({"content_hash": source_hash, "language": "en", "route_id": route_id})
            con.execute("UPDATE files SET source_hash=?,content_hash=? WHERE path='a.py'", (source_hash, identity))
        for i, part in enumerate(["alpha ", "beta"]):
            digest = stable_hash({"chunk_hash": _fragment_hash(part), "language": "en", "route_id": route_id})
            new.execute("UPDATE chunks SET text=?,content_hash=? WHERE path='a.py' AND chunk_no=?", (part, digest, i))

        def check(scan=True, roots=None):
            return _verify_connections(old, new, legacy_fingerprint=LEGACY, candidate_fingerprint=CANDIDATE,
                                       space=SPACE, document_route=route, candidate_config=config,
                                       workspace_roots=roots, scan_full_projects=scan)

        roots = {WORKSPACE: str(root)}
        before = (list(old.iterdump()), list(new.iterdump()))
        assert check(False, roots)["full_scan_project_files"] is None
        with pytest.raises(ValueError, match="trusted workspace"):
            check()
        with pytest.raises(ValueError, match="boolean"):
            check("true", roots)
        report = check(True, roots)
        assert report["full_scan_project_files"] == 1
        assert report["files"] == 2 and not report["source_chunks_verified"]
        assert not report["activation_allowed"]
        new.execute("SAVEPOINT inconsistent_chunk")
        digest = stable_hash({"chunk_hash": _fragment_hash("wrong"), "language": "en", "route_id": route_id})
        new.execute("UPDATE chunks SET text='wrong',content_hash=? WHERE path='a.py' AND chunk_no=1", (digest,))
        with pytest.raises(ValueError, match="source"):
            check(True, roots)
        new.execute("ROLLBACK TO inconsistent_chunk")
        new.execute("RELEASE inconsistent_chunk")
        extra = root / "new.py"
        extra.write_bytes(b"")
        with pytest.raises(ValueError, match="unindexed"):
            check(True, roots)
        extra.write_bytes(b"01234567890")
        config["rag"]["max_file_bytes"] = 10
        with pytest.raises(ValueError, match="incomplete"):
            check(True, roots)
        extra.unlink()
        stat = project.stat()
        project.write_bytes(b"alpha zeta")
        os.utime(project, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        with pytest.raises(ValueError, match="changed project content"):
            check(True, roots)
        project.write_bytes(b"alpha beta")
        def unreadable(path):
            raise PermissionError("test discovery unavailable")

        with monkeypatch.context() as patch:
            patch.setattr(os, "scandir", unreadable)
            with pytest.raises(ValueError, match="incomplete"):
                check(True, roots)
        project.unlink()
        with pytest.raises(ValueError, match="incomplete"):
            check(True, roots)
        assert not (root / "state").exists()
        assert before == (list(old.iterdump()), list(new.iterdump()))


def test_full_scan_replays_published_project_after_reindex(fixture_store):
    root, store = fixture_store
    source = root / "example.py"
    source.write_bytes(b"def example():\r\n    return 17\r\n")
    (root / "empty.txt").write_bytes(b" \n")
    assert store.index(str(root), workspace=WORKSPACE)["success"]

    def verify():
        with closing(store._connect()) as con:
            con.execute("PRAGMA query_only=ON")
            return nomic_shadow_coverage._verify_full_project_scan(con, store.config, {WORKSPACE: root})

    assert verify() == 2
    source.write_bytes(b"def example():\r\n    return 42\r\n")
    with pytest.raises(ValueError, match="changed project content"):
        verify()
    assert store.index(str(root), workspace=WORKSPACE)["success"]
    assert verify() == 2


def test_public_shadow_preflight_opens_existing_indexes_read_only(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    old_path, new_path = state / "rag.sqlite3", state / "candidate.sqlite3"
    for path, candidate in ((old_path, False), (new_path, True)):
        con = _db(candidate)
        con.execute("UPDATE project_file_owners SET root=?", (str(tmp_path.resolve()),))
        con.execute("UPDATE rag_meta SET value=? WHERE key=?", (
            RAGIndexMixin._project_root_identity(tmp_path), RAGIndexMixin._workspace_root_identity_key(WORKSPACE)))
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
    assert result["workspace_roots_verified"] is False
    assert open_modes == [True, True]
    roots = {WORKSPACE: str(tmp_path.resolve())}
    checked = nomic_shadow_coverage.verify_nomic_shadow_coverage(*configs, workspace_roots=roots)
    assert checked["workspace_roots_verified"] is True
    assert checked["source_chunks_verified"] is checked["activation_allowed"] is False
    for invalid in ({}, {**roots, "extra": roots[WORKSPACE]}, {WORKSPACE: "."},
                    {WORKSPACE: str(state.resolve())}, {WORKSPACE: str(tmp_path / "missing")},
                    {WORKSPACE: str(old_path)}, {WORKSPACE: None}):
        with pytest.raises(ValueError, match="root binding"):
            nomic_shadow_coverage.verify_nomic_shadow_coverage(*configs, workspace_roots=invalid)
    assert all(open_modes)
    assert before == (old_path.read_bytes(), new_path.read_bytes())


@pytest.mark.parametrize("standalone_only", [False, True])
def test_public_shadow_preflight_accepts_only_separate_qualified_cpu_index(tmp_path, monkeypatch, standalone_only):
    state = tmp_path / "state"
    state.mkdir()
    old_path = state / "rag.sqlite3"
    new_path = state / "rag-nomic-q5-d256-cpu-candidate.sqlite3"
    for path, candidate in ((old_path, False), (new_path, True)):
        con = _db(candidate, "cpu")
        # A standalone document is also published under a repository binding.
        if standalone_only:
            con.execute("DELETE FROM project_file_owners")
            con.execute("DELETE FROM files WHERE path='a.py'")
            con.execute("DELETE FROM chunks WHERE path='a.py'")
        con.execute("UPDATE project_file_owners SET root=?", (str(tmp_path.resolve()),))
        con.execute("UPDATE rag_meta SET value=? WHERE key=?", (
            RAGIndexMixin._project_root_identity(tmp_path), RAGIndexMixin._workspace_root_identity_key(WORKSPACE)))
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
    result = nomic_shadow_coverage.verify_nomic_shadow_coverage(
        legacy, candidate, workspace_roots={WORKSPACE: str(tmp_path.resolve())})
    assert result["files"] == (1 if standalone_only else 2)
    assert result["workspace_roots_verified"] is True
    assert result["coverage_verified"] is True and result["activation_allowed"] is False
    assert result["embedding_space_id"] == SPACE
    if standalone_only:
        scanned = nomic_shadow_coverage.verify_nomic_shadow_coverage(
            legacy, {**candidate, "rag": {"extensions": [".py"], "ignore_dirs": ["state"]}},
            workspace_roots={WORKSPACE: str(tmp_path.resolve())}, scan_full_projects=True)
        assert scanned["full_scan_project_files"] == 0
        assert not scanned["source_chunks_verified"] and not scanned["activation_allowed"]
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
