from contextlib import closing
from types import SimpleNamespace
import time

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("cpu_phase", ["inventory", "hash", "code_index", "deterministic", "lexical"])
def test_gpu_rebalance_keeps_a_slot_for_cpu_indexing(tmp_path, cpu_phase):
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "max_preprocessing_projects": 2}}
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, services=None, rag=None, scheduler=scheduler,
                               runtime=None, repo_tools=RepositoryTools(config), code_index=None)
    prep._init_db()
    now = time.time()
    try:
        with closing(prep._connect()) as con, con:
            for root, phase, status, age in (("gpu1", "rag", "queued", 900),
                                             ("gpu2", "file_card_enrichment", "queued", 800),
                                             ("cpu", cpu_phase, "waiting", 10)):
                con.execute("INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
                            "VALUES(?,?,?,?,?,?)", (root, root, status, phase, now - age, now - age))
        for _ in range(3):
            assert prep._next_gpu_project() is not None
            row = prep._next_cpu_project(rebalance=False, cpu_index_only=True)
            assert row is not None and row["root"] == "cpu"
        with closing(prep._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM projects WHERE status IN ('queued','running')").fetchone()[0] == 2
    finally:
        prep.close()


def test_cpu_worker_selects_reserved_index_before_gpu_phase(tmp_path, monkeypatch):
    import local_ai_hub.preprocess as preprocess

    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "startup_delay_seconds": 0}}
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False,
                                acquire_background_cpu=lambda **_: {"state": "accepted"})
    prep = ProjectPreprocessor(config, services=None, rag=None, scheduler=scheduler,
                               runtime=None, repo_tools=RepositoryTools(config), code_index=None)
    selected = []
    monkeypatch.setattr(preprocess, "set_current_thread_priority", lambda _: None)
    monkeypatch.setattr(prep, "_background_work_allowed", lambda: True)
    monkeypatch.setattr(prep, "_scheduler_background_allowed", lambda: True)
    monkeypatch.setattr(prep, "_next_cpu_project", lambda **kw: (
        {"root": "cpu", "phase": "inventory"} if kw.get("cpu_index_only") else
        {"root": "gpu", "phase": "rag"}))

    def run_step(row, **kwargs):
        selected.append((row["root"], kwargs.get("cpu_index_only")))
        prep._stop.set()
        return True

    monkeypatch.setattr(prep, "_run_project_step", run_step)
    try:
        prep._cpu_loop()
        assert selected == [("cpu", True)]
    finally:
        prep.close()
