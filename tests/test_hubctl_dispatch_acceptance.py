from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import types
from contextlib import closing
from pathlib import Path

import pytest

import tools
import tools.hubctl as hubctl
import pytest
<<<<<<< HEAD
from local_ai_hub.repo_agent_state import ensure_agent_os_layout
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_tasks import build_project_task_record
=======
>>>>>>> origin/feat/native-desktop-hub


def _invoke(monkeypatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["hubctl.py", *args])
    return hubctl.main()


def test_hubctl_status_dispatch_reports_offline(monkeypatch, capsys):
    monkeypatch.setattr(hubctl, "status", lambda *_args: {"running": False})
    monkeypatch.setattr(hubctl, "load_config", lambda *_args: {})

    assert _invoke(monkeypatch, "status") == 0
    assert "Local AI Hub: Offline (stopped)" in capsys.readouterr().out


<<<<<<< HEAD
def test_hubctl_plans_reports_transport_failure_instead_of_empty_plan_list(monkeypatch, capsys, tmp_path):
    class OfflineClient:
        def list_plans(self, **_kwargs):
            return {
                "success": False, "error": "plan service unavailable",
                "terminal": True, "retryable": False, "request_id": "req-plan-list",
            }

    monkeypatch.setattr(hubctl, "client", lambda: OfflineClient())

    assert _invoke(monkeypatch, "plans", "--root", str(tmp_path)) == 1
    captured = capsys.readouterr()
    assert "No plans found" not in captured.out
    assert "plan service unavailable" in captured.err
    assert "req-plan-list" in captured.err


def test_hubctl_plan_get_preserves_transport_failure_as_json(monkeypatch, capsys, tmp_path):
    failure = {
        "success": False, "error": "plan service unavailable",
        "terminal": True, "retryable": False, "request_id": "req-plan-get",
    }

    class OfflineClient:
        def get_plan(self, *_args, **_kwargs):
            return failure

    monkeypatch.setattr(hubctl, "client", lambda: OfflineClient())

    assert _invoke(
        monkeypatch, "plans", "--root", str(tmp_path), "--task-id", "plan_x", "--json",
    ) == 1
    assert json.loads(capsys.readouterr().out) == failure


=======
>>>>>>> origin/feat/native-desktop-hub
def test_hubctl_rejects_removed_legacy_migration_flags(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [
        "hubctl.py", "knowledge", "catalog", "--root", str(Path.cwd()),
        "--after-task-id", "old-cursor", "--snapshot", "old-snapshot",
    ])

    with pytest.raises(SystemExit) as error:
        hubctl.main()

    assert error.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


<<<<<<< HEAD
@pytest.mark.parametrize("removed_command", ["legacy-memory-batch", "legacy-incident-batch"])
def test_hubctl_rejects_removed_legacy_batch_commands(monkeypatch, capsys, removed_command):
    monkeypatch.setattr(sys, "argv", [
        "hubctl.py", "knowledge", removed_command, "--root", str(Path.cwd()),
    ])

    with pytest.raises(SystemExit) as error:
        hubctl.main()

    assert error.value.code == 2
    assert "knowledge requires" in capsys.readouterr().err


def test_hubctl_projection_rebuild_publishes_canonical_task_to_sqlite(monkeypatch, capsys, tmp_path):
    root = tmp_path / "billing-service"
    control = root / ".local-ai-hub"
    control.mkdir(parents=True)
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True)
    ensure_agent_os_layout(root)
    store = RepoKnowledgeStore(root)
    record = build_project_task_record(store, {
        "task_id": "task-cli-rebuild",
        "status": "active",
        "contract": {
            "goal": "Keep billing retries idempotent", "description": "",
            "acceptance_criteria": ["One charge per request key"],
            "non_goals": [], "constraints": [], "risk_profile": "normal",
        },
        "checkpoint": {
            "phase": "verification", "next_action": "check retry replay",
            "blockers": [], "affected_paths": [],
        },
    })
    task_path = control / "agent-os/tasks/task-cli-rebuild.json"
    task_path.write_text(json.dumps(record), encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub/agent-os"], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "task contract"],
                   check=True)
    initial_head = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True,
        text=True,
    ).stdout.strip()

    state_dir = tmp_path / "hub-state"
    monkeypatch.setattr(hubctl, "load_config", lambda *_: {
        "server": {"state_dir": str(state_dir)},
        "security": {"allowed_roots": [str(tmp_path)]},
    })

    assert _invoke(monkeypatch, "knowledge", "projection-rebuild", "--root", str(root)) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["success"] is True
    assert result["rebuilt"]["tasks"] == 1
    with closing(sqlite3.connect(state_dir / "agent_state.sqlite")) as con:
        row = con.execute(
            "SELECT status,contract FROM agent_tasks_projection WHERE task_id='task-cli-rebuild'"
        ).fetchone()
    assert row is not None
    assert row[0] == "active"
    assert json.loads(row[1])["goal"] == "Keep billing retries idempotent"
    assert subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True,
        text=True,
    ).stdout.strip() == initial_head


