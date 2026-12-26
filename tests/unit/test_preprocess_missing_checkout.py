import sqlite3
import time
from contextlib import closing

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor


@pytest.mark.parametrize("entry", ["step", "inventory"])
def test_missing_checkout_retains_registration_and_index(tmp_path, monkeypatch, entry):
    root = tmp_path / "temporarily-unmounted"
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    prep = ProjectPreprocessor(config, None, None, None, None, None)
    try:
        now = time.time()
        with closing(sqlite3.connect(prep.db_path)) as con:
            con.execute("INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
                        "VALUES(?,?,'queued','inventory',?,?)", (str(root), "workspace", now, now))
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,updated_at) "
                        "VALUES(?,'kept.py','hash',1,1,?)", (str(root), now))
            con.commit()
        monkeypatch.setattr(prep, "_background_work_allowed", lambda: True)
        monkeypatch.setattr(prep, "unregister", lambda *a, **k: pytest.fail("unexpected purge"))
        row = dict(prep._project_row(str(root)))
        assert not (prep._step(row) if entry == "step" else prep._step_inventory(row))
        with closing(sqlite3.connect(prep.db_path)) as con:
            assert con.execute("SELECT status,last_error FROM projects WHERE root=?", (str(root),)).fetchone() == (
                "waiting", "project_root_missing")
            assert con.execute("SELECT path FROM file_refs WHERE root=?", (str(root),)).fetchone() == ("kept.py",)
    finally:
        prep.close()
