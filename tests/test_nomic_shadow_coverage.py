"""Focused namespace checks for read-only Nomic shadow coverage."""

import hashlib
import json
import sqlite3

import pytest

from tools.nomic_shadow_coverage import (
    _matches_declared_namespace,
    _standalone_candidate_coverage,
    _standalone_source_inventory,
)


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_shadow_route_matches_declared_namespace(device):
    route = {
        "operation": "document",
        "language": "en",
        "backend": "llama_cpp",
        "device": device,
        "embedding_space_id": "a" * 64,
    }

    assert _matches_declared_namespace(route, language="en", space="a" * 64, device=device)


@pytest.mark.parametrize(
    ("field", "value", "expected_device", "expected_space"),
    [
        ("backend", "sentence-transformers", "cpu", "a" * 64),
        ("device", "cuda:0", "cpu", "a" * 64),
        ("device", "cpu", "cuda:0", "a" * 64),
        ("embedding_space_id", "b" * 64, "cpu", "a" * 64),
        ("language", "fr", "cpu", "a" * 64),
        ("operation", "query", "cpu", "a" * 64),
    ],
)
def test_shadow_route_rejects_mismatched_namespace(field, value, expected_device, expected_space):
    route = {
        "operation": "document",
        "language": "en",
        "backend": "llama_cpp",
        "device": "cpu",
        "embedding_space_id": "a" * 64,
    }
    route[field] = value

    assert not _matches_declared_namespace(
        route, language="en", space=expected_space, device=expected_device)

def _source_db(*, with_receipts=True):
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE rag_documents(workspace TEXT NOT NULL, path TEXT NOT NULL);
        CREATE TABLE project_file_owners(workspace TEXT NOT NULL, path TEXT NOT NULL, root TEXT);
        CREATE TABLE files(workspace TEXT NOT NULL, path TEXT NOT NULL, source_hash TEXT NOT NULL);
    """)
    if with_receipts:
        con.execute("""
            CREATE TABLE rag_original_sources(
                workspace TEXT NOT NULL, path TEXT NOT NULL, root_path_sha256 TEXT NOT NULL,
                source_id TEXT NOT NULL, generation INTEGER NOT NULL,
                raw_content_sha256 TEXT NOT NULL, indexed_input_sha256 TEXT NOT NULL,
                raw_content TEXT NOT NULL, title TEXT NOT NULL, metadata_json TEXT NOT NULL,
                content_bytes INTEGER NOT NULL, updated_at_ns INTEGER NOT NULL,
                PRIMARY KEY(workspace,path), UNIQUE(workspace,source_id)
            )
        """)
    return con


def _candidate_db():
    con = _source_db(with_receipts=False)
    con.execute("CREATE TABLE chunks(workspace TEXT, path TEXT, chunk_no INTEGER)")
    con.execute("""
        CREATE TABLE nomic_shadow_source_map(
            candidate_workspace TEXT NOT NULL, candidate_path TEXT NOT NULL,
            original_workspace TEXT NOT NULL, root_path_sha256 TEXT NOT NULL,
            source_id TEXT NOT NULL, generation INTEGER NOT NULL,
            raw_content_sha256 TEXT NOT NULL, indexed_input_sha256 TEXT NOT NULL,
            content_bytes INTEGER NOT NULL, updated_at_ns INTEGER NOT NULL,
            candidate_content_hash TEXT NOT NULL,
            PRIMARY KEY(candidate_workspace,candidate_path), UNIQUE(original_workspace,source_id)
        )
    """)
    return con


@pytest.fixture
def source_db_factory():
    connections = []

    def create(*, candidate=False, **kwargs):
        con = _candidate_db() if candidate else _source_db(**kwargs)
        connections.append(con)
        return con

    yield create
    for con in connections:
        con.close()


def _insert_original(con, content="original source", *, generation=1, raw_digest=None):
    raw_digest = raw_digest or hashlib.sha256(content.encode("utf-8")).hexdigest()
    indexed_input = f"Title: title\nContent:\n{content.strip()}"
    con.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", "note.md"))
    con.execute("""
        INSERT INTO rag_original_sources VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        "standalone", "note.md", hashlib.sha256(b"root").hexdigest(),
        "ragdoc:" + hashlib.sha256(
            (hashlib.sha256(b"root").hexdigest() + "\0standalone\0note.md").encode()
        ).hexdigest(), generation, raw_digest,
        hashlib.sha256(indexed_input.encode("utf-8")).hexdigest(), content, "title", "{}",
        len(content.encode("utf-8")), 100 + generation,
    ))
    return content


