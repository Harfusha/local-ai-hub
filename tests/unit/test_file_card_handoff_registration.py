import contextlib
import hashlib
import sqlite3
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("race", ["none", "replacement", "force_refresh", "queued", "rehash", "cache", "cache_rehash", "cache_hit", "rollback"])
def test_file_card_batch_respects_new_registration_and_refresh(tmp_path, monkeypatch, race):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False, "file_card_max_bytes": 100}}
    pre = ProjectPreprocessor(config, None, None,
                              SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                              None, RepositoryTools(config))
    digest = hashlib.sha256(b"oversized fixture").hexdigest()
    try:
        now = time.time()
        with contextlib.closing(pre._connect()) as con:
            con.execute("""INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source,
                inventory_request_generation,inventory_completed_generation,stats_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(root), "old-workspace", "running", "files", 1, 0, now, now, 0, 0, 0, "test", 1, 1, "{}"))
            con.execute("""INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at)
                VALUES(?,?,?,?,?,?,?,?)""", (str(root), "large.py", digest, 200, 1, 0, 1, now))
            con.commit()
        selected = dict(pre._project_row(str(root)))
        after_race = []

        def find_items(*args, **kwargs):
            if race not in {"none", "cache_hit", "rollback"}:
                with contextlib.closing(pre._connect()) as con:
                    if race in {"replacement", "cache"}:
                        con.execute("""UPDATE projects SET workspace=?,registered_at=?,status='queued'
                            WHERE root=?""", ("new-workspace", now + 1, str(root)))
                    elif race == "queued":
                        con.execute("UPDATE projects SET force_refresh=1, "
                                    "inventory_request_generation=inventory_request_generation+1 WHERE root=?",
                                    (str(root),))
                    elif race in {"rehash", "cache_rehash"}:
                        con.execute("UPDATE file_refs SET needs_hash=1 WHERE root=?", (str(root),))
                    else:
                        # Durable forced inventory request arriving while the
                        # previous file-card worker was searching for items.
                        con.execute("""UPDATE projects SET phase='inventory',status='queued',force_refresh=1,
                            inventory_request_generation=inventory_request_generation+1 WHERE root=?""", (str(root),))
                    con.commit()
                after_race.append(dict(pre._project_row(str(root))))
            if race.startswith("cache"):
                with contextlib.closing(pre._connect()) as con:
                    return [con.execute("SELECT * FROM file_refs WHERE root=?", (str(root),)).fetchone()]
            return []

        monkeypatch.setattr(pre, "_find_next_files", find_items)
        if race.startswith("cache"):
            from local_ai_hub.preprocess import PREPROCESS_ANALYZER_VERSION
            with contextlib.closing(pre._connect()) as con, con:
                con.execute("""INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,
                            card_json,created_at,accessed_at,hits) VALUES('key',?,'deterministic',?,'{}',1,1,0)""",
                            (digest, PREPROCESS_ANALYZER_VERSION))
            monkeypatch.setattr(pre, "_reusable_file_card", lambda *_a, **_kw: True)
        if race == "rollback":
            with contextlib.closing(pre._connect()) as con, con:
                con.execute("""CREATE TRIGGER reject_handoff BEFORE UPDATE OF phase ON projects
                               WHEN NEW.phase='serena_optional' BEGIN SELECT RAISE(ABORT,'reject handoff'); END""")
            with pytest.raises(sqlite3.IntegrityError, match="reject handoff"):
                pre._step_file_card(selected)
        else:
            progressed = pre._step_file_card(selected)
        with contextlib.closing(pre._connect()) as con:
            ref = con.execute("SELECT card_key FROM file_refs WHERE root=? AND path='large.py'", (str(root),)).fetchone()
            cards = con.execute("SELECT COUNT(*) FROM content_cards").fetchone()[0]
        current = dict(pre._project_row(str(root)))
        if race == "rollback":
            assert current == selected
            assert cards == 0 and ref[0] is None
        elif race == "none":
            assert current["phase"] == "serena_optional"
            assert current["force_refresh"] == 0
            assert ref[0] is not None
            assert cards == 1 and progressed is True
        elif race == "cache_hit":
            assert progressed is True and ref[0] == "key"
            with contextlib.closing(pre._connect()) as con:
                assert con.execute("SELECT hits FROM content_cards").fetchone()[0] == 1
        else:
            assert current == after_race[0]
            assert ref[0] is None
            assert cards == (1 if race.startswith("cache") else 0)
            assert progressed is False
            if race.startswith("cache"):
                with contextlib.closing(pre._connect()) as con:
                    assert con.execute("SELECT hits FROM content_cards").fetchone()[0] == 0
    finally:
        pre.close()
