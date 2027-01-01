import contextlib
import json
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("race", ["none", "profile", "inventory", "resume", "resume_replaced", "resume_requested"])
def test_project_card_rejects_replaced_registration(tmp_path, monkeypatch, race):
    root = tmp_path / "project"
    root.mkdir()
    (root / "example.py").write_text("value = 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    repo_tools = RepositoryTools(config)
    services = SimpleNamespace(repo_profile=repo_tools.project_profile, repo_map=repo_tools.repo_map)
    pre = ProjectPreprocessor(config, services, None,
                              SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                              None, repo_tools)
    monkeypatch.setattr(pre, "_configured_preprocessing_model", lambda: None)
    try:
        now = time.time()
        with contextlib.closing(pre._connect()) as con:
            con.execute("""INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source,
                inventory_request_generation,inventory_completed_generation,stats_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(root), "old-workspace", "running", "project", 1, 0, now, now, 0, 0, 0, "test", 1, 1, "{}"))
            con.execute("INSERT INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                        (str(root), "old-revision", '{"sentinel":true}', now))
            con.commit()
        selected = dict(pre._project_row(str(root)))
        replaced = []

        def replace_registration():
            if replaced:
                return
            with contextlib.closing(pre._connect()) as con:
                con.execute("""UPDATE projects SET workspace=?,registered_at=?,status='queued'
                    WHERE root=?""", ("new-workspace", now + 1, str(root)))
                con.commit()
            replaced.append(dict(pre._project_row(str(root))))

        if race == "profile":
            original = services.repo_profile

            def profile(*args, **kwargs):
                result = original(*args, **kwargs)
                replace_registration()
                return result

            monkeypatch.setattr(services, "repo_profile", profile)
        elif race == "inventory":
            original = pre._project_business_inventory_with_links

            def inventory(*args, **kwargs):
                result = original(*args, **kwargs)
                replace_registration()
                return result

            monkeypatch.setattr(pre, "_project_business_inventory_with_links", inventory)
        assert pre._step_project(selected) is (race == "none" or race.startswith("resume"))
        if race.startswith("resume"):
            # Replay a completed business page scan with its original finish phase.
            with contextlib.closing(pre._connect()) as con, con:
                data = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (str(root),)).fetchone()[0])
                data["business_logic_page_scan"] = {"status": "complete", "finish_phase": "file_card_enrichment"}
                con.execute("UPDATE project_cards SET card_json=? WHERE root=?", (json.dumps(data), str(root)))
                con.execute("UPDATE projects SET phase='project',status='running' WHERE root=?", (str(root),))
            selected = dict(pre._project_row(str(root)))
            finish = pre._finish_project_card_step

            def resume(row):
                if race == "resume_replaced":
                    replace_registration()
                elif race == "resume_requested":
                    with contextlib.closing(pre._connect()) as con, con:
                        con.execute("UPDATE projects SET force_refresh=1,inventory_request_generation=2 WHERE root=?",
                                    (str(root),))
                    replaced.append(dict(pre._project_row(str(root))))
                return finish(row)

            monkeypatch.setattr(pre, "_finish_project_card_step", resume)
            assert pre._step_project(selected) is (race == "resume")
            after = dict(pre._project_row(str(root)))
            if race == "resume":
                assert after["phase"] == after["status"] == "complete"
            else:
                assert after == replaced[0]
            return
        with contextlib.closing(pre._connect()) as con:
            card = dict(con.execute("SELECT * FROM project_cards WHERE root=?", (str(root),)).fetchone())
        current = dict(pre._project_row(str(root)))
        if race == "none":
            assert card["revision_hash"] != "old-revision"
            assert current["phase"] != "project"
        else:
            assert len(replaced) == 1
            assert current == replaced[0]
            assert card["revision_hash"] == "old-revision"
            assert card["card_json"] == '{"sentinel":true}'
            assert card["updated_at"] == now
    finally:
        pre.close()
