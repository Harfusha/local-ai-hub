import json
import time
from contextlib import closing

import pytest

from local_ai_hub.preprocess_cards import BUSINESS_SOURCE_SCAN_VERSION, PROJECT_PROMPT_VERSION

from test_preprocess_rag_projection_loop import _build, _row


@pytest.mark.parametrize("event", ["more", "complete", "writer", "watcher", "missing", "unchanged"])
def test_unchanged_inventory_audit_is_bound_to_registration(tmp_path, monkeypatch, event):
    with _build(tmp_path, monkeypatch) as (root, prep, _rag, _embed):
        root_text = str(root)
        with closing(prep._connect()) as con, con:
            con.execute(
                "UPDATE projects SET phase='inventory',status='queued',force_refresh=0,last_complete_at=?,"
                "inventory_request_generation=inventory_completed_generation WHERE root=?",
                (time.time(), root_text),
            )
            con.execute("UPDATE file_refs SET rag_hash=content_hash,card_key='fixture' WHERE root=?", (root_text,))
            card = {"project_prompt_version": PROJECT_PROMPT_VERSION,
                    "business_source_scan": {"version": BUSINESS_SOURCE_SCAN_VERSION}}
            con.execute("INSERT OR REPLACE INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                        (root_text, "fixture", json.dumps(card), time.time()))
        monkeypatch.setattr(prep, "_pending_stub_cards", lambda *_args: 0)
        monkeypatch.setattr(prep, "_rag_reindex_paths", lambda *_args, **_kwargs: [])
        snapshot = _row(prep, root)
        calls = []

        def replace_registration():
            with closing(prep._connect()) as con, con:
                if event == "watcher":
                    con.execute("UPDATE projects SET inventory_request_generation=inventory_request_generation+1,"
                                "force_refresh=1 WHERE root=?", (root_text,))
                else:
                    con.execute(
                        "UPDATE projects SET workspace='replacement-workspace',registered_at=registered_at+1,"
                        "phase='inventory',status='queued',force_refresh=1 WHERE root=?", (root_text,),
                    )

        def late_audit(_root, _workspace, **_kwargs):
            calls.append(_workspace)
            if event not in {"unchanged", "writer"}:
                replace_registration()
            return event == "more"

        if event == "missing":
            def read_index(*, workspace, paths):
                calls.append(workspace)
                replace_registration()
                return set()

            monkeypatch.setattr(prep.rag, "indexed_paths", read_index)
            monkeypatch.setattr(prep.rag, "indexed_lexical_paths", lambda **kwargs: set())
        else:
            monkeypatch.setattr(prep, "_audit_rag_sync_batch", late_audit)
        if event == "writer":
            original_write = prep._write_retry

            def delayed_write(operation, **kwargs):
                if calls:
                    replace_registration()
                return original_write(operation, **kwargs)

            monkeypatch.setattr(prep, "_write_retry", delayed_write)
        woken = []
        monkeypatch.setattr(prep, "_wake_discovered_worktrees", woken.append)
        advanced = prep._step_inventory(snapshot)
        assert calls == [snapshot["workspace"]]
        current = _row(prep, root)
        if event == "unchanged":
            assert advanced is True and current["phase"] == "complete"
            assert woken == [root_text]
            return
        if event == "missing":
            with closing(prep._connect()) as con:
                assert con.execute("SELECT COUNT(*) FROM file_refs WHERE rag_hash IS NULL").fetchone()[0] == 0
        assert not woken
        assert advanced is False
        if event == "watcher":
            assert current["inventory_request_generation"] > current["inventory_completed_generation"]
            assert current["phase"] == "inventory" and current["force_refresh"] == 1
            return
        assert current["workspace"] == "replacement-workspace"
        assert current["phase"] == "inventory"
        assert current["force_refresh"] == 1
