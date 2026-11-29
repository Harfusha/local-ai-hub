"""Contract tests for the native desktop controller (no service or display)."""
from unittest.mock import MagicMock, call, patch
import json

import pytest

from tools import desktop


def test_desktop_task_create_builds_typed_verified_execution_contract(tmp_path):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.return_value = {"success": True}

    desktop.dispatch(control, {"op": "task_create", "args": {
        "root": str(tmp_path), "goal": "Ship the change",
        "criteria": "source_review: inspect the implementation\ntest: targeted tests pass\nbenchmark: measure latency\n",
        "confirmed": True,
    }})

    payload = client.post.call_args.args[1]
    assert "context" not in payload
    assert payload["contract"]["acceptance_criteria"] == [
        "inspect the implementation", "targeted tests pass", "measure latency",
    ]
    assert payload["contract"]["slo_profile"]["verified_execution"] == {
        "version": 1,
        "units": {
            "inspect the implementation": {"evidence_type": "source_review"},
            "targeted tests pass": {"evidence_type": "test"},
            "measure latency": {"evidence_type": "benchmark"},
        },
    }


def test_desktop_session_task_create_binds_explicit_session_id(tmp_path):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.return_value = {"success": True}

    desktop.dispatch(control, {"op": "task_create", "args": {
        "root": str(tmp_path), "goal": "Review this session",
        "criteria": "source_review: review the change", "scope": "session",
        "session_id": "session-123", "confirmed": True,
    }})

    payload = client.post.call_args.args[1]
    assert payload["context"] == {"session_id": "session-123"}


@pytest.mark.parametrize("criteria", [
    "criterion without a type",
    "unknown: criterion",
    "test: duplicate\ntest: duplicate",
    "test:",
])
def test_desktop_task_create_rejects_untyped_or_invalid_execution_contract(criteria, tmp_path):
    control = MagicMock()
    with pytest.raises(ValueError):
        desktop.dispatch(control, {"op": "task_create", "args": {
            "root": str(tmp_path), "goal": "Ship the change", "criteria": criteria,
            "confirmed": True,
        }})
    control._client.assert_not_called()


@pytest.mark.parametrize("scope,session_id", [("session", ""), ("task", "session-123")])
def test_desktop_task_create_rejects_missing_or_mismatched_session_binding(scope, session_id, tmp_path):
    control = MagicMock()
    with pytest.raises(ValueError, match="session"):
        desktop.dispatch(control, {"op": "task_create", "args": {
            "root": str(tmp_path), "goal": "Review this session",
            "criteria": "source_review: review the change", "scope": scope,
            "session_id": session_id, "confirmed": True,
        }})
    control._client.assert_not_called()


def test_read_never_autostarts_or_calls_offline_hub():
    with patch.object(desktop, "HubClient") as factory:
        factory.return_value._online.return_value = False
        control = desktop.HubControl("config.toml")
        with pytest.raises(RuntimeError, match="not reachable"):
            control.read("Overview")
        factory.assert_called_once_with(config_path="config.toml", auto_start=False)
        factory.return_value.get.assert_not_called()
        factory.return_value.close.assert_called_once()


@pytest.mark.parametrize("view", [
    "Overview", "Requests", "Active requests", "Async jobs", "Work orders",
    "Laya", "Commands", "Models & search", "Runtime health",
])
def test_status_views_use_canonical_process_scope(view):
    expected = "/api/live/status?scope=process" if view == "Commands" else "/api/live/status?light=1&scope=process"
    assert desktop.VIEWS[view] == expected


def test_scoped_read_requires_explicit_root():
    control = desktop.HubControl()
    with patch.object(desktop, "HubClient") as factory:
        with pytest.raises(ValueError, match="explicit"):
            control.read("Tasks")
        factory.assert_not_called()


def test_scoped_read_encodes_root(tmp_path):
    root = tmp_path / "space & name"
    root.mkdir()
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "tasks": []}
        result = desktop.HubControl().read("Tasks", str(root))
        assert result["tasks"] == []
        from urllib.parse import parse_qs, urlsplit
        url = client.get.call_args.args[0]
        assert parse_qs(urlsplit(url).query)["root"] == [str(root.resolve())]
        client.close.assert_called_once()


