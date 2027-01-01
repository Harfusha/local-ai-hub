import sqlite3
import time
from contextlib import closing

import pytest

from test_preprocess_rag_projection_loop import _build, _row


@pytest.mark.parametrize("replace_registration", [False, True])
def test_changed_inventory_publication_is_bound_to_registration(tmp_path, monkeypatch, replace_registration):
    with _build(tmp_path, monkeypatch) as (root, prep, _rag, _embed):
        root_text = str(root)
        path = root / "package.json"
        path.write_text('{"name":"changed-fixture","scripts":{"test":"fixture"}}\n', encoding="utf-8")
        with closing(prep._connect()) as con, con:
            con.execute(
                "UPDATE projects SET phase='inventory',status='queued',force_refresh=0,last_complete_at=?,"
                "inventory_request_generation=inventory_completed_generation WHERE root=?",
                (time.time(), root_text),
            )
        snapshot = _row(prep, root)
        inventory = prep.repo_tools.file_inventory
        scans = []

        def scan_then_replace(*args, **kwargs):
            result = inventory(*args, **kwargs)
            assert result["success"] and result["complete"]
            scans.append(True)
            if replace_registration:
                # Replace after the real scan and before its file_refs publication.
                with closing(prep._connect()) as con, con:
                    con.execute(
                        "UPDATE projects SET workspace='replacement-workspace',registered_at=registered_at+1,"
                        "generation=77,phase='inventory',status='queued',force_refresh=1 WHERE root=?",
                        (root_text,),
                    )
                    con.execute(
                        "UPDATE file_refs SET content_hash=?,size=999,mtime_ns=123,needs_hash=0,"
                        "rag_hash=?,generation=77 WHERE root=? AND path='package.json'",
                        ("b" * 64, "b" * 64, root_text),
                    )
            return result

        monkeypatch.setattr(prep.repo_tools, "file_inventory", scan_then_replace)
        prep._step_inventory(snapshot)
        assert scans == [True]
        current = _row(prep, root)
        with closing(prep._connect()) as con:
            ref = con.execute(
                "SELECT content_hash,size,mtime_ns,needs_hash,rag_hash,generation FROM file_refs "
                "WHERE root=? AND path='package.json'", (root_text,),
            ).fetchone()
        if replace_registration:
            assert current["workspace"] == "replacement-workspace"
            assert current["phase"] == "inventory" and current["force_refresh"] == 1
            assert tuple(ref) == ("b" * 64, 999, 123, 0, "b" * 64, 77)
        else:
            assert current["phase"] == "hash"
            assert ref["size"] == path.stat().st_size and ref["needs_hash"] == 1


def test_changed_inventory_rolls_back_refs_when_phase_write_fails(tmp_path, monkeypatch):
    with _build(tmp_path, monkeypatch) as (root, prep, _rag, _embed):
        (root / "added.py").write_text("value = 1\n", encoding="utf-8")
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET phase='inventory', status='queued' WHERE root=?", (str(root),))
            con.execute("""CREATE TRIGGER reject_phase BEFORE UPDATE OF phase ON projects
                           WHEN NEW.phase='hash' BEGIN SELECT RAISE(ABORT,'reject phase'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="reject phase"):
            prep._step_inventory(_row(prep, root))
        with closing(prep._connect()) as con:
            assert con.execute("SELECT 1 FROM file_refs WHERE root=? AND path='added.py'",
                               (str(root),)).fetchone() is None
            assert _row(prep, root)["phase"] == "inventory"
