from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

import tools
import tools.hubctl as hubctl

import json

import sqlite3
import subprocess
from contextlib import closing
from local_ai_hub.repo_agent_state import ensure_agent_os_layout
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_tasks import build_project_task_record


def _invoke(monkeypatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["hubctl.py", *args])
    return hubctl.main()


def test_hubctl_status_dispatch_reports_offline(monkeypatch, capsys):
    monkeypatch.setattr(hubctl, "status", lambda *_args: {"running": False})
    monkeypatch.setattr(hubctl, "load_config", lambda *_args: {})

    assert _invoke(monkeypatch, "status") == 0
    assert "Local AI Hub: Offline (stopped)" in capsys.readouterr().out


def test_hubctl_status_calls_managed_routes_online_not_loaded_models(monkeypatch, capsys):
    monkeypatch.setattr(hubctl, "status", lambda *_args: {
        "running": True,
        "hub_pid": 321,
        "version": "8.2.1",
        "ollama_online": True,
        "scheduler": {"active_model": None},
        "ollama_profile": {"llama_cpp": {
            "online": True,
            "online_models": ["minicpm5:15b-a2.5b-q4-k-m", "qwen3.8:27b-iq3-s"],
            "mode": "CUDA0",
        }},
        "hardware": {"gpus": []},
    })
    monkeypatch.setattr(hubctl, "load_config", lambda *_args: {
        "ollama": {"enabled": True},
        "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True},
    })
    monkeypatch.setattr(hubctl, "_activity_mode_request", lambda **_kwargs: {
        "success": True, "mode": "active",
    })

    assert _invoke(monkeypatch, "status") == 0
    output = capsys.readouterr().out
    assert "2 model routes online" in output
    assert "2 models online" not in output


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


def test_hubctl_rejects_retired_dashboard_alias(monkeypatch, capsys):
    with pytest.raises(SystemExit) as exc_info:
        _invoke(monkeypatch, "dashboard")

    assert exc_info.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_hubctl_execution_can_run_server_critic(monkeypatch, tmp_path, capsys):
    calls = []

    class Client:
        def __init__(self, **_kwargs):
            pass

        def coord(self, action, **kwargs):
            calls.append((action, kwargs))
            return {"success": True, "critic_review": {"status": "unavailable", "reason": "no route"}}

        def verify_completion(self, task_id, *, root):
            calls.append(("verify_completion", {"task_id": task_id, "root": root}))
            return {"success": True, "completion": {"complete": False, "execution": {
                "critic_review_required": True, "critic_review_blocker": "no route",
                "ready_for_completion_attempt": False, "coverage": {"verified": 0, "total": 1},
            }}}

    monkeypatch.setattr(hubctl, "HubClient", Client)
    assert _invoke(monkeypatch, "execution", "--task-id", "task-1", "--root", str(tmp_path), "--critic-review") == 2
    assert calls[0] == ("critic_review", {"root": str(tmp_path), "task_id": "task-1"})
    assert calls[1][0] == "verify_completion"
    output = capsys.readouterr().out
    assert "Critic review: unavailable" in output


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
    profile_checks = []
    generator_module = types.ModuleType("local_ai_hub.generator")

    def should_include_profiled_plugin_assets(config, target, *, source_root):
        profile_checks.append((config, target, source_root))
        return Path(config["setup"]["install_dir"]).resolve() == Path(source_root).resolve()

    def write_all_generated(config, root, python_bin, *, include_profiled_plugin_assets=True):
        generated.append((config, root, python_bin, include_profiled_plugin_assets))
        return {"files": ["generated"]}

    generator_module.should_include_profiled_plugin_assets = should_include_profiled_plugin_assets
    generator_module.write_all_generated = write_all_generated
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
    assert generated[0][3] is True
    assert profile_checks == [(
        {"setup": {"install_dir": str(hubctl.ROOT), "install_agent_configs": False}},
        hubctl.ROOT,
        hubctl.ROOT,
    )]
    assert len(configured) == 1
    assert '"success": true' in capsys.readouterr().out


