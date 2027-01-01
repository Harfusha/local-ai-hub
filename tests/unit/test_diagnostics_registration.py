import contextlib
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("race", ["none", "replacement", "refresh", "profile", "command", "cleanup", "success"])
def test_diagnostics_preserves_new_registration_or_request(tmp_path, monkeypatch, race):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    pre = ProjectPreprocessor(config, None, None,
                              SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                              None, RepositoryTools(config))
    try:
        now = time.time()
        with contextlib.closing(pre._connect()) as con:
            con.execute("""INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source,
                inventory_request_generation,inventory_completed_generation,stats_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(root), "old-workspace", "running", "diagnostics", 1, 0, now, now, 0, 0, 0, "test", 1, 1, "{}"))
            con.commit()
        selected = dict(pre._project_row(str(root)))
        original_set = pre._set_project
        after_race = []

        def set_after_race(*args, **kwargs):
            if race in {"replacement", "refresh"} and not after_race:
                with contextlib.closing(pre._connect()) as con:
                    if race == "replacement":
                        con.execute("""UPDATE projects SET workspace=?,registered_at=?,status='queued'
                            WHERE root=?""", ("new-workspace", now + 1, str(root)))
                    else:
                        con.execute("""UPDATE projects SET inventory_request_generation=inventory_request_generation+1,
                            force_refresh=1 WHERE root=?""", (str(root),))
                    con.commit()
                after_race.append(dict(pre._project_row(str(root))))
            return original_set(*args, **kwargs)

        monkeypatch.setattr(pre, "_set_project", set_after_race)
        calls = []
        if race in {"profile", "command", "cleanup", "success"}:
            pre.cfg["idle_diagnostics_enabled"] = True
            monkeypatch.setattr(pre, "_gpu_yield", lambda: False)
            monkeypatch.setattr(pre, "_scheduler_background_allowed", lambda: True)

            def replace():
                with contextlib.closing(pre._connect()) as con, con:
                    con.execute("UPDATE projects SET workspace='new',registered_at=registered_at+1 WHERE root=?",
                                (str(root),))
                after_race.append(dict(pre._project_row(str(root))))

            def profile(_root):
                if race == "profile":
                    replace()
                return {"validation_commands": [{"argv": ["fixture-only"]}]}

            def run(*args, **kwargs):
                calls.append(args)
                if race != "success":
                    replace()
                if race == "cleanup":
                    class Unconfirmed(RuntimeError):
                        cleanup_confirmed = False
                    raise Unconfirmed("cleanup pending")
                return SimpleNamespace(stdout="fixture", stderr="", returncode=0)

            pre.services = SimpleNamespace(repo_profile=profile)
            monkeypatch.setattr(pre, "_project_profile", lambda _, value: value)
            monkeypatch.setattr("local_ai_hub.process_utils.run_hidden", run)
        if race == "cleanup":
            with pytest.raises(RuntimeError, match="cleanup pending"):
                pre._step_diagnostics(selected)
        else:
            assert pre._step_diagnostics(selected) is (race in {"none", "success"})
        assert len(calls) == int(race in {"command", "cleanup", "success"})
        with contextlib.closing(pre._connect()) as con:
            count = con.execute("SELECT COUNT(*) FROM diagnostic_baselines").fetchone()[0]
            assert count == int(race == "success")
        current = dict(pre._project_row(str(root)))
        if race in {"none", "success"}:
            assert current["phase"] == "complete"
            assert current["status"] == "complete"
            assert current["last_complete_at"] >= now
        else:
            assert len(after_race) == 1
            assert current == after_race[0]
            assert current["last_complete_at"] is None
            if race == "refresh":
                assert current["force_refresh"] == 1
                assert current["inventory_request_generation"] == 2
    finally:
        pre.close()
