from contextlib import closing
import hashlib
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub import preprocess
from local_ai_hub.preprocess_phases import PreprocessPhaseMixin


@pytest.mark.parametrize("single_worker", [False, True])
@pytest.mark.parametrize("bad_count", [1, 3])
def test_unreadable_file_does_not_discard_other_hashes(tmp_path, monkeypatch, single_worker, bad_count):
    root = tmp_path / "project"
    root.mkdir()
    bad = [f"a{i}.py" for i in range(bad_count)]
    names = [*bad, "b.py"]
    for name in names:
        (root / name).write_bytes(name.encode())
    db = tmp_path / "state.sqlite"
    with closing(sqlite3.connect(db)) as con, con:
        con.executescript("""
            CREATE TABLE projects(root, registered_at, workspace, generation, phase,
                inventory_request_generation, inventory_completed_generation);
            CREATE TABLE file_refs(root, path, content_hash, size, mtime_ns, needs_hash,
                rag_hash, card_key, generation, updated_at);
            CREATE TABLE source_index(root, path, content_hash);
        """)
        con.execute("INSERT INTO projects VALUES (?,1,?,1,'hash',1,1)", (str(root), str(root)))
        con.executemany("INSERT INTO file_refs VALUES (?,?,'',1,1,1,NULL,NULL,1,1)",
                        [(str(root), name) for name in names])

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    def hash_file(path):
        if path.name in bad:
            raise PermissionError("fixture")
        return hashlib.sha256(path.read_bytes()).hexdigest()

    class Harness:
        _step_hash = PreprocessPhaseMixin._step_hash
        _db_lock = threading.RLock()
        _stats_lock = threading.RLock()
        _hash_git_maps_lock = threading.RLock()
        _stats = {}
        cfg = {"hash_files_per_step": 2}
        repo_tools = SimpleNamespace(_hash_file_only=hash_file)
        _cpu_index_step = SimpleNamespace(owner="test" if single_worker else None)

        def _connect(self):
            return connect()

        def _hash_pool(self):
            return SimpleNamespace(map=map)

        def _link_cached_file_cards(self, *args):
            pass

        def _link_cached_source_text(self, *args):
            pass

        def _link_missing_fts_rows(self, *args):
            pass

        def _record_progress(self, *args):
            pass

    monkeypatch.setattr("local_ai_hub.preprocess_phases.delete_superseded_business_pages",
                        lambda *args: None)
    prep = Harness()
    row = {"root": str(root), "phase": "hash"}
    for _ in range(6):
        assert prep._step_hash(row)
        with closing(connect()) as con:
            refs = {item["path"]: item["needs_hash"] for item in con.execute("SELECT * FROM file_refs")}
        if refs["b.py"] == 0:
            break
    assert refs == {**dict.fromkeys(bad, 1), "b.py": 0}
    for _ in range(6):
        try:
            prep._step_hash(row)
        except preprocess._RetryablePreprocessingError as exc:
            assert "Source hash unavailable for a" in str(exc)
            break
    else:
        pytest.fail("unreadable paths must eventually report a retryable failure")
