from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from local_ai_hub.command_broker import CommandBroker
from fencing_lease_support import FakeFencingLeaseStore, install_test_work_attempt_fence


class _Artifacts:
    def put(self, *_args, **_kwargs):
        return "artifact"


class _RepoState:
    def fingerprint(self, _cwd, force=False):
        return {"fingerprint": "stable"}


class _TaskStore:
    def __init__(self, worktree_path):
        self.worktree_path = str(worktree_path)
        path = Path(worktree_path).resolve()
        path.mkdir(parents=True, exist_ok=True)
        probe = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False)
        if probe.returncode != 0:
            subprocess.run(["git", "init"], cwd=str(path), capture_output=True, check=True)
            top = str(path)
            branch = "master"
        else:
            top = probe.stdout.strip()
            branch = subprocess.run(["git", "-C", str(path), "symbolic-ref", "--quiet", "--short", "HEAD"], capture_output=True, text=True, check=False).stdout.strip() or "master"
        self.task = SimpleNamespace(
            checkpoint=SimpleNamespace(
                state_data={"worktree": {
                    "worktree_path": self.worktree_path,
                    "success": True,
                    "repo_root": top,
                    "branch": branch,
                }}
            )
        )

    def get(self, _task_id):
        return self.task


def _register_task_worktree(broker, tmp_path):
    broker.set_task_store(_TaskStore(tmp_path))
    install_test_work_attempt_fence(broker, FakeFencingLeaseStore())
    broker._transaction_docker_ready = lambda: (True, "")
    broker._validate_registered_git_worktree = lambda _registered, _worktree: None
    broker._run_private_transaction = (
        lambda cmd, cwd, cancel_event=None, **kwargs: broker._execute(
            cmd, cwd, 30, cancel_event
        )
    )


def _default_broker(tmp_path):
    return CommandBroker(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "commands": {"enabled": True},
            "features": {"diagnostic_artifacts": True, "local_diagnostic_dispatch": True},
        },
        _Artifacts(),
        _RepoState(),
    )


def test_command_is_not_blocked_by_default(tmp_path):
    broker = _default_broker(tmp_path)
    res = broker.run(f'{sys.executable} -c "print(123)"', str(tmp_path))
    assert res.get("policy_blocked") is not True
    assert res.get("success") is True
    assert "123" in res.get("stdout", "")