def _insert_candidate(con, original, *, generation=None, candidate_hash=None):
    row = original.execute("""
        SELECT workspace,path,root_path_sha256,source_id,generation,raw_content_sha256,
               indexed_input_sha256,title,metadata_json,content_bytes,updated_at_ns,raw_content
        FROM rag_original_sources
    """).fetchone()
    workspace, _path, root_digest, source_id, original_generation, raw_digest, input_digest, title, metadata_json, content_bytes, updated_ns, raw_content = row
    metadata = json.loads(metadata_json)
    parts = [f"Title: {title}"]
    if metadata:
        parts.append(f"Metadata: {metadata_json}")
    parts.append(f"Content:\n{raw_content.strip()}")
    indexed = "\n".join(parts).encode("utf-8")
    input_hash = hashlib.sha256(indexed).hexdigest()
    candidate_hash = candidate_hash or input_hash
    candidate_workspace = "candidate-workspace"
    candidate_path = "source-00000.txt"
    con.execute("ALTER TABLE files ADD COLUMN chunk_count INTEGER NOT NULL DEFAULT 1")
    con.execute("INSERT INTO chunks VALUES (?,?,0)", (candidate_workspace, candidate_path))
    con.execute("INSERT INTO files(workspace,path,source_hash) VALUES (?,?,?)", (
        candidate_workspace, candidate_path, hashlib.sha1(indexed, usedforsecurity=False).hexdigest()))
    con.execute("INSERT INTO rag_documents VALUES (?,?)", (candidate_workspace, candidate_path))
    con.execute("INSERT INTO project_file_owners VALUES (?,?,?)", (candidate_workspace, candidate_path, "C:/stage"))
    con.execute("INSERT INTO nomic_shadow_source_map VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
        candidate_workspace, candidate_path, workspace, root_digest, source_id,
        original_generation if generation is None else generation, raw_digest, input_digest,
        content_bytes, updated_ns, candidate_hash,
    ))


def test_standalone_source_inventory_and_candidate_coverage_reverify_payload(source_db_factory):
    original = source_db_factory()
    candidate = source_db_factory(candidate=True)
    source = _insert_original(original)
    _insert_candidate(candidate, original)

    inventory = _standalone_source_inventory(original, {("standalone", "note.md"): source})
    coverage = _standalone_candidate_coverage(
        original, candidate, {("standalone", "note.md"): source.encode("utf-8")})

    assert inventory["status"] == "verified"
    assert inventory["count"] == 1
    assert inventory["payload_status"] == "matched"
    assert coverage == {"status": "verified", "source_count": 1, "candidate_count": 1}
    assert source not in repr(inventory)
    assert source not in repr(coverage)


def test_legacy_fragments_without_source_receipt_are_unknown_not_zero(source_db_factory):
    legacy = source_db_factory(with_receipts=False)
    legacy.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", "fragment-only.md"))

    inventory = _standalone_source_inventory(legacy)

    assert inventory["status"] == "unknown_source_table_missing"
    assert inventory["count"] is None
    assert inventory["missing_origin_documents"] == 1


def test_malformed_receipt_and_source_hash_mismatch_cannot_claim_coverage(source_db_factory):
    malformed = source_db_factory()
    _insert_original(malformed, raw_digest="not-a-sha256")
    assert _standalone_source_inventory(malformed)["status"] == "unknown_source_receipt_malformed"

    inconsistent = source_db_factory()
    source = _insert_original(inconsistent)
    inconsistent.execute("UPDATE rag_original_sources SET content_bytes=content_bytes+1")
    receipt = _standalone_source_inventory(inconsistent, {("standalone", "note.md"): source})
    assert receipt["payload_status"] == "mismatch"

    original = source_db_factory()
    candidate = source_db_factory(candidate=True)
    source = _insert_original(original)
    _insert_candidate(candidate, original)
    result = _standalone_candidate_coverage(
        original, candidate, {("standalone", "note.md"): "different payload"})
    assert result["status"] == "unknown_source_payload_not_reverified"


