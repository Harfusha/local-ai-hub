import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("replace_registration", ["none", "selected", "claimed", "generation"])
def test_step_rejects_replaced_registration_in_same_phase(tmp_path, monkeypatch, replace_registration):
    root = tmp_path / "project"
    root.mkdir()
    root_text = str(root)
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False},
              "features": {"rag": False}}
    prep = ProjectPreprocessor(config, services=SimpleNamespace(), rag=None,
                               scheduler=SimpleNamespace(), runtime=None, repo_tools=RepositoryTools(config))
    prep._background_work_allowed = lambda: True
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
        selected = dict(prep._project_row(root_text))

        def replace():
            with closing(prep._connect()) as con, con:
                if replace_registration == "generation":
                    con.execute("UPDATE projects SET inventory_request_generation=2,"
                                "inventory_completed_generation=2,updated_at=? WHERE root=?",
                                (now + 1, root_text))
                    return
                con.execute(
                    "UPDATE projects SET workspace='replacement',registered_at=?,generation=2,"
                    "status='queued',updated_at=? WHERE root=?", (now + 1, now + 1, root_text),
                )
        if replace_registration in {"selected", "generation"}:
            replace()
        claims = []
        claim = prep._claim_project_step

        def observe_claim(*args, **kwargs):
            result = claim(*args, **kwargs)
            claims.append(result)
            if result and replace_registration == "claimed":
                replace()
            return result

        monkeypatch.setattr(prep, "_claim_project_step", observe_claim)
        assert prep._step(selected) is (replace_registration == "none")
        current = dict(prep._project_row(root_text))
        if replace_registration != "none":
            assert current["workspace"] == ("original" if replace_registration == "generation" else "replacement")
            assert current["phase"] == "rag" and current["status"] == "queued"
            assert current["updated_at"] == now + 1
            assert claims == ([True] if replace_registration == "claimed" else [])
        else:
            assert current["phase"] == "files"
            assert claims == [True]
    finally:
        prep.close()


def test_recheck_does_not_clear_replacement_error_during_maintenance(tmp_path, monkeypatch):
    root = str(tmp_path / "repo")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    prep = ProjectPreprocessor(config, None, None, SimpleNamespace(), None, RepositoryTools(config))
    try:
        with closing(prep._connect()) as con, con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,registered_at,updated_at) "
                "VALUES(?, 'original','complete','complete',1,100,100)", (root,),
            )
        selected = dict(prep._project_row(root))

        def replace():
            with closing(prep._connect()) as con, con:
                con.execute(
                    "UPDATE projects SET workspace='new',registered_at=200,phase='inventory',"
                    "status='waiting',last_error='inventory_incomplete',retry_after=500 WHERE root=?", (root,),
                )

        monkeypatch.setattr(prep, "_run_idle_database_maintenance", replace)
        advanced = prep._step_complete(selected)
        current = prep._project_row(root)
        assert current["workspace"] == "new"
        assert current["status"] == "waiting"
        assert current["last_error"] == "inventory_incomplete"
        assert current["retry_after"] == 500
        assert advanced is False
    finally:
        prep.close()
