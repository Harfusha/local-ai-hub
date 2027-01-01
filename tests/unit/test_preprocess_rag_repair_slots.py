import contextlib
import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("state", ["ready", "locked", "paused", "backoff", "gpu_blocked", "shared"])
def test_rag_hash_repair_competes_for_project_slots(tmp_path, state):
    roots = [tmp_path / "older", tmp_path / "repair"]
    if state == "shared":
        roots.append(tmp_path / "second")
    for root in roots:
        root.mkdir()
    older, repair = (str(root.resolve()) for root in roots[:2])
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False, "reject_temp_projects": False},
    }
    scheduler = SimpleNamespace(background_allowed=lambda: state == "shared", foreground_busy=lambda: False)
    pre = ProjectPreprocessor(config, None, None, scheduler, None, RepositoryTools(config))
    pre.max_preprocessing_projects = 2 if state == "shared" else 1
    pre._inventory_recovery_checked = True
    now = time.time()
    lock = threading.Lock()
    try:
        with contextlib.closing(pre._connect()) as con, con:
            projects = [(older, "older-workspace", "running", 1000),
                        (repair, "repair-workspace", "waiting", 600)]
            if state == "shared":
                projects.append((str(roots[2].resolve()), "second-workspace", "queued", 800))
            for root, workspace, status, age in projects:
                con.execute(
                    """INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                       registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source,
                       inventory_request_generation,inventory_completed_generation,retry_after,stats_json)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (root, workspace, status, "rag", 1, 0, now - age, now - age, 0,
                     int(root == repair and state == "paused"), 0, "test", 1, 1,
                     now + 600 if root == repair and state == "backoff" else 0, "{}"),
                )
            con.execute(
                """INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (repair, "changed.py", "a" * 64, 10, 1, 1, 1, now),
            )
        if state == "locked":
            lock.acquire()
            pre._step_locks[older] = lock
        if state in ("shared", "gpu_blocked"):
            # Normal rebalance must also leave CPU repair accessible to the
            # index worker without requiring a second reshuffle of the slots.
            pre._next_cpu_project()
            selected = pre._next_cpu_project(rebalance=False, cpu_index_only=True)
        else:
            selected = pre._next_cpu_project(cpu_index_only=True)
        if state in ("ready", "shared", "gpu_blocked"):
            assert selected is not None and selected["root"] == repair
        else:
            assert selected is None
        with contextlib.closing(pre._connect()) as con:
            active = con.execute(
                "SELECT root FROM projects WHERE paused=0 AND status IN ('queued','running')"
            ).fetchall()
            assert len(active) <= pre.max_preprocessing_projects
            if state == "shared":
                assert {row["root"] for row in active} == {older, repair}
            if state == "locked":
                assert [row["root"] for row in active] == [older]
            if state in ("paused", "backoff"):
                row = con.execute("SELECT paused,retry_after FROM projects WHERE root=?", (repair,)).fetchone()
                assert bool(row["paused"]) is (state == "paused")
                if state == "backoff":
                    assert row["retry_after"] > now
    finally:
        if lock.locked():
            lock.release()
        pre.close()
