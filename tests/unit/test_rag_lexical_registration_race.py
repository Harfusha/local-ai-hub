import hashlib
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_lexical import insert_fts_rows
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("change", ["watcher", "registration", "new_source"])
def test_uncertain_rag_relexicalization_is_bound_to_registration(tmp_path, change):
    root = tmp_path / "project"
    root.mkdir()
    content = b"def example():\n    return 1\n"
    (root / "example.py").write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    root_text = str(root)
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    rag = SimpleNamespace(index_paths_step=lambda *_args, **_kwargs: {
        "success": True, "processed_paths": [], "read_uncertain_paths": ["example.py"],
        "inventory_stale_paths": [], "processed_source_sha256": {},
    })
    prep = ProjectPreprocessor(config, services=SimpleNamespace(), rag=rag,
                               scheduler=SimpleNamespace(), runtime=None, repo_tools=RepositoryTools(config))
    prep._yield = lambda: False
    try:
        prep._init_db()
        now = time.time()
        with closing(prep._connect()) as con, con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,registered_at,updated_at,"
                "inventory_completed_generation,inventory_request_generation) VALUES(?,?,'queued','rag',1,?,?,1,1)",
                (root_text, "original", now, now),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at) "
                "VALUES(?,?,?,?,?,0,1,?)", (root_text, "example.py", digest, len(content), 1, now),
            )
            con.execute(
                "INSERT INTO source_index(root,path,content_hash,text,updated_at) VALUES(?,?,?,?,?)",
                (root_text, "example.py", digest, "original source", now),
            )
        snapshot = dict(prep._project_row(root_text))
        invalidations = []

        def invalidate(path, *, root):
            invalidations.append(path)
            with closing(prep._connect()) as con, con:
                if change == "registration":
                    con.execute(
                        "UPDATE projects SET workspace='replacement',registered_at=?,phase='inventory' WHERE root=?",
                        (now + 1, root),
                    )
                    con.execute("UPDATE source_index SET text='replacement source' WHERE root=? AND path=?",
                                (root, path))
                else:
                    con.execute("UPDATE projects SET inventory_request_generation=2 WHERE root=?", (root,))
                    if change == "new_source":
                        con.execute("UPDATE source_index SET content_hash=?,text='new source' WHERE root=? AND path=?",
                                    (hashlib.sha256(b"new source").hexdigest(), root, path))
                text = con.execute("SELECT text FROM source_index WHERE root=? AND path=?", (root, path)).fetchone()[0]
                insert_fts_rows(con, [(root, path, text)])

        prep.ingest_cache = SimpleNamespace(invalidate=invalidate, get=lambda *_a, **_kw: None)
        assert prep._step_rag(snapshot) is (change != "registration")
        assert invalidations == ["example.py"]
        current = dict(prep._project_row(root_text))
        with closing(prep._connect()) as con:
            source = con.execute(
                "SELECT text FROM source_index WHERE root=? AND path=?", (root_text, "example.py"),
            ).fetchone()
            published = con.execute(
                "SELECT COUNT(*) FROM source_fts_bindings WHERE root=? AND path=?", (root_text, "example.py"),
            ).fetchone()[0]
        assert published == (0 if change == "watcher" else 1)
        if change == "registration":
            assert current["workspace"] == "replacement" and current["phase"] == "inventory"
            assert source is not None and source[0] == "replacement source"
        else:
            assert current["phase"] == "lexical"
            assert current["inventory_request_generation"] == 2
            if change == "new_source":
                assert source is not None and source[0] == "new source"
            else:
                assert source is None
    finally:
        prep.close()
