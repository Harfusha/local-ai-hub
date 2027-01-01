import contextlib
import time
from types import SimpleNamespace

import pytest

from local_ai_hub import preprocess_cards
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("case", ["pending", "empty", "disabled"])
@pytest.mark.parametrize("replace", [False, True])
def test_hot_query_respects_registration(tmp_path, monkeypatch, case, replace):
    root_path = tmp_path / "project"
    root_path.mkdir()
    root = str(root_path)
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {
            "enabled": False, "fs_watcher_enabled": False,
            "hot_queries_enabled": case != "disabled",
        },
    }
    pre = ProjectPreprocessor(
        config, None, None,
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
        None, RepositoryTools(config),
    )
    now = time.time()

    def replace_registration():
        if not replace:
            return
        with contextlib.closing(pre._connect()) as con, con:
            con.execute(
                "UPDATE projects SET workspace=?, registered_at=?, status='queued', phase='hot_queries' WHERE root=?",
                ("replacement-workspace", now + 1, root),
            )

    def feature_allowed(*args, **kwargs):
        if case == "disabled":
            replace_registration()
        return True

    def queries():
        if case == "empty":
            replace_registration()
            return []
        return ["fixture query"]

    def deterministic_query(*args, **kwargs):
        replace_registration()
        return {"direct_answer": "fixture answer", "confidence": 1.0, "evidence": []}

    try:
        with contextlib.closing(pre._connect()) as con, con:
            con.execute(
                """INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                   registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source,
                   inventory_request_generation,inventory_completed_generation,stats_json)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (root, "original-workspace", "running", "hot_queries", 1, 0,
                 now, now, 0, 0, 0, "test", 1, 1, "{}"),
            )
        selected = dict(pre._project_row(root))
        monkeypatch.setattr(preprocess_cards, "feature_allowed", feature_allowed)
        monkeypatch.setattr(pre, "_hot_queries", queries)
        monkeypatch.setattr(pre, "_yield", lambda: False)
        pre.rag = SimpleNamespace(revision=lambda **kwargs: "fixture-revision")
        pre.learner = None
        pre.code_index = None
        pre.deterministic = SimpleNamespace(query=deterministic_query, related_paths=lambda *args: ["fixture.py"])
        before = pre._stats.get("hot_queries", 0)
        hits = pre._stats["deterministic_hot_query_hits"]
        progressed = pre._step_hot_query(selected)
        assert pre._stats["deterministic_hot_query_hits"] == hits + int(case == "pending" and not replace)
        current = dict(pre._project_row(root))
        with contextlib.closing(pre._connect()) as con:
            states = con.execute("SELECT COUNT(*) FROM hot_query_state WHERE root=?", (root,)).fetchone()[0]
            capsules = con.execute("SELECT COUNT(*) FROM task_capsules WHERE root=?", (root,)).fetchone()[0]
        if replace:
            assert progressed is False
            assert current["workspace"] == "replacement-workspace"
            assert current["phase"] == "hot_queries"
            assert states == capsules == 0
            assert pre._stats.get("hot_queries", 0) == before
        else:
            assert progressed is True
            assert current["phase"] == ("hot_queries" if case == "pending" else "diagnostics")
            assert states == capsules == int(case == "pending")
            assert pre._stats.get("hot_queries", 0) == before + int(case == "pending")
    finally:
        pre.close()
