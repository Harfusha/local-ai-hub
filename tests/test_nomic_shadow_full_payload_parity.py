import contextlib
import hashlib

import pytest

from local_ai_hub.cache import stable_hash
from local_ai_hub.rag_chunking import _fragment_hash
from local_ai_hub.rag_index import RAGIndexMixin
from local_ai_hub.rag_workspaces import _original_document_source_id
from tools.nomic_shadow_coverage import _verify_connections
from tests.test_nomic_cuda_cutover import CANDIDATE, LEGACY, SPACE, WORKSPACE, _add_fts, _db, _route


def _standalone_pair(old, new):
    path = "manual:note"
    raw = "original standalone body"
    rendered = "Title: note\nContent:\n" + raw
    root_hash = "f" * 64
    source_id = _original_document_source_id(root_hash, WORKSPACE, path)
    raw_hash = hashlib.sha256(raw.encode()).hexdigest()
    indexed_hash = hashlib.sha256(rendered.encode()).hexdigest()
    file_hash = hashlib.sha1(rendered.encode(), usedforsecurity=False).hexdigest()
    fragment_hash = _fragment_hash(rendered)
    for con, route in ((old, "legacy-route"), (new, RAGIndexMixin._document_route_id(_route("en")))):
        con.execute("DELETE FROM chunks WHERE path='a.py'")
        con.execute("DELETE FROM files WHERE path='a.py'")
        con.execute("DELETE FROM project_file_owners")
        con.execute("UPDATE files SET source_hash=?,content_hash=? WHERE workspace=? AND path=?",
                    (file_hash, stable_hash({"content_hash": file_hash, "language": "en", "route_id": route}),
                     WORKSPACE, path))
        con.execute("UPDATE rag_documents SET content_hash=? WHERE workspace=? AND path=?",
                    (fragment_hash, WORKSPACE, path))
        con.execute("UPDATE chunks SET text=?,content_hash=? WHERE workspace=? AND path=?",
                    (rendered, fragment_hash, WORKSPACE, path))
        con.execute("""CREATE TABLE rag_original_sources(
            workspace TEXT,path TEXT,root_path_sha256 TEXT,source_id TEXT,generation INTEGER,
            raw_content_sha256 TEXT,indexed_input_sha256 TEXT,title TEXT,metadata_json TEXT,
            raw_content TEXT,content_bytes INTEGER,updated_at_ns INTEGER)""")
        con.execute("INSERT INTO rag_original_sources VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (WORKSPACE, path, root_hash, source_id, 4, raw_hash, indexed_hash,
                     "note", "{}", raw, len(raw.encode()), 123456789))
        con.commit()
    new.execute("""CREATE TABLE nomic_shadow_final_source_map(
        candidate_workspace TEXT,candidate_path TEXT,original_workspace TEXT,root_path_sha256 TEXT,
        source_id TEXT,generation INTEGER,raw_content_sha256 TEXT,indexed_input_sha256 TEXT,
        content_bytes INTEGER,updated_at_ns INTEGER,candidate_content_hash TEXT)""")
    new.execute("INSERT INTO nomic_shadow_final_source_map VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (WORKSPACE, path, WORKSPACE, root_hash, source_id, 4, raw_hash,
                 indexed_hash, len(raw.encode()), 123456789, indexed_hash))
    _add_fts(new)
    return {(WORKSPACE, path): rendered}, {(WORKSPACE, path): raw}


@pytest.mark.parametrize("damage", ["metadata_json", "generation", "content_bytes", "updated_at_ns"])
def test_full_verifier_rejects_noncanonical_sqlite_types(damage):
    with contextlib.closing(_db(False)) as old, contextlib.closing(_db(True)) as new:
        indexed, originals = _standalone_pair(old, new)
        kwargs = dict(legacy_fingerprint=LEGACY, candidate_fingerprint=CANDIDATE,
                      space=SPACE, document_route=_route, source_snapshot=indexed,
                      standalone_snapshot=originals, candidate_config={})
        assert _verify_connections(old, new, **kwargs)["coverage_verified"] is True
        if damage == "metadata_json":
            # Both copies match each other, but the owner requires text.
            for con in (old, new):
                con.execute("UPDATE rag_original_sources SET metadata_json=CAST('{}' AS BLOB)")
        else:
            # SQLite would coerce an integral float back to INTEGER on UPDATE.
            new.execute("ALTER TABLE nomic_shadow_final_source_map RENAME TO original_map")
            fields = [r[1] for r in new.execute("PRAGMA table_info(original_map)")]
            columns = ", ".join(f"CAST({f} AS REAL) AS {f}" if f == damage else f for f in fields)
            new.execute("CREATE TABLE nomic_shadow_final_source_map AS SELECT " + columns + " FROM original_map")
            assert new.execute(f"SELECT typeof({damage}) FROM nomic_shadow_final_source_map").fetchone()[0] == "real"
        with pytest.raises(ValueError):
            _verify_connections(old, new, **kwargs)