def test_mutating_command_bypasses_existing_singleflight(tmp_path, monkeypatch):
    broker = CommandBroker(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "commands": {"enabled": True, "allow_mutating": True, "coalesced_wait_seconds": 1},
        },
        _Artifacts(),
        _RepoState(),
    )
    _register_task_worktree(broker, tmp_path)
    command = "git add changed.py"
    classification = broker.classify(command)
    assert classification["class"] == "mutating"
    key, _ = broker._key(command, str(tmp_path), classification)
    blocker = threading.Event()
    broker._inflight[key] = blocker
    calls = []

    def execute(*_args, **_kwargs):
        calls.append(command)
        return {"success": True, "exit_code": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr(broker, "_execute", execute)

    result = broker.run(command, str(tmp_path), task_id="task-owned", paths=["changed.py"])

    assert result["success"] is True
    assert result["coalesced"] is False
    assert calls == [command]
    assert broker._inflight[key] is blocker
    assert blocker.is_set() is False


def test_concurrent_mutating_commands_keep_separate_active_entries(tmp_path, monkeypatch):
    broker = CommandBroker(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "commands": {"enabled": True, "allow_mutating": True},
        },
        _Artifacts(),
        _RepoState(),
    )
    _register_task_worktree(broker, tmp_path)
    command = "git add changed.py"
    started = [threading.Event(), threading.Event()]
    release = [threading.Event(), threading.Event()]
    call_lock = threading.Lock()
    calls = 0

    def execute(*_args, **_kwargs):
        nonlocal calls
        with call_lock:
            index = calls
            calls += 1
        started[index].set()
        assert release[index].wait(2)
        return {"success": True, "exit_code": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr(broker, "_execute", execute)
    workers = [
        threading.Thread(
            target=broker.run,
            args=(command, str(tmp_path)),
            kwargs={"task_id": "task-owned", "paths": ["changed.py"]},
        )
        for _ in range(2)
    ]
    try:
        for worker in workers:
            worker.start()
        assert started[0].wait(2)
        assert started[1].wait(2)
        assert broker.stats()["active_count"] == 2

        release[0].set()
        deadline = time.monotonic() + 2
        while broker.stats()["active_count"] != 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert broker.stats()["active_count"] == 1

        release[1].set()
        for worker in workers:
            worker.join(5)
        assert all(not worker.is_alive() for worker in workers)
    finally:
        for r in release:
            r.set()
        for worker in workers:
            worker.join(5)


def test_concurrent_mutating_commands_require_exact_execution_id_for_cancel(tmp_path, monkeypatch):
    broker = CommandBroker(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "commands": {"enabled": True, "allow_mutating": True},
        },
        _Artifacts(),
        _RepoState(),
    )
    _register_task_worktree(broker, tmp_path)
    command = "git add changed.py"
    started = [threading.Event(), threading.Event()]
    release = [threading.Event(), threading.Event()]
    call_lock = threading.Lock()
    calls = 0
    results = []

    def execute(*args, **_kwargs):
        nonlocal calls
        with call_lock:
            index = calls
            calls += 1
        started[index].set()
        assert release[index].wait(2)
        return {"success": False, "cancelled": args[3].is_set(), "exit_code": 1, "stdout": "", "stderr": ""}

    monkeypatch.setattr(broker, "_execute", execute)
    workers = [
        threading.Thread(
            target=lambda: results.append(
                broker.run(command, str(tmp_path), task_id="task-owned", paths=["changed.py"])
            )
        )
        for _ in range(2)
    ]
    for worker in workers:
        worker.start()
    assert started[0].wait(2)
    assert started[1].wait(2)
    active = broker.stats()["active"]
    execution_ids = {item["execution_id"] for item in active}
    assert len(execution_ids) == 2

    ambiguous = broker.cancel(command, str(tmp_path))
    assert ambiguous["success"] is False
    assert set(ambiguous["execution_ids"]) == execution_ids

    exact_id = next(iter(execution_ids))
    cancelled = broker.cancel("", "", execution_id=exact_id)
    assert cancelled["success"] is True
    assert cancelled["execution_id"] == exact_id

    for event in release:
        event.set()
    for worker in workers:
        worker.join(2)
    assert all(not worker.is_alive() for worker in workers)
    assert {result["execution_id"] for result in results} == execution_ids


def test_execution_id_cannot_cancel_unmatched_command(tmp_path, monkeypatch):
    broker = CommandBroker(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "commands": {"enabled": True, "allow_mutating": True},
        },
        _Artifacts(),
        _RepoState(),
    )
    _register_task_worktree(broker, tmp_path)
    started = threading.Event()
    release = threading.Event()

    def execute(*_args, **_kwargs):
        started.set()
        assert release.wait(2)
        return {"success": True, "exit_code": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr(broker, "_execute", execute)
    worker = threading.Thread(
        target=broker.run,
        args=("git add changed.py", str(tmp_path)),
        kwargs={"task_id": "task-owned", "paths": ["changed.py"]},
    )
    worker.start()
    assert started.wait(2)
    active = broker.stats()["active"]
    assert len(active) == 1
    assert "tenant" not in active[0]
    assert "tenant_identity" not in active[0]

    denied = broker.cancel("", "", execution_id="exec_unknown")
    assert denied["success"] is False
    assert denied["error"] == "no matching active command"

    release.set()
    worker.join(2)
    assert worker.is_alive() is False


def test_non_cacheable_read_command_coalesces_existing_singleflight(tmp_path, monkeypatch):
    broker = _default_broker(tmp_path)
    command = "git status; git diff --check"
    classification = broker.classify(command)
    assert classification["class"] == "read"
    assert classification["cacheable"] is False
    key, _ = broker._key(command, str(tmp_path), classification, timeout=broker.timeout)
    completed = threading.Event()
    completed.set()
    broker._inflight[key] = completed
    broker._last[key] = {"success": True, "exit_code": 0, "stdout": "cached", "stderr": ""}
    calls = []

    def execute(*_args, **_kwargs):
        calls.append(command)
        return {"success": True, "exit_code": 0, "stdout": "executed", "stderr": ""}

    monkeypatch.setattr(broker, "_execute", execute)

    result = broker.run(command, str(tmp_path))

    assert result["success"] is True
    assert result["coalesced"] is True
    assert result["stdout"] == "cached"
    assert calls == []


def test_mutating_policy_block_is_not_suppressed(tmp_path):
    broker = CommandBroker(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "commands": {"enabled": True, "policy_blocking": True, "allow_mutating": False},
        },
        _Artifacts(),
        _RepoState(),
    )
    _register_task_worktree(broker, tmp_path)

    first = broker.run("git add changed.py", str(tmp_path), task_id="task-owned")
    second = broker.run("git add changed.py", str(tmp_path), task_id="task-owned")

    assert first["policy_blocked"] is True
    assert first["native_fallback_allowed"] is False
    assert second["policy_blocked"] is True
    assert second["native_fallback_allowed"] is False
    assert second.get("suppression_cache_hit") is not True
    assert broker.stats()["blocked"] == 2


