import contextlib
import hashlib
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("needs_hash,request_changed", [(False, False), (True, False), (False, True)])
def test_enriched_card_store_rechecks_pending_hash(tmp_path, monkeypatch, needs_hash, request_changed):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    pre = ProjectPreprocessor(config, None, None,
                              SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                              None, RepositoryTools(config))
    digest = hashlib.sha256(b"original source").hexdigest()
    captures = []
    monkeypatch.setattr(pre, "_capture_preprocessing_training_example", lambda *args: captures.append(args))
    try:
        now = time.time()
        with contextlib.closing(pre._connect()) as con:
            con.execute("""INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source,
                inventory_request_generation,inventory_completed_generation,stats_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(root), "workspace", "running", "files", 1, 0, now, now, 0, 0, now, "test", 1, 1, "{}"))
            con.execute("""INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at)
                VALUES(?,?,?,?,?,?,?,?)""", (str(root), "example.py", digest, 15, 1, 0, 1, now))
            con.commit()
            item = con.execute("SELECT * FROM file_refs WHERE root=? AND path=?",
                               (str(root), "example.py")).fetchone()
        snapshot = dict(pre._project_row(str(root)))
        claim = pre._claim_file_card_enrichment(digest, "synthetic-model")
        assert claim is not None
        # A watcher marks the source dirty after dispatch, before publication.
        with contextlib.closing(pre._connect()) as con:
            con.execute("UPDATE file_refs SET needs_hash=? WHERE root=? AND path=?",
                        (int(needs_hash), str(root), "example.py"))
            if request_changed:
                con.execute("UPDATE projects SET inventory_request_generation=inventory_request_generation+1 WHERE root=?",
                            (str(root),))
            con.commit()
        stored = pre._store_file_card(str(root), item, "synthetic-card", {"purpose": "fixture"},
                                      "synthetic-model", digest, enrichment_claim=claim, expected_snapshot=snapshot)
        with contextlib.closing(pre._connect()) as con:
            ref = con.execute("SELECT card_key,content_hash,needs_hash FROM file_refs WHERE root=? AND path=?",
                              (str(root), "example.py")).fetchone()
            cards = con.execute("SELECT COUNT(*) FROM content_cards").fetchone()[0]
            state = con.execute("""SELECT status,claim_id FROM file_card_enrichment
                WHERE content_hash=? AND model=? AND pipeline_version=?""", claim[:3]).fetchone()
        assert ref["content_hash"] == digest
        assert ref["needs_hash"] == int(needs_hash)
        if needs_hash or request_changed:
            assert stored is False
            assert ref["card_key"] is None
            assert cards == 0
            assert state["status"] == "running"
            assert state["claim_id"] == claim.claim_id
            assert captures == []
        else:
            assert stored is True
            assert ref["card_key"] == "synthetic-card"
            assert cards == 1
            assert state["status"] == "complete"
            assert len(captures) == 1
    finally:
        pre.close()
