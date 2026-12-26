from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_purge_removes_only_unregistered_project_capsules(tmp_path):
    roots = [tmp_path / name for name in ("removed", "retained")]
    for root in roots:
        root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False},
    }
    rag = SimpleNamespace(workspace_id=lambda root: root, remove_project=lambda *a, **k: None)
    prep = ProjectPreprocessor(config, None, rag,
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    try:
        prep.enabled = True
        for root in roots:
            assert prep.register(str(root))["success"]
        with closing(prep._connect()) as con, con:
            con.executemany("INSERT INTO task_capsules VALUES(?,?,?,?,?)",
                            [(str(root.resolve()), "query", "revision", "{}", 1.0) for root in roots])
            con.executemany(
                "INSERT INTO external_index_state(root,backend,revision_hash,status,updated_at) VALUES(?,?,?,?,?)",
                [(str(root.resolve()), "fixture", "revision", "ready", 1.0) for root in roots],
            )
        assert prep.unregister(str(roots[0]), purge_data=True)["success"]
        with closing(prep._connect()) as con:
            assert [row[0] for row in con.execute("SELECT root FROM task_capsules")] == [str(roots[1].resolve())]
            assert [row[0] for row in con.execute("SELECT root FROM external_index_state")] == [str(roots[1].resolve())]
        assert prep.register(str(roots[0]))["success"]
        with closing(prep._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM task_capsules WHERE root=?", (str(roots[0].resolve()),)).fetchone()[0] == 0
    finally:
        prep.close()