def test_docker_sandbox_mutation_is_not_suppressed(tmp_path, monkeypatch):
    broker = CommandBroker(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "commands": {"enabled": True, "policy_blocking": True, "allow_mutating": False},
        },
        _Artifacts(),
        _RepoState(),
    )
    _register_task_worktree(broker, tmp_path)
    monkeypatch.setattr("local_ai_hub.command_broker.shutil.which", lambda name: "docker" if name == "docker" else None)

    first = broker.run("git add changed.py", str(tmp_path), task_id="task-owned", sandbox="docker")
    second = broker.run("git add changed.py", str(tmp_path), task_id="task-owned", sandbox="docker")

    assert first["policy_blocked"] is True
    assert "git add may mutate" in first["error"]
    assert second["policy_blocked"] is True
    assert second.get("suppression_cache_hit") is not True
    assert broker.stats()["blocked"] == 2


def test_unknown_command_policy_block_is_not_suppressed(tmp_path):
    broker = CommandBroker(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "commands": {"enabled": True, "policy_blocking": True, "allow_unknown": False},
        },
        _Artifacts(),
        _RepoState(),
    )

    first = broker.run("unknown-tool", str(tmp_path))
    second = broker.run("unknown-tool", str(tmp_path))

    assert first["policy_blocked"] is True
    assert first["native_fallback_allowed"] is False
    assert first["native_fallback_reason"] == "unknown_command_requires_authorization"
    assert second["policy_blocked"] is True
    assert second["native_fallback_allowed"] is False
    assert second.get("suppression_cache_hit") is not True
    assert broker.stats()["blocked"] == 2


def test_error_distillation_on_command_failure(tmp_path):
    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, check=True)
    broker = _default_broker(tmp_path)
    res = broker.run("git status --not-a-real-option", str(tmp_path))
    assert res.get("success") is False
    assert res.get("policy_blocked") is not True
    assert "error_distillation" in res
    assert "option" in res["error_distillation"].lower()
    assert res["artifact_id"] == "artifact"


def test_model_error_distiller_requires_verified_diagnostic_context(tmp_path):
    broker = _default_broker(tmp_path)
    calls = []
    broker.set_error_distiller(lambda payload: calls.append(payload) or "local model summary")

    # Without a retrievable verified diagnostic artifact, no nested model call
    # is authorized, even for an unsuccessful validation command.
    res = broker.run(f'"{sys.executable}" -m pytest -q', str(tmp_path))

    assert res["success"] is False
    assert "no tests ran" in res["error_distillation"].lower()
    assert res["error_distillation_source"] == "deterministic"
    assert calls == []


def test_model_error_distiller_skips_structured_parser_result(tmp_path):
    broker = _default_broker(tmp_path)
    broker.set_error_distiller(lambda _payload: (_ for _ in ()).throw(AssertionError("must not run")))

    failing_test = tmp_path / "test_parsed_failure.py"
    failing_test.write_text(
        "def test_parsed_failure():\n    assert False, 'parsed failure'\n",
        encoding="utf-8",
    )
    res = broker.run(f'"{sys.executable}" -m pytest -q "{failing_test}"', str(tmp_path))

    assert res["success"] is False
    assert "parsed failure" in res["error_distillation"]
    assert res["error_distillation_source"] == "deterministic"


def test_failed_command_without_artifact_service_still_returns_diagnostics(tmp_path):
    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, check=True)
    broker = CommandBroker({"server": {"state_dir": str(tmp_path / "state")}, "commands": {"enabled": True}})

    res = broker.run("git status --not-a-real-option", str(tmp_path))

    assert res["success"] is False
    assert "option" in res["error_distillation"].lower()
    assert "artifact_id" not in res