@pytest.mark.parametrize("action", ["stop", "restart"])
def test_lifecycle_reuses_existing_cli(action):
    control = desktop.HubControl("config.toml")
    with patch.object(control, "_cli", return_value="completed") as cli:
        assert control.lifecycle(action) == "completed"
        cli.assert_called_once_with((action,), timeout=760)


def test_start_when_offline():
    control = desktop.HubControl()
    with patch.object(control, "online", return_value=False), patch.object(
        control, "_cli", return_value="started"
    ) as cli:
        assert control.lifecycle("start") == "started"
        cli.assert_called_once_with(("start",), timeout=760)


def test_start_is_idempotent_if_online():
    control = desktop.HubControl()
    with patch.object(control, "online", return_value=True), patch.object(control, "_cli") as cli:
        assert control.lifecycle("start") == "Hub is already online."
        cli.assert_not_called()


@pytest.mark.parametrize("value", ["command", "start && anything", "--help"])
def test_rejects_unregistered_lifecycle_and_modes(value):
    control = desktop.HubControl()
    with patch.object(control, "_cli") as cli:
        with pytest.raises(ValueError):
            control.lifecycle(value)
        with pytest.raises(ValueError):
            control.mode(value)
        cli.assert_not_called()


def test_cli_uses_fixed_argv_no_shell():
    control = desktop.HubControl("config.toml")
    with patch.object(desktop.subprocess, "run") as run:
        run.return_value = MagicMock(returncode=0, stdout="started", stderr="")
        assert control._cli(("start",), 760) == "started"
        args, kwargs = run.call_args
        assert args[0] == [desktop.sys.executable, str(desktop.ROOT / "tools" / "hubctl.py"), "start"]
        assert not kwargs.get("shell", False)
        assert kwargs["env"]["LOCAL_AI_CONFIG"] == "config.toml"


def test_api_failure_is_not_rendered_as_success():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": False, "error": "denied"}
        with pytest.raises(RuntimeError, match="denied"):
            desktop.HubControl().read("Overview")
        client.close.assert_called_once()


def test_telemetry_report_uses_explicit_bounded_window():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "report": {"window_days": 7}}
        result = desktop.HubControl().telemetry_report(7)
        assert result["report"]["window_days"] == 7
        client.get.assert_called_once_with(
            "/api/telemetry/report?days=7&scope=window", timeout=15.0, requires_heavy_work=False,
        )
        client.close.assert_called_once()


@pytest.mark.parametrize("days", [0, 366, True, "7"])
def test_telemetry_report_rejects_invalid_window_before_transport(days):
    control = desktop.HubControl()
    with pytest.raises(ValueError, match="days"):
        control.telemetry_report(days)


def test_maintenance_requires_explicit_success():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.post.return_value = {"success": False, "error": "denied"}
        with pytest.raises(RuntimeError, match="denied"):
            desktop.HubControl().maintenance("Purge expired cache (7 days)")
        assert client.post.call_args.args == ("/api/maintenance/purge_cache", {"days": 7})
        client.close.assert_called_once()


def test_unknown_maintenance_is_rejected_before_transport():
    with patch.object(desktop, "HubClient") as factory:
        with pytest.raises(KeyError):
            desktop.HubControl().maintenance("arbitrary shell")
        factory.assert_not_called()


def test_bridge_rejects_arbitrary_route_and_shell():
    control = MagicMock()
    for request in (
        {"op": "post", "args": {"route": "/api/command"}},
        {"op": "shell", "args": {"command": "echo no"}},
        {"op": "project", "args": {"action": "arbitrary", "confirmed": True}},
    ):
        with pytest.raises(ValueError):
            desktop.dispatch(control, request)
    control._client.assert_not_called()


@pytest.mark.parametrize("op,args", [
    ("maintenance", {"action": "Purge detailed traces"}),
    ("telemetry", {"mode": "full"}),
    ("config_reset", {}),
    ("task", {"action": "complete", "id": "task_1"}),
    ("project", {"action": "unregister"}),
])
def test_bridge_requires_confirmation(op, args):
    with pytest.raises(ValueError, match="confirmation"):
        desktop.dispatch(MagicMock(), {"op": op, "args": args})


