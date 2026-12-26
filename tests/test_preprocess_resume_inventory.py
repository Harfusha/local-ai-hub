"""Changes during a project pause must be reconciled without watcher events."""
from contextlib import closing
import json
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("file_row_present", [False, True])
def test_unchanged_unwatched_inventory_recovers_lost_rag_rows(tmp_path, monkeypatch, file_row_present):
    from local_ai_hub.preprocess_cards import BUSINESS_SOURCE_SCAN_VERSION, PROJECT_PROMPT_VERSION

    root = tmp_path / "project"
    root.mkdir()
    (root / "service.py").write_text("def service():\n    return 42\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "fs_watcher_enabled": False, "idle_diagnostics_enabled": False},
        "features": {"rag": False}, "ollama": {"enabled": False},
    }
    rag = SimpleNamespace(workspace_id=lambda path: path,
                          indexed_paths=lambda **kwargs: {"service.py"} if file_row_present else set(),
                          indexed_chunk_paths=lambda **kwargs: set(),
                          indexed_lexical_paths=lambda **kwargs: set())
    prep = ProjectPreprocessor(config, SimpleNamespace(), rag,
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
        SimpleNamespace(), RepositoryTools(config))
    try:
        prep.enabled = True
        monkeypatch.setattr(prep, "_background_work_allowed", lambda: True)
        monkeypatch.setattr(prep, "_yield", lambda: False)
        assert prep.register(str(root))["success"]
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        with closing(prep._connect()) as con:
            con.execute("UPDATE file_refs SET content_hash='hash',rag_hash='hash',needs_hash=0,card_key='card' WHERE root=?", (str(root),))
            con.execute("INSERT INTO project_cards(root,card_json,revision_hash,updated_at) VALUES(?,?,'test',0)",
                (str(root), json.dumps({"project_prompt_version": PROJECT_PROMPT_VERSION,
                 "business_source_scan": {"version": BUSINESS_SOURCE_SCAN_VERSION, "status": "complete"}})))
            con.execute("UPDATE projects SET status='complete',phase='inventory',last_complete_at=1,force_refresh=0 WHERE root=?", (str(root),))
            con.commit()
        monkeypatch.setattr(prep, "_project_phase_allowed", lambda _root, phase: phase == "rag")
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        row = prep._project_row(str(root))
        assert row["phase"] == "rag" and row["status"] == "queued"
        with closing(prep._connect()) as con:
            assert con.execute("SELECT rag_hash FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] is None
    finally:
        prep.close()


@pytest.mark.parametrize("global_resume", [False, True])
def test_resume_reconciles_changes_missed_while_paused(tmp_path, monkeypatch, global_resume):
    root = tmp_path / "project"
    root.mkdir()
    (root / "old.py").write_text("old = 1\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "fs_watcher_enabled": False, "idle_diagnostics_enabled": False},
        "features": {"rag": False}, "ollama": {"enabled": False},
    }
    prep = ProjectPreprocessor(
        config, SimpleNamespace(), SimpleNamespace(workspace_id=lambda path: path),
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
        SimpleNamespace(), RepositoryTools(config),
    )
    try:
        prep.enabled = True
        monkeypatch.setattr(prep, "_background_work_allowed", lambda: True)
        monkeypatch.setattr(prep, "_yield", lambda: False)
        assert prep.register(str(root))["success"]
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        prep.pause(None if global_resume else str(root))
        (root / "old.py").unlink()
        (root / "new.py").write_text("new = 2\n", encoding="utf-8")
        prep.resume(None if global_resume else str(root))
        row = dict(prep._project_row(str(root)))
        assert row["phase"] == "inventory"
        assert row["inventory_request_generation"] > row["inventory_completed_generation"]
        # Resume leaves the durable generation fence for the normal scheduler
        # boundary to consume. Calling _step_inventory directly skips it.
        assert prep._step(row)
        with closing(prep._connect()) as con:
            paths = {r[0] for r in con.execute("SELECT path FROM file_refs WHERE root=?", (str(root),))}
        assert paths == {"new.py"}
    finally:
        prep.close()
