from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_legacy_serena_phase_is_migrated_without_resuming_paused_projects(tmp_path):
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, services=None, rag=None, scheduler=scheduler,
                               runtime=None, repo_tools=RepositoryTools(config), code_index=None)
    prep._init_db()
    try:
        with closing(prep._connect()) as con, con:
            for root, paused in (("active", 0), ("paused", 1)):
                con.execute("INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,paused,retry_after) "
                            "VALUES(?,?,'queued','serena',1,2,?,0)", (root, root, paused))
        prep._init_db()
        prep._init_db()
        with closing(prep._connect()) as con:
            rows = {r["root"]: tuple(r)[1:] for r in con.execute(
                "SELECT root,phase,status,paused,retry_after,updated_at FROM projects ORDER BY root")}
        assert rows == {"active": ("serena_optional", "queued", 0, 0, 2),
                        "paused": ("serena_optional", "queued", 1, 0, 2)}
        assert prep._next_cpu_project(rebalance=False)["root"] == "active"
    finally:
        prep.close()
