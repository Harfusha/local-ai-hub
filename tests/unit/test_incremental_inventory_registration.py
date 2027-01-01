import time
from contextlib import closing

import pytest

from test_preprocess_rag_projection_loop import _build, _row


@pytest.mark.parametrize("replacement", ["none", "before_refs", "after_refs", "during_watch_step"])
def test_incremental_inventory_does_not_publish_to_replaced_registration(tmp_path, monkeypatch, replacement):
    with _build(tmp_path, monkeypatch, extras=True) as (root, prep, _rag, _embed):
        root_text = str(root)
        path = root / "active.py"
        path.write_text("active_fixture = 123456\n", encoding="utf-8")
        with closing(prep._connect()) as con, con:
            con.execute(
                "UPDATE projects SET phase='inventory',status='queued',force_refresh=0,last_complete_at=?,"
                "inventory_request_generation=inventory_completed_generation "
                "WHERE root=?", (time.time(), root_text),
            )
        snapshot = _row(prep, root)
        replaced = []

        def replace_registration():
            replaced.append(True)
            with closing(prep._connect()) as con, con:
                con.execute(
                    "UPDATE projects SET workspace='replacement-workspace',registered_at=registered_at+1,"
                    "generation=77,phase='inventory',status='queued',force_refresh=1 WHERE root=?", (root_text,),
                )
                con.execute(
                    "UPDATE file_refs SET content_hash=?,size=999,mtime_ns=123,needs_hash=0,"
                    "rag_hash=?,generation=77 WHERE root=? AND path='active.py'",
                    ("b" * 64, "b" * 64, root_text),
                )

        hash_file = prep.repo_tools._hash_file_only
        write_retry = prep._write_retry

        def hash_then_replace(*args, **kwargs):
            digest = hash_file(*args, **kwargs)
            if replacement in {"before_refs", "during_watch_step"} and not replaced:
                replace_registration()
            return digest

        def write_then_replace(operation, *args, **kwargs):
            result = write_retry(operation, *args, **kwargs)
            if replacement == "after_refs" and operation.__name__ == "_apply" and not replaced:
                replace_registration()
            return result

        monkeypatch.setattr(prep.repo_tools, "_hash_file_only", hash_then_replace)
        monkeypatch.setattr(prep, "_write_retry", write_then_replace)
        if replacement == "during_watch_step":
            monkeypatch.setattr(prep, "_consume_dirty_paths", lambda _: {"active.py"})
            monkeypatch.setattr(prep, "_pending_stub_cards", lambda _: 0)
            monkeypatch.setattr(prep.repo_tools, "file_inventory",
                                lambda *a, **kw: pytest.fail("stale registration started a full scan"))
            advanced = prep._step_inventory(snapshot)
        else:
            advanced = prep._step_incremental_inventory(snapshot, {"active.py"})
        assert advanced is (replacement == "none")
        current = _row(prep, root)
        with closing(prep._connect()) as con:
            ref = con.execute(
                "SELECT content_hash,size,mtime_ns,needs_hash,rag_hash,generation FROM file_refs "
                "WHERE root=? AND path='active.py'", (root_text,),
            ).fetchone()
        if replacement == "none":
            assert current["phase"] == "hash"
            assert ref["size"] == path.stat().st_size
        else:
            assert replaced == [True]
            assert current["workspace"] == "replacement-workspace"
            assert current["phase"] == "inventory" and current["force_refresh"] == 1
            assert tuple(ref) == ("b" * 64, 999, 123, 0, "b" * 64, 77)
