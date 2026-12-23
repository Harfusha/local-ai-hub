from __future__ import annotations

import sys
import threading
import time

from local_ai_hub.command_broker import CommandBroker


class _Artifacts:
    def put(self, *_args, **_kwargs):
        return "artifact"


class _RepoState:
    def fingerprint(self, _cwd, force=False):
        return {"fingerprint": "stable"}


def _broker(tmp_path):
    return CommandBroker(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "commands": {"enabled": True, "allow_read": True, "allow_validation": True, "policy_blocking": True},
        },
        _Artifacts(),
        _RepoState(),
    )


def test_non_mutating_policy_block_is_terminal_and_rechecked(tmp_path):
    broker = _broker(tmp_path)
    broker.config["commands"]["allow_validation"] = False

    first = broker.run("pytest -q", str(tmp_path))
    second = broker.run("pytest -q", str(tmp_path))

    assert first["policy_blocked"] is True
    assert first["terminal"] is True
    assert first["retryable"] is False
    assert second["policy_blocked"] is True
    assert second.get("suppression_cache_hit") is not True
    assert broker.stats()["blocked"] == 2
    assert broker.stats()["recent"] == []


def test_missing_safe_executable_is_rejected_before_spawn(tmp_path, monkeypatch):
    import local_ai_hub.command_broker as module

    broker = _broker(tmp_path)
    monkeypatch.setattr(module.shutil, "which", lambda _name: None)

    first = broker.run("rg needle", str(tmp_path))
    second = broker.run("rg needle", str(tmp_path))

    assert first["preflight"] is True
    assert first["terminal"] is True
    assert broker.executed == 0
    assert second["suppression_cache_hit"] is True


def test_missing_working_directory_is_rejected_before_fingerprint(tmp_path):
    broker = _broker(tmp_path)
    missing = tmp_path / "deleted-worktree"

    result = broker.run(f'"{sys.executable}" -m pytest -q', str(missing))

    assert result.get("preflight") is True, result
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert "working directory does not exist" in result["error"]
    assert broker.executed == 0


def test_cancel_stops_active_command_and_clears_broker_state(tmp_path):
    (tmp_path / "test_wait.py").write_text(
        "import time\n\ndef test_wait():\n    time.sleep(10)\n",
        encoding="utf-8",
    )
    broker = _broker(tmp_path)
    command = f'"{sys.executable}" -m pytest -q test_wait.py'
    result: dict = {}
    worker = threading.Thread(target=lambda: result.setdefault("value", broker.run(command, str(tmp_path), timeout=1)))
    worker.start()
    deadline = time.monotonic() + 2
    while not broker.stats()["active_count"] and time.monotonic() < deadline:
        time.sleep(0.02)
    try:
        stats = broker.stats()
        assert stats["active_count"] == 1
        active = stats["active"][0]
        assert active["name"] == "python.exe"
        assert active["timeout_seconds"] == 1
        assert "command" not in active
        cancelled = broker.cancel(command, str(tmp_path))
        assert cancelled["success"] is True
        assert cancelled["cancellation_requested"] is True
    finally:
        worker.join(10)
    assert worker.is_alive() is False
    assert result["value"]["cancelled"] is True
    stats = broker.stats()
    assert stats["active_count"] == 0
    assert stats["recent"][0]["outcome"] == "cancelled"


def test_command_stats_include_redacted_recent_execution_history(tmp_path):
    (tmp_path / "test_history.py").write_text(
        "def test_history():\n    assert True\n",
        encoding="utf-8",
    )
    broker = _broker(tmp_path)
    command = f'"{sys.executable}" -m pytest -q test_history.py'

    result = broker.run(command, str(tmp_path))

    assert result["success"] is True, result
    history = broker.stats()["recent"]
    assert len(history) == 1
    entry = history[0]
    assert entry["execution_id"] == result["execution_id"]
    assert entry["name"] == "python.exe"
    assert entry["outcome"] == "succeeded"
    assert entry["class"]
    assert entry["cwd"] == str(tmp_path)
    assert entry["duration_ms"] >= 0
    assert entry["age_ms"] >= 0
    assert entry["timeout_seconds"] > 0
    assert entry["exit_code"] == 0
    assert entry["output_truncated"] is False
    assert not {"command", "stdout", "stderr"}.intersection(entry)
    assert broker._recent_commands.maxlen == 24


def test_command_stats_report_final_output_truncation(tmp_path, monkeypatch):
    broker = _broker(tmp_path)
    broker.inline_chars = 16
    monkeypatch.setattr(
        broker, "_execute",
        lambda *_args, **_kwargs: {
            "success": True, "exit_code": 0, "stdout": "x" * 100, "stderr": "",
        },
    )

    result = broker.run(f'"{sys.executable}" -m pytest -q', str(tmp_path))

    assert result["output_truncated"] is True
    recent = broker.stats()["recent"][0]
    assert recent["execution_id"] == result["execution_id"]
    assert recent["exit_code"] == 0
    assert recent["output_truncated"] is True


def test_command_stats_record_failed_execution_outcome(tmp_path):
    (tmp_path / "test_failure.py").write_text(
        "def test_failure():\n    assert False\n",
        encoding="utf-8",
    )
    broker = _broker(tmp_path)
    command = f'"{sys.executable}" -m pytest -q test_failure.py'

    result = broker.run(command, str(tmp_path))

    assert result["success"] is False
    assert broker.stats()["recent"][0]["outcome"] == "failed"
