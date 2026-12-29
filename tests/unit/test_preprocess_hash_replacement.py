import hashlib
import os
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor, _RetryablePreprocessingError
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("replacements", [1, 2])
def test_hash_rechecks_same_metadata_replacement(tmp_path, monkeypatch, replacements):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "file.py"
    source.write_bytes(b"value = 1\n")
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
    calls = []

    def replace_after_hash(path):
        digest = original_hash(path)
        calls.append(digest)
        if len(calls) <= replacements:
            previous = source.stat()
            replacement = tmp_path / "replacement.py"
            replacement.write_bytes(f"value = {len(calls) + 1}\n".encode())
            os.utime(replacement, ns=(previous.st_atime_ns, previous.st_mtime_ns))
            os.replace(replacement, source)
        return digest

    monkeypatch.setattr(tools, "_hash_file_only", replace_after_hash)
    try:
        prep.register(key)
        assert prep._step_inventory(dict(prep._project_row(key)))
        row = dict(prep._project_row(key))
        if replacements == 2:
            with pytest.raises(_RetryablePreprocessingError):
                prep._step_hash(row)
        else:
            assert prep._step_hash(row)
        with closing(prep._connect()) as con:
            ref = con.execute("SELECT content_hash,needs_hash FROM file_refs WHERE root=? AND path=?",
                              (key, source.name)).fetchone()
        if replacements == 2:
            assert ref["needs_hash"] == 1
        else:
            assert tuple(ref) == (hashlib.sha256(source.read_bytes()).hexdigest(), 0)
        assert len(calls) == 2
    finally:
        prep.close()
