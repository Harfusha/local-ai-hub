from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("denied_first", [False, True])
@pytest.mark.parametrize("readable", [False, True])
def test_missing_source_requeues_even_with_permission_error(tmp_path, monkeypatch, denied_first, readable):
    root = tmp_path / "repo"
    root.mkdir()
    denied = root / ("a_denied.py" if denied_first else "b_denied.py")
    missing = root / ("b_missing.py" if denied_first else "a_missing.py")
    good = root / "c_readable.py"
    for path in [denied, missing] + ([good] if readable else []):
        path.write_text("value = 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False, "hash_files_per_step": 10}}
    tools = RepositoryTools(config)
    rag = SimpleNamespace(workspace_id=lambda root: "workspace")
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, tools)
    prep.enabled = True
    key = str(root.resolve())
    original_hash = tools._hash_file_only
    good_digest = original_hash(good) if readable else None

    def hash_file(path):
        if path.name == denied.name:
            raise PermissionError("synthetic access failure")
        return original_hash(path)

    monkeypatch.setattr(tools, "_hash_file_only", hash_file)
    try:
        prep.register(key)
        assert prep._step_inventory(dict(prep._project_row(key)))
        before = dict(prep._project_row(key))
        missing.unlink()
        assert prep._step_hash(before) is readable
        after = dict(prep._project_row(key))
        assert (after["phase"], after["status"], after["last_error"]) == (
            "inventory", "queued", "source_path_missing")
        assert after["inventory_request_generation"] == before["inventory_request_generation"] + 1
        assert after["retry_after"] == 0
        with closing(prep._connect()) as con:
            refs = {row["path"]: (row["content_hash"], row["needs_hash"]) for row in con.execute(
                "SELECT path,content_hash,needs_hash FROM file_refs WHERE root=?", (key,))}
        assert refs[denied.name][1] == 1
        if readable:
            assert refs[good.name] == (good_digest, 0)
        # A stale worker cannot enqueue the same missing snapshot again.
        assert not prep._step_hash(before)
        assert prep._project_row(key)["inventory_request_generation"] == after["inventory_request_generation"]
    finally:
        prep.close()