def test_execution_cli_uses_authoritative_read_only_status(monkeypatch, capsys, tmp_path):
    calls = []

    class Client:
        def verify_completion(self, task_id, *, root):
            calls.append((task_id, root))
            return {"success": True, "completion": {"complete": False, "execution": {
                "coverage": {"verified": 1, "total": 2},
                "dimensions": {"review": {"verified": 1, "total": 2}},
                "next_obligation": {"criterion": "review b"},
                "ready_for_completion_attempt": False,
            }}}

    monkeypatch.setattr(hubctl, "HubClient", lambda **kwargs: Client())
    assert _invoke(monkeypatch, "execution", "--task-id", "task-1", "--root", str(tmp_path)) == 2
    assert calls == [("task-1", str(tmp_path.resolve()))]
    assert "Next obligation: review b" in capsys.readouterr().out


def test_hubctl_rejects_removed_legacy_migration_flags(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [
        "hubctl.py", "knowledge", "catalog", "--root", str(Path.cwd()),
        "--after-task-id", "old-cursor", "--snapshot", "old-snapshot",
    ])

    with pytest.raises(SystemExit) as error:
        hubctl.main()

    assert error.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_hubctl_rejects_retired_dashboard_action(monkeypatch):
    with pytest.raises(SystemExit) as exc:
        _invoke(monkeypatch, "dashboard")
    assert exc.value.code == 2


def test_hubctl_json_mode_reports_argument_errors_as_json(monkeypatch, capsys):
    with pytest.raises(SystemExit) as exit_info:
        _invoke(monkeypatch, "changes", "--continuation-token", "abc", "--changed-path", "src/file.py", "--json")

    assert exit_info.value.code == 2
    result = json.loads(capsys.readouterr().out)
    assert result["success"] is False
    assert "requires --root" in result["error"]
    assert result["terminal"] is True
    assert result["retryable"] is False


def test_hubctl_changes_summary_forwards_server_snapshot_cursor(monkeypatch, capsys, tmp_path):
    captured = {}

    class Client:
        def __init__(self, config_path=None):
            pass

        def post(self, path, payload, timeout=None):
            captured.update(path=path, payload=payload)
            return {"success": True, "continuation_token": "z" * 48, "commit_ready": False}

    monkeypatch.setattr(hubctl, "HubClient", Client)

    assert _invoke(
        monkeypatch, "changes", "summary", "--root", str(tmp_path), "--continuation-token", "c" * 48,
    ) == 0
    assert captured["path"] == "/api/repo/split_changes"
    assert captured["payload"]["continuation_token"] == "c" * 48
    assert '"continuation_token": "z' in capsys.readouterr().out


def test_hubctl_snapshot_cursor_requires_unscoped_summary(monkeypatch, tmp_path):
    with pytest.raises(SystemExit):
        _invoke(
            monkeypatch, "changes", "details", "--root", str(tmp_path), "--continuation-token", "c" * 48,
        )


def test_hubctl_delta_forwards_current_snapshot_revision(monkeypatch, capsys, tmp_path):
    captured = {}

    class Client:
        def __init__(self, config_path=None):
            pass

        def post(self, path, payload, timeout=None):
            captured.update(path=path, payload=payload)
            return {"success": True, "commit_ready": False}

    monkeypatch.setattr(hubctl, "HubClient", Client)
    current_revision = "a" * 64
    assert _invoke(
        monkeypatch, "changes", "delta", "--root", str(tmp_path),
        "--expected-revision", "b" * 64, "--current-observation-revision", current_revision,
    ) == 0
    assert captured["path"] == "/api/repo/split_changes"
    assert captured["payload"]["current_observed_change_set_id"] == current_revision
    capsys.readouterr()