def test_plan_board_requires_explicit_scope():
    with pytest.raises(ValueError, match="explicit"):
        desktop.dispatch(MagicMock(), {"op": "plan_board", "args": {"id": "plan_1"}})


def test_project_unregister_keeps_data(tmp_path):
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        desktop.dispatch(control, {"op": "project", "args": {
            "root": str(tmp_path), "action": "unregister", "confirmed": True}})
        post.assert_called_once_with(control, "/api/preprocess", {
            "root": str(tmp_path.resolve()), "action": "unregister", "purge_data": False})


def test_bridge_never_imports_tkinter():
    import ast
    from pathlib import Path
    tree = ast.parse(Path(desktop.__file__).read_text(encoding="utf-8"))
    imports = [a.name for node in ast.walk(tree) if isinstance(node, ast.Import) for a in node.names]
    assert "tkinter" not in imports
    assert not any(isinstance(node, ast.ImportFrom) and node.module == "tkinter"
                   for node in ast.walk(tree))


def test_trace_identifier_cannot_select_another_route():
    control = MagicMock()
    with pytest.raises(ValueError, match="Invalid trace identifier"):
        desktop.dispatch(control, {"op": "trace_detail", "args": {"id": "../config"}})
    control._client.assert_not_called()


def test_trace_index_read_passes_and_encodes_page_offset():
    control = MagicMock()
    desktop.dispatch(control, {"op": "read", "args": {"view": "Trace index", "offset": 200}})
    control.read.assert_called_once_with("Trace index", "", offset=200)

    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "items": []}
        desktop.HubControl().read("Trace index", offset=200)
        from urllib.parse import parse_qs, urlsplit
        assert parse_qs(urlsplit(client.get.call_args.args[0]).query)["offset"] == ["200"]


@pytest.mark.parametrize("offset", [-1, True, 1 << 63])
def test_trace_index_read_rejects_invalid_page_offset(offset):
    with pytest.raises(ValueError, match="offset"):
        desktop.HubControl().read("Trace index", offset=offset)


def test_non_trace_read_does_not_accept_page_offset():
    with pytest.raises(ValueError, match="offset"):
        desktop.HubControl().read("Overview", offset=1)


def test_activity_page_bridge_encodes_older_and_newer_cursors():
    control = MagicMock()
    desktop.dispatch(control, {"op": "activity_page", "args": {"before": 50}})
    control.activity_page.assert_called_once_with(after=0, before=50)
    desktop.dispatch(control, {"op": "activity_page", "args": {"after": 75}})
    control.activity_page.assert_called_with(after=75, before=None)

    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "events": []}
        desktop.HubControl().activity_page(before=50)
        from urllib.parse import parse_qs, urlsplit
        assert parse_qs(urlsplit(client.get.call_args.args[0]).query) == {"before": ["50"], "limit": ["50"]}


@pytest.mark.parametrize("args", [{"after": -1}, {"before": True}, {"before": 1 << 63}, {"after": 1, "before": 2}])
def test_activity_page_rejects_invalid_cursors(args):
    with pytest.raises(ValueError, match="cursor"):
        desktop.dispatch(MagicMock(), {"op": "activity_page", "args": args})


def test_plan_edit_requires_current_revision(tmp_path):
    control = MagicMock()
    with pytest.raises(ValueError, match="revision"):
        desktop.dispatch(control, {"op": "plan_update", "args": {
            "root": str(tmp_path), "id": "plan_1", "title": "new", "confirmed": True}})
    control._client.assert_not_called()


@pytest.mark.parametrize("operation", ["bundle_import", "bundle_export", "diagnostics_export"])
def test_binary_transfer_requires_confirmation(operation):
    control = MagicMock()
    with pytest.raises(ValueError, match="confirmation"):
        desktop.dispatch(control, {"op": operation, "args": {"file": "test.zip"}})
    control._client.assert_not_called()


def test_native_setting_rejects_removed_web_feature_flag():
    control = MagicMock()
    with pytest.raises(ValueError, match="unsupported"):
        desktop.dispatch(control, {"op": "setting", "args": {
            "key": "features.dashboard", "value": True, "confirmed": True}})
    control._client.assert_not_called()


