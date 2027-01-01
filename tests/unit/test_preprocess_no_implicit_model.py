from types import SimpleNamespace
from contextlib import closing
import json

import pytest
from local_ai_hub.basalt_profiles import MINICPM_MODEL

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("model", ["", MINICPM_MODEL])
def test_module_without_configured_model_uses_local_summary(model):
    prep = object.__new__(ProjectPreprocessor)
    prep.config = {"models": {}, "preprocessing": {"model": model}}
    prep.cfg = prep.config["preprocessing"]
    prep.deterministic = None
    prep.background_gpu = SimpleNamespace(ready=lambda: (_ for _ in ()).throw(AssertionError("unexpected model")))
    prep._modules_needing_card = lambda _root, *, prefix_limit=None, needed_limit=None: [("docs", "revision", [{
        "path": "README.md", "card": {"purpose": "Project overview", "epistemic_class": "deterministic_fact"},
    }])]
    prep._derived_epistemic_class = lambda _cards: "deterministic_fact"
    stored = []
    prep._store_module_card = lambda *args: stored.append(args)
    assert prep._step_module({"root": "project"}) is True
    assert len(stored) == 1
    assert prep._configured_preprocessing_model() == model


@pytest.mark.parametrize("model", ["", MINICPM_MODEL])
def test_project_without_configured_model_commits_local_revision(tmp_path, model):
    root = tmp_path / "project"
    root.mkdir()
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "reject_temp_projects": False, "model": model}}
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
        assert json.loads(saved["card_json"])["business_logic"]["page_scan"]["status"] == "disabled"
        assert prep._configured_preprocessing_model() == model
        assert not prep._file_card_enrichment_enabled()
        assert prep._step_project(row)
        with closing(prep._connect()) as con:
            assert con.execute("SELECT revision_hash FROM project_cards WHERE root=?", (str(root),)).fetchone()[0] == saved["revision_hash"]
    finally:
        prep.close()


def test_unsupported_mini_structured_direct_guard_precedes_budget_or_worker():
    prep = object.__new__(ProjectPreprocessor)
    prep.config = {"preprocessing": {"model": MINICPM_MODEL}}
    result = prep._run_background_generate(MINICPM_MODEL, "fixture", "system", {"type": "object"},
                                           32, "preprocess:file-card")
    assert result["error_code"] == "basalt_mini_request_unsupported"
    assert result["operation_not_started"] and result["request_not_sent"]
    assert result["terminal"] is True and result["retryable"] is False
