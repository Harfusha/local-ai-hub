import subprocess
import sys
import threading
from queue import Queue
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.artifacts import ArtifactStore


_CRASH_WORKER = r'''
import os, sys
from pathlib import Path
from types import SimpleNamespace
from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.artifacts import ArtifactStore

root, supplied = Path(sys.argv[1]), sys.argv[2] == "yes"
def crash(action, payload):
    (root / "entered").write_text("entered", encoding="utf-8")
    if sys.argv[3] == "hold":
        print("ready", flush=True)
        sys.stdin.readline()
        return {"success": True, "value": "worker completed"}
    if sys.argv[3] == "complete-exit":
        return {"success": True, "value": "worker completed"}
    os._exit(17)

manager = AsyncJobManager(
    {"server": {"state_dir": str(root)}, "async_jobs": {"max_attempts": 3}, "models": {"fast_code": "fixture-model"}},
    scheduler=SimpleNamespace(resource_status=lambda: {"available": True, "pressure_level": "nominal", "context_budget_factor": 1.0}),
    artifacts=ArtifactStore(root) if sys.argv[3] == "complete-exit" else None, executor=crash,
)
payload = {"task": "crash fixture"}
if supplied:
    payload["request_id"] = "crash-fixture-request"
job = manager.submit("batch", payload, dispatch_delay_seconds=30)["job_id"]
manager._delayed_dispatch.pop(job).cancel()
(root / "job").write_text(job, encoding="utf-8")
manager._execute(job)
if sys.argv[3] == "complete-exit":
    os._exit(19)
manager.close()
'''


@pytest.mark.parametrize("supplied", [False, True])
def test_recover_after_real_worker_exit(tmp_path, monkeypatch, supplied):
    child = subprocess.run([sys.executable, "-B", "-c", _CRASH_WORKER, str(tmp_path),
                            "yes" if supplied else "no", "crash"], capture_output=True, text=True, timeout=30)
    assert child.returncode == 17, child.stderr
    assert (tmp_path / "entered").read_text(encoding="utf-8") == "entered"
    job = (tmp_path / "job").read_text(encoding="utf-8")
    calls = []
    def execute(action, payload):
        calls.append((action, payload.get("request_id")))
        return {"success": True, "value": "recovered"}

    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path)}, "async_jobs": {"max_attempts": 3}, "models": {"fast_code": "fixture-model"}},
        scheduler=SimpleNamespace(resource_status=lambda: {"available": True, "pressure_level": "nominal", "context_budget_factor": 1.0}),
        artifacts=None, executor=execute,
    )
    dispatched = []
    monkeypatch.setattr(manager, "_dispatch", dispatched.append)
    try:
        # A live lease fences recovery even when the original process died.
        assert manager.recover() == 0
        assert manager.status(job)["state"] == "running"
        # Advance only the persisted lease boundary, avoiding a long sleep.
        with closing(manager._connect()) as con:
            con.execute("UPDATE async_jobs SET lease_until=0 WHERE job_id=?", (job,))
            con.commit()
        assert manager.recover() == int(supplied)
        if supplied:
            assert manager.status(job)["state"] == "queued"
            assert dispatched == [job]
            manager._execute(job)
            assert calls == [("batch", "crash-fixture-request")]
            assert manager.result(job)["result"]["value"] == "recovered"
        else:
            assert manager.status(job)["state"] == "outcome_unknown"
            assert dispatched == []
            assert calls == []
    finally:
        manager.close()


def test_second_manager_does_not_steal_live_worker_lease(tmp_path, monkeypatch):
    child = subprocess.Popen([sys.executable, "-B", "-c", _CRASH_WORKER, str(tmp_path), "yes", "hold"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    ready = Queue()
    threading.Thread(target=lambda: ready.put(child.stdout.readline()), daemon=True).start()
    manager = None
    try:
        assert ready.get(timeout=30).strip() == "ready"
        job = (tmp_path / "job").read_text(encoding="utf-8")
        calls = []
        manager = AsyncJobManager(
            {"server": {"state_dir": str(tmp_path)}, "async_jobs": {"max_attempts": 3}, "models": {"fast_code": "fixture-model"}},
            scheduler=SimpleNamespace(resource_status=lambda: {"available": True, "pressure_level": "nominal", "context_budget_factor": 1.0}),
            artifacts=None, executor=lambda *args: calls.append(args),
        )
        monkeypatch.setattr(manager, "_dispatch", calls.append)
        assert manager.recover() == 0
        assert manager.status(job)["state"] == "running"
        assert calls == []
        _, stderr = child.communicate(input="continue\n", timeout=30)
        assert child.returncode == 0, stderr
        assert manager.result(job)["result"]["value"] == "worker completed"
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=10)
        for stream in (child.stdin, child.stdout, child.stderr):
            if stream is not None:
                stream.close()
        if manager is not None:
            manager.close()


def test_completed_result_survives_abrupt_process_exit(tmp_path, monkeypatch):
    child = subprocess.run([sys.executable, "-B", "-c", _CRASH_WORKER, str(tmp_path),
                            "yes", "complete-exit"], capture_output=True, text=True, timeout=30)
    assert child.returncode == 19, child.stderr
    job = (tmp_path / "job").read_text(encoding="utf-8")
    calls = []
    artifacts = ArtifactStore(tmp_path)
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path)}, "async_jobs": {"max_attempts": 3}, "models": {"fast_code": "fixture-model"}},
        scheduler=SimpleNamespace(resource_status=lambda: {"available": True, "pressure_level": "nominal", "context_budget_factor": 1.0}),
        artifacts=artifacts, executor=lambda *args: calls.append(args),
    )
    monkeypatch.setattr(manager, "_dispatch", calls.append)
    try:
        assert manager.recover() == 0
        assert manager.status(job)["state"] == "done"
        result = manager.result(job)
        assert result["result"]["value"] == "worker completed"
        assert result["artifact_id"]
        artifact = artifacts.get(result["artifact_id"])
        assert artifact["success"] is True
        assert '"worker completed"' in artifact["text"]
        assert calls == []
    finally:
        manager.close()
