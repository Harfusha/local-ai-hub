from contextlib import closing
import json
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_refresh_business_logic_queues_only_selected_project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {}}
    prep = ProjectPreprocessor(
        cfg, SimpleNamespace(), SimpleNamespace(index_reset=False, workspace_id=lambda _: "workspace"),
        SimpleNamespace(), SimpleNamespace(), RepositoryTools(cfg),
    )
    try:
        prep.enabled = True
        prep._background_work_allowed = lambda: True
        prep._wake_all = lambda: None
        resolved = prep._root(str(root))

        def seed(con):
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) VALUES(?,?,?,?,?,?)",
                (resolved, "workspace", "complete", "complete", 1, 1),
            )
            con.execute(
                "INSERT INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                (resolved, "revision", json.dumps({"business_logic": {"status": "draft"}}), 1),
            )

        prep._write_retry(seed)
        lock = prep._project_step_lock(resolved)
        with lock:
            assert prep.refresh_business_logic(resolved)["retryable"] is True
        prep._paused.set()
        try:
            assert prep.refresh_business_logic(resolved)["error"] == "preprocessing paused"
        finally:
            prep._paused.clear()
        assert prep.refresh_business_logic(resolved)["queued"] is True
        with closing(prep._connect()) as con:
            row = con.execute("SELECT phase,status,force_refresh FROM projects WHERE root=?", (resolved,)).fetchone()
            card = con.execute("SELECT revision_hash,card_json FROM project_cards WHERE root=?", (resolved,)).fetchone()
        assert tuple(row) == ("project", "queued", 0)
        assert card["revision_hash"] == "revision"
        assert json.loads(card["card_json"])["synthesis_pending"] is True
        assert prep.refresh_business_logic(resolved)["retryable"] is True
        assert prep.refresh_business_logic(str(tmp_path / "missing"))["terminal"] is True
    finally:
        prep.close()
