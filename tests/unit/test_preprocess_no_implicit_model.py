from types import SimpleNamespace
from contextlib import closing
import json

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_module_without_configured_model_uses_local_summary():
    prep = object.__new__(ProjectPreprocessor)
    prep.config = {"models": {}, "preprocessing": {}}
    prep.cfg = {}
    prep.deterministic = None
    prep.background_gpu = SimpleNamespace(ready=lambda: (_ for _ in ()).throw(AssertionError("unexpected model")))
    prep._modules_needing_card = lambda _root, *, prefix_limit=None: [("docs", "revision", [{
        "path": "README.md", "card": {"purpose": "Project overview", "epistemic_class": "deterministic_fact"},
    }])]
    prep._derived_epistemic_class = lambda _cards: "deterministic_fact"
    stored = []
    prep._store_module_card = lambda *args: stored.append(args)
    assert prep._step_module({"root": "project"}) is True
    assert len(stored) == 1


def test_project_without_configured_model_commits_local_revision(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    noop = SimpleNamespace()
    services = SimpleNamespace(repo_profile=lambda *_: {}, repo_map=lambda *_: {})
    prep = ProjectPreprocessor(cfg, services, SimpleNamespace(index_reset=False, workspace_id=lambda _: "test"),
                               noop, noop, RepositoryTools(cfg))
    try:
        prep.deterministic = None
        prep.enabled = True
        prep.status = lambda *_: {"success": True}
        assert prep.register(str(root))["success"]
        row = {"root": str(root), "phase": "project"}
        assert prep._step_project(row)
        with closing(prep._connect()) as con:
            saved = con.execute("SELECT revision_hash,card_json FROM project_cards WHERE root=?", (str(root),)).fetchone()
        assert saved and json.loads(saved["card_json"])["synthesis_disabled"] is True
        assert prep._step_project(row)
        with closing(prep._connect()) as con:
            assert con.execute("SELECT revision_hash FROM project_cards WHERE root=?", (str(root),)).fetchone()[0] == saved["revision_hash"]
    finally:
        prep.close()