def test_native_settings_accept_coordination_feature_from_backend_contract():
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        desktop.dispatch(control, {"op": "setting", "args": {
            "key": "features.coord", "value": True, "confirmed": True}})
        post.assert_called_once_with(control, "/api/config/update", {
            "action": "update", "settings": {"features.coord": True}})


def test_native_plan_move_cannot_claim_done(tmp_path):
    control = MagicMock()
    with pytest.raises(ValueError, match="completion"):
        desktop.dispatch(control, {"op": "plan_task_move", "args": {
            "root": str(tmp_path), "id": "plan_1", "revision": "rev", "task_id": "task_1",
            "status": "done", "confirmed": True}})
    control._client.assert_not_called()


def test_vision_rejects_non_image_before_transport(tmp_path):
    image = tmp_path / "not-image.png"
    image.write_bytes(b"not an image")
    control = MagicMock()
    with pytest.raises(ValueError, match="Unsupported image"):
        desktop.dispatch(control, {"op": "vision_review", "args": {
            "file": str(image), "prompt": "Describe", "confirmed": True}})
    control._client.assert_not_called()


def test_native_event_stream_requires_repository_and_stream():
    with pytest.raises(ValueError, match="explicit"):
        desktop.dispatch(MagicMock(), {"op": "event_stream", "args": {"stream": "task_1"}})


def test_native_update_install_requires_confirmation():
    control = MagicMock()
    with pytest.raises(ValueError, match="confirmation"):
        desktop.dispatch(control, {"op": "update_install", "args": {"version": "1.0.0"}})
    control._client.assert_not_called()


def test_work_center_uses_existing_verification_route(tmp_path):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.side_effect = [
        {"success": True, "completion": {
            "complete": False, "execution": {"coverage": {"total": 4, "verified": 1}},
        }},
        {"success": True, "offset": 0, "limit": 12, "total": 0, "receipts": []},
    ]
    result = desktop.dispatch(control, {"op": "execution_status", "args": {
        "root": str(tmp_path), "id": "task-1", "receipt_history_offset": 0,
        "receipt_history_limit": 12,
    }})
    assert result["completion"]["complete"] is False
    assert result["receipt_history"]["total"] == 0
    assert client.post.call_args_list == [
        call("/api/agent-state/verification", {
            "action": "completion", "root": str(tmp_path.resolve()), "task_id": "task-1",
            "obligation_offset": 0, "obligation_limit": 12,
        }, timeout=30.0),
        call("/api/agent-state/verification", {
            "action": "history", "task_id": "task-1", "offset": 0, "limit": 12,
        }, timeout=30.0),
    ]
    assert client.close.call_count == 2


def test_work_center_forwards_obligation_page_bounds(tmp_path):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.return_value = {"success": True, "completion": {
        "complete": False, "execution": {"obligation_page": {"offset": 24}},
    }}
    client.post.side_effect = [
        client.post.return_value,
        {"success": True, "offset": 12, "limit": 12, "total": 30, "receipts": []},
    ]
    desktop.dispatch(control, {"op": "execution_status", "args": {
        "root": str(tmp_path), "id": "task-1", "obligation_offset": 24, "obligation_limit": 12,
        "receipt_history_offset": 12, "receipt_history_limit": 12,
    }})
    assert client.post.call_args_list == [
        call("/api/agent-state/verification", {
            "action": "completion", "root": str(tmp_path.resolve()), "task_id": "task-1",
            "obligation_offset": 24, "obligation_limit": 12,
        }, timeout=30.0),
        call("/api/agent-state/verification", {
            "action": "history", "task_id": "task-1", "offset": 12, "limit": 12,
        }, timeout=30.0),
    ]


def test_work_center_critic_runs_review_then_returns_updated_completion(tmp_path):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.side_effect = [
        {"success": True, "critic_review": {"status": "identity_unverified"}},
        {"success": True, "completion": {"execution": {
            "critic_review": {"status": "identity_unverified"},
        }}},
        {"success": True, "receipts": []},
    ]
    result = desktop.dispatch(control, {"op": "execution_critic_review", "args": {
        "root": str(tmp_path), "id": "task-critic",
    }})

    assert result["completion"]["execution"]["critic_review"]["status"] == "identity_unverified"
    assert len(client.post.call_args_list) == 3
    assert client.post.call_args_list[0].args[:2] == (
        "/api/agent-state/verification", {"action": "critic_review",
        "root": str(tmp_path.resolve()), "task_id": "task-critic"},
    )