=======
>>>>>>> origin/feat/native-desktop-hub
def test_hubctl_start_dispatch_calls_start_and_reports_result(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(hubctl, "start", lambda: calls.append("start") or True)

    assert _invoke(monkeypatch, "start") == 0
    assert calls == ["start"]
    assert capsys.readouterr().out.strip() == "started"


def test_hubctl_stop_dispatch_calls_stop_and_reports_failure(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(hubctl, "stop", lambda: calls.append("stop") or False)

    assert _invoke(monkeypatch, "stop") == 1
    assert calls == ["stop"]
    assert capsys.readouterr().out.strip() == "stop failed"


def test_hubctl_restart_dispatch_stops_before_starting(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(hubctl, "stop", lambda: calls.append("stop") or True)
    monkeypatch.setattr(hubctl, "start", lambda: calls.append("start") or True)

    assert _invoke(monkeypatch, "restart") == 0
    assert calls == ["stop", "start"]
    assert capsys.readouterr().out.strip() == "restarted"


def test_hubctl_watch_dispatch_calls_monitor_and_returns_status(monkeypatch):
    calls = []
    monkeypatch.setattr(
        hubctl.subprocess,
        "call",
        lambda args: calls.append(args) or 7,
    )

    assert _invoke(monkeypatch, "watch") == 7
    assert len(calls) == 1
    assert calls[0][0] == sys.executable
    assert Path(calls[0][1]) == hubctl.ROOT / "tools" / "monitor.py"


def test_hubctl_rejects_retired_dashboard_action(monkeypatch):
    with pytest.raises(SystemExit) as exc:
        _invoke(monkeypatch, "dashboard")
    assert exc.value.code == 2


def test_hubctl_service_status_dispatch_reads_status_file(monkeypatch, tmp_path, capsys):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    payload = '{"running":true,"pid":321}'
    (state_dir / "supervisor.status.json").write_text(payload, encoding="utf-8")
    monkeypatch.setattr(
        hubctl,
        "load_config",
        lambda *_args: {"server": {"state_dir": str(state_dir)}},
    )

    assert _invoke(monkeypatch, "service-status") == 0
    assert capsys.readouterr().out.strip() == payload


def test_hubctl_service_status_marks_missing_supervisor_stale(monkeypatch, tmp_path, capsys):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    payload = {
        "state": "degraded", "pid": 321,
        "supervisor_owner": {"pid": 321, "state_dir": str(state_dir), "role": "supervisor"},
    }
    (state_dir / "supervisor.status.json").write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(hubctl, "load_config", lambda *_args: {"server": {"state_dir": str(state_dir)}})
    monkeypatch.setattr(hubctl, "process_owner_state", lambda *_args: "stale", raising=False)

    assert _invoke(monkeypatch, "service-status") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["supervisor_owner_state"] == "stale"
    assert result["running"] is False
    assert result["status_stale"] is True


def test_hubctl_clean_dispatch_forwards_full_clean_flag(monkeypatch, capsys):
    clean_calls = []
    clean_module = types.ModuleType("tools.clean")
    clean_module.clean = lambda root, all_clean=False: clean_calls.append((root, all_clean)) or (2, 3)
    monkeypatch.setitem(sys.modules, "tools.clean", clean_module)
    monkeypatch.setattr(tools, "clean", clean_module, raising=False)

    assert _invoke(monkeypatch, "clean", "--ports") == 0
    assert clean_calls == [(hubctl.ROOT, True)]
    assert "Cleaned 2 directories and 3 cache/build files." in capsys.readouterr().out


def test_hubctl_generate_dispatch_calls_generator_and_install(monkeypatch, capsys):
    generated = []
    configured = []
    generator_module = types.ModuleType("local_ai_hub.generator")
    generator_module.write_all_generated = lambda config, root, python_bin: generated.append(
        (config, root, python_bin)
    ) or {"files": ["generated"]}
    setup_module = types.ModuleType("tools.setup")
    setup_module.venv_python = lambda _root: Path(sys.executable)
    setup_module.expand = lambda _path: hubctl.ROOT
    setup_module.configure_agents = lambda *args: configured.append(args)
    monkeypatch.setitem(sys.modules, "local_ai_hub.generator", generator_module)
    monkeypatch.setitem(sys.modules, "tools.setup", setup_module)
    monkeypatch.setattr(tools, "setup", setup_module, raising=False)
    monkeypatch.setattr(
        hubctl,
        "load_config",
        lambda *_args: {
            "setup": {
                "install_dir": str(hubctl.ROOT),
                "install_agent_configs": False,
            }
        },
    )

    assert _invoke(monkeypatch, "generate", "--install") == 0
    assert len(generated) == 1
    assert generated[0][1] == hubctl.ROOT
    assert generated[0][2] == Path(sys.executable)
    assert len(configured) == 1
    assert '"success": true' in capsys.readouterr().out
