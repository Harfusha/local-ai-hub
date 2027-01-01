import json
import hashlib
from contextlib import closing
from unittest.mock import MagicMock

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.preprocess_registry import PreprocessRegistryMixin
from local_ai_hub.repo_tools import RepositoryTools


def test_full_graph_budget_allows_other_indexing_then_retries(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "module.py").write_text("def target(): return 1\n", encoding="utf-8")
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    services = MagicMock()
    services.evidence_store.recent_paths.return_value = []
    index = MagicMock()
    index.prune.return_value = {"success": True}
    index.files_needing_reindex.side_effect = lambda _root, refs: refs
    index.update_files_batch.return_value = {"budget_limited": True, "budget_limited_paths": ["module.py"]}
    prep = ProjectPreprocessor(cfg, services, MagicMock(), MagicMock(), MagicMock(), RepositoryTools(cfg), index)
    prep._init_db()
    prep._project_path_allowed = lambda *_a, **_kw: True
    prep._proactive_git_seeds = lambda *_a: []
    monkeypatch.setattr("local_ai_hub.code_index_demand.one_hop_related_files", lambda *_a, **_kw: [])
    prep._record_progress = lambda *_a: None
    transitions = []
    prep._set_project = lambda _root, **values: transitions.append(values)
    try:
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,updated_at) "
                        "VALUES(?,?,?,32,0,1,0)", (str(root), "module.py", "hash"))
        row = {"root": str(root), "generation": 1, "stats_json": '{"changed_files":1}'}
        for _ in range(4):
            prep._step_code_index(row)
            if transitions:
                break
        assert transitions[-1]["phase"] == "deterministic"
        assert json.loads(transitions[-1]["stats_json"])["code_index_deferred"] is True
        transitions.clear()
        row["stats_json"] = '{"code_index_deferred":true,"code_index_retry":true}'
        index.files_needing_reindex.side_effect = lambda *_a: []
        prep._step_code_index(row)
        assert transitions[-1]["phase"] == "complete"
        assert "code_index_deferred" not in json.loads(transitions[-1]["stats_json"])
    finally:
        prep.close()


def test_completion_waits_for_deferred_graph_and_preserves_retry_deadline(monkeypatch):
    from local_ai_hub.preprocess_storage import PreprocessStorageMixin

    def capture(self, root, **values):
        self.values = values

    monkeypatch.setattr(PreprocessStorageMixin, "_set_project", capture)

    class Registry(PreprocessRegistryMixin):
        def _project_row(self, root):
            return {"stats_json": '{"code_index_deferred":true}'}

    registry = Registry()
    registry._set_project("repo", phase="complete", status="complete", last_complete_at=1)
    assert registry.values["phase"] == "code_index" and registry.values["status"] == "waiting"
    assert registry.values["retry_after"] > 0 and "last_complete_at" not in registry.values
    assert json.loads(registry.values["stats_json"])["code_index_retry"] is True
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._project_row = lambda _root: {"status": "waiting", "last_error": "code_index_budget_limited"}
    pre._set_project = lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("wait was cleared"))
    pre._mark_step_recovered("repo")


def test_real_lexical_index_survives_graph_storage_limit(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    content = b"def searchable_target(): return 42\n"
    (root / "module.py").write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "code_index": {"max_index_bytes": 1},
           "preprocessing": {"enabled": False}}
    tools = RepositoryTools(cfg)
    index = CodeIndex(cfg, tools)
    monkeypatch.setattr(index, "update_files_batch", lambda *_a: (_ for _ in ()).throw(
        AssertionError("parser started despite an exhausted write budget")))
    services = MagicMock()
    services.evidence_store.recent_paths.return_value = []
    prep = ProjectPreprocessor(cfg, services, MagicMock(), MagicMock(), MagicMock(), tools, index)
    prep._init_db()
    prep._project_path_allowed = lambda *_a, **_kw: True
    prep._proactive_git_seeds = lambda *_a: []
    monkeypatch.setattr("local_ai_hub.code_index_demand.one_hop_related_files", lambda *_a, **_kw: [])
    prep._record_progress = lambda *_a: None
    try:
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO projects(root,workspace,status,phase,generation,registered_at,updated_at) "
                        "VALUES(?,?,'queued','code_index',1,0,0)", (str(root), "workspace"))
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,updated_at) "
                        "VALUES(?,?,?,?,0,1,0)", (str(root), "module.py", digest, len(content)))
        for _ in range(5):
            prep._step_code_index(dict(prep._project_row(str(root))))
            if prep._project_row(str(root))["phase"] == "deterministic":
                break
        assert prep._project_row(str(root))["phase"] == "deterministic"
        for _ in range(5):
            prep._step_lexical(dict(prep._project_row(str(root))))
            if prep._project_row(str(root))["phase"] == "rag":
                break
        with closing(prep._connect()) as con:
            assert "searchable_target" in con.execute("SELECT text FROM source_index WHERE root=?", (str(root),)).fetchone()[0]
        prep._set_project(str(root), phase="complete", status="complete", last_complete_at=1)
        row = prep._project_row(str(root))
        assert row["phase"] == "code_index" and row["status"] == "waiting" and row["retry_after"] > 0
    finally:
        prep.close()
        index.close()
