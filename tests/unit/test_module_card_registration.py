import contextlib
import hashlib
import json
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import PREPROCESS_ANALYZER_VERSION, ProjectPreprocessor
from local_ai_hub.preprocess_card_store import path_file_card_key
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("race", [False, True])
@pytest.mark.parametrize("has_module", [False, True])
def test_module_step_respects_registration(tmp_path, monkeypatch, race, has_module):
    root = tmp_path / "project"
    root.mkdir()
    root = str(root)
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {
            "enabled": False, "fs_watcher_enabled": False,
            "prefer_deterministic_modules": True, "disable_llm_card_synthesis": True,
        },
    }
    pre = ProjectPreprocessor(
        config, None, None,
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
        None, RepositoryTools(config),
    )
    now = time.time()

    def replace_registration():
        with contextlib.closing(pre._connect()) as con, con:
            con.execute(
                "UPDATE projects SET workspace=?, registered_at=?, status='queued', phase='modules' WHERE root=?",
                ("replacement-workspace", now + 1, root),
            )

    try:
        with contextlib.closing(pre._connect()) as con, con:
            con.execute(
                """INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                   registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source,
                   inventory_request_generation,inventory_completed_generation,stats_json)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (root, "original-workspace", "running", "modules", 1, 0,
                 now, now, 0, 0, 0, "test", 1, 1, "{}"),
            )
            if has_module:
                path = "package/example.py"
                digest = hashlib.sha256(b"synthetic module").hexdigest()
                key = path_file_card_key(digest, "deterministic", root, path)
                card = json.dumps({"purpose": "fixture", "epistemic_class": "deterministic_fact"})
                con.execute(
                    """INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,
                       card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,0)""",
                    (key, digest, "deterministic", PREPROCESS_ANALYZER_VERSION, card, now, now),
                )
                con.execute(
                    """INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at,card_key)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (root, path, digest, 16, 1, 0, 1, now, key),
                )

        selected = dict(pre._project_row(root))
        real_select = pre._modules_needing_card
        calls = []

        def select(*args, **kwargs):
            result = real_select(*args, **kwargs)
            assert bool(result) is has_module
            if race and not has_module:
                replace_registration()
            return result

        def module_card(*args):
            calls.append(args)
            if race:
                replace_registration()
            return {"success": True, "confidence": 1.0, "card": {"purpose": "fixture module"}}

        monkeypatch.setattr(pre, "_modules_needing_card", select)
        pre.deterministic = SimpleNamespace(module_card=module_card)
        progressed = pre._step_module(selected)
        current = dict(pre._project_row(root))
        with contextlib.closing(pre._connect()) as con:
            stored = con.execute("SELECT COUNT(*) FROM module_cards WHERE root=?", (root,)).fetchone()[0]
        if race:
            assert progressed is False
            assert current["workspace"] == "replacement-workspace"
            assert current["phase"] == "modules"
            assert stored == 0
        else:
            assert progressed is True
            assert current["phase"] == ("modules" if has_module else "project")
            assert stored == int(has_module)
        assert len(calls) == int(has_module)
    finally:
        pre.close()