def test_hubctl_delta_requires_both_summary_revisions(monkeypatch, tmp_path):
    for options in (
        ("--current-observation-revision", "a" * 64),
        ("--expected-revision", "b" * 64),
    ):
        with pytest.raises(SystemExit) as error:
            _invoke(monkeypatch, "changes", "delta", "--root", str(tmp_path), *options)
        assert error.value.code == 2


def test_hubctl_commit_reconcile_requires_apply_and_dispatches_locally(monkeypatch, capsys, tmp_path):
    from local_ai_hub import change_commit_journal, repository_scope, state_paths

    root = str(tmp_path.resolve())
    operation_id = "a" * 32
    calls = []

    class Journal:
        def __init__(self, _state_dir):
            pass

        def reconcile_published(self, scoped_root, scoped_operation_id):
            calls.append((scoped_root, scoped_operation_id))
            return {"success": True, "state": "published", "reconciled": True}

    monkeypatch.setattr(hubctl, "load_config", lambda *_args: {})
    monkeypatch.setattr(repository_scope, "authorized_repository_root", lambda _config, candidate: candidate)
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda _config: tmp_path / "state")
    monkeypatch.setattr(change_commit_journal, "CommitJournal", Journal)

    with pytest.raises(SystemExit) as error:
        _invoke(monkeypatch, "changes", "commit-reconcile", "--root", root, "--operation-id", operation_id, "--json")
    assert error.value.code == 2
    assert "requires --apply" in json.loads(capsys.readouterr().out)["error"]
    assert calls == []

    with pytest.raises(SystemExit) as error:
        _invoke(monkeypatch, "changes", "commit-reconcile", "--root", root, "--operation-id", operation_id,
                "--apply", "--changed-path", "src/ignored.py", "--json")
    assert error.value.code == 2
    assert "changes commit-reconcile does not accept --changed-path" in json.loads(capsys.readouterr().out)["error"]
    assert calls == []

    with pytest.raises(SystemExit) as error:
        _invoke(monkeypatch, "changes", "commit-reconcile", "--root", root, "--operation-id", operation_id,
                "--apply", "--head", "HEAD", "--json")
    assert error.value.code == 2
    assert "changes commit-reconcile does not accept --head" in json.loads(capsys.readouterr().out)["error"]
    assert calls == []

    assert _invoke(
        monkeypatch, "changes", "commit-reconcile", "--root", root, "--operation-id", operation_id, "--apply", "--json",
    ) == 0
    assert json.loads(capsys.readouterr().out)["reconciled"] is True
    assert calls == [(root, operation_id)]


def test_hubctl_changes_rejects_unused_options(monkeypatch, capsys, tmp_path):
    calls = []

    class Client:
        def __init__(self, **_kwargs):
            pass

        def post(self, path, payload, **_kwargs):
            calls.append((path, payload))
            return {"success": True}

    monkeypatch.setattr(hubctl, "HubClient", Client)
    with pytest.raises(SystemExit) as error:
        _invoke(monkeypatch, "changes", "summary", "--root", str(tmp_path), "--expected-tree", "deadbeef", "--json")

    assert error.value.code == 2
    assert "changes summary does not accept --expected-tree" in json.loads(capsys.readouterr().out)["error"]
    assert calls == []


def test_hubctl_rejects_legacy_dashboard_command(monkeypatch, capsys):
    with pytest.raises(SystemExit) as error:
        _invoke(monkeypatch, "dashboard")

    assert error.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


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


@pytest.mark.parametrize("removed_command", ["legacy-memory-batch", "legacy-incident-batch"])
def test_hubctl_rejects_removed_legacy_batch_commands(monkeypatch, capsys, removed_command):
    monkeypatch.setattr(sys, "argv", [
        "hubctl.py", "knowledge", removed_command, "--root", str(Path.cwd()),
    ])

    with pytest.raises(SystemExit) as error:
        hubctl.main()

    assert error.value.code == 2
    assert "knowledge requires" in capsys.readouterr().err
