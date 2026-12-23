from __future__ import annotations

import sys
import subprocess
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from local_ai_hub.agent_dispatcher import get_agent_executable, execute_agent_task, main, poll_and_dispatch_once


def test_get_agent_executable_known():
    with patch("shutil.which", return_value="C:\\bin\\codex.exe"):
        exe = get_agent_executable("codex")
        assert exe == "C:\\bin\\codex.exe"


def test_get_agent_executable_unknown():
    with patch("shutil.which", return_value=None):
        exe = get_agent_executable("nonexistent_agent_xyz")
        assert exe is None


def test_execute_agent_task_not_found():
    with patch("local_ai_hub.agent_dispatcher.get_agent_executable", return_value=None):
        res = execute_agent_task("fake_agent", "do something", Path.cwd())
        assert res["success"] is False
        assert "not found" in res["error"]


def test_execute_agent_task_mock_success():
    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.stdout = "Task completed successfully"
    mock_proc.stderr = ""
    mock_proc.stdout_truncated = False
    mock_proc.stderr_truncated = False
    mock_proc.discarded_output_bytes = 0

    with patch("local_ai_hub.agent_dispatcher.get_agent_executable", return_value="C:\\bin\\codex.exe"):
        with patch("local_ai_hub.agent_dispatcher.run_hidden", return_value=mock_proc) as run:
            res = execute_agent_task("codex", "run tests", Path.cwd())
            assert res["success"] is True
            assert res["returncode"] == 0
            assert "completed" in res["stdout"]
    run.assert_called_once()
    assert run.call_args.args[0] == ["C:\\bin\\codex.exe", "exec", "--full-auto", "-p", "run tests"]
    assert run.call_args.kwargs["shell"] is False
    assert run.call_args.kwargs["timeout"] == 300
    assert run.call_args.kwargs["max_output_bytes"] == 256_000
    assert res["stdout_truncated"] is False
    assert res["discarded_output_bytes"] == 0


@pytest.mark.parametrize("cleanup_confirmed", [True, False])
def test_execute_agent_task_timeout_reports_cleanup_state(cleanup_confirmed):
    timeout_error = subprocess.TimeoutExpired(["codex"], 10)
    timeout_error.cleanup_confirmed = cleanup_confirmed
    timeout_error.output_capture_unconfirmed = not cleanup_confirmed
    with patch("local_ai_hub.agent_dispatcher.get_agent_executable", return_value="C:\\bin\\codex.exe"):
        with patch("local_ai_hub.agent_dispatcher.run_hidden", side_effect=timeout_error):
            result = execute_agent_task("codex", "run tests", Path.cwd(), timeout=10)

    assert result["success"] is False
    assert result["cleanup_confirmed"] is cleanup_confirmed
    assert result["output_capture_unconfirmed"] is (not cleanup_confirmed)


def test_execute_agent_task_bounds_captured_process_output(tmp_path):
    script = tmp_path / "emit_output.py"
    script.write_text(
        "import sys\n"
        "sys.stdout.write('o' * 400000)\n"
        "sys.stderr.write('e' * 400000)\n",
        encoding="utf-8",
    )
    with patch("local_ai_hub.agent_dispatcher.get_agent_executable", return_value=sys.executable):
        result = execute_agent_task("custom", str(script), tmp_path, timeout=10)

    assert result["success"] is True
    assert len(result["stdout"]) == 8000
    assert len(result["stderr"]) == 4000
    assert result["stdout_truncated"] is True
    assert result["stderr_truncated"] is True
    assert result["discarded_output_bytes"] > 0


@pytest.mark.parametrize("argv", [
    ["agent-dispatcher"],
    ["agent-dispatcher", "--agent", "codex"],
    ["agent-dispatcher", "--prompt", "run tests"],
    ["agent-dispatcher", "--once", "--agent", "codex", "--prompt", "run tests"],
])
def test_main_rejects_ambiguous_dispatch_without_spawning(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", argv)
    with patch("local_ai_hub.agent_dispatcher.poll_and_dispatch_once") as poll:
        with patch("local_ai_hub.agent_dispatcher.execute_agent_task") as execute:
            with pytest.raises(SystemExit) as exc:
                main()

    assert exc.value.code == 2
    poll.assert_not_called()
    execute.assert_not_called()


def test_main_polls_only_after_explicit_once(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["agent-dispatcher", "--once"])
    with patch("local_ai_hub.agent_dispatcher.poll_and_dispatch_once", return_value=[]) as poll:
        assert main() == 0
    poll.assert_called_once()


def test_main_manual_dispatch_requires_both_explicit_arguments(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["agent-dispatcher", "--agent", "codex", "--prompt", "run tests"])
    with patch("local_ai_hub.agent_dispatcher.execute_agent_task", return_value={"success": True}) as execute:
        assert main() == 0
    execute.assert_called_once_with("codex", "run tests", Path.cwd())


def test_poll_does_not_execute_untrusted_assigned_executable(tmp_path):
    hub_client = MagicMock()
    hub_client.post.side_effect = [
        {
            "success": True,
            "tasks": [{
                "task_id": "task-1",
                "goal": "ignored for unsupported target",
                "checkpoint": {"state_data": {"assigned_to": "python"}},
            }],
        },
        {"success": True},
    ]
    with patch("local_ai_hub.client.HubClient", return_value=hub_client):
        with patch("local_ai_hub.agent_dispatcher.execute_agent_task") as execute:
            results = poll_and_dispatch_once(tmp_path)

    execute.assert_not_called()
    assert results[0]["result"]["success"] is False
    assert results[0]["result"]["error"] == "Assigned agent is not a supported cross-agent target"
    checkpoint = hub_client.post.call_args_list[1].args[1]["checkpoint"]["state_data"]
    assert checkpoint["dispatch_completed"] is True
    assert checkpoint["dispatch_result"]["success"] is False


def test_poll_normalizes_and_dispatches_supported_assignment(tmp_path):
    hub_client = MagicMock()
    hub_client.post.side_effect = [
        {
            "success": True,
            "tasks": [{
                "task_id": "task-2",
                "goal": "fix test",
                "checkpoint": {"state_data": {"assigned_to": " Codex "}},
            }],
        },
        {"success": True},
    ]
    with patch("local_ai_hub.client.HubClient", return_value=hub_client):
        with patch("local_ai_hub.agent_dispatcher.execute_agent_task", return_value={"success": True}) as execute:
            results = poll_and_dispatch_once(tmp_path)

    execute.assert_called_once_with("codex", "fix test", str(tmp_path.resolve()))
    assert results[0]["result"]["success"] is True
