from contextlib import closing
from pathlib import Path
import sqlite3

from local_ai_hub.config import load_config
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


class _Noop:
    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


class _Rag(_Noop):
    index_reset = False

    @staticmethod
    def workspace_id(root):
        return f"workspace:{root}"


def _preprocessor(tmp_path: Path) -> ProjectPreprocessor:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"[local_ai_hub]\nconfig_schema_version=1\n\n"
        f"[server]\nstate_dir=\"{(tmp_path / 'state').as_posix()}\"\n"
        "[hardware]\nprofile=\"cpu\"\n"
        "[preprocessing]\nenabled=false\nfs_watcher_enabled=false\n",
        encoding="utf-8",
    )
    config = load_config(str(config_path))
    return ProjectPreprocessor(config, _Noop(), _Rag(), _Noop(), _Noop(), RepositoryTools(config))


def test_per_root_resume_requeues_incomplete_inventory_only(tmp_path):
    preprocessor = _preprocessor(tmp_path)
    projects = {
        "completed": ("complete", "complete", 0),
        "stuck": ("queued", "complete", 0),
        "rag": ("paused", "rag", 1),
    }
    roots = {name: str((tmp_path / name).resolve()) for name in projects}
    for root in roots.values():
        Path(root).mkdir()

    try:
        with closing(sqlite3.connect(preprocessor.db_path)) as con:
            for name, (status, phase, paused) in projects.items():
                root = roots[name]
                con.execute(
                    """INSERT INTO projects(
                        root,workspace,status,phase,generation,force_refresh,inventory_hash,
                        structural_hash,registered_at,updated_at,last_complete_at,next_check_at,
                        retry_after,last_error,stats_json,paused,last_requested_at,registration_source
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (root, f"workspace:{name}", status, phase, 7, 0, "inventory-cache",
                     "structure-cache", 1, 1, 1, 99, 88, "previous error", "{}", paused, 1, "agent"),
                )
            con.commit()

        for root in roots.values():
            result = preprocessor.resume(root)
            assert result["success"] is True

        completed = preprocessor._project_row(roots["completed"])
        stuck = preprocessor._project_row(roots["stuck"])
        rag = preprocessor._project_row(roots["rag"])

        assert (completed["status"], completed["phase"], completed["paused"]) == ("complete", "complete", 0)
        assert (stuck["status"], stuck["phase"], stuck["paused"]) == ("queued", "inventory", 0)
        assert (rag["status"], rag["phase"], rag["paused"]) == ("queued", "inventory", 0)
        assert (completed["generation"], completed["force_refresh"], completed["inventory_hash"],
                completed["structural_hash"], completed["next_check_at"], completed["retry_after"]) == (
                    7, 0, "inventory-cache", "structure-cache", 99, 88)
        assert stuck["force_refresh"] == 0
        assert rag["force_refresh"] == 1
        for row in (stuck, rag):
            assert row["generation"] == 7
            assert row["inventory_hash"] == "inventory-cache"
            assert row["structural_hash"] == "structure-cache"
    finally:
        preprocessor.close()