@pytest.mark.parametrize("changed", ["root", "workspace", "path", "id"])
def test_matching_maps_cannot_relabel_a_standalone_source(source_db_factory, changed):
    original = source_db_factory()
    candidate = source_db_factory(candidate=True)
    source = _insert_original(original)
    if changed == "root":
        original.execute("UPDATE rag_original_sources SET root_path_sha256=?", ("b" * 64,))
    elif changed == "workspace":
        original.execute("UPDATE rag_original_sources SET workspace='other'")
        original.execute("UPDATE rag_documents SET workspace='other'")
    elif changed == "path":
        original.execute("UPDATE rag_original_sources SET path='renamed.md'")
        original.execute("UPDATE rag_documents SET path='renamed.md'")
    else:
        original.execute("UPDATE rag_original_sources SET source_id=?", ("ragdoc:" + "a" * 64,))
    # Both sides repeat the same inconsistent ID. Text and all payload digests still match.
    _insert_candidate(candidate, original)
    key = original.execute("SELECT workspace,path FROM rag_documents").fetchone()
    snapshot = {key: source}
    coverage = _standalone_candidate_coverage(original, candidate, snapshot)
    assert coverage == {"status": "unknown_original_inventory", "source_count": None,
                        "candidate_count": None}
    inventory = _standalone_source_inventory(original, snapshot)
    assert inventory["status"] == "unknown_source_receipt_malformed"
    assert inventory["count"] is None and inventory["inventory_sha256"] is None


def test_stale_standalone_generation_is_not_candidate_coverage(source_db_factory):
    original = source_db_factory()
    candidate = source_db_factory(candidate=True)
    source = _insert_original(original)
    _insert_candidate(candidate, original, generation=2)

    result = _standalone_candidate_coverage(
        original, candidate, {("standalone", "note.md"): source})

    assert result == {"status": "mismatch", "source_count": 1, "candidate_count": 0}


def test_missing_candidate_map_is_unknown_not_coverage(source_db_factory):
    original = source_db_factory()
    candidate = source_db_factory(with_receipts=False)
    source = _insert_original(original)

    result = _standalone_candidate_coverage(
        original, candidate, {("standalone", "note.md"): source})

    assert result == {
        "status": "unknown_candidate_map_missing", "source_count": 1, "candidate_count": None}


def test_authoritative_empty_source_table_is_distinct_from_missing_schema(source_db_factory):
    original = source_db_factory()
    candidate = source_db_factory(candidate=True)

    assert _standalone_candidate_coverage(original, candidate, {}) == {
        "status": "verified_zero", "source_count": 0, "candidate_count": 0}


def test_unmapped_candidate_document_prevents_verified_zero(source_db_factory):
    original = source_db_factory()
    candidate = source_db_factory(candidate=True)
    candidate.execute("INSERT INTO files VALUES (?,?,?)", (
        "candidate-workspace", "source-00000.txt", "a" * 40))

    assert _standalone_candidate_coverage(original, candidate, {}) == {
        "status": "mismatch", "source_count": 0, "candidate_count": 0}


