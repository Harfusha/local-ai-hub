from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("mode", ["traversal", "simulated_link", "real_link"])
def test_incremental_inventory_defers_entire_mixed_batch_on_unsafe_path(tmp_path, monkeypatch, mode):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("value = 2\n", encoding="utf-8")
    outside = tmp_path / "outside.py"
    outside.write_text("private = 1\n", encoding="utf-8")
    if mode == "real_link":
        try:
            (root / "replaced.py").symlink_to(outside)
        except OSError:
            pytest.skip("symlink creation unavailable")
        unsafe = "replaced.py"
    elif mode == "simulated_link":
        (root / "replaced.py").write_text("value = 1\n", encoding="utf-8")
        unsafe = "replaced.py"
    else:
        unsafe = "../outside.py"

    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": True}}
    tools = RepositoryTools(config)
    pre = ProjectPreprocessor(config, SimpleNamespace(), SimpleNamespace(), SimpleNamespace(),
                              SimpleNamespace(), tools)
    try:
        if mode == "simulated_link":
            original = tools._inventory_path_has_link
            monkeypatch.setattr(tools, "_inventory_path_has_link",
                                lambda base, path: path.name == "replaced.py" or original(base, path))
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)", (str(root), unsafe, "old", 1, 1, 0, 0, 0),
            )
            con.commit()
        monkeypatch.setattr(tools, "_hash_file_only", lambda *_: pytest.fail("unsafe batch must not hash"))
        assert pre._step_incremental_inventory({"root": str(root), "generation": 0}, {"a.py", unsafe}) is False
        with closing(pre._connect()) as con:
            rows = con.execute("SELECT path,content_hash FROM file_refs WHERE root=?", (str(root),)).fetchall()
        assert [(row["path"], row["content_hash"]) for row in rows] == [(unsafe, "old")]
    finally:
        pre.close()