@pytest.mark.parametrize(("offset", "limit"), [
    (True, 12), (-1, 12), (0, 0), (0, 13),
])
def test_work_center_rejects_invalid_obligation_page_bounds(tmp_path, offset, limit):
    control = MagicMock()
    with pytest.raises(ValueError, match="obligation page bounds"):
        desktop.dispatch(control, {"op": "execution_status", "args": {
            "root": str(tmp_path), "id": "task-1",
            "obligation_offset": offset, "obligation_limit": limit,
        }})
    control._client.assert_not_called()


@pytest.mark.parametrize(("offset", "limit"), [(True, 12), (-1, 12), (0, 0), (0, 13)])
def test_work_center_rejects_invalid_receipt_history_page_bounds(tmp_path, offset, limit):
    control = MagicMock()
    with pytest.raises(ValueError, match="receipt history page bounds"):
        desktop.dispatch(control, {"op": "execution_status", "args": {
            "root": str(tmp_path), "id": "task-1", "obligation_offset": 0,
            "obligation_limit": 12, "receipt_history_offset": offset,
            "receipt_history_limit": limit,
        }})
    control._client.assert_not_called()


def test_work_center_plan_uses_read_only_plan_validation(tmp_path):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.return_value = {"success": True, "execution": {"complete": False}}
    desktop.dispatch(control, {"op": "execution_plan", "args": {
        "root": str(tmp_path), "id": "plan-1", "task_offset": 128, "task_limit": 64,
    }})
    client.post.assert_called_once_with("/api/coord/plan_validate", {
        "root": str(tmp_path.resolve()), "plan_id": "plan-1", "include": ["execution"],
        "task_offset": 128, "task_limit": 64,
    }, timeout=30.0)


@pytest.mark.parametrize(("task_offset", "task_limit"), [
    (True, 64), (-1, 64), (0, 0), (0, 129),
])
def test_work_center_plan_rejects_invalid_page_bounds(tmp_path, task_offset, task_limit):
    control = MagicMock()
    with pytest.raises(ValueError, match="plan task page"):
        desktop.dispatch(control, {"op": "execution_plan", "args": {
            "root": str(tmp_path), "id": "plan-1", "task_offset": task_offset,
            "task_limit": task_limit,
        }})
    control._client.assert_not_called()


def test_work_center_rejects_missing_root_or_task_id(tmp_path):
    control = MagicMock()
    for args in ({"id": "task-1"}, {"root": str(tmp_path)}):
        with pytest.raises(ValueError):
            desktop.dispatch(control, {"op": "execution_status", "args": args})
    control._client.assert_not_called()


def test_work_center_graph_revision_uses_scoped_checkpoint_with_revision_cas(tmp_path):
    control = MagicMock()
    control._client.return_value._online.return_value = True
    control._client.return_value.post.return_value = {"success": True}
    patch = {"add_criteria": ["Review release evidence"]}
    desktop.dispatch(control, {"op": "execution_graph_revise", "args": {
        "root": str(tmp_path), "id": "task-1", "expected_revision": 3,
        "reason": "Release scope expanded", "patch": json.dumps(patch),
        "confirmed": True,
    }})
    control._client.return_value.post.assert_called_once_with(
        "/api/agent-state/tasks/checkpoint", {
            "root": str(tmp_path.resolve()), "task_id": "task-1", "action": "checkpoint",
            "checkpoint": {
                "phase": "graph_revision", "next_action": "reload_contract",
                "affected_paths": [], "evidence_ids": [], "blockers": [],
                "state_data": {"execution_graph_revision": {
                    "expected_revision": 3, "reason": "Release scope expanded", "patch": patch,
                }},
            },
        }, timeout=120.0,
    )