def test_final_candidate_coverage_ignores_project_owned_documents(source_db_factory):
    original = source_db_factory()
    candidate = source_db_factory(candidate=True)
    source = _insert_original(original)

    project_path = "src/app.py"
    project_hash = hashlib.sha1(b"project source", usedforsecurity=False).hexdigest()
    for con in (original, candidate):
        con.execute("INSERT INTO files VALUES (?,?,?)", ("standalone", project_path, project_hash))
        con.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", project_path))
        con.execute("INSERT INTO project_file_owners VALUES (?,?,?)", (
            "standalone", project_path, "C:/project"))
    candidate.execute("DROP TABLE nomic_shadow_source_map")
    candidate.execute("""
        CREATE TABLE nomic_shadow_final_source_map(
            candidate_workspace TEXT NOT NULL, candidate_path TEXT NOT NULL,
            original_workspace TEXT NOT NULL, root_path_sha256 TEXT NOT NULL,
            source_id TEXT NOT NULL, generation INTEGER NOT NULL,
            raw_content_sha256 TEXT NOT NULL, indexed_input_sha256 TEXT NOT NULL,
            content_bytes INTEGER NOT NULL, updated_at_ns INTEGER NOT NULL,
            candidate_content_hash TEXT NOT NULL,
            PRIMARY KEY(candidate_workspace,candidate_path),
            UNIQUE(original_workspace,source_id)
        )
    """)
    receipt = original.execute("""
        SELECT workspace,path,root_path_sha256,source_id,generation,raw_content_sha256,
               indexed_input_sha256,content_bytes,updated_at_ns,raw_content
        FROM rag_original_sources
    """).fetchone()
    (workspace, path, root_hash, source_id, generation, raw_hash, input_hash,
     content_bytes, updated_ns, raw_content) = receipt
    indexed = f"Title: title\nContent:\n{raw_content.strip()}".encode("utf-8")
    candidate.execute("INSERT INTO files VALUES (?,?,?)", (
        workspace, path, hashlib.sha1(indexed, usedforsecurity=False).hexdigest()))
    candidate.execute("INSERT INTO rag_documents VALUES (?,?)", (workspace, path))
    candidate.execute("INSERT INTO nomic_shadow_final_source_map VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
        workspace, path, workspace, root_hash, source_id, generation, raw_hash, input_hash,
        content_bytes, updated_ns, hashlib.sha256(indexed).hexdigest()))

    coverage = _standalone_candidate_coverage(
        original, candidate, {(workspace, path): source.encode("utf-8")})
    assert coverage == {"status": "verified", "source_count": 1, "candidate_count": 1}

    candidate.execute("INSERT INTO files VALUES (?,?,?)", (
        workspace, "extra-unmapped.md", hashlib.sha1(b"extra", usedforsecurity=False).hexdigest()))
    candidate.execute("INSERT INTO rag_documents VALUES (?,?)", (workspace, "extra-unmapped.md"))
    coverage = _standalone_candidate_coverage(
        original, candidate, {(workspace, path): source.encode("utf-8")})
    assert coverage == {"status": "mismatch", "source_count": 1, "candidate_count": 1}


@pytest.mark.parametrize("damage", ["orphan", "missing", "duplicate", "hole", "fraction", "count", "schema"])
def test_direct_candidate_requires_exact_chunk_roster(source_db_factory, damage):
    original = source_db_factory()
    candidate = source_db_factory(candidate=True)
    source = _insert_original(original)
    _insert_candidate(candidate, original)
    candidate.execute("UPDATE files SET chunk_count=2")
    candidate.execute("INSERT INTO chunks SELECT workspace,path,1 FROM files")
    snapshot = {("standalone", "note.md"): source}
    assert _standalone_candidate_coverage(original, candidate, snapshot)["status"] == "verified"

    candidate.execute({
        "orphan": "INSERT INTO chunks VALUES ('other','residual.md',0)",
        "missing": "DELETE FROM chunks",
        "duplicate": "UPDATE chunks SET chunk_no=0",
        "hole": "UPDATE chunks SET chunk_no=2 WHERE chunk_no=1",
        "fraction": "UPDATE chunks SET chunk_no=0.5 WHERE chunk_no=1",
        "count": "UPDATE files SET chunk_count=3",
        "schema": "DROP TABLE chunks",
    }[damage])
    result = _standalone_candidate_coverage(original, candidate, snapshot)
    assert result["status"] == ("unknown_candidate_rows_unreadable" if damage == "schema" else "mismatch")


def test_empty_direct_map_with_orphan_chunk_is_not_verified_zero(source_db_factory):
    original = source_db_factory()
    candidate = source_db_factory(candidate=True)
    candidate.execute("INSERT INTO chunks VALUES ('other','residual.md',0)")
    assert _standalone_candidate_coverage(original, candidate, {})["status"] == "mismatch"


def test_final_candidate_coverage_rejects_residual_in_other_workspace(source_db_factory):
    original = source_db_factory()
    candidate = source_db_factory(candidate=True)
    source = _insert_original(original)
    _insert_candidate(candidate, original)

    coverage = _standalone_candidate_coverage(
        original, candidate, {("standalone", "note.md"): source.encode("utf-8")})
    assert coverage == {"status": "verified", "source_count": 1, "candidate_count": 1}

    candidate.execute("INSERT INTO files(workspace,path,source_hash) VALUES (?,?,?)", (
        "other-workspace", "residual.md", hashlib.sha1(b"residual", usedforsecurity=False).hexdigest()))
    candidate.execute("INSERT INTO rag_documents VALUES (?,?)", ("other-workspace", "residual.md"))

    coverage = _standalone_candidate_coverage(
        original, candidate, {("standalone", "note.md"): source.encode("utf-8")})
    assert coverage == {"status": "mismatch", "source_count": 1, "candidate_count": 1}
