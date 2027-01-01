from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor, _RetryablePreprocessingError
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("interruption", ["rename", "paused", "new_request", "publishing_recheck", "permission"])
def test_hash_disappearance_reconciles_only_current_project(tmp_path, monkeypatch, interruption):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "orders.py"
    source.write_text("value = 1\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "reject_temp_projects": False},
    }
    tools = RepositoryTools(config)
    rag = SimpleNamespace(workspace_id=lambda root: "workspace")
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, tools)
    prep.enabled = True
    key = str(root.resolve())
    original_hash = tools._hash_file_only

    def interrupted_hash(path):
        if interruption == "permission":
            raise PermissionError("temporary access failure")
        source.rename(tmp_path / "moved.py")
        if interruption == "paused":
            with closing(prep._connect()) as con:
                con.execute("UPDATE projects SET paused=1,status='paused' WHERE root=?", (key,))
                con.commit()
        elif interruption in ("new_request", "publishing_recheck"):
            assert prep.request_project_inventory(key, content_recheck=interruption == "publishing_recheck")
        return original_hash(path)

    monkeypatch.setattr(tools, "_hash_file_only", interrupted_hash)
    try:
        prep.register(key)
        if interruption == "publishing_recheck":
            assert prep.request_project_inventory(key)
        assert prep._step_inventory(dict(prep._project_row(key)))
        before = dict(prep._project_row(key))
        if interruption == "permission":
            with pytest.raises(_RetryablePreprocessingError) as error:
                prep._step_hash(before)
            assert isinstance(error.value.__cause__, PermissionError)
        else:
            assert not prep._step_hash(before)
        after = dict(prep._project_row(key))
        if interruption == "rename":
            assert after["phase"] == "inventory" and after["status"] == "queued"
            assert after["retry_after"] == 0
            assert after["inventory_request_generation"] == before["inventory_request_generation"] + 1
            assert prep._step_inventory(after)
            with closing(prep._connect()) as con:
                assert con.execute("SELECT 1 FROM file_refs WHERE root=? AND path=?",
                                   (key, source.name)).fetchone() is None
        elif interruption == "paused":
            assert after["paused"] == 1 and after["status"] == "paused"
            assert after["inventory_request_generation"] == before["inventory_request_generation"]
        elif interruption == "new_request":
            assert after["inventory_request_generation"] == before["inventory_request_generation"] + 1
            assert after["phase"] == before["phase"]
        elif interruption == "publishing_recheck":
            assert before["inventory_completed_generation"] > 0
            assert after["phase"] == "inventory" and after["status"] == "queued"
            assert after["inventory_request_generation"] == before["inventory_request_generation"] + 1
            assert after["inventory_content_recheck_generation"] == after["inventory_request_generation"]
        else:
            assert after["inventory_request_generation"] == before["inventory_request_generation"]
    finally:
        prep.close()