@pytest.mark.parametrize("args", [
    {"id": "task-1", "expected_revision": 1,
     "reason": "change", "patch": "{}"},
    {"id": "task-1", "expected_revision": True,
     "reason": "change", "patch": "{}", "confirmed": True},
    {"id": "task-1", "expected_revision": 1,
     "reason": "change", "patch": "[]", "confirmed": True},
    {"id": "task-1", "expected_revision": 1,
     "reason": "change", "patch": "{", "confirmed": True},
])
def test_work_center_graph_revision_rejects_unconfirmed_or_invalid_command(args, tmp_path):
    control = MagicMock()
    payload = {**args, **({"root": str(tmp_path)} if "confirmed" in args else {})}
    with pytest.raises(ValueError):
        desktop.dispatch(control, {"op": "execution_graph_revise", "args": payload})
    control._client.assert_not_called()


def test_work_center_plan_steering_uses_canonical_revision_checked_route(tmp_path):
    control = MagicMock()
    control._client.return_value._online.return_value = True
    control._client.return_value.post.return_value = {"success": True}
    desktop.dispatch(control, {"op": "execution_plan_steer", "args": {
        "root": str(tmp_path), "id": "task-1", "steering_id": "steer-1",
        "spec_rel_path": "docs/feature.md", "spec_content": "Updated spec\n",
        "acceptance_criteria": "First criterion\nSecond criterion\n",
        "expected_revision": "a" * 64, "expected_spec_revision": "b" * 64,
        "summary": "Clarified scope", "execution_patch": "{\"mode\":\"update\"}",
        "confirmed": True,
    }})
    control._client.return_value.post.assert_called_once_with(
        "/api/coord/plan_reconcile_steering", {
            "root": str(tmp_path.resolve()), "task_id": "task-1", "steering_id": "steer-1",
            "spec_rel_path": "docs/feature.md", "spec_content": "Updated spec\n",
            "acceptance_criteria": ["First criterion", "Second criterion"],
            "expected_revision": "a" * 64, "expected_spec_revision": "b" * 64,
            "summary": "Clarified scope", "execution_patch": {"mode": "update"},
        }, timeout=120.0,
    )


@pytest.mark.parametrize("args", [
    {"confirmed": False},
    {"confirmed": True, "acceptance_criteria": ""},
    {"confirmed": True, "acceptance_criteria": "criterion", "expected_revision": "stale"},
    {"confirmed": True, "acceptance_criteria": "criterion", "expected_revision": "g" * 64},
    {"confirmed": True, "acceptance_criteria": "criterion", "expected_revision": "a" * 64,
     "expected_spec_revision": "b" * 64, "spec_rel_path": "../outside.md"},
    {"confirmed": True, "acceptance_criteria": "criterion", "expected_revision": "a" * 64,
     "expected_spec_revision": "b" * 64, "spec_rel_path": "docs/spec.md", "execution_patch": "[]"},
])
def test_work_center_plan_steering_rejects_unconfirmed_or_invalid_command(args, tmp_path):
    control = MagicMock()
    payload = {"root": str(tmp_path), "id": "task-1", "steering_id": "steer-1",
               "spec_rel_path": "docs/spec.md", "spec_content": "spec",
               "acceptance_criteria": "criterion", "expected_revision": "a" * 64,
               "expected_spec_revision": "b" * 64, "summary": "change",
               **args}
    with pytest.raises(ValueError):
        desktop.dispatch(control, {"op": "execution_plan_steer", "args": payload})
    control._client.assert_not_called()


def test_work_center_problem_report_uses_checkpoint_and_explicit_share_choice(tmp_path):
    control = MagicMock()
    control._client.return_value._online.return_value = True
    control._client.return_value.post.return_value = {"success": True}
    desktop.dispatch(control, {"op": "execution_problem_report", "args": {
        "root": str(tmp_path), "id": "task-1", "problem_id": "issue-1",
        "title": "Missing evidence", "criterion": "Review artifacts",
        "share_repository": True, "confirmed": True,
    }})
    control._client.return_value.post.assert_called_once_with(
        "/api/agent-state/tasks/checkpoint", {
            "root": str(tmp_path.resolve()), "task_id": "task-1", "action": "checkpoint",
            "checkpoint": {
                "phase": "problem_report", "next_action": "investigate_reported_problem",
                "affected_paths": [], "evidence_ids": [], "blockers": [],
                "state_data": {"execution_problem_report": {
                    "id": "issue-1", "title": "Missing evidence",
                    "criterion": "Review artifacts", "blocking": True,
                    "evidence_ids": [], "share_repository": True,
                }},
            },
        }, timeout=120.0,
    )


def test_work_center_problem_report_rejects_missing_share_choice(tmp_path):
    control = MagicMock()
    with pytest.raises(ValueError, match="sharing choice"):
        desktop.dispatch(control, {"op": "execution_problem_report", "args": {
            "root": str(tmp_path), "id": "task-1", "problem_id": "issue-1",
            "title": "Missing evidence", "criterion": "Review artifacts", "confirmed": True,
        }})
    control._client.assert_not_called()


def test_work_center_problem_disposition_uses_signed_checkpoint(tmp_path):
    control = MagicMock()
    control._client.return_value._online.return_value = True
    control._client.return_value.post.return_value = {"success": True}
    desktop.dispatch(control, {"op": "execution_problem_disposition", "args": {
        "root": str(tmp_path), "id": "task-1", "problem_id": "issue-1",
        "decision_id": "decision-1", "decision": "defer",
        "reason": "Awaiting reproduction", "reviewer_id": "reviewer-1",
        "signature": "BASE64", "confirmed": True,
    }})
    assert control._client.return_value.post.call_args.args[0] == "/api/agent-state/tasks/checkpoint"
    payload = control._client.return_value.post.call_args.args[1]
    assert payload["task_id"] == "task-1"
    assert payload["checkpoint"]["state_data"]["execution_problem_disposition"] == {
        "id": "issue-1", "decision_id": "decision-1", "action": "defer",
        "reason": "Awaiting reproduction", "reviewer_id": "reviewer-1", "signature": "BASE64",
    }


@pytest.mark.parametrize(("decision", "confirmed"), [("delete", True), ("defer", False)])
def test_work_center_problem_disposition_rejects_unapproved_action(decision, confirmed, tmp_path):
    control = MagicMock()
    with pytest.raises(ValueError):
        desktop.dispatch(control, {"op": "execution_problem_disposition", "args": {
            "root": str(tmp_path), "id": "task-1", "problem_id": "issue-1",
            "decision_id": "decision-1", "decision": decision, "reason": "reviewed",
            "reviewer_id": "reviewer-1", "signature": "BASE64", "confirmed": confirmed,
        }})
    control._client.assert_not_called()


def test_work_center_knowledge_publication_preview_is_read_only_and_scoped(tmp_path):
    control = MagicMock()
    control._client.return_value._online.return_value = True
    control._client.return_value.post.return_value = {"success": True, "preview_digest": "d" * 64}
    desktop.dispatch(control, {"op": "execution_knowledge_publication", "args": {
        "root": str(tmp_path), "id": "task-1", "problem_id": "issue-1",
        "expected_revision": "", "action": "preview",
    }})
    control._client.return_value.post.assert_called_once_with("/api/repo/knowledge/manage", {
        "action": "preview_execution_problem", "root": str(tmp_path.resolve()),
        "task_id": "task-1", "problem_id": "issue-1", "expected_revision": "",
    }, timeout=120.0)


def test_work_center_knowledge_publication_apply_requires_confirmation_and_digest(tmp_path):
    control = MagicMock()
    with pytest.raises(ValueError, match="confirmation"):
        desktop.dispatch(control, {"op": "execution_knowledge_publication", "args": {
            "root": str(tmp_path), "id": "task-1", "problem_id": "issue-1",
            "expected_revision": "", "action": "apply", "preview_digest": "d" * 64,
            "operation_id": "publish-1",
        }})
    control._client.assert_not_called()
    control._client.return_value._online.return_value = True
    control._client.return_value.post.return_value = {"success": True}
    desktop.dispatch(control, {"op": "execution_knowledge_publication", "args": {
        "root": str(tmp_path), "id": "task-1", "problem_id": "issue-1",
        "expected_revision": "", "action": "apply", "preview_digest": "d" * 64,
        "operation_id": "publish-1", "confirmed": True,
    }})
    control._client.return_value.post.assert_called_once_with("/api/repo/knowledge/manage", {
        "action": "save_execution_problem", "root": str(tmp_path.resolve()),
        "task_id": "task-1", "problem_id": "issue-1", "expected_revision": "",
        "preview_digest": "d" * 64, "operation_id": "publish-1", "apply": True,
    }, timeout=120.0)
