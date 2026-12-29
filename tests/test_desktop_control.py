"""Contract tests for the native desktop controller (no service or display)."""
import io
import json
import os
import re
import stat
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

from tools import desktop


def test_reset_base_config_rejection_preserves_only_verified_prewrite_failure():
    from urllib.error import HTTPError

    control = MagicMock()
    client = control._client.return_value
    receipt = {
        "success": False, "error_code": "config_update_rejected",
        "error": "configuration update rejected", "failure_stage": "reload",
        "terminal": True, "retryable": False,
    }
    exc = HTTPError("http://localhost/api/config/update", 400, "Bad Request", {},
                    io.BytesIO(json.dumps(receipt).encode()))
    failure = desktop.HubClient._error_response(exc, "reset-test", replay_safe=False)
    client.post.return_value = failure
    request = {"op": "config_reset", "args": {"confirmed": True, "expected_revision": "a" * 64}}
    assert desktop.dispatch(control, request) == {
        **receipt, "status_code": 400, "request_id": "reset-test", "action": "reset",
    }
    client.post.assert_called_once()
    client.close.assert_called_once()

    for change in ({"failure_stage": "persistence"}, {"retryable": True},
                   {"terminal": False}, {"error_code": "revision_conflict"}, {"status_code": 500}):
        client.post.return_value = {**failure, **change}
        with pytest.raises(RuntimeError, match="configuration update rejected"):
            desktop.dispatch(control, request)
    client.post.return_value = {**failure, "outcome_unknown": True}
    with pytest.raises(desktop.DesktopOutcomeUnknownError):
        desktop.dispatch(control, request)


def test_stored_vector_measurement_is_explicit_and_scoped(tmp_path):
    root = str(tmp_path.resolve())
    response = {"success": True, "projects": [{"root": root}]}
    with patch.object(desktop, "checked_post", return_value=response) as post:
        assert desktop.dispatch(object(), {
            "op": "preprocess_vector_coverage", "args": {"root": root},
        }) == response
        post.assert_called_once()
        assert post.call_args.args[1:] == ("/api/preprocess", {
            "action": "status", "root": root, "include_vector_coverage": True,
        })
    with pytest.raises(ValueError):
        desktop.dispatch(object(), {"op": "preprocess_vector_coverage", "args": {}})
    with pytest.raises(ValueError):
        desktop.dispatch(object(), {"op": "preprocess_vector_coverage", "args": {"root": root, "action": "resume"}})


def test_tray_snapshot_uses_hub_status_resources_and_system_gpu_view():
    from tools.desktop_dispatch import dispatch

    control = MagicMock()
    control.read.side_effect = [
        {"success": True, "mode": "active"},
        {
            "success": True, "cpu_percent": 2.5, "memory_bytes": 1024,
            "gpu_reservation": {
                "success": True, "reservation_present": True, "state": "reserved",
                "expired": False, "manual_intervention_required": False,
            },
        },
        {
            "available": True,
            "gpu_utilization_pct": 12.0,
        },
    ]

    assert dispatch(desktop, control, {"op": "tray_snapshot", "args": {"desktop_monitor": False}}) == {
        "status": {"success": True, "mode": "active"},
        "resources": {
            "success": True, "cpu_percent": 2.5, "memory_bytes": 1024,
            "gpu_reservation": {
                "success": True, "reservation_present": True, "state": "reserved",
                "expired": False, "manual_intervention_required": False,
            },
        },
        "gpu": {
            "available": True,
            "gpu_utilization_pct": 12.0,
            "gpu_reservation": {
                "success": True, "reservation_present": True, "state": "reserved",
                "expired": False, "manual_intervention_required": False,
            },
        },
    }
    assert control.read.call_args_list == [
        call("Overview", desktop_monitor=True),
        call("Tray resources", desktop_monitor=True),
        call("GPU", desktop_monitor=True),
    ]


def test_tray_snapshot_keeps_hub_metrics_when_gpu_telemetry_fails():
    from tools.desktop_dispatch import dispatch

    control = MagicMock()
    control.read.side_effect = [
        {"success": True, "mode": "active"},
        {"success": True, "cpu_percent": 2.5, "memory_bytes": 1024},
        RuntimeError("GPU telemetry unavailable"),
    ]

    result = dispatch(desktop, control, {"op": "tray_snapshot", "args": {}})

    assert result["status"]["success"] is True
    assert result["resources"]["cpu_percent"] == 2.5
    assert result["gpu"] == {
        "available": False,
        "gpu_reservation": {
            "success": False, "state": "unknown",
            "error": "GPU reservation status unavailable",
        },
    }


def test_tray_snapshot_does_not_trust_reservation_from_failed_resources():
    from tools.desktop_dispatch import dispatch

    control = MagicMock()
    control.read.side_effect = [
        {"success": True, "mode": "active"},
        {"success": False, "gpu_reservation": {"success": True, "state": "reserved"}},
        {"available": True, "gpu_utilization_pct": 10.0},
    ]

    result = dispatch(desktop, control, {"op": "tray_snapshot", "args": {}})

    assert result["gpu"]["gpu_reservation"] == {
        "success": False, "state": "unknown",
        "error": "GPU reservation status unavailable",
    }


def test_native_settings_form_matches_the_server_override_allowlist():
    from local_ai_hub.operator_settings_contracts import _BOOLEAN_SETTINGS, _PROFILES

    source = (Path(__file__).parents[1] / "desktop/src/settings.rs").read_text(encoding="utf-8")
    profiles_block = source.split("const PROFILES", 1)[1].split("];", 1)[0]
    flags_block = source.split("const FLAGS", 1)[1].split("];", 1)[0]
    # PROFILES tuples keep the canonical server-facing key first; labels and
    # help text are localized display metadata and must not enter this set.
    profiles = set(re.findall(r'\(\s*"([a-z_]+)"\s*,', profiles_block))
    settings = set(re.findall(r'\("([^\"]+)",\s*"[^\"]+"\)', flags_block))

    assert profiles == _PROFILES
    assert settings == _BOOLEAN_SETTINGS


def test_read_only_probes_health_when_hub_is_offline():
    with patch.object(desktop, "HubClient") as factory:
        factory.return_value._online.return_value = False
        factory.return_value._readiness_local.retryable = True
        factory.return_value.get.return_value = {"success": False, "hub_online": False}
        control = desktop.HubControl("config.toml")
        with pytest.raises(RuntimeError, match="not reachable"):
            control.read("Overview")
        factory.assert_called_once_with(config_path="config.toml", auto_start=False)
        factory.return_value.get.assert_called_once_with(
            "/health", timeout=2.0, requires_heavy_work=False, startup_preflight_complete=True,
        )
        factory.return_value.close.assert_called_once()


@pytest.mark.parametrize("retryable", [None, False])
def test_read_only_does_not_probe_health_without_retryable_readiness(retryable):
    with patch.object(desktop, "HubClient") as factory:
        factory.return_value._online.return_value = False
        factory.return_value._readiness_local.retryable = retryable
        control = desktop.HubControl("config.toml")
        with pytest.raises(RuntimeError, match="not reachable"):
            control.read("Overview")
        factory.return_value.get.assert_not_called()
        factory.return_value.close.assert_called_once()


def test_gpu_read_includes_canonical_reservation_status():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "hardware": {"gpus": []}}
        status = {"success": True, "reservation_present": True, "state": "reserved",
                  "owner": "benchmark:123", "generation": "gen_1", "expires_at": 1234.0}
        client.post.return_value = status

        result = desktop.HubControl().read("GPU")

        assert result["gpu_reservation"] == status
        client.post.assert_called_once_with(
            "/api/gpu-reservation", {"action": "status"}, timeout=15.0,
        )
        client.close.assert_called_once()


def test_gpu_read_preserves_hardware_when_reservation_status_is_unavailable():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "hardware": {"gpus": []}}
        client.post.side_effect = RuntimeError("status endpoint unavailable")

        result = desktop.HubControl().read("GPU")

        assert result["hardware"] == {"gpus": []}
        assert result["gpu_reservation"] == {
            "success": False, "state": "unknown",
            "error": "GPU reservation status unavailable",
        }
        client.close.assert_called_once()


def test_passive_gpu_hardware_read_skips_reservation_post():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "hardware": {"gpus": [{"vram_total_mb": 8192}]}}

        result = desktop.HubControl().read("GPU", desktop_monitor=True)

        assert result["hardware"]["gpus"][0]["vram_total_mb"] == 8192
        client.get.assert_called_once_with(
            "/api/hardware/gpu", timeout=15.0, requires_heavy_work=False,
        )
        client.post.assert_not_called()
        client.close.assert_called_once()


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


@pytest.mark.parametrize("selected_root", ["", "/missing/selected/repository", "/repo/first"])
@pytest.mark.parametrize("period", ["process", "window"])
def test_projects_inventory_keeps_global_scope_and_observed_details(selected_root, period):
    inventory = {"success": True, "enabled": False, "paused": True, "scope": "all_projects",
                 "offset": 0, "inventory_revision": "a" * 64, "total_projects": 2, "next_offset": None, "projects": [
        {"project": "Shared", "root": "/repo/first", "status": "paused", "files": 12,
         "external_indexes": {"serena": {"status": "ready"}}},
        {"project": "Shared", "root": "/repo/second", "status": "queued"},
    ]}
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = inventory

        result = desktop.HubControl().read("Projects", selected_root, period=period)

        assert result["enabled"] is False
        assert [project["root"] for project in result["projects"]] == ["/repo/first", "/repo/second"]
        assert "files" not in result["projects"][1]
        client.get.assert_called_once()
        assert client.get.call_args.args[0] == "/api/preprocess/projects?page=1&offset=0&limit=8"
        assert 0 < client.get.call_args.kwargs["timeout"] <= 15
        assert client.get.call_args.kwargs["requires_heavy_work"] is False
        client.post.assert_not_called()
        factory.assert_called_once_with(config_path=desktop.HubControl().config, auto_start=False)
        client.close.assert_called_once()


@pytest.mark.parametrize("response", [
    {"success": True},
    {"success": False, "error": "denied"},
    {"success": False, "projects": []},
    {"projects": []},
    {"success": True, "projects": {}},
    {"success": True, "outcome_unknown": True, "projects": []},
])
def test_projects_inventory_unavailable_is_not_presented_as_an_empty_list(response):
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = response

        with pytest.raises(RuntimeError):
            desktop.HubControl().read("Projects")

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


def test_maintenance_requires_explicit_success():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.post.return_value = {"success": False, "error": "denied"}
        with pytest.raises(RuntimeError, match="denied"):
            desktop.HubControl().maintenance("Purge expired cache (7 days)")
        assert client.post.call_args.args == ("/api/maintenance/purge_cache", {"days": 7})
        client.close.assert_called_once()


@pytest.mark.parametrize(("action", "path", "payload"), [
    ("Optimize databases", "/api/maintenance/optimize_db", {}),
    ("Purge expired cache (7 days)", "/api/maintenance/purge_cache", {"days": 7}),
    ("Cleanup stale agent state", "/api/agent-state/cleanup", {}),
    ("Purge detailed traces", "/api/debug-traces/purge", {"confirm": True}),
    ("Reset all statistics", "/api/telemetry/endpoint-stats/reset", {"root": "", "purge_telemetry": True}),
])
def test_each_named_maintenance_control_uses_its_fixed_endpoint(action, path, payload):
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.post.return_value = {"success": True}

        result = desktop.dispatch(desktop.HubControl(), {
            "op": "maintenance", "args": {"action": action, "confirmed": True},
        })

        assert result == {"success": True}
        client.post.assert_called_once_with(path, payload, timeout=120.0)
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
    ("mode", {"mode": "active"}),
    ("maintenance", {"action": "Purge detailed traces"}),
    ("telemetry", {"mode": "full"}),
    ("config_reset", {}),
    ("task", {"action": "complete", "id": "task_1"}),
    ("project", {"action": "unregister"}),
])
def test_bridge_requires_confirmation(op, args):
    with pytest.raises(ValueError, match="confirmation"):
        desktop.dispatch(MagicMock(), {"op": op, "args": args})


@pytest.mark.parametrize("mode", ["active", "gaming", "maintenance", "preprocessing"])
def test_activity_mode_uses_only_the_named_cli_mode(mode):
    control = desktop.HubControl("config.toml")
    with patch.object(control, "_cli", return_value="mode changed") as run:
        result = desktop.dispatch(control, {
            "op": "mode", "args": {"mode": mode, "confirmed": True},
        })
    assert result == "mode changed"
    run.assert_called_once_with(("mode", mode), timeout=30)


@pytest.mark.parametrize("mode", ["off", "minimal", "full"])
def test_telemetry_mode_uses_the_canonical_config_update(mode):
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        result = desktop.dispatch(control, {
            "op": "telemetry", "args": {"mode": mode, "expected_revision": "a" * 64, "confirmed": True},
        })
    assert result == {"success": True}
    post.assert_called_once_with(control, "/api/config/update", {
        "settings": {"telemetry.mode": mode}, "expected_revision": "a" * 64,
    })


def test_plan_board_requires_explicit_scope():
    with pytest.raises(ValueError, match="explicit"):
        desktop.dispatch(MagicMock(), {"op": "plan_board", "args": {"id": "plan_1"}})


def test_plan_board_dispatch_pages_to_api_window_and_keeps_scope(tmp_path):
    from tools.desktop_dispatch_coordination import dispatch_coordination

    root = str(tmp_path.resolve())
    cards = [{"plan_id": f"plan_{index}", "plan_file_revision": f"rev_{index}"}
             for index in range(2001)]
    requests = []

    class Bridge:
        def explicit_root(self, value):
            return root

        def checked_post(self, control, route, payload):
            assert route == "/api/coord/plan_board_view"
            requests.append(dict(payload))
            offset, limit = payload["offset"], payload["limit"]
            page_cards = cards[offset:offset + limit]
            has_more = offset + len(page_cards) < len(cards)
            return {
                "success": True, "project_root": root, "plan_filter": "plan_filter",
                "columns": {"planned": page_cards}, "counts": {"planned": len(cards)},
                "total_items": len(cards), "offset": offset, "limit": limit,
                "returned_count": len(page_cards), "has_more": has_more,
                "next_offset": offset + len(page_cards) if has_more else None,
                "partial": has_more, "complete": not has_more,
            }

    result = dispatch_coordination(Bridge(), object(), "plan_board", {
        "root": root, "query": "needle", "id": "plan_filter",
    })

    assert result["success"] is True
    assert result["complete"] is True
    assert result["returned_count"] == len(cards)
    assert result["columns"]["planned"] == cards
    assert all(request["root"] == root and request["query"] == "needle"
               and request["plan_id"] == "plan_filter" for request in requests)
    assert requests[-1]["offset"] == 2000
    assert requests[-1]["limit"] == 49


def test_plan_board_dispatch_accepts_empty_filter_from_unfiltered_api_page(tmp_path):
    from tools.desktop_dispatch_coordination import dispatch_coordination

    root = str(tmp_path.resolve())
    card = {"plan_id": "plan_1", "task_id": "task_1", "plan_file_revision": "revision"}

    class Bridge:
        def explicit_root(self, value):
            return root

        def checked_post(self, control, route, payload):
            assert route == "/api/coord/plan_board_view"
            assert "plan_id" not in payload
            return {
                "success": True, "project_root": root, "plan_filter": "",
                "columns": {"planned": [card]}, "counts": {"planned": 1},
                "total_items": 1, "offset": 0, "limit": 100, "returned_count": 1,
                "has_more": False, "next_offset": None, "partial": False, "complete": True,
            }

    result = dispatch_coordination(Bridge(), object(), "plan_board", {"root": root})

    assert result["success"] is True
    assert result["complete"] is True
    assert result["columns"]["planned"] == [card]


@pytest.mark.parametrize("field,value", [("project_root", "other-root"), ("plan_filter", "other-plan")])
def test_plan_board_dispatch_rejects_pages_for_a_different_scope(tmp_path, field, value):
    from tools.desktop_dispatch_coordination import dispatch_coordination

    root = str(tmp_path.resolve())

    class Bridge:
        def explicit_root(self, value):
            return root

        def checked_post(self, control, route, payload):
            return {
                "success": True, "project_root": root, "plan_filter": "plan_filter",
                field: value, "columns": {"planned": []}, "counts": {"planned": 0},
                "total_items": 0, "offset": 0, "limit": 100, "returned_count": 0,
                "has_more": False, "next_offset": None, "partial": False, "complete": True,
            }

    result = dispatch_coordination(Bridge(), object(), "plan_board", {
        "root": root, "query": "", "id": "plan_filter",
    })

    assert result["success"] is False
    assert result["partial"] is True
    assert result["complete"] is False
    assert "columns" not in result


def test_plan_board_dispatch_hides_partial_cards_when_a_later_page_fails(tmp_path):
    from tools.desktop_dispatch_coordination import dispatch_coordination

    root = str(tmp_path.resolve())
    cards = [{"plan_id": f"plan_{index}", "plan_file_revision": "revision"}
             for index in range(100)]

    class Bridge:
        calls = 0

        def explicit_root(self, value):
            return root

        def checked_post(self, control, route, payload):
            self.calls += 1
            if self.calls == 2:
                raise RuntimeError("bridge failed")
            return {
                "success": True, "project_root": root, "plan_filter": None,
                "columns": {"planned": cards}, "counts": {"planned": 101},
                "total_items": 101, "offset": 0, "limit": 100, "returned_count": 100,
                "has_more": True, "next_offset": 100, "partial": True, "complete": False,
            }

    result = dispatch_coordination(Bridge(), object(), "plan_board", {"root": root})

    assert result["success"] is False
    assert result["partial"] is True
    assert result["complete"] is False
    assert "columns" not in result


def test_project_unregister_keeps_data(tmp_path):
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        desktop.dispatch(control, {"op": "project", "args": {
            "root": str(tmp_path), "action": "unregister", "confirmed": True}})
        post.assert_called_once_with(control, "/api/preprocess", {
            "root": str(tmp_path.resolve()), "action": "unregister", "purge_data": False})


def test_project_register_requires_confirmation_and_uses_explicit_root(tmp_path):
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        desktop.dispatch(control, {"op": "project", "args": {
            "root": str(tmp_path), "action": "register", "confirmed": True}})
    post.assert_called_once_with(control, "/api/preprocess", {
        "root": str(tmp_path.resolve()), "action": "register"})


def test_project_cancel_requires_confirmation_and_keeps_cache(tmp_path):
    control = MagicMock()
    args = {"root": str(tmp_path), "action": "cancel"}
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        with pytest.raises(ValueError, match="confirmation"):
            desktop.dispatch(control, {"op": "project", "args": args})
        post.assert_not_called()
        desktop.dispatch(control, {"op": "project", "args": {**args, "confirmed": True}})
        post.assert_called_once_with(control, "/api/preprocess", {
            "root": str(tmp_path.resolve()), "action": "cancel"})


def test_worktree_inventory_uses_selected_repository_root(tmp_path):
    control = MagicMock()
    with patch.object(desktop, "scoped_read", return_value={"worktrees": []}) as read:
        result = desktop.dispatch(control, {"op": "worktrees", "args": {"root": str(tmp_path)}})
    assert result == {"worktrees": []}
    read.assert_called_once_with(control, "/api/coord/worktrees", str(tmp_path.resolve()))


def test_worktree_prune_requires_confirmation_and_uses_selected_root(tmp_path):
    control = MagicMock()
    with pytest.raises(ValueError, match="confirmation"):
        desktop.dispatch(control, {"op": "worktree_prune", "args": {"root": str(tmp_path)}})
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        desktop.dispatch(control, {"op": "worktree_prune", "args": {
            "root": str(tmp_path), "confirmed": True}})
    post.assert_called_once_with(control, "/api/coord/worktree_prune", {
        "root": str(tmp_path.resolve())})


def test_worktree_release_requires_exact_confirmed_path(tmp_path):
    control = MagicMock()
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    with pytest.raises(ValueError, match="confirmation"):
        desktop.dispatch(control, {"op": "worktree_release", "args": {
            "root": str(tmp_path), "id": str(worktree)}})
    with pytest.raises(ValueError):
        desktop.dispatch(control, {"op": "worktree_release", "args": {
            "root": str(tmp_path), "id": str(worktree), "confirmed": True}})
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        desktop.dispatch(control, {"op": "worktree_release", "args": {
            "root": str(tmp_path), "id": str(worktree), "worktree_id": "worktree_fixture", "confirmed": True}})
    post.assert_called_once_with(control, "/api/coord/worktree_release", {
        "root": str(tmp_path.resolve()), "worktree_path": str(worktree.resolve()), "worktree_id": "worktree_fixture"})


def test_cleanup_missing_projects_requires_confirmation_and_uses_canonical_action():
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        result = desktop.dispatch(control, {"op": "global_preprocess", "args": {
            "action": "cleanup_deleted", "confirmed": True}})
    assert result["success"] is True
    post.assert_called_once_with(control, "/api/preprocess", {"action": "cleanup_deleted"})

    with pytest.raises(ValueError, match="confirmation"):
        desktop.dispatch(control, {"op": "global_preprocess", "args": {
            "action": "cleanup_deleted"}})
    with pytest.raises(ValueError, match="Unsupported preprocessing action"):
        desktop.dispatch(control, {"op": "global_preprocess", "args": {
            "action": "arbitrary", "confirmed": True}})
    post.assert_called_once()


@pytest.mark.parametrize("action", ["pause", "resume", "recheck_all"])
def test_global_preprocess_pause_and_resume_use_canonical_actions(action):
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        result = desktop.dispatch(control, {
            "op": "global_preprocess", "args": {"action": action, "confirmed": True},
        })
    assert result["success"] is True
    post.assert_called_once_with(control, "/api/preprocess", {"action": action})


def test_global_preprocess_rejects_accidental_project_scope():
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="project scope"):
            desktop.dispatch(MagicMock(), {"op": "global_preprocess", "args": {
                "action": "recheck_all", "confirmed": True, "root": "C:/project"}})
    post.assert_not_called()


def test_bridge_never_imports_tkinter():
    import ast
    from pathlib import Path
    tree = ast.parse(Path(desktop.__file__).read_text(encoding="utf-8"))
    imports = [a.name for node in ast.walk(tree) if isinstance(node, ast.Import) for a in node.names]
    assert "tkinter" not in imports
    assert not any(isinstance(node, ast.ImportFrom) and node.module == "tkinter"
                   for node in ast.walk(tree))


def test_desktop_catalog_has_no_legacy_migration_preview_actions():
    from tools.desktop_operator import catalog

    names = {item["name"] for item in catalog()["operations"]}
    assert not any(name.startswith("Legacy ") for name in names)


def test_desktop_resources_route_passes_configured_ollama_url(monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import http_api_get
    from local_ai_hub.http_api_get import HttpGetMixin

    backend_url = "http://127.0.0.1:11435"
    monkeypatch.setattr(
        http_api_get.services_module,
        "APP",
        SimpleNamespace(config={"ollama": {"url": backend_url}}),
    )
    handler = MagicMock()
    handler.path = "/api/desktop/resources"
    handler._reject_identity_fields.return_value = True
    handler._require_authorized.return_value = True

    with patch(
        "local_ai_hub.desktop_resources.resource_snapshot",
        return_value={"success": True},
    ) as snapshot:
        HttpGetMixin.do_GET(handler)

    snapshot.assert_called_once_with(backend_url)
    handler._send.assert_called_once_with(200, {
        "success": True,
        "gpu_reservation": {
            "success": False,
            "error": "GPU reservation status unavailable",
        },
    })


@pytest.mark.parametrize("path", ["/", "/dashboard", "/dashboard/", "/favicon.ico"])
def test_http_web_ui_route_is_retired(path):
    from local_ai_hub.http_api_get import HttpGetMixin
    handler = MagicMock()
    handler.path = path
    handler._reject_identity_fields.return_value = True
    HttpGetMixin.do_GET(handler)
    handler._send.assert_called_once_with(
        404, {"success": False, "error": "Route not found."}
    )


def test_trace_identifier_cannot_select_another_route():
    control = MagicMock()
    with pytest.raises(ValueError, match="Invalid trace identifier"):
        desktop.dispatch(control, {"op": "trace_detail", "args": {"id": "../config"}})
    control._client.assert_not_called()


def test_trace_page_filters_by_request_id():
    from urllib.parse import parse_qs, urlsplit

    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.get.return_value = {"success": True, "items": [], "total": 0}

    result = desktop.dispatch(control, {"op": "trace_page", "args": {"request_id": "req-42"}})

    assert result["success"] is True
    url = client.get.call_args.args[0]
    assert parse_qs(urlsplit(url).query)["request_id"] == ["req-42"]
    client.close.assert_called_once()


def test_trace_page_bounds_request_id_filter():
    control = MagicMock()

    with pytest.raises(ValueError, match="Invalid trace filter: request_id"):
        desktop.dispatch(control, {"op": "trace_page", "args": {"request_id": "x" * 161}})

    control._client.assert_not_called()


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


def test_native_setting_uses_canonical_allowlist_for_unsupported_keys():
    control = MagicMock()
    with pytest.raises(ValueError, match="unsupported or invalid setting"):
        desktop.dispatch(control, {"op": "setting", "args": {
            "key": "features.dashboard", "value": True, "confirmed": True}})
    control._client.assert_not_called()


def test_native_settings_batch_rejects_retired_key_before_revision():
    control = MagicMock()
    with pytest.raises(ValueError, match="unsupported or invalid setting"):
        desktop.dispatch(control, {"op": "settings_batch", "args": {
            "settings": {"features.dashboard": True}, "confirmed": True}})
    control._client.assert_not_called()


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
    with pytest.raises(ValueError, match="valid PNG, JPEG or WebP"):
        desktop.dispatch(control, {"op": "vision_review", "args": {
            "file": str(image), "prompt": "Describe", "confirmed": True}})
    control._client.assert_not_called()


def test_native_event_stream_requires_repository_and_stream():
    with pytest.raises(ValueError, match="explicit"):
        desktop.dispatch(MagicMock(), {"op": "event_stream", "args": {"stream": "task_1"}})


def test_native_event_stream_rejects_missing_stream_before_transport(tmp_path):
    control = MagicMock()
    with pytest.raises(ValueError, match="stream"):
        desktop.dispatch(control, {
            "op": "event_stream",
            "args": {"root": str(tmp_path)},
        })
    control._client.assert_not_called()


def test_native_event_stream_deduplicates_and_reports_retention_gaps(tmp_path):
    rows = (
        ("event", {"seq": 4, "kind": "task.started"}),
        ("event", {"seq": 4, "kind": "task.started"}),
        ("retention_gap", {"first_retained_seq": 4, "gap_ranges": [[1, 3]]}),
        ("event", {"seq": 5, "kind": "task.completed"}),
    )
    closed = []

    def stream(**_kwargs):
        try:
            yield from rows
        finally:
            closed.append(True)

    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.stream_events.side_effect = stream
        result = desktop.dispatch(desktop.HubControl(), {
            "op": "event_stream",
            "args": {"root": str(tmp_path), "stream": "task:one", "after": 3},
        })

    assert [event["seq"] for event in result["events"]] == [4, 5]
    assert result["controls"] == [{
        "kind": "retention_gap",
        "first_retained_seq": 4,
        "gap_ranges": [[1, 3]],
    }]
    assert result["next_seq"] == 5
    client.stream_events.assert_called_once_with(
        stream_id="task:one", after_seq=3, timeout=5.0, root=str(tmp_path)
    )
    client.close.assert_called_once()
    assert closed == [True]


def test_native_event_stream_cursor_reset_discards_prior_buffer(tmp_path):
    rows = (
        ("event", {"seq": 11, "kind": "task.started"}),
        ("replay_cursor_reset", {"next_seq": 5, "requested_after_seq": 10}),
        ("event", {"seq": 6, "kind": "task.resumed"}),
    )

    def stream(**_kwargs):
        yield from rows

    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.stream_events.side_effect = stream
        result = desktop.dispatch(desktop.HubControl(), {
            "op": "event_stream",
            "args": {"root": str(tmp_path), "stream": "task:one", "after": 10},
        })

    assert [event["seq"] for event in result["events"]] == [6]
    assert result["next_seq"] == 6
    assert result["controls"][0]["kind"] == "replay_cursor_reset"
    client.close.assert_called_once()


def test_native_event_stream_disconnect_preserves_cursor_for_reconnect(tmp_path):
    closed = []

    def stream(**_kwargs):
        try:
            yield "replay_error", {"error": "stream reset"}
        finally:
            closed.append(True)

    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.stream_events.side_effect = stream
        with pytest.raises(RuntimeError, match="stream reset"):
            desktop.dispatch(desktop.HubControl(), {
                "op": "event_stream",
                "args": {"root": str(tmp_path), "stream": "task:one", "after": 8},
            })

    client.stream_events.assert_called_once_with(
        stream_id="task:one", after_seq=8, timeout=5.0, root=str(tmp_path)
    )
    client.close.assert_called_once()
    assert closed == [True]


def test_native_update_install_requires_confirmation():
    control = MagicMock()
    with pytest.raises(ValueError, match="confirmation"):
        desktop.dispatch(control, {"op": "update_install", "args": {"version": "1.0.0"}})
    control._client.assert_not_called()


def test_operator_catalog_is_available_without_hub():
    control = MagicMock()
    result = desktop.dispatch(control, {"op": "operator_catalog"})
    assert any(row["name"] == "Knowledge query" for row in result["operations"])
    assert any(row["name"] == "Compact memory records" for row in result["operations"])
    assert not any(row["name"].startswith("Legacy ") for row in result["operations"])
    control._client.assert_not_called()


@pytest.mark.parametrize("report,expected", [
    ({"complete": True, "state": "local_changes"}, True),
    ({"complete": False, "state": "local_changes"}, False),
    ({"complete": True, "state": "conflict"}, False),
])
def test_knowledge_sync_status_distinguishes_local_changes_from_errors(tmp_path, report, expected):
    control = MagicMock()
    control._cli.return_value = {"success": False, "exit_code": 1, "report": report, "stderr": ""}
    result = desktop.dispatch(control, {"op": "operator_run", "args": {
        "name": "Knowledge sync status", "root": str(tmp_path), "fields": {},
    }})
    assert result["success"] is expected
    assert result["report"] == report
    assert result["exit_code"] == 1


def test_knowledge_query_uses_live_projection_instead_of_offline_cli(tmp_path):
    from tools.desktop_dispatch import dispatch

    bridge, control = MagicMock(), MagicMock()
    bridge.checked_post.return_value = {
        "success": True, "records": [], "business_logic_draft": {"status": "generated_draft"},
    }
    request = {"op": "operator_run", "args": {
        "name": "Knowledge query", "root": str(tmp_path),
        "fields": {"query": "business logic", "limit": "8"},
    }}
    result = dispatch(bridge, control, request)
    bridge.checked_post.assert_called_once_with(control, "/api/repo/knowledge/query", {
        "root": str(tmp_path.resolve()), "query": "business logic", "limit": 8,
    }, timeout=60)
    control._cli.assert_not_called()
    assert result["business_logic_draft"]["status"] == "generated_draft"
    request["args"]["fields"]["limit"] = "9"
    with pytest.raises(ValueError):
        dispatch(bridge, control, request)
    assert bridge.checked_post.call_count == 1


def test_retired_operator_names_are_rejected(tmp_path):
    from tools.desktop_operator import build_argv
    with pytest.raises(ValueError, match="Unsupported operator command"):
        build_argv({"name": "Legacy knowledge query", "root": str(tmp_path)})


def test_operator_fields_cannot_inject_cli_flags(tmp_path):
    from tools.desktop_operator import build_argv
    argv, _ = build_argv({"name": "Knowledge query", "root": str(tmp_path),
                          "fields": {"query": "--apply", "limit": "8"}})
    assert "--query=--apply" in argv
    assert "--apply" not in argv
    assert "--no-auto-start" in argv
    with pytest.raises(ValueError, match="Unknown operator field"):
        build_argv({"name": "Knowledge query", "root": str(tmp_path), "fields": {"apply": True}})


def test_native_knowledge_view_maps_every_fixed_knowledge_operation():
    import re
    from pathlib import Path
    from tools.desktop_operator import OPERATIONS

    source = Path("desktop/src/main.rs").read_text(encoding="utf-8")
    start = source.index("const KNOWLEDGE_OPERATIONS:")
    end = source.index("];", start)
    actual = set(re.findall(r'"([^"]+)"', source[start:end]))
    expected = {
        name for name in OPERATIONS
        if name.startswith(("Knowledge ", "Handoff "))
        or name in {
            "Initialize knowledge", "Save knowledge record", "Review knowledge finding",
                "Rebuild knowledge projection", "List task handoffs", "Refresh project business logic",
                "Private chat list", "Private chat get", "Private chat ask", "Private chat delete",
                "Inspect business test receipt", "Export project business logic",
        }
    }
    assert actual == expected


def test_native_maintenance_view_maps_fixed_maintenance_operations():
    import re
    from pathlib import Path
    from tools.desktop_operator import OPERATIONS

    source = Path("desktop/src/main.rs").read_text(encoding="utf-8")
    start = source.index("const MAINTENANCE_OPERATIONS:")
    end = source.index("];", start)
    actual = set(re.findall(r'"([^"]+)"', source[start:end]))
    assert actual == {
        "Clean build/cache files",
        "Cleanup agent state and inspect ports",
        "Optimize offline databases",
    }
    assert actual <= OPERATIONS.keys()


@pytest.mark.parametrize(("name", "subcommand", "digest", "mutation"), [
    ("Review staged instructions", "review-staged", False, False),
    ("Apply reviewed instructions", "apply-staged", True, True),
    ("Restore staged instructions", "restore-staged", True, True),
])
def test_instruction_manifest_operations_are_scoped_and_digest_bound(tmp_path, name, subcommand, digest, mutation):
    from tools.desktop_operator import build_argv

    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    staging = tmp_path / "staging"
    staging.mkdir()
    fields = {"manifest": str(manifest), "staging-dir": str(staging)}
    if digest:
        fields["manifest-sha256"] = "a" * 64
    argv, operation = build_argv({"name": name, "root": str(tmp_path), "fields": fields,
                                  "confirmed": mutation})

    assert argv[:2] == ("compress-instructions", subcommand)
    assert "--root=" + str(tmp_path.resolve()) in argv
    assert "--manifest=" + str(manifest.resolve()) in argv
    assert "--staging-dir=" + str(staging.resolve()) in argv
    assert ("--manifest-sha256=" + "a" * 64 in argv) is digest
    assert operation.mutation is mutation
    assert operation.root is True


def test_instruction_manifest_apply_requires_fresh_review_digest(tmp_path):
    from tools.desktop_operator import build_argv

    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="digest"):
        build_argv({"name": "Apply reviewed instructions", "root": str(tmp_path),
                    "fields": {"manifest": str(manifest)}, "confirmed": True})


def test_operator_mutations_and_review_digests_fail_closed(tmp_path):
    from tools.desktop_operator import build_argv
    with pytest.raises(ValueError, match="confirmation"):
        build_argv({"name": "Knowledge batch apply", "root": str(tmp_path)})
    record = tmp_path / "batch.json"
    record.write_text('{"records":[]}', encoding="utf-8")
    with pytest.raises(ValueError, match="digest"):
        build_argv({"name": "Knowledge batch apply", "root": str(tmp_path), "confirmed": True,
                    "fields": {"record-file": str(record), "operation-id": "op"}})


def test_trace_export_requires_confirmed_server_redaction(tmp_path):
    control = desktop.HubControl()
    target = tmp_path / "trace.json"
    args = {"id": "trace-1", "file": str(target), "confirmed": True}
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "redacted_export": False}
        with pytest.raises(RuntimeError, match="redacted"):
            desktop.dispatch(control, {"op": "trace_export", "args": args})
        assert not target.exists()
        client.get.return_value = {"success": True, "redacted_export": True, "events": []}
        result = desktop.dispatch(control, {"op": "trace_export", "args": args})
        assert result["success"] and target.is_file()
        with pytest.raises(ValueError, match="Destination exists"):
            desktop.dispatch(control, {"op": "trace_export", "args": args})


def test_trace_rejects_conflicting_cursors():
    with patch.object(desktop, "HubClient") as factory:
        with pytest.raises(ValueError, match="either"):
            desktop.dispatch(desktop.HubControl(), {"op": "trace_detail", "args": {"id": "t", "before": 1, "after": 2}})
        factory.assert_not_called()


def test_trace_detail_attaches_exact_request_metrics_without_failing_when_unavailable():
    detail = {"success": True, "trace_id": "trace-1", "session": {"trace_id": "trace-1"}}
    metrics = {
        "available": True,
        "inference_events": 1,
        "input_tokens": 619,
        "cache_read_tokens": 12,
        "output_tokens": 638,
        "cache_hits": 1,
        "cache_hit_rate": 1.0,
        "avoided_cloud_tokens": 42,
    }
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.side_effect = [
            detail,
            {"success": True, "trace_id": "trace-1", "metrics": metrics},
        ]
        result = desktop.dispatch(
            desktop.HubControl(), {"op": "trace_detail", "args": {"id": "trace-1"}}
        )
        assert result["metrics"] == metrics
        assert client.get.call_args_list[1].args[0] == "/api/debug-traces/trace-1/metrics"

        client.get.side_effect = [
            detail,
            {"success": True, "trace_id": "trace-2", "metrics": metrics},
        ]
        result = desktop.dispatch(
            desktop.HubControl(), {"op": "trace_detail", "args": {"id": "trace-1"}}
        )
        assert result["success"] is True
        assert result["metrics"] == {"available": False}

        client.get.side_effect = [detail, RuntimeError("telemetry unavailable")]
        result = desktop.dispatch(
            desktop.HubControl(), {"op": "trace_detail", "args": {"id": "trace-1"}}
        )
        assert result["success"] is True
        assert result["metrics"] == {"available": False}


@pytest.mark.parametrize("op,args", [("lifecycle", {"action": "stop"}), ("lifecycle", {"action": "restart"}), ("mode", {"mode": "active"}), ("trace_content", {"id": "trace-1", "field": "request"})])
def test_sensitive_operator_actions_require_confirmation(op, args):
    with patch.object(desktop, "HubClient") as factory:
        with pytest.raises(ValueError, match="confirmation"):
            desktop.dispatch(desktop.HubControl(), {"op": op, "args": args})
        factory.assert_not_called()


def test_task_gate_is_scoped_and_preserves_server_receipts(tmp_path):
    control = desktop.HubControl()
    response = {"success": True, "completion": {"unsatisfied_criteria": ["test"]}}
    with patch.object(desktop, "checked_post", return_value=response) as post:
        result = desktop.dispatch(control, {"op": "task_gate", "args": {"root": str(tmp_path), "id": "t"}})
        assert result == response
        post.assert_called_once_with(control, "/api/agent-state/verification",
                                     {"root": str(tmp_path.resolve()), "action": "completion", "task_id": "t"})


@pytest.mark.parametrize("confirmation", [{}, {"confirmed": False}])
def test_task_inspection_is_a_scoped_read_without_confirmation(tmp_path, confirmation):
    control = desktop.HubControl()
    response = {"success": True, "task": {"task_id": "task_a", "status": "planned"}}
    with patch.object(desktop, "checked_post", return_value=response) as post:
        result = desktop.dispatch(control, {"op": "task", "args": {
            "root": str(tmp_path), "id": "task_a", "action": "get", **confirmation,
        }})
    assert result == response
    post.assert_called_once_with(control, "/api/agent-state/tasks", {
        "root": str(tmp_path.resolve()), "action": "get", "task_id": "task_a",
    })


@pytest.mark.parametrize("action", ["revise", "complete", "fail", "transition"])
@pytest.mark.parametrize("confirmation", [{}, {"confirmed": False}, {"confirmed": 1}, {"confirmed": "true"}])
def test_task_mutation_requires_true_confirmation_before_post(tmp_path, action, confirmation):
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="Explicit confirmation required"):
            desktop.dispatch(desktop.HubControl(), {"op": "task", "args": {
                "root": str(tmp_path), "id": "task_a", "action": action,
                "reason": "operator decision", "status": "active", **confirmation,
            }})
        post.assert_not_called()


def test_task_action_is_validated_before_confirmation():
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="Unsupported task action"):
            desktop.dispatch(desktop.HubControl(), {"op": "task", "args": {"action": "delete"}})
        post.assert_not_called()


@pytest.mark.parametrize("response", [
    {"success": True, "task": None},
    {"success": True, "task": {"task_id": "another-task"}},
    {"success": False, "task": {"task_id": "task_a"}},
])
def test_task_inspection_requires_success_for_the_exact_task(tmp_path, response):
    with patch.object(desktop, "checked_post", return_value=response):
        with pytest.raises(RuntimeError, match="not confirmed for exact task"):
            desktop.dispatch(desktop.HubControl(), {"op": "task", "args": {
                "root": str(tmp_path), "id": "task_a", "action": "get",
            }})


@pytest.mark.parametrize("invalid", [{"root": ""}, {"id": ""}])
def test_task_inspection_requires_explicit_scope_and_identity(tmp_path, invalid):
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError):
            desktop.dispatch(desktop.HubControl(), {"op": "task", "args": {
                "root": str(tmp_path), "id": "task_a", "action": "get", **invalid,
            }})
        post.assert_not_called()


def test_task_transition_does_not_bypass_completion_gate(tmp_path):
    with patch.object(desktop, "checked_post") as post:
        args = {"root": str(tmp_path), "id": "t", "action": "transition", "status": "completed",
                "reason": "review", "confirmed": True}
        with pytest.raises(ValueError, match="transition"):
            desktop.dispatch(desktop.HubControl(), {"op": "task", "args": args})
        post.assert_not_called()


def test_endpoint_reset_needs_explicit_global_scope():
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="global"):
            desktop.dispatch(desktop.HubControl(), {"op": "endpoint_reset", "args": {"confirmed": True}})
        post.assert_not_called()


@pytest.mark.parametrize("root,global_scope", [("", True), ("selected", False)])
def test_endpoint_reset_sends_only_confirmed_exact_scope(tmp_path, root, global_scope):
    resolved_root = str(tmp_path.resolve()) if root else ""
    control = MagicMock()
    with patch.object(desktop, "explicit_root", return_value=resolved_root), patch.object(
        desktop, "checked_post", return_value={"reset": True}
    ) as post:
        result = desktop.dispatch(control, {"op": "endpoint_reset", "args": {
            "root": root, "global": global_scope, "confirmed": True,
        }})
    assert result == {"reset": True}
    post.assert_called_once_with(
        control, "/api/telemetry/endpoint-stats/reset", {"root": resolved_root}
    )


def test_project_purge_requires_confirmation_and_boolean(tmp_path):
    with patch.object(desktop, "checked_post") as post:
        args = {"root": str(tmp_path), "action": "unregister", "purge_data": "yes", "confirmed": True}
        with pytest.raises(ValueError, match="purge"):
            desktop.dispatch(desktop.HubControl(), {"op": "project", "args": args})
        post.assert_not_called()
        args["purge_data"] = True
        desktop.dispatch(desktop.HubControl(), {"op": "project", "args": args})
        assert post.call_args.args[2]["purge_data"] is True


def test_settings_batch_validates_before_transport():
    control = desktop.HubControl()
    with patch.object(desktop, "checked_post", return_value={"success": True, "restart_required": True}) as post:
        for settings in ({"features.dashboard": True}, {"telemetry.mode": "full"}, {"features.tasks": "true"}):
            with pytest.raises(ValueError):
                desktop.dispatch(control, {"op": "settings_batch", "args": {"confirmed": True, "settings": settings}})
        post.assert_not_called()
        settings = {"features.tasks": False, "hardware.profile": "cpu"}
        result = desktop.dispatch(control, {"op": "settings_batch", "args": {
            "confirmed": True, "settings": settings, "expected_revision": "a" * 64,
        }})
        assert result["restart_required"] is True
        post.assert_called_once_with(control, "/api/config/update", {
            "action": "update", "settings": settings, "expected_revision": "a" * 64,
        })


def test_live_period_is_allowlisted_and_not_injected():
    control = desktop.HubControl()
    with patch.object(desktop, "HubClient") as factory:
        with pytest.raises(ValueError, match="period"):
            control.read("Overview", period="window&secret=true")
        factory.assert_not_called()
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True}
        control.read("Overview", period="window")
        assert [call.args[0] for call in client.get.call_args_list] == [
            "/api/live/status?light=1&scope=window",
            "/api/models/resident",
            "/api/telemetry/endpoint-stats",
        ]


def test_desktop_monitor_marks_only_overview_resident_and_tray_resource_gets():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.side_effect = [
            {"success": True},
            {"success": True, "loaded_model_details": []},
            {"success": True},
            {"success": True, "cpu_percent": 2.5},
        ]
        control = desktop.HubControl()

        control.read("Overview", desktop_monitor=True)
        control.read("Tray resources", desktop_monitor=True)

        assert client.get.call_args_list == [
            call("/api/live/status?light=1&scope=process", timeout=15.0, requires_heavy_work=False),
            call("/api/models/resident", timeout=1.5, requires_heavy_work=False, desktop_monitor=True),
            call("/api/telemetry/endpoint-stats", timeout=1.5, requires_heavy_work=False),
            call("/api/desktop/resources", timeout=15.0, requires_heavy_work=False, desktop_monitor=True),
        ]
        assert client.close.call_count == 2


def test_manual_resident_inventory_does_not_use_desktop_monitor_class():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "loaded_model_details": []}

        desktop.HubControl().read("Resident inventory")

        client.get.assert_called_once_with(
            "/api/models/resident", timeout=15.0, requires_heavy_work=False,
        )


def test_stats_reset_unavailable_is_not_success(tmp_path):
    with patch.object(desktop, "checked_post", return_value={"success": True, "reset": False, "available": False}):
        with pytest.raises(RuntimeError, match="confirm reset"):
            desktop.dispatch(desktop.HubControl(), {"op": "endpoint_reset", "args": {"root": str(tmp_path), "confirmed": True}})


@pytest.mark.parametrize("lines", [100, 250, 500])
def test_log_tail_uses_fixed_endpoint_and_no_autostart(lines):
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "lines": ["INFO ready"]}
        result = desktop.dispatch(desktop.HubControl("config.toml"),
                                  {"op": "log_tail", "args": {"lines": lines}})
        assert result["lines"] == ["INFO ready"]
        factory.assert_called_once_with(config_path="config.toml", auto_start=False)
        client.get.assert_called_once_with(f"/api/logs/tail?lines={lines}",
                                           timeout=15.0, requires_heavy_work=False)
        client.close.assert_called_once()


@pytest.mark.parametrize("lines", [0, 501, -1, "250", True])
def test_log_tail_rejects_unbounded_or_untyped_limits(lines):
    with patch.object(desktop, "HubClient") as factory:
        with pytest.raises(ValueError, match="Log tail requires"):
            desktop.dispatch(desktop.HubControl(), {"op": "log_tail", "args": {"lines": lines}})
        factory.assert_not_called()


@pytest.mark.parametrize("result", [
    {"success": False, "error": "disabled"},
    {"success": True, "lines": "not a list"},
    {"success": True, "lines": [None]},
    {"success": True, "lines": ["line"] * 101},
])
def test_log_tail_does_not_present_invalid_or_disabled_data_as_empty(result):
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = result
        with pytest.raises(RuntimeError):
            desktop.dispatch(desktop.HubControl(), {"op": "log_tail", "args": {"lines": 100}})
        client.close.assert_called_once()


def test_plan_detail_is_scoped_and_reads_canonical_route(tmp_path):
    with patch.object(desktop, "checked_post") as post:
        desktop.dispatch(desktop.HubControl(), {"op": "plan_detail", "args": {
            "root": str(tmp_path), "id": "plan_1",
        }})
        post.assert_called_once_with(
            post.call_args.args[0], "/api/coord/plan_get",
            {"root": str(tmp_path.resolve()), "plan_id": "plan_1"},
        )


def test_plan_text_patch_does_not_overwrite_omitted_fields():
    assert desktop.plan_text_patch({"next_action": "review"}, task=True) == {"next_action": "review"}
    assert desktop.plan_text_patch({"description": ""}, task=False) == {"description": ""}
    assert desktop.plan_text_patch({"blocker": ""}, task=True) == {"blocker": None}
    assert desktop.plan_text_patch({"criteria": "one\ntwo"}, task=True) == {
        "acceptance_criteria": ["one", "two"],
    }
    with pytest.raises(ValueError, match="description"):
        desktop.plan_text_patch({"description": "a" * 32769}, task=True)
    with pytest.raises(ValueError, match="next_action"):
        desktop.plan_text_patch({"next_action": 1}, task=True)
    with pytest.raises(ValueError, match="No plan fields"):
        desktop.plan_text_patch({}, task=True)


def test_plan_typed_criteria_preserve_execution_metadata_and_validate_dependencies():
    typed = desktop.plan_text_patch({"criteria": "source_review: inspect\ntest: verify"}, task=True)
    assert typed["acceptance_criteria"] == ["inspect", "verify"]
    graph = typed["verified_execution"]
    assert graph["units"]["inspect"]["evidence_type"] == "source_review"
    assert graph["units"]["verify"]["evidence_type"] == "test"
    graph["units"]["verify"]["depends_on"] = ["inspect"]
    graph["units"]["verify"]["risk"] = 90
    graph["require_independent_critic"] = True
    current = {"acceptance_criteria": ["inspect", "verify"], "verified_execution": graph}
    edited = desktop.plan_text_patch({"criteria": "source_review: inspect\nbenchmark: verify"},
                                     task=True, current_task=current)
    assert edited["verified_execution"]["units"]["verify"] == {
        **graph["units"]["verify"], "evidence_type": "benchmark",
    }
    assert edited["verified_execution"]["require_independent_critic"] is True
    assert graph["units"]["verify"]["evidence_type"] == "test", "Do not mutate the observed record"
    with pytest.raises(ValueError, match="dependency"):
        desktop.plan_text_patch({"criteria": "test: verify"}, task=True, current_task=current)
    with pytest.raises(ValueError, match="every line"):
        desktop.plan_text_patch({"criteria": "source_review: inspect\nverify"}, task=True)


def test_plan_advanced_execution_graph_uses_exact_names_and_current_criteria():
    current = {"acceptance_criteria": ["test: unusual criterion"]}
    graph = {"version": 1, "units": {"test: unusual criterion": {"evidence_type": "source_review"}}}
    patch = desktop.plan_text_patch({"verified_execution_json": json.dumps(graph)},
                                     task=True, current_task=current)
    assert set(patch) == {"verified_execution"}
    assert set(patch["verified_execution"]["units"]) == {"test: unusual criterion"}
    current.update(patch)
    exact = desktop.plan_text_patch({"criteria": "test: unusual criterion"}, task=True, current_task=current)
    assert exact["acceptance_criteria"] == ["test: unusual criterion"]
    assert exact["verified_execution"] == patch["verified_execution"]
    for raw in ("", "null", "[]", "{}"):
        with pytest.raises(ValueError):
            desktop.plan_text_patch({"verified_execution_json": raw}, task=True, current_task=current)


def test_plan_text_patch_round_trips_canonical_spec_refs():
    spec_refs = [{
        "path": "docs/superpowers/specs/example.md",
        "revision": {"kind": "working", "content_sha256": "a" * 64},
    }]
    encoded = json.dumps(spec_refs)
    assert desktop.plan_text_patch({"spec_refs_json": encoded}, task=False) == {
        "spec_refs": spec_refs,
    }
    assert desktop.plan_text_patch({"spec_refs_json": encoded}, task=True) == {
        "spec_refs": spec_refs,
    }
    with pytest.raises(ValueError, match="specification references"):
        desktop.plan_text_patch({"spec_refs_json": "[{\"path\":\"x\"}]"}, task=False)
    with pytest.raises(ValueError, match="specification references"):
        desktop.plan_text_patch({"spec_refs_json": "[] " * 30000}, task=True)


@pytest.mark.parametrize("existing,observed_revision", [(True, "rev"), (False, "stale")])
def test_add_task_refuses_existing_id_or_stale_revision(tmp_path, existing, observed_revision):
    plan = {"success": True, "file_revision": observed_revision,
            "plan": {"id": "plan_1", "tasks": {"task_1": {}} if existing else {}}}
    with patch.object(desktop, "checked_post", return_value=plan) as post:
        with pytest.raises(ValueError, match="already exists|Plan changed"):
            desktop.dispatch(desktop.HubControl(), {"op": "plan_task_create", "args": {
                "root": str(tmp_path), "id": "plan_1", "task_id": "task_1",
                "revision": "rev", "title": "new", "confirmed": True,
            }})
        assert post.call_count == 1
        assert post.call_args.args[1] == "/api/coord/plan_get"


def test_add_task_uses_exact_reviewed_revision_for_new_id(tmp_path):
    plan = {"success": True, "file_revision": "rev",
            "plan": {"id": "plan_1", "tasks": {}}}
    with patch.object(desktop, "checked_post", side_effect=[plan, {"success": True}]) as post:
        result = desktop.dispatch(desktop.HubControl(), {"op": "plan_task_create", "args": {
            "root": str(tmp_path), "id": "plan_1", "task_id": "task_1",
            "revision": "rev", "title": "new", "confirmed": True,
        }})
        assert result["success"] is True
        assert post.call_count == 2
        assert post.call_args.args[1] == "/api/coord/plan_task_edit"
        payload = post.call_args.args[2]
        assert payload["expected_revision"] == "rev" and payload["task_id"] == "task_1"
        assert payload["task_data"]["title"] == "new"


def test_desktop_doctor_uses_post_and_preserves_failed_checks():
    report = {"success": True, "checks": [
        {"component": "Runtime", "status": "FAIL", "detail": "offline"},
    ]}
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value=report) as post:
        assert desktop.dispatch(control, {"op": "doctor", "args": {}}) == report
        post.assert_called_once_with(control, "/api/doctor", {}, timeout=120.0)


@pytest.mark.parametrize("before,limit", [(True, 100), (-1, 100), (0, 99), (2**63, 100), (0, True)])
def test_telemetry_page_rejects_invalid_input(before, limit):
    control = MagicMock()
    with pytest.raises(ValueError):
        desktop.dispatch(control, {"op": "timeline_page", "args": {"before": before, "limit": limit}})
    control._client.assert_not_called()


def test_telemetry_page_uses_exclusive_cursor_and_never_autostarts():
    from urllib.parse import parse_qs, urlsplit

    page = {"success": True, "timeline": [{"id": 11}, {"id": 12}], "has_more": True, "next_cursor": 11}
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = page
        result = desktop.dispatch(desktop.HubControl(), {"op": "timeline_page", "args": {"before": 13, "limit": 50}})
        assert result == page
        assert factory.call_args.kwargs["auto_start"] is False
        route = urlsplit(client.get.call_args.args[0])
        assert route.path == "/api/telemetry/timeline"
        assert parse_qs(route.query) == {"limit": ["50"], "before_id": ["13"]}
        client.close.assert_called_once()


def test_request_history_page_filters_http_events():
    from urllib.parse import parse_qs, urlsplit

    page = {"success": True, "timeline": [{"id": 11}], "has_more": False, "next_cursor": None}
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = page
        result = desktop.dispatch(
            desktop.HubControl(),
            {"op": "timeline_page", "args": {"before": 13, "limit": 50, "event_type": "http", "search": "  model x  "}},
        )
        assert result == page
        route = urlsplit(client.get.call_args.args[0])
        assert parse_qs(route.query) == {
            "limit": ["50"],
            "before_id": ["13"],
            "event_type": ["http"],
            "search": ["model x"],
        }
        client.close.assert_called_once()


@pytest.mark.parametrize("search", [True, "x" * 201])
def test_request_history_page_rejects_invalid_search(search):
    control = MagicMock()
    with pytest.raises(ValueError, match="Invalid telemetry search"):
        desktop.dispatch(control, {"op": "timeline_page", "args": {"event_type": "http", "search": search}})
    control._client.assert_not_called()


@pytest.mark.parametrize("rows,more,cursor", [
    ([{"id": 12}, {"id": 11}], False, None),
    ([{"id": 11}, {"id": 11}], False, None),
    ([{"id": 13}], False, None),
    ([{"id": True}], False, None),
    ([{"id": 11}], True, 12),
    ([], True, None),
    ([{"id": 11}], False, 11),
])
def test_telemetry_page_rejects_malformed_server_cursors(rows, more, cursor):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.get.return_value = {"success": True, "timeline": rows, "has_more": more, "next_cursor": cursor}
    with pytest.raises(RuntimeError, match="Malformed telemetry"):
        desktop.dispatch(control, {"op": "timeline_page", "args": {"before": 13}})
    client.close.assert_called_once()


@pytest.mark.parametrize("scope,field", [("task", "task_id"), ("session", "session_id"),
    ("clone", "clone_id"), ("worktree", "worktree_id"), ("branch", "branch")])
def test_memory_find_transmits_only_selected_scope(tmp_path, scope, field):
    control = MagicMock()
    with patch.object(desktop, "checked_post") as post:
        desktop.dispatch(control, {"op": "memory_find", "args": {
            "root": str(tmp_path), "scope": scope, field: "exact",
            "query": "search", "value": "not part of query",
        }})
        post.assert_called_once_with(control, "/api/agent-state/memory", {
            "root": str(tmp_path.resolve()), "scope": scope, field: "exact",
            "action": "find", "query": "search", "limit": 100,
        })


def test_repository_memory_record_requires_the_versioned_knowledge_flow(tmp_path):
    request = {"op": "memory_record", "args": {
        "root": str(tmp_path), "scope": "repository", "key": "fact",
        "value": "value", "kind": "fact", "confirmed": True,
    }}
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="Knowledge"):
            desktop.dispatch(MagicMock(), request)
        post.assert_not_called()


def test_memory_delete_requires_exact_record_and_scope(tmp_path):
    control = MagicMock()
    args = {"root": str(tmp_path), "scope": "task", "task_id": "task_a",
            "confirmed": True, "key": "not an identity"}
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError):
            desktop.dispatch(control, {"op": "memory_delete", "args": args})
        post.assert_not_called()
        args["record_id"] = "record_a"
        desktop.dispatch(control, {"op": "memory_delete", "args": args})
        post.assert_called_once_with(control, "/api/agent-state/memory", {
            "root": str(tmp_path.resolve()), "scope": "task", "task_id": "task_a",
            "action": "delete", "record_id": "record_a",
        })


def test_desktop_does_not_bypass_worktree_memory_delete_gate(tmp_path):
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="verified scope"):
            desktop.dispatch(MagicMock(), {"op": "memory_delete", "args": {
                "root": str(tmp_path), "scope": "worktree", "worktree_id": "wt_a",
                "record_id": "record_a", "confirmed": True,
            }})
        post.assert_not_called()


@pytest.mark.parametrize("owner", ["wrong", ""])
def test_file_lease_release_requires_observed_owner(tmp_path, owner):
    with patch.object(desktop, "scoped_read", return_value={"success": True,
            "leases": [{"lease_id": "lease_a", "owner": "writer"}]}), patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError):
            desktop.dispatch(MagicMock(), {"op": "lease_release", "args": {
                "root": str(tmp_path), "id": "lease_a", "owner": owner, "confirmed": True,
            }})
        post.assert_not_called()


@pytest.mark.parametrize("released_rows", [0, True, None, 2])
def test_file_lease_release_checks_actual_result(tmp_path, released_rows):
    control = MagicMock()
    with patch.object(desktop, "scoped_read", return_value={"success": True,
            "leases": [{"lease_id": "lease_a", "owner": "writer"}]}) as read, patch.object(
            desktop, "checked_post", return_value={"success": True, "released_rows": released_rows}) as post:
        request = {"op": "lease_release", "args": {
            "root": str(tmp_path), "id": "lease_a", "owner": "writer", "confirmed": True,
        }}
        if type(released_rows) is int and released_rows > 0:
            assert desktop.dispatch(control, request)["released_rows"] == released_rows
        else:
            with pytest.raises(RuntimeError, match="release not confirmed"):
                desktop.dispatch(control, request)
        read.assert_called_once_with(control, "/api/leases", str(tmp_path.resolve()))
        post.assert_called_once_with(control, "/api/leases/release", {"lease_id": "lease_a", "owner": "writer"})


def test_semaphore_release_uses_owner_and_checks_release():
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True, "released": False}) as post:
        with pytest.raises(RuntimeError, match="not released"):
            desktop.dispatch(control, {"op": "semaphore_release", "args": {
                "name": "gpu", "id": "lease_a", "owner": "worker", "confirmed": True,
            }})
        post.assert_called_once_with(control, "/api/coord/semaphore_release",
                                     {"name": "gpu", "lease_id": "lease_a", "owner": "worker"}, timeout=120.0)


def test_semaphore_acquire_preserves_ttl_and_wait_timeout():
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True, "acquired": True}) as post:
        desktop.dispatch(control, {"op": "semaphore_acquire", "args": {
            "name": "gpu", "id": "worker", "capacity": 3,
            "ttl_seconds": 45, "timeout": 12, "confirmed": True,
        }})
        post.assert_called_once_with(control, "/api/coord/semaphore_acquire", {
            "name": "gpu", "owner": "worker", "capacity": 3,
            "ttl_seconds": 45, "timeout": 12,
        }, timeout=120.0)


@pytest.mark.parametrize(
    ("field", "value"),
    [("capacity", 0), ("capacity", 101), ("ttl_seconds", 0),
     ("ttl_seconds", 3601), ("timeout", -1), ("timeout", 601),
     ("ttl_seconds", True), ("timeout", 1.5)],
)
def test_semaphore_acquire_rejects_out_of_range_or_non_integer_timing(field, value):
    control = MagicMock()
    args = {"name": "gpu", "id": "worker", "confirmed": True}
    args[field] = value
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError):
            desktop.dispatch(control, {"op": "semaphore_acquire", "args": args})
        post.assert_not_called()


def test_session_briefing_is_scoped_read_without_confirmation(tmp_path):
    control = MagicMock()
    with patch.object(desktop, "checked_post") as post:
        desktop.dispatch(control, {"op": "session_briefing", "args": {"root": str(tmp_path)}})
        post.assert_called_once_with(control, "/api/coord/session_briefing", {
            "root": str(tmp_path.resolve()), "include": ["board", "plans", "active_tasks"],
        })
        post.reset_mock()
        with pytest.raises(ValueError, match="sections"):
            desktop.dispatch(control, {"op": "session_briefing", "args": {
                "root": str(tmp_path), "include": ["board", "board"],
            }})
        post.assert_not_called()


@pytest.mark.parametrize("op", ["plan_task_edit", "plan_task_move", "plan_task_delete"])
def test_plan_task_mutation_never_upserts_missing_card(tmp_path, op):
    plan = {"success": True, "file_revision": "rev",
            "plan": {"id": "plan_1", "tasks": {}}}
    with patch.object(desktop, "checked_post", return_value=plan) as post:
        with pytest.raises(ValueError, match="not found"):
            desktop.dispatch(desktop.HubControl(), {"op": op, "args": {
                "root": str(tmp_path), "id": "plan_1", "task_id": "task_missing",
                "revision": "rev", "title": "unexpected", "status": "ready", "confirmed": True,
            }})
        assert post.call_count == 1
        assert post.call_args.args[1] == "/api/coord/plan_get"


@pytest.mark.parametrize("limit", [True, 0, 1000, "100"])
def test_plan_list_rejects_unbounded_limits(tmp_path, limit):
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="limit"):
            desktop.dispatch(MagicMock(), {"op": "plans", "args": {"root": str(tmp_path), "limit": limit}})
        post.assert_not_called()


def test_plan_list_forwards_offset_and_preserves_continuation_metadata(tmp_path):
    control = MagicMock()
    response = {
        "success": True, "plans": [{"id": "plan_1"}], "count": 1,
        "offset": 13, "limit": 25, "has_more": True, "next_offset": 14,
        "partial": True, "complete": False, "truncated": False,
    }
    with patch.object(desktop, "checked_post", return_value=response) as post:
        result = desktop.dispatch(control, {"op": "plans", "args": {
            "root": str(tmp_path), "query": "desktop", "lifecycle": "active",
            "limit": 25, "offset": 13,
        }})

    post.assert_called_once_with(control, "/api/coord/plan_list", {
        "root": str(tmp_path), "query": "desktop", "limit": 25,
        "lifecycle": "active", "offset": 13,
    })
    assert {key: result[key] for key in ("offset", "next_offset", "has_more")} == {
        "offset": 13, "next_offset": 14, "has_more": True,
    }


def test_plan_list_without_offset_keeps_first_page_default(tmp_path):
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        desktop.dispatch(control, {"op": "plans", "args": {
            "root": str(tmp_path), "limit": 25,
        }})

    post.assert_called_once_with(control, "/api/coord/plan_list", {
        "root": str(tmp_path), "query": "", "limit": 25, "offset": 0,
    })


@pytest.mark.parametrize("offset", [True, -1, 1800, 2048, "13", None])
def test_plan_list_rejects_invalid_offset_before_post(tmp_path, offset):
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="offset"):
            desktop.dispatch(MagicMock(), {"op": "plans", "args": {
                "root": str(tmp_path), "limit": 250, "offset": offset,
            }})
        post.assert_not_called()


def test_model_compare_requires_explicit_confirmation():
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="confirmation"):
            desktop.dispatch(MagicMock(), {"op": "compare", "args": {"prompt": "test"}})
        post.assert_not_called()


def test_model_compare_uses_only_named_auto_and_high_routes_after_confirmation():
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.side_effect = [{"success": True}, {"success": True}]
    result = desktop.dispatch(control, {"op": "compare", "args": {
        "prompt": "compare prompt", "confirmed": True}})
    assert result["auto"]["result"] == {"success": True}
    assert result["high"]["result"] == {"success": True}
    assert [call.args for call in client.post.call_args_list] == [
        ("/api/delegate", {"task": "compare prompt", "complexity": "auto"}),
        ("/api/delegate", {"task": "compare prompt", "complexity": "high"}),
    ]
    assert result["success"] is True
    assert client.close.call_count == 2


@pytest.mark.parametrize("view", ["Model statistics", "Execution profiles", "Cache layers",
    "Agent statistics", "Execution routes", "Laya capture"])
def test_operational_statistics_use_existing_light_status_endpoint(view):
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.side_effect = [
            {"success": True, "observability": {"data_available": False}},
            {"success": True, "report": {"summary": {"enabled": True}, "execution_routes": [{"calls": 2}],
                                         "by_model": [], "by_agent": [], "cache_layers": []}},
        ]
        result = desktop.HubControl().read(view, period="window")
        paths = [call.args[0] for call in client.get.call_args_list]
        expected = ["/api/live/status?light=1&scope=window"]
        if view in {"Model statistics", "Agent statistics", "Cache layers", "Execution routes"}:
            expected.append("/api/telemetry/report?days=30&scope=window")
            assert result["observability"]["data_available"] is True
            assert result["observability"]["execution_routes"] == [{"calls": 2}]
        assert paths == expected
        client.close.assert_called_once()


def test_statistics_rejects_missing_aggregate():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.side_effect = [{"success": True}, {"success": False, "error": "unavailable"}]
        with pytest.raises(RuntimeError, match="unavailable"):
            desktop.HubControl().read("Execution routes", period="process")
        client.close.assert_called_once()


def test_statistics_preserves_unavailable_minimal_telemetry():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.side_effect = [{"success": True}, {"success": True, "report": {
            "status": "unavailable", "reason": "telemetry_mode_minimal", "summary": {"enabled": True}}}]
        result = desktop.HubControl().read("Execution routes")["observability"]
        assert result["data_available"] is False and result["reason"] == "telemetry_mode_minimal"


@pytest.mark.parametrize("period", ["process", "window"])
def test_process_sessions_use_metrics_endpoint_with_selected_scope(period):
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "metrics": {"sessions": []}}
        desktop.HubControl().read("Process sessions", period=period)
        client.get.assert_called_once_with(f"/api/metrics?scope={period}",
                                           timeout=15.0, requires_heavy_work=False)
        client.close.assert_called_once()


def test_activity_read_uses_the_requested_sequence_cursor():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "cursor": 42, "events": []}
        desktop.HubControl().read("Activity", after=17)
        assert [call.args[0] for call in client.get.call_args_list] == [
            "/api/live?after=17&limit=50",
            "/api/live/status?light=1&scope=process",
        ]
        client.close.assert_called_once()


def test_activity_read_uses_before_cursor_and_keeps_watch_status():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        events = {"success": True, "cursor": 42, "events": [{"seq": 1}]}
        status = {"success": True, "scheduler": {"queued": 3}}
        client.get.side_effect = [events, status]

        result = desktop.HubControl().read("Activity", period="window", before=2)

        assert result["events"] == events["events"]
        assert result["watch_status"] == status
        assert [call.args[0] for call in client.get.call_args_list] == [
            "/api/live?before=2&limit=50",
            "/api/live/status?light=1&scope=window",
        ]
        client.close.assert_called_once()


def test_activity_watch_reads_live_status_alongside_cursor_events():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        events = {"success": True, "cursor": 42, "events": [{"seq": 42}]}
        status = {"success": True, "scheduler": {"queued": 3}}
        client.get.side_effect = [events, status]

        result = desktop.HubControl().read("Activity", period="window", after=17)

        assert result["events"] == events["events"]
        assert result["watch_status"] == status
        assert [call.args[0] for call in client.get.call_args_list] == [
            "/api/live?after=17&limit=50",
            "/api/live/status?light=1&scope=window",
        ]
        client.close.assert_called_once()


def test_activity_watch_keeps_events_when_live_status_is_unavailable():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        events = {"success": True, "cursor": 42, "events": [{"seq": 42}]}
        client.get.side_effect = [events, RuntimeError("offline status")]

        result = desktop.HubControl().read("Activity", after=17)

        assert result["events"] == events["events"]
        assert result["watch_status"] == {
            "success": False, "error": "Live status unavailable",
        }


@pytest.mark.parametrize("after", [-1, True, "17"])
def test_activity_read_rejects_invalid_cursor_before_transport(after):
    with patch.object(desktop, "HubClient") as factory:
        with pytest.raises(ValueError, match="non-negative integer"):
            desktop.HubControl().read("Activity", after=after)
        factory.assert_not_called()


def test_desktop_bridge_forwards_activity_cursor():
    from tools.desktop_dispatch import dispatch as dispatch_bridge

    bridge = MagicMock()
    bridge.text_field.return_value = "Activity"
    control = MagicMock()
    dispatch_bridge(bridge, control, {"op": "read", "args": {"view": "Activity", "after": 17}})
    control.read.assert_called_once_with("Activity", "", "process", after=17)


def test_desktop_bridge_forwards_activity_before_cursor():
    from tools.desktop_dispatch import dispatch as dispatch_bridge

    bridge = MagicMock()
    bridge.text_field.return_value = "Activity"
    control = MagicMock()
    dispatch_bridge(bridge, control, {"op": "read", "args": {"view": "Activity", "before": 2}})
    control.read.assert_called_once_with("Activity", "", "process", after=0, before=2)


def test_search_workspace_read_forwards_a_bounded_page_to_http():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {
            "success": True, "total": 201,
            "workspaces": [{"workspace": "private-id", "root": "/repo", "registration_status": "registered"}],
        }

        page = desktop.HubControl().read("Search workspaces", limit=100, offset=0, query="Scan2Cad")

        client.get.assert_called_once_with(
            "/api/rag/workspaces?limit=100&offset=0&query=Scan2Cad",
            timeout=15.0,
            requires_heavy_work=False,
        )
        assert page["workspaces"] == [{"root": "/repo", "registration_status": "registered"}]
        client.close.assert_called_once()


def test_desktop_dispatch_forwards_workspace_query():
    from tools.desktop_dispatch import dispatch as dispatch_bridge

    bridge = MagicMock()
    bridge.text_field.return_value = "Search workspaces"
    control = MagicMock()
    dispatch_bridge(bridge, control, {"op": "read", "args": {
        "view": "Search workspaces", "limit": 100, "offset": 0, "query": "Scan2Cad",
    }})
    control.read.assert_called_once_with(
        "Search workspaces", "", "process", after=0,
        limit=100, offset=0, query="Scan2Cad",
    )


def test_search_workspace_read_keeps_unfiltered_page_url_compatible():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "total": 0, "workspaces": []}

        desktop.HubControl().read("Search workspaces", limit=100, offset=0)

        assert client.get.call_args.args[0] == "/api/rag/workspaces?limit=100&offset=0"


def test_search_workspace_read_rejects_unbounded_query_before_transport():
    with patch.object(desktop, "HubClient") as factory:
        with pytest.raises(ValueError, match="Invalid Search workspaces page"):
            desktop.HubControl().read("Search workspaces", limit=100, offset=0, query="x" * 257)
        factory.assert_not_called()


@pytest.mark.parametrize(
    ("view", "limit", "offset"),
    [
        ("Search workspaces", 0, 0),
        ("Search workspaces", 101, 0),
        ("Search workspaces", 100, -1),
        ("Search workspaces", 100, 2_147_483_648),
        ("Search workspaces", 100, None),
        ("Search workspaces", None, 0),
        ("Search workspaces", True, 0),
        ("Overview", 10, 0),
    ],
)
def test_desktop_read_rejects_invalid_workspace_paging_before_transport(view, limit, offset):
    with patch.object(desktop, "HubClient") as factory:
        with pytest.raises(ValueError, match="Paging|page"):
            desktop.HubControl().read(view, limit=limit, offset=offset)
        factory.assert_not_called()


def test_desktop_bridge_forwards_page_arguments_only_for_search_workspaces():
    from tools.desktop_dispatch import dispatch as dispatch_bridge

    bridge = MagicMock()
    bridge.text_field.return_value = "Search workspaces"
    control = MagicMock()
    dispatch_bridge(
        bridge,
        control,
        {"op": "read", "args": {"view": "Search workspaces", "limit": 100, "offset": 200}},
    )
    control.read.assert_called_once_with(
        "Search workspaces", "", "process", after=0, limit=100, offset=200,
    )

    bridge.text_field.return_value = "Overview"
    control.reset_mock()
    dispatch_bridge(
        bridge,
        control,
        {"op": "read", "args": {"view": "Overview", "limit": 100, "offset": 200}},
    )
    control.read.assert_called_once_with("Overview", "", "process", after=0)


def test_archive_body_reads_bounded_chunks_and_rejects_short_file():
    raw = b"x" * 150_000
    body = desktop.BoundedArchiveBody(io.BytesIO(raw + b"ignored"), len(raw))
    chunks = [body.read(1_000_000), body.read(1_000_000), body.read(1_000_000)]
    assert max(map(len, chunks)) == 65536
    assert b"".join(chunks) == raw and body.remaining == 0
    assert body.read() == b""
    short = desktop.BoundedArchiveBody(io.BytesIO(b"a"), 2)
    assert short.read() == b"a"
    with pytest.raises(RuntimeError, match="changed during upload"):
        short.read()


def test_archive_import_streams_content_length_and_checks_zip(tmp_path):
    archive = tmp_path / "fixture.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("fixture.txt", b"x" * 150_000)
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.config = {}
    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 200
    response.read.return_value = b'{"success": true}'
    seen = []

    def send(method, path, body, headers):
        assert method == "POST" and path.startswith("/api/bundle/import?")
        assert headers["Content-Length"] == str(archive.stat().st_size)
        assert isinstance(body, desktop.BoundedArchiveBody)
        while chunk := body.read(8192):
            assert len(chunk) <= 8192
            seen.append(chunk)

    connection.request.side_effect = send
    args = {"file": str(archive), "root": str(tmp_path), "confirmed": True}
    progress = []
    with patch.object(desktop.http.client, "HTTPConnection", return_value=connection):
        result = desktop.transfer(control, "bundle_import", args,
                                  progress=lambda *item: progress.append(item))
        assert result["success"] is True
        assert b"".join(seen) == archive.read_bytes()
        assert progress[0] == ("upload", 0, archive.stat().st_size)
        assert progress[-1] == ("upload", archive.stat().st_size, archive.stat().st_size)
        connection.request.reset_mock()
        archive.write_bytes(b"PK" + b"not a zip archive" * 3)
        with pytest.raises(ValueError, match="Invalid ZIP"):
            desktop.transfer(control, "bundle_import", args)
        connection.request.assert_not_called()


@pytest.mark.parametrize("valid", [True, False])
def test_export_requires_complete_valid_archive(tmp_path, valid):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as output:
        output.writestr("fixture.txt", "test")
    payload = buffer.getvalue() if valid else b"not a zip"
    target = tmp_path / "export.zip"
    control = MagicMock()
    control._client.return_value._online.return_value = True
    control._client.return_value.config = {}
    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 200
    response.getheader.side_effect = lambda key, default=None: {
        "Content-Type": "application/zip", "Content-Length": str(len(payload)),
        "X-Local-AI-Export-Password": "fixture-only-password",
    }.get(key, default)
    response.read.side_effect = [payload, b""]
    progress = []
    with patch.object(desktop.http.client, "HTTPConnection", return_value=connection):
        args = {"file": str(target), "confirmed": True}
        if valid:
            result = desktop.transfer(control, "diagnostics_export", args,
                                      progress=lambda *item: progress.append(item))
            assert result["archive_password"] == "fixture-only-password"
            assert target.read_bytes() == payload
            assert progress[0] == ("download", 0, len(payload))
            assert progress[-1] == ("download", len(payload), len(payload))
            if os.name == "posix":
                assert stat.S_IMODE(target.stat().st_mode) & 0o077 == 0
        else:
            with pytest.raises(RuntimeError, match="invalid ZIP"):
                desktop.transfer(control, "diagnostics_export", args)
            assert not target.exists()
    connection.close.assert_called_once()
    control._client.return_value.close.assert_called_once()


def test_export_streams_to_private_sibling_before_publishing(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as output:
        output.writestr("fixture.txt", "complete")
    payload = buffer.getvalue()
    target = tmp_path / "export.zip"
    control = MagicMock()
    control._client.return_value._online.return_value = True
    control._client.return_value.config = {}
    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 200
    response.getheader.side_effect = lambda key, default=None: {
        "Content-Type": "application/zip", "Content-Length": str(len(payload)),
    }.get(key, default)
    chunks = [payload, b""]
    staging_paths = []

    def read(_size):
        assert not target.exists()
        staging = list(tmp_path.glob(".local-ai-export-*.partial"))
        assert len(staging) == 1
        staging_paths.append(staging[0])
        return chunks.pop(0)

    response.read.side_effect = read
    with patch.object(desktop.http.client, "HTTPConnection", return_value=connection):
        result = desktop.transfer(control, "bundle_export", {
            "file": str(target), "root": str(tmp_path), "confirmed": True,
        })

    assert result["success"] is True
    assert target.read_bytes() == payload
    assert staging_paths
    assert list(tmp_path.glob(".local-ai-export-*.partial")) == []


def test_export_cancel_cleans_staging_without_creating_destination(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as output:
        output.writestr("fixture.txt", "complete")
    payload = buffer.getvalue()
    target = tmp_path / "export.zip"
    control = MagicMock()
    control._client.return_value._online.return_value = True
    control._client.return_value.config = {}
    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 200
    response.getheader.side_effect = lambda key, default=None: {
        "Content-Type": "application/zip", "Content-Length": str(len(payload)),
    }.get(key, default)
    response.read.side_effect = [payload, b""]

    def cancel_after_chunk(stage, received, _length):
        if stage == "download" and received:
            raise RuntimeError("cancelled")

    with patch.object(desktop.http.client, "HTTPConnection", return_value=connection):
        with pytest.raises(RuntimeError, match="cancelled"):
            desktop.transfer(control, "bundle_export", {
                "file": str(target), "root": str(tmp_path), "confirmed": True,
            }, progress=cancel_after_chunk)

    assert not target.exists()
    assert list(tmp_path.glob(".local-ai-export-*.partial")) == []


def test_export_incomplete_download_never_creates_destination(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as output:
        output.writestr("fixture.txt", "complete")
    payload = buffer.getvalue()
    target = tmp_path / "export.zip"
    control = MagicMock()
    control._client.return_value._online.return_value = True
    control._client.return_value.config = {}
    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 200
    response.getheader.side_effect = lambda key, default=None: {
        "Content-Type": "application/zip", "Content-Length": str(len(payload)),
    }.get(key, default)
    response.read.side_effect = [payload[:-10], b""]

    with patch.object(desktop.http.client, "HTTPConnection", return_value=connection):
        with pytest.raises(RuntimeError, match="Incomplete archive"):
            desktop.transfer(control, "bundle_export", {
                "file": str(target), "root": str(tmp_path), "confirmed": True,
            })

    assert not target.exists()
    assert list(tmp_path.glob(".local-ai-export-*.partial")) == []


def test_export_publish_never_replaces_racing_destination(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as output:
        output.writestr("fixture.txt", "complete")
    payload = buffer.getvalue()
    target = tmp_path / "export.zip"
    control = MagicMock()
    control._client.return_value._online.return_value = True
    control._client.return_value.config = {}
    connection = MagicMock()
    response = connection.getresponse.return_value
    response.status = 200
    response.getheader.side_effect = lambda key, default=None: {
        "Content-Type": "application/zip", "Content-Length": str(len(payload)),
    }.get(key, default)
    response.read.side_effect = [payload, b""]

    def race_with_exporter(stage, received, _length):
        if stage == "download" and received:
            target.write_bytes(b"replacement")

    with patch.object(desktop.http.client, "HTTPConnection", return_value=connection):
        with pytest.raises(FileExistsError):
            desktop.transfer(control, "bundle_export", {
                "file": str(target), "root": str(tmp_path), "confirmed": True,
            }, progress=race_with_exporter)

    assert target.read_bytes() == b"replacement"
    assert list(tmp_path.glob(".local-ai-export-*.partial")) == []


def test_desktop_transfer_progress_stays_separate_from_bridge_json(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(desktop.sys, "stdin", SimpleNamespace(
        buffer=io.BytesIO(b'{"op":"bundle_export","args":{}}')
    ))
    output = io.StringIO()
    errors = io.StringIO()
    monkeypatch.setattr(desktop.sys, "stdout", output)
    monkeypatch.setattr(desktop.sys, "stderr", errors)
    monkeypatch.setattr(desktop.sys, "argv", ["desktop.py", "--bridge"])

    def dispatch(_control, _request, progress=None):
        progress("upload", 0, 10)
        progress("upload", 10, 10)
        return {"success": True}

    monkeypatch.setattr(desktop, "dispatch", dispatch)
    assert desktop.main() == 0

    assert json.loads(output.getvalue()) == {"ok": True, "result": {"success": True}}
    frames = [line.removeprefix("LOCAL_AI_PROGRESS ") for line in errors.getvalue().splitlines()]
    assert [json.loads(frame)["completed"] for frame in frames] == [0, 10]


def test_task_page_uses_server_filters_and_exact_continuation(tmp_path):
    from urllib.parse import parse_qs, urlsplit

    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    page = {"success": True, "tasks": [{"task_id": "task_a"}],
            "offset": 50, "limit": 25, "next_offset": 51, "has_more": True,
            "query_truncated": True}
    client.get.return_value = page
    result = desktop.dispatch(control, {"op": "task_page", "args": {
        "root": str(tmp_path), "status": "waiting", "query": "a & b",
        "limit": 25, "offset": 50, "include_counts": False,
    }})
    assert result == page
    query = parse_qs(urlsplit(client.get.call_args.args[0]).query)
    assert query["status"] == ["waiting"]
    assert query["query"] == ["a & b"]
    assert query["limit"] == ["25"] and query["offset"] == ["50"]
    assert query["root"] == [str(tmp_path.resolve())]
    assert query["include_counts"] == ["false"]
    client.close.assert_called_once()


@pytest.mark.parametrize("patch_fields", [
    {"status": "unknown"}, {"limit": True}, {"limit": 1000}, {"include_counts": 0},
])
def test_invalid_task_filters_rejected_before_transport(tmp_path, patch_fields):
    control = MagicMock()
    with pytest.raises(ValueError):
        desktop.dispatch(control, {"op": "task_page", "args": {
            "root": str(tmp_path), **patch_fields,
        }})
    control._client.assert_not_called()


@pytest.mark.parametrize("bad_page", [{"next_offset": -1}, {"next_offset": True},
    {"has_more": "true"}, {"limit": 25}, {"offset": 1}])
def test_task_page_rejects_invalid_server_cursor(tmp_path, bad_page):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.get.return_value = {"success": True, "tasks": [], "offset": 0,
                               "limit": 100, "next_offset": 0, "has_more": False, **bad_page}
    with pytest.raises(RuntimeError, match="Malformed task page"):
        desktop.dispatch(control, {"op": "task_page", "args": {"root": str(tmp_path)}})
    client.close.assert_called_once()


def test_memory_find_filters_do_not_include_mutation_fields(tmp_path):
    control = MagicMock()
    with patch.object(desktop, "checked_post") as post:
        desktop.dispatch(control, {"op": "memory_find", "args": {
            "root": str(tmp_path), "scope": "repository", "key": "exact",
            "query": "query", "status": "quarantined", "limit": 25,
            "reason": "unused", "record_id": "unused", "value": "unused",
        }})
        post.assert_called_once_with(control, "/api/agent-state/memory", {
            "root": str(tmp_path.resolve()), "scope": "repository", "action": "find",
            "key": "exact", "query": "query", "status": "quarantined", "limit": 25,
        })


@pytest.mark.parametrize("fields", [{"status": "wrong"}, {"limit": True}, {"limit": 1000}])
def test_memory_filter_rejects_invalid_values(tmp_path, fields):
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError):
            desktop.dispatch(MagicMock(), {"op": "memory_find", "args": {
                "root": str(tmp_path), **fields,
            }})
        post.assert_not_called()


@pytest.mark.parametrize("op", ["memory_get", "memory_quarantine"])
def test_memory_exact_response_identity_is_required(tmp_path, op):
    args = {"root": str(tmp_path), "scope": "repository", "record_id": "rec_a",
            "reason": "bad evidence", "confirmed": True}
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={
        "success": True, "record": {"record_id": "rec_other", "scope": "repository", "status": "quarantined"},
    }) as post:
        with pytest.raises(RuntimeError, match="not confirmed"):
            desktop.dispatch(control, {"op": op, "args": args})
        payload = {"root": str(tmp_path.resolve()), "scope": "repository",
                   "record_id": "rec_a", "action": "get" if op == "memory_get" else "quarantine"}
        if op == "memory_quarantine":
            payload["reason"] = "bad evidence"
        post.assert_called_once_with(control, "/api/agent-state/memory", payload)


@pytest.mark.parametrize("fields", [{"confirmed": False}, {"reason": ""},
    {"scope": "worktree", "worktree_id": "worktree-a"}])
def test_memory_quarantine_requires_confirmed_authorized_scope_and_reason(tmp_path, fields):
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError):
            desktop.dispatch(MagicMock(), {"op": "memory_quarantine", "args": {
                "root": str(tmp_path), "scope": "repository", "record_id": "rec_a",
                "reason": "review", "confirmed": True, **fields,
            }})
        post.assert_not_called()


def test_checked_desktop_post_uses_fixed_route_and_local_owner_marker(monkeypatch):
    sent = {}

    class Response:
        status = 200

        @staticmethod
        def read(limit):
            assert limit == 1_000_001
            return b'{"success":true}'

    class Connection:
        def __init__(self, host, port, timeout):
            sent.update(host=host, port=port, timeout=timeout)

        def request(self, method, route, body, headers):
            sent.update(method=method, route=route, body=body, headers=headers)

        @staticmethod
        def getresponse():
            return Response()

        def close(self):
            sent["connection_closed"] = True

    monkeypatch.setattr(desktop.http.client, "HTTPConnection", Connection)
    client = MagicMock()
    client._online.return_value = True
    client._http_port = 32100
    client.agent = "desktop-test"
    control = MagicMock()
    control._client.return_value = client
    assert desktop.checked_desktop_post(
        control, "/api/repo/knowledge/manage", {"action": "preview_incident"},
    ) == {"success": True}
    assert sent["host"] == "127.0.0.1" and sent["port"] == 32100
    assert sent["method"] == "POST" and sent["route"] == "/api/repo/knowledge/manage"
    assert sent["headers"]["X-LocalAI-Client"] == "desktop"
    assert sent["headers"]["X-LocalAI-Agent"] == "desktop-test"
    assert sent["connection_closed"] is True
    client.close.assert_called_once()


def test_incident_record_preview_uses_versioned_knowledge_contract(tmp_path, monkeypatch):
    posted = {}

    def fake_post(control, route, payload):
        posted.update(route=route, payload=payload)
        return {"success": True, "preview": True}

    monkeypatch.setattr(desktop, "checked_desktop_post", fake_post, raising=False)
    incident = {
        "operation_class": "command", "error_class": "RuntimeError",
        "redacted_message": "Build failed because the configured path was missing",
        "root_cause": "The project path was not configured.",
        "verified_fix": "Set the project path and rerun the command.",
        "resolved": True, "confidence": 0.9,
    }
    result = desktop.dispatch(desktop.HubControl(), {
        "op": "incident_record_preview", "args": {"root": str(tmp_path), "incident": incident},
    })
    assert result["preview"] is True
    assert posted["route"] == "/api/repo/knowledge/manage"
    assert posted["payload"] == {
        "action": "preview_incident", "root": str(tmp_path.resolve()), "incident": incident,
    }


def test_incident_record_save_binds_preview_digest_revision_and_consent(tmp_path, monkeypatch):
    posted = {}
    monkeypatch.setattr(
        desktop, "checked_desktop_post",
        lambda control, route, payload: posted.update(route=route, payload=payload) or {"success": True},
    )
    incident = {
        "operation_class": "command", "error_class": "RuntimeError",
        "redacted_message": "Build failed because the configured path was missing",
        "root_cause": "The project path was not configured.",
        "verified_fix": "Set the project path and rerun the command.",
        "resolved": True, "confidence": 0.9,
    }
    result = desktop.dispatch(desktop.HubControl(), {
        "op": "incident_record_save", "args": {
            "root": str(tmp_path), "incident": incident,
            "expected_revision": "a" * 64, "preview_digest": "b" * 64,
            "operation_id": "incident_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "confirmed": True,
        },
    })
    assert result["success"] is True
    assert posted["payload"] == {
        "action": "save_incident", "root": str(tmp_path.resolve()), "incident": incident,
        "expected_revision": "a" * 64, "preview_digest": "b" * 64,
        "operation_id": "incident_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "apply": True,
    }


@pytest.mark.parametrize("change", [
    {"operation_class": "dashboard"},
    {"resolved": True},
    {"confidence": True},
    {"unscoped_write": True},
])
def test_incident_record_preview_rejects_invalid_fields_before_transport(tmp_path, change):
    with patch.object(desktop, "checked_desktop_post", create=True) as post:
        incident = {
            "operation_class": "command", "error_class": "RuntimeError",
            "redacted_message": "redacted failure", "root_cause": "",
            "verified_fix": "", "resolved": False, "confidence": 0.9,
            **change,
        }
        with pytest.raises(ValueError):
            desktop.dispatch(desktop.HubControl(), {
                "op": "incident_record_preview", "args": {"root": str(tmp_path), "incident": incident},
            })
        post.assert_not_called()


def test_incident_record_save_requires_confirmation():
    with patch.object(desktop, "checked_desktop_post", create=True) as post:
        with pytest.raises(ValueError, match="confirmation"):
            desktop.dispatch(desktop.HubControl(), {
                "op": "incident_record_save", "args": {"root": ".", "confirmed": False},
            })
        post.assert_not_called()


@pytest.mark.parametrize("status", ["", "unresolved", "resolved", "ignored"])
def test_incident_list_is_root_scoped_and_bounded(tmp_path, status):
    control = MagicMock()
    incidents = [
        {"incident_id": "open", "resolved": False},
        {"incident_id": "fixed", "resolved": True},
        {"incident_id": "ignored", "resolved": False, "ignored": True},
    ]
    with patch.object(desktop, "checked_post", return_value={"success": True, "incidents": incidents}) as post:
        result = desktop.dispatch(control, {"op": "incident_list", "args": {
            "root": str(tmp_path), "status": status, "limit": 25,
        }})
    expected = {
        "": ["open", "fixed", "ignored"],
        "unresolved": ["open", "ignored"],
        "resolved": ["fixed"],
        "ignored": ["ignored"],
    }[status]
    assert [row["incident_id"] for row in result["incidents"]] == expected
    assert "negative_knowledge" not in result
    post.assert_called_once_with(control, "/api/agent-state/incidents", {
        "root": str(tmp_path.resolve()), "action": "inventory", "limit": 25,
    })


def test_incident_find_does_not_send_mutation_fields(tmp_path):
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True, "incidents": []}) as post:
        desktop.dispatch(control, {"op": "incident_find", "args": {
            "root": str(tmp_path), "query": "prior failure", "limit": 50,
            "cause": "unused", "fix": "unused", "status": "ignored",
        }})
        post.assert_called_once_with(control, "/api/agent-state/incidents", {
            "root": str(tmp_path.resolve()), "action": "find", "query": "prior failure", "limit": 50,
        })


def test_incident_record_legacy_operation_is_removed():
    with pytest.raises(ValueError, match="Unsupported desktop operation"):
        desktop.dispatch(MagicMock(), {"op": "incident", "args": {}})


def test_model_configuration_view_uses_redacted_settings_endpoint():
    assert desktop.VIEWS["Model configuration"] == "/api/config"


def test_project_config_update_requires_confirmation_and_sends_revision(tmp_path):
    control = MagicMock()
    result = {"success": True, "changed": True, "revision": "a" * 64}
    with patch.object(desktop, "checked_post", return_value=result) as post:
        assert desktop.dispatch(control, {"op": "project_config_update", "args": {
            "root": str(tmp_path), "expected_revision": "missing",
            "patch": {"model_profile": "high", "skip_phases": ["rag"],
                      "custom_extensions": {"text": [".md"], "binary": []},
                      "file_limits": {"max_file_size_bytes": 1024},
                      "entry_points": ["src/main.py"], "pinned_context": ["docs/start.md"]}, "confirmed": True,
        }}) == result
    post.assert_called_once_with(control, "/api/project/config", {
        "root": str(tmp_path.resolve()), "expected_revision": "missing",
        "patch": {"model_profile": "high", "skip_phases": ["rag"],
                  "custom_extensions": {"text": [".md"], "binary": []},
                  "file_limits": {"max_file_size_bytes": 1024},
                  "entry_points": ["src/main.py"], "pinned_context": ["docs/start.md"]}, "confirmed": True,
    })

    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="Explicit confirmation required"):
            desktop.dispatch(control, {"op": "project_config_update", "args": {
                "root": str(tmp_path), "expected_revision": "missing",
                "patch": {"model_profile": "high"},
            }})
    post.assert_not_called()

    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="Invalid project config patch"):
            desktop.dispatch(control, {"op": "project_config_update", "args": {
                "root": str(tmp_path), "expected_revision": "missing",
                "patch": {"commands": {"test": "arbitrary command"}},
                "confirmed": True,
            }})
    post.assert_not_called()


def test_task_create_sends_canonical_goal_contract_and_requires_receipt(tmp_path):
    control = MagicMock()
    response = {"success": True, "task": {"task_id": "task_a", "status": "planned"}}
    with patch.object(desktop, "checked_post", return_value=response) as post:
        assert desktop.dispatch(control, {"op": "task_create", "args": {
            "root": str(tmp_path), "goal": "Goal", "criteria": "source_review: first\ntest: second",
            "description": "description", "scope": "branch", "risk": "critical",
            "constraints": "stay local", "non_goals": "unrelated work",
            "slo": '{"latency_ms": 100}', "confirmed": True,
        }}) == response
        post.assert_called_once_with(control, "/api/agent-state/tasks", {
            "root": str(tmp_path.resolve()), "action": "create", "contract": {
                "goal": "Goal", "acceptance_criteria": ["first", "second"],
                "description": "description", "scope": "branch", "risk_profile": "critical",
                "constraints": ["stay local"], "non_goals": ["unrelated work"],
                "slo_profile": {"latency_ms": 100, "verified_execution": {"version": 1, "units": {
                    "first": {"evidence_type": "source_review"}, "second": {"evidence_type": "test"}}}},
            },
        })


@pytest.mark.parametrize("invalid", [{"scope": "system"}, {"risk": "unknown"}, {"slo": "[]"},
    {"slo": "not JSON"}, {"constraints": []}, {"non_goals": 123}, {"confirmed": False}])
def test_task_create_invalid_contract_never_reaches_server(tmp_path, invalid):
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError):
            desktop.dispatch(MagicMock(), {"op": "task_create", "args": {
                "root": str(tmp_path), "goal": "Goal", "confirmed": True, **invalid,
            }})
        post.assert_not_called()


@pytest.mark.parametrize("task", [None, {"task_id": "wrong", "status": "waiting"},
    {"task_id": "task_a", "status": "completed"}])
def test_task_transition_requires_exact_task_and_target_status(tmp_path, task):
    with patch.object(desktop, "checked_post", return_value={"success": True, "task": task}):
        with pytest.raises(RuntimeError, match="not confirmed|unexpected status"):
            desktop.dispatch(MagicMock(), {"op": "task", "args": {
                "root": str(tmp_path), "id": "task_a", "action": "transition",
                "status": "waiting", "reason": "waiting for input", "confirmed": True,
            }})


@pytest.mark.parametrize(("op", "action", "route", "id_key"), [
    ("async_job", "status", "/api/async-jobs", "job_id"),
    ("async_job", "result", "/api/async-jobs", "job_id"),
    ("async_job", "cancel", "/api/async-jobs", "job_id"),
    ("work_order", "status", "/api/work-orders", "work_id"),
    ("work_order", "get", "/api/work-orders", "work_id"),
    ("work_order", "cancel", "/api/work-orders", "work_id"),
    ("work_order", "continue", "/api/work-orders", "work_id"),
])
def test_workflow_controls_use_exact_supported_lifecycle_routes(op, action, route, id_key):
    control = MagicMock()
    response = {"success": True, "state": "active"}
    args = {"id": "exact-work-id", "action": action, "confirmed": True}
    if action == "continue":
        args["answer"] = "provide missing detail"
    with patch.object(desktop, "checked_post", return_value=response) as post:
        assert desktop.dispatch(control, {"op": op, "args": args}) == response
    payload = {"action": action, id_key: "exact-work-id"}
    if action == "continue":
        payload["answer"] = "provide missing detail"
    post.assert_called_once_with(control, route, payload)


@pytest.mark.parametrize(("op", "action"), [
    ("async_job", "cancel"), ("work_order", "cancel"), ("work_order", "continue"),
])
def test_workflow_mutations_require_explicit_confirmation(op, action):
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="Explicit confirmation required"):
            desktop.dispatch(MagicMock(), {"op": op, "args": {
                "id": "exact-work-id", "action": action, "answer": "continue",
            }})
        post.assert_not_called()


def test_async_job_safe_retry_uses_selected_root_and_requires_confirmation(tmp_path):
    control = MagicMock()
    root = str(tmp_path.resolve())
    response = {"success": True, "job_id": "retry-job"}
    with patch.object(desktop, "checked_post", return_value=response) as post:
        assert desktop.dispatch(control, {"op": "async_job", "args": {
            "id": "failed-job", "action": "retry", "root": root, "confirmed": True,
        }}) == response
    post.assert_called_once_with(control, "/api/async-jobs", {
        "action": "retry", "job_id": "failed-job", "root": root, "confirmed": True,
    })
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="Explicit confirmation required"):
            desktop.dispatch(control, {"op": "async_job", "args": {
                "id": "failed-job", "action": "retry", "root": root,
            }})
        post.assert_not_called()


def test_work_order_inventory_uses_exact_root_and_page_contract(tmp_path):
    control = MagicMock()
    response = {"success": True, "work_orders": [], "has_more": False, "next_offset": None, "total": 0}
    with patch.object(desktop, "checked_post", return_value=response) as post:
        result = desktop.dispatch(control, {"op": "work_order", "args": {
            "action": "inventory", "root": str(tmp_path), "status": "queued",
            "limit": 25, "offset": 50, "sort": "updated_at", "descending": False,
        }})
    assert result == response
    post.assert_called_once_with(control, "/api/work-orders", {
        "action": "inventory", "root": str(tmp_path.resolve()), "status": "queued",
        "limit": 25, "offset": 50, "sort": "updated_at", "descending": False,
    })


def test_async_job_inventory_uses_exact_root_and_filter_contract(tmp_path):
    control = MagicMock()
    response = {"success": True, "async_jobs": [], "has_more": False, "next_offset": None, "total": 0}
    with patch.object(desktop, "checked_post", return_value=response) as post:
        result = desktop.dispatch(control, {"op": "async_job", "args": {
            "action": "inventory", "root": str(tmp_path), "state": "failed",
            "job_action": "reason", "since_seconds": 86400, "limit": 25,
            "offset": 50, "sort": "updated_at", "descending": False,
        }})
    assert result == response
    post.assert_called_once_with(control, "/api/async-jobs", {
        "action": "inventory", "root": str(tmp_path.resolve()), "state": "failed",
        "job_action": "reason", "since_seconds": 86400, "limit": 25,
        "offset": 50, "sort": "updated_at", "descending": False,
    })


def test_recovery_journal_inventory_uses_metadata_only_contract():
    control = MagicMock()
    response = {"success": True, "requests": [], "has_more": False, "next_offset": None, "total": 0}
    with patch.object(desktop, "checked_post", return_value=response) as post:
        result = desktop.dispatch(control, {"op": "recovery_journal_inventory", "args": {
            "state": "failed", "journal_action": "write", "since_seconds": 86400,
            "limit": 50, "offset": 25, "sort": "updated_at", "descending": False,
        }})
    assert result == response
    post.assert_called_once_with(control, "/api/recovery-journal", {
        "action": "inventory", "state": "failed", "journal_action": "write",
        "since_seconds": 86400, "limit": 50, "offset": 25,
        "sort": "updated_at", "descending": False,
    })


def test_task_contract_revision_uses_current_cas_revision_and_checks_response(tmp_path):
    control = MagicMock()
    updated = {"success": True, "task": {
        "task_id": "task_a", "status": "active", "checkpoint": {"state_data": {"contract_revision": 5}},
    }}
    with patch.object(desktop, "checked_post", return_value=updated) as post:
        assert desktop.dispatch(control, {"op": "task", "args": {
            "root": str(tmp_path), "id": "task_a", "action": "revise",
            "expected_revision": 4,
            "contract": {"goal": "Updated goal", "description": "Updated description",
                "acceptance_criteria": ["one", "two"], "scope": "repository",
                "risk_profile": "high", "non_goals": ["out of scope"],
                "constraints": ["stay local"], "slo_profile": {"max_runtime_seconds": 30}},
            "context": {"session_id": "session-2"},
            "reason": "requirements clarified", "confirmed": True,
        }}) == updated
    assert post.call_args_list == [
        call(control, "/api/agent-state/tasks", {
            "root": str(tmp_path.resolve()), "action": "revise", "task_id": "task_a",
            "contract": {"goal": "Updated goal", "description": "Updated description",
                "acceptance_criteria": ["one", "two"], "scope": "repository",
                "risk_profile": "high", "non_goals": ["out of scope"],
                "constraints": ["stay local"], "slo_profile": {"max_runtime_seconds": 30}},
            "context": {"session_id": "session-2"}, "reason": "requirements clarified",
            "expected_revision": 4,
        }),
    ]


def test_plan_metadata_patch_is_exact_and_does_not_claim_completion():
    assert desktop.plan_text_patch({
        "lifecycle": "paused", "default_target_ref": "", "accountable_role": "reviewer",
    }, task=False) == {"lifecycle": "paused", "default_target_ref": None, "accountable_role": "reviewer"}
    for field, value in (("lifecycle", "completed"), ("lifecycle", "archived"),
                         ("default_target_ref", "master"), ("accountable_role", "")):
        with pytest.raises(ValueError):
            desktop.plan_text_patch({field: value}, task=False)


def test_task_dependency_patch_is_exact_and_bounded():
    dependency = {"plan_id": "plan_1", "task_id": "task_2"}
    assert desktop.plan_text_patch({
        "depends_on_json": json.dumps([dependency]), "kind": "analysis",
        "work_phase": "verification", "order": "42",
    }, task=True) == {"depends_on": [dependency], "kind": "analysis",
                      "work_phase": "verification", "order": 42}
    assert desktop.plan_text_patch({"depends_on_json": "[]"}, task=True) == {"depends_on": []}
    for value in (None, "{}", "[1]", json.dumps([dependency, dependency]),
                  json.dumps([{"plan_id": "other", "task_id": "task_2"}]),
                  json.dumps([{**dependency, "unexpected": True}]), "a" * 50001):
        with pytest.raises(ValueError):
            desktop.plan_text_patch({"depends_on_json": value}, task=True)
    for field, value in (("kind", "unknown"), ("work_phase", "done"), ("order", "-1"),
                         ("order", "1000000001"), ("accountable_role", "")):
        with pytest.raises(ValueError):
            desktop.plan_text_patch({field: value}, task=True)


def test_plan_binding_uses_exact_persisted_session_and_revision(tmp_path):
    args = {"root": str(tmp_path), "id": "plan_1", "task_id": "task_card",
            "execution_id": "task_execution", "revision": "reviewed-rev", "confirmed": True}
    root = str(tmp_path.resolve())
    task = {"success": True, "task": {"task_id": "task_execution", "context": {"session_id": "session-1"}}}
    receipt = {"success": True, "task_id": "task_execution", "plan_id": "plan_1",
               "plan_task_id": "task_card", "session_id": "session-1", "file_revision": "next-rev"}
    with patch.object(desktop, "checked_post", side_effect=[task, receipt]) as post:
        assert desktop.dispatch(MagicMock(), {"op": "plan_bind_task", "args": args}) == receipt
        assert post.call_args_list[0].args[1:] == (
            "/api/agent-state/tasks", {"root": root, "action": "get", "task_id": "task_execution"})
        assert post.call_args_list[1].args[1:] == (
            "/api/coord/plan_bind_task", {"root": root, "task_id": "task_execution", "plan_id": "plan_1",
                                         "plan_task_id": "task_card", "expected_revision": "reviewed-rev",
                                         "session_id": "session-1"})
    with patch.object(desktop, "checked_post", return_value={"success": True, "task": {
        "task_id": "task_execution", "context": {"session_id": ""}}}) as post:
        with pytest.raises(ValueError, match="persisted session"):
            desktop.dispatch(MagicMock(), {"op": "plan_bind_task", "args": args})
        assert post.call_count == 1
    with patch.object(desktop, "checked_post", side_effect=[task, {**receipt, "task_id": "other"}]):
        with pytest.raises(RuntimeError, match="receipt incomplete"):
            desktop.dispatch(MagicMock(), {"op": "plan_bind_task", "args": args})


@pytest.mark.parametrize("session", [None, 1, " padded", "bad\x00id", "x" * 201])
def test_task_create_rejects_invalid_session_before_transport(tmp_path, session):
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="session ID"):
            desktop.dispatch(MagicMock(), {"op": "task_create", "args": {
                "root": str(tmp_path), "goal": "Task", "session_id": session, "confirmed": True}})
        post.assert_not_called()


@pytest.mark.parametrize("name", ["", "https://example.com/model", "../model", "/local/model", "a//b", "model:", "a b"])
def test_model_management_rejects_invalid_identifier_before_transport(name):
    control = MagicMock()
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError):
            desktop.dispatch(control, {"op": "model_manage", "args": {
                "action": "pull", "model": name, "confirmed": True}})
        control.read.assert_not_called()
        post.assert_not_called()


def test_model_pull_requires_confirmation_enabled_backend_and_exact_receipt():
    control = MagicMock()
    args = {"action": "pull", "model": "qwen:7b", "confirmed": True}
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="confirmation"):
            desktop.dispatch(control, {"op": "model_manage", "args": {**args, "confirmed": False}})
        control.read.return_value = {"config": {"ollama": {"enabled": False}}}
        with pytest.raises(RuntimeError, match="disabled"):
            desktop.dispatch(control, {"op": "model_manage", "args": args})
        post.assert_not_called()
        control.read.return_value = {"config": {"ollama": {"enabled": True}}}
        post.return_value = {"success": True, "pulled": "qwen:7b"}
        assert desktop.dispatch(control, {"op": "model_manage", "args": args}) == post.return_value
        post.assert_called_once_with(control, "/api/models/manage",
                                     {"action": "pull", "model": "qwen:7b"}, timeout=630.0)
        post.return_value = {"success": True, "pulled": "other"}
        with pytest.raises(RuntimeError, match="receipt incomplete"):
            desktop.dispatch(control, {"op": "model_manage", "args": args})


@pytest.mark.parametrize("rows,known", [
    ([{"name": "qwen:7b-large", "running": False}], True),
    ([{"name": "qwen:7b", "running": True}], True),
    ([{"name": "qwen:7b", "running": None}], False),
    ([{"name": "qwen:7b", "running": False}], False),
    ([{"name": "qwen:7b", "running": False}] * 2, True),
])
def test_model_delete_fails_closed_on_missing_ambiguous_or_resident_model(rows, known):
    control = MagicMock()
    control.read.side_effect = [{"config": {"ollama": {"enabled": True}}},
                               {"models": rows, "running_status_available": known}]
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(RuntimeError, match="verified non-resident"):
            desktop.dispatch(control, {"op": "model_manage", "args": {
                "action": "delete", "model": "qwen:7b", "confirmed": True}})
        post.assert_not_called()


def test_model_delete_checks_fresh_exact_inventory_and_receipt():
    control = MagicMock()
    control.read.side_effect = [{"config": {"ollama": {"enabled": True}}},
                               {"models": [{"name": "qwen:7b", "running": False}],
                                "running_status_available": True}]
    with patch.object(desktop, "checked_post", return_value={"success": True, "deleted": "qwen:7b"}) as post:
        result = desktop.dispatch(control, {"op": "model_manage", "args": {
            "action": "delete", "model": "qwen:7b", "confirmed": True}})
        assert result["deleted"] == "qwen:7b"
        post.assert_called_once_with(control, "/api/models/manage",
                                     {"action": "delete", "model": "qwen:7b"}, timeout=30.0)


def test_hardware_benchmark_requires_confirmation_and_bounded_inputs():
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.return_value = {"success": True}
    args = {"model": "qwen:7b", "prompt": "def add(a, b):", "num_tokens": 40,
            "context_tokens": 8192, "confirmed": True}
    with pytest.raises(ValueError, match="confirmation"):
        desktop.dispatch(control, {"op": "benchmark_run", "args": {**args, "confirmed": False}})
    with pytest.raises(ValueError, match="context_tokens"):
        desktop.dispatch(control, {"op": "benchmark_run", "args": {**args, "context_tokens": 2048}})
    control._client.assert_not_called()
    result = desktop.dispatch(control, {"op": "benchmark_run", "args": args})
    assert result["success"] is True
    client.post.assert_called_once_with("/api/benchmark/run", {
        "model": "qwen:7b", "prompt": "def add(a, b):", "num_tokens": 40,
        "context_tokens": 8192,
    }, timeout=900.0)


@pytest.mark.parametrize("operation,args,route,payload,timeout", [
    ("eval_suite", {"suite_name": "default", "model": "qwen:7b"},
     "/api/task/eval_suite", {"suite_name": "default", "model": "qwen:7b"}, 900.0),
    ("prompt_eval", {"template": "Hello {name}", "variables_json": '{"name":"Ada"}'},
     "/api/task/prompt_eval", {"template": "Hello {name}", "variables": {"name": "Ada"}}, 60.0),
    ("eval_drift", {"suite_name": "default"},
     "/api/task/eval_drift", {"suite_name": "default"}, 900.0),
])
def test_evaluation_operations_are_explicit_and_use_canonical_routes(operation, args, route, payload, timeout):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.return_value = {"success": True}
    with pytest.raises(ValueError, match="confirmation"):
        desktop.dispatch(control, {"op": operation, "args": {**args, "confirmed": False}})
    control._client.assert_not_called()
    assert desktop.dispatch(control, {"op": operation, "args": {**args, "confirmed": True}}) == {"success": True}
    client.post.assert_called_once_with(route, payload, timeout=timeout)


@pytest.mark.parametrize("variables", ["[]", '{"nested": {}}', '{"value": NaN}'])
def test_prompt_evaluation_rejects_non_scalar_variables_before_transport(variables):
    control = MagicMock()
    with pytest.raises(ValueError, match="variables"):
        desktop.dispatch(control, {"op": "prompt_eval", "args": {
            "template": "Hello", "variables_json": variables, "confirmed": True,
        }})
    control._client.assert_not_called()


def test_evaluation_report_is_explicit_and_bounded():
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        for days in (True, 0, 366, "30"):
            with pytest.raises(ValueError, match="days"):
                desktop.dispatch(control, {"op": "evaluation_report", "args": {"days": days}})
        post.assert_not_called()
        assert desktop.dispatch(control, {"op": "evaluation_report", "args": {"days": 30}}) == {"success": True}
    post.assert_called_once_with(control, "/api/evaluation", {"action": "report", "days": 30})


def test_evaluation_record_requires_exact_confirmed_receipt():
    control = MagicMock()
    args = {"task_id": "task-123", "cohort": "hub_on", "quality_pass": True,
            "test_pass": False, "duration_ms": 250, "confirmed": True}
    with patch.object(desktop, "checked_post", return_value={
        "success": True, "task_id": "task-123", "cohort": "hub_on",
    }) as post:
        with pytest.raises(ValueError, match="confirmation"):
            desktop.dispatch(control, {"op": "evaluation_record", "args": {**args, "confirmed": False}})
        post.assert_not_called()
        result = desktop.dispatch(control, {"op": "evaluation_record", "args": args})
    assert result["success"] is True
    post.assert_called_once_with(control, "/api/evaluation", {
        "action": "record", "task_id": "task-123", "cohort": "hub_on",
        "quality_pass": True, "test_pass": False, "duration_ms": 250,
    })


def _instruction_fixture(tmp_path):
    from local_ai_hub.caveman_instructions import stage_instruction

    root = tmp_path / "repository"
    root.mkdir()
    source = root / "AGENTS.md"
    original = "# Rules\nValidate before committing. Validate before committing.\n"
    candidate = "# Rules\nValidate before committing.\n"
    source.write_bytes(original.encode("utf-8"))
    state = tmp_path / "state"
    stage = state / "caveman-staging"
    staged = stage_instruction(source, stage, lambda _text: candidate,
                               lambda _a, _b: {"equivalent": True, "missing": [],
                                               "weakened": [], "changed": [], "uncertain": []})
    assert staged.candidate is not None
    return root, source, state, staged, original, candidate


def test_instruction_manifest_review_apply_restore_is_exact_and_no_inference(tmp_path):
    from local_ai_hub import caveman_instructions
    root, source, state, staged, original, candidate = _instruction_fixture(tmp_path)
    assert staged.candidate is not None
    manifest = staged.candidate.parent / "manifest.json"
    control = MagicMock()
    args = {"root": str(root), "manifest": str(manifest)}
    with patch("local_ai_hub.config.load_config", return_value={"server": {"state_dir": str(state)}}), \
         patch.object(caveman_instructions, "compress_with_caveman") as compress, \
         patch.object(caveman_instructions, "review_instruction_semantics") as review:
        inspected = desktop.dispatch(control, {"op": "instruction_manifest", "args": args})
        assert inspected["original"] == original and inspected["candidate"] == candidate
        assert inspected["status"] == "staged"
        digest = inspected["manifest_sha256"]
        assert source.read_bytes() == original.encode("utf-8")
        with pytest.raises(ValueError, match="confirmation"):
            desktop.dispatch(control, {"op": "instruction_manifest", "args": {**args, "action": "apply"}})
        with pytest.raises(ValueError, match="digest changed"):
            desktop.dispatch(control, {"op": "instruction_manifest", "args": {
                **args, "action": "apply", "manifest_sha256": "0" * 64, "confirmed": True}})
        applied = desktop.dispatch(control, {"op": "instruction_manifest", "args": {
            **args, "action": "apply", "manifest_sha256": digest, "confirmed": True}})
        assert applied["status"] == "applied" and source.read_bytes() == candidate.encode("utf-8")
        assert "candidate" not in applied
        restored = desktop.dispatch(control, {"op": "instruction_manifest", "args": {
            **args, "action": "restore", "manifest_sha256": digest, "confirmed": True}})
        assert restored["status"] == "staged" and source.read_bytes() == original.encode("utf-8")
        compress.assert_not_called()
        review.assert_not_called()
        control._client.assert_not_called()


def test_instruction_manifest_uses_explicit_staging_directory(tmp_path):
    from local_ai_hub.caveman_instructions import stage_instruction

    root, source, state, _staged, _original, _candidate = _instruction_fixture(tmp_path)
    stage = tmp_path / "custom-stage"
    stage.mkdir()
    staged = stage_instruction(
        source, stage, lambda _text: "# Rules\nValidate before committing.\n",
        lambda _a, _b: {"equivalent": True, "missing": [], "weakened": [], "changed": [], "uncertain": []},
    )
    assert staged.candidate is not None
    control = MagicMock()
    with patch("local_ai_hub.config.load_config", return_value={"server": {"state_dir": str(state)}}):
        result = desktop.dispatch(control, {"op": "instruction_manifest", "args": {
            "root": str(root), "manifest": str(staged.candidate.parent / "manifest.json"),
            "staging_dir": str(stage),
        }})
        assert result["status"] == "staged"
        with pytest.raises(ValueError, match="existing staging directory"):
            desktop.dispatch(control, {"op": "instruction_manifest", "args": {
                "root": str(root), "manifest": str(staged.candidate.parent / "manifest.json"),
                "staging_dir": str(tmp_path / "missing-stage"),
            }})


def test_instruction_manifest_rejects_foreign_scope_and_modified_candidate(tmp_path):
    from local_ai_hub.caveman_instructions import reviewed_instruction_manifest
    root, source, state, staged, original, _candidate = _instruction_fixture(tmp_path)
    assert staged.candidate is not None
    manifest = staged.candidate.parent / "manifest.json"
    stage = state / "caveman-staging"
    inspected = reviewed_instruction_manifest(manifest, repository_root=root, stage_root=stage)
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    with pytest.raises(ValueError, match="authorized repository"):
        reviewed_instruction_manifest(manifest, repository_root=foreign, stage_root=stage)
    source.write_bytes(b"Edited by another process")
    changed = reviewed_instruction_manifest(manifest, repository_root=root, stage_root=stage)
    assert changed["status"] == "source_changed"
    with pytest.raises(ValueError, match="source changed"):
        reviewed_instruction_manifest(manifest, repository_root=root, stage_root=stage,
                                      action="apply", expected_digest=inspected["manifest_sha256"])
    source.write_bytes(original.encode("utf-8"))
    staged.candidate.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="contents changed"):
        reviewed_instruction_manifest(manifest, repository_root=root, stage_root=stage)
    assert source.read_bytes() == original.encode("utf-8")


def _encoded_image(format_name="PNG", size=(1, 1), color=(255, 0, 0)):
    from io import BytesIO
    from PIL import Image

    output = BytesIO()
    Image.new("RGB", size, color).save(output, format=format_name)
    return output.getvalue()


def _png_with_declared_dimensions(width, height):
    import struct
    import zlib

    raw = bytearray(_encoded_image())
    raw[16:24] = struct.pack(">II", width, height)
    raw[29:33] = struct.pack(">I", zlib.crc32(raw[12:29]) & 0xFFFFFFFF)
    return bytes(raw)


def test_local_vision_preview_is_bounded_and_never_uses_transport(tmp_path):
    import hashlib

    image = tmp_path / "example.png"
    raw = _encoded_image(size=(640, 320), color=(0, 0, 255))
    image.write_bytes(raw)
    control = MagicMock()
    receipt = desktop.dispatch(control, {"op": "vision_inspect", "args": {
        "file": str(image), "local_preview": True,
    }})
    preview = receipt["local_preview"]
    assert receipt["image_sha256"] == hashlib.sha256(raw).hexdigest()
    assert (preview["width"], preview["height"]) == (256, 128)
    assert bytes.fromhex(preview["rgba"]) == bytes((0, 0, 255, 255)) * (256 * 128)
    control._client.assert_not_called()


def test_vision_inspection_is_local_and_binds_exact_uploaded_bytes(tmp_path):
    import hashlib
    import base64

    image = tmp_path / "image.png"
    raw = _encoded_image()
    image.write_bytes(raw)
    control = MagicMock()
    args = {"file": str(image), "prompt": "Describe"}
    with patch.object(desktop, "checked_post") as post:
        receipt = desktop.dispatch(control, {"op": "vision_inspect", "args": args})
        assert receipt == {"success": True, "file": str(image),
                           "image_sha256": hashlib.sha256(raw).hexdigest(),
                           "mime": "image/png", "size_bytes": len(raw),
                           "width": 1, "height": 1}
        post.assert_not_called()
        with pytest.raises(ValueError, match="confirmation"):
            desktop.dispatch(control, {"op": "vision_review", "args": {
                **args, "image_sha256": receipt["image_sha256"]}})
        with pytest.raises(ValueError, match="not inspected"):
            desktop.dispatch(control, {"op": "vision_review", "args": {
                **args, "confirmed": True}})
        image.write_bytes(_encoded_image(color=(0, 0, 255)))
        with pytest.raises(ValueError, match="Image changed"):
            desktop.dispatch(control, {"op": "vision_review", "args": {
                **args, "image_sha256": receipt["image_sha256"], "confirmed": True}})
        post.assert_not_called()
        image.write_bytes(raw)
        desktop.dispatch(control, {"op": "vision_review", "args": {
            **args, "image_sha256": receipt["image_sha256"], "confirmed": True}})
        post.assert_called_once_with(control, "/api/task/vision", {
            "prompt": "Describe", "source": "upload",
            "image": "data:image/png;base64," + base64.b64encode(raw).decode("ascii")}, timeout=360.0)


def test_vision_capture_list_uses_authenticated_bounded_server_cursor():
    cursor = {"created_at": 1234, "artifact_id": "art_" + "a" * 24}
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True, "artifacts": [],
                                                               "next_cursor": None}) as post:
        result = desktop.dispatch(control, {"op": "vision_artifact_list", "args": {"cursor": cursor}})
    assert result["success"] is True
    post.assert_called_once_with(control, "/api/artifact/list", {
        "kind": "frontend-review-bundle", "limit": 20, "cursor": cursor})


@pytest.mark.parametrize("cursor", [
    {"created_at": True, "artifact_id": "art_" + "a" * 24},
    {"created_at": 1, "artifact_id": "arbitrary"},
    {"created_at": 1, "artifact_id": "art_" + "A" * 24},
    {"created_at": 1, "artifact_id": "art_" + "a" * 24, "extra": 1},
])
def test_vision_capture_list_rejects_malformed_server_cursor(cursor):
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="cursor"):
            desktop.dispatch(MagicMock(), {"op": "vision_artifact_list", "args": {"cursor": cursor}})
        post.assert_not_called()


def test_vision_bundle_review_requires_ready_exact_artifact_and_confirmation():
    control = MagicMock()
    args = {"artifact_id": "art_" + "b" * 24, "kind": "frontend-review-bundle",
            "review_ready": True, "prompt": "Review selected page", "confirmed": True}
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        assert desktop.dispatch(control, {"op": "vision_bundle_review", "args": args}) == {"success": True}
    post.assert_called_once_with(control, "/api/task/vision", {
        "bundle_artifact_id": args["artifact_id"], "prompt": args["prompt"]}, timeout=360.0)
    for changed in ({"confirmed": False}, {"review_ready": False}, {"kind": "other"},
                    {"artifact_id": "user-input"}):
        with patch.object(desktop, "checked_post") as post:
            with pytest.raises(ValueError):
                desktop.dispatch(control, {"op": "vision_bundle_review", "args": {**args, **changed}})
            post.assert_not_called()


def test_vision_inspection_rejects_empty_unsupported_and_magic_only_images(tmp_path):
    invalid_images = {
        "empty.png": b"",
        "fake.png": b"\x89PNG\r\n\x1a\nnot a PNG",
        "animated.gif": _encoded_image("GIF"),
    }
    with patch.object(desktop, "checked_post") as post:
        for name, raw in invalid_images.items():
            image = tmp_path / name
            image.write_bytes(raw)
            with pytest.raises(ValueError, match="valid PNG, JPEG or WebP"):
                desktop.dispatch(MagicMock(), {"op": "vision_inspect", "args": {"file": str(image)}})
        post.assert_not_called()


def test_vision_inspection_rejects_corrupt_and_oversized_images(tmp_path):
    corrupt = tmp_path / "truncated.png"
    corrupt.write_bytes(_encoded_image()[:-8])
    oversized = tmp_path / "oversized.png"
    oversized.write_bytes(_png_with_declared_dimensions(5000, 4000))
    with patch.object(desktop, "checked_post") as post:
        for image in (corrupt, oversized):
            with pytest.raises(ValueError):
                desktop.dispatch(MagicMock(), {"op": "vision_inspect", "args": {"file": str(image)}})
        post.assert_not_called()


def test_vision_inspection_accepts_decodable_jpeg(tmp_path):
    image = tmp_path / "image.jpg"
    image.write_bytes(_encoded_image("JPEG", size=(2, 3)))
    result = desktop.dispatch(MagicMock(), {"op": "vision_inspect", "args": {"file": str(image)}})
    assert result["mime"] == "image/jpeg"
    assert (result["width"], result["height"]) == (2, 3)


def test_vision_inspection_rejects_large_file_without_contacting_hub(tmp_path):
    image = tmp_path / "large.png"
    with image.open("wb") as target:
        target.truncate(8 * 1024 * 1024 + 1)
    with patch.object(desktop, "checked_post") as post:
        with pytest.raises(ValueError, match="8 MiB"):
            desktop.dispatch(MagicMock(), {"op": "vision_inspect", "args": {"file": str(image)}})
        post.assert_not_called()


def test_commit_reconcile_requires_explicit_confirmation_and_uses_scoped_operation(tmp_path):
    root = str(tmp_path.resolve())
    control = MagicMock()
    with pytest.raises(ValueError, match="Explicit confirmation required"):
        desktop.change_transaction(control, {"action": "commit-reconcile", "root": root})

    with (
        patch("local_ai_hub.config.load_config", return_value={}),
        patch("local_ai_hub.repository_scope.authorized_repository_root", return_value=root),
        patch("local_ai_hub.state_paths.configured_state_dir", return_value=tmp_path),
        patch("local_ai_hub.change_commit_journal.CommitJournal") as journal,
    ):
        journal.return_value.reconcile_published.return_value = {"success": True, "journal_reconciled": True}
        result = desktop.change_transaction(control, {
            "action": "commit-reconcile", "root": root,
            "operation_id": "a" * 32, "confirmed": True,
        })

    assert result["journal_reconciled"] is True
    journal.return_value.reconcile_published.assert_called_once_with(root, "a" * 32)

@pytest.mark.parametrize("path", ["/", "/dashboard", "/dashboard/", "/favicon.ico"])
def test_removed_http_pages_return_not_found(path):
    from local_ai_hub.http_api_get import HttpGetMixin
    handler = MagicMock()
    handler.path = path
    handler._reject_identity_fields.return_value = True
    HttpGetMixin.do_GET(handler)
    handler._send.assert_called_once_with(
        404, {"success": False, "error": "Route not found."}
    )

def test_native_setting_rejects_retired_web_flags():
    control = MagicMock()
    with pytest.raises(ValueError, match="unsupported"):
        desktop.dispatch(control, {"op": "setting", "args": {
            "key": "features.dashboard", "value": True, "confirmed": True}})
    control._client.assert_not_called()

def test_quick_changes_reads_names_and_states_only(tmp_path):
    import subprocess

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init")
    tracked = tmp_path / "space name.txt"
    tracked.write_text("staged content")
    git("add", "--", tracked.name)
    tracked.write_text("private worktree content")
    (tmp_path / "příloha.md").write_text("private text")
    args = {"root": str(tmp_path), "mode": "quick"}
    control = desktop.HubControl()
    with patch("local_ai_hub.repository_scope.authorized_repository_root", return_value=tmp_path) as authorize:
        result = desktop.dispatch(control, {"op": "change_plan", "args": args})
        authorize.assert_called_once()
    assert result["total_files"] == 2 and result["quick_status"] and not result["truncated"]
    assert {row["path"]: row["status"] for row in result["clusters"][0]["changes"]} == {
        "space name.txt": "AM", "příloha.md": "??",
    }
    assert "private" not in repr(result) and "observed_change_set_id" not in result
    with pytest.raises(ValueError, match="unscoped"):
        desktop.dispatch(control, {"op": "change_plan", "args": dict(args, path="sub")})


def test_change_plan_bridge_is_read_only_and_scoped(tmp_path):
    control = MagicMock()
    with patch.object(desktop, "checked_post", return_value={"success": True}) as post:
        desktop.dispatch(control, {"op": "change_plan", "args": {
            "root": str(tmp_path), "mode": "summary", "offset": 4,
            "expected_revision": "abc",
        }})
        assert post.call_args.args == (
            control, "/api/repo/split_changes",
            {"root": str(tmp_path.resolve()), "mode": "summary", "offset": 4,
             "limit": 4, "expected_revision": "abc"},
        )
        assert post.call_args.kwargs["cancel_on_disconnect"] is True
        with pytest.raises(ValueError):
            desktop.dispatch(control, {"op": "change_plan", "args": {
                "root": str(tmp_path), "mode": "apply",
            }})

def test_change_transaction_rejects_unconfirmed_or_unknown_actions(tmp_path):
    control = MagicMock()
    for action in ("stage-apply", "commit-staged", "annotate", "sequence-apply", "sequence-verify", "arbitrary-command"):
        with pytest.raises(ValueError):
            desktop.dispatch(control, {"op": "change_transaction", "args": {
                "action": action, "root": str(tmp_path), "confirmed": False,
            }})

def test_local_stage_preview_bridge(tmp_path):
    control = MagicMock()
    with patch("local_ai_hub.config.load_config", return_value={}), \
         patch("local_ai_hub.deterministic.DeterministicEngine"), \
         patch("local_ai_hub.leases.ScopeLeaseStore"), \
         patch("local_ai_hub.state_paths.configured_state_dir", return_value=tmp_path / "state"), \
         patch("local_ai_hub.change_stage_execution.stage_selection", return_value={"success": True}) as stage:
        result = desktop.dispatch(control, {"op": "change_transaction", "args": {
            "action": "stage-preview", "root": str(tmp_path), "paths": ["a.py"],
            "expected_revision": "a" * 64,
        }})
        assert result["success"]
        assert stage.call_args.kwargs["apply"] is False
        assert stage.call_args.kwargs["paths"] == ["a.py"]

def test_desktop_sequence_requires_existing_receipts_and_exact_preview(tmp_path):
    control = MagicMock()
    common = {"root": str(tmp_path), "paths": ["a.py"], "expected_revision": "a" * 64,
              "expected_tree": "b" * 40, "sequence": [{"paths": ["a.py"], "message": "fix: a"}]}
    with patch("local_ai_hub.config.load_config", return_value={}), \
         patch("local_ai_hub.deterministic.DeterministicEngine"), \
         patch("local_ai_hub.leases.ScopeLeaseStore"), \
         patch("local_ai_hub.state_paths.configured_state_dir", return_value=tmp_path / "state"), \
         patch("local_ai_hub.change_commit_journal.CommitJournal"), \
         patch("local_ai_hub.change_commit_execution.execute_staged_commit", return_value={"success": True}) as execute:
        desktop.change_transaction(control, {**common, "action": "sequence-preview"})
        assert execute.call_args.kwargs["preview_only"] is True
        assert execute.call_args.kwargs["approved"] is False
        execute.reset_mock()
        with pytest.raises(ValueError, match="receipts"):
            desktop.change_transaction(control, {**common, "action": "sequence-apply", "confirmed": True})
        execute.assert_not_called()
        manifest = {"environment_id": "c" * 64, "commands": [["/trusted/python", "-m", "pytest"]]}
        desktop.change_transaction(control, {**common, "action": "sequence-apply", "confirmed": True,
                                             "preview_digest": "d" * 64, "verification_manifest": manifest})
        assert execute.call_args.kwargs["verification_manifest"] == manifest
        assert execute.call_args.kwargs["preview_digest"] == "d" * 64
        assert execute.call_args.kwargs["approved"] is True

def test_desktop_annotation_reobserves_exact_root(tmp_path):
    control = MagicMock()
    record = {"atom_ids": ["a" * 64], "actor": "operator", "task_id": "task", "status": "reviewed"}
    with patch("local_ai_hub.config.load_config", return_value={}), \
         patch("local_ai_hub.deterministic.DeterministicEngine") as engine, \
         patch("local_ai_hub.state_paths.configured_state_dir", return_value=tmp_path / "state"), \
         patch("local_ai_hub.change_ledger.ChangeLedger") as ledger:
        desktop.change_transaction(control, {"root": str(tmp_path), "action": "annotate",
                                             "expected_revision": "b" * 64, "record": record, "confirmed": True})
        engine.return_value.split_changes.assert_called_once_with(str(tmp_path.resolve()), None)
        ledger.return_value.annotate.assert_called_once_with(engine.return_value.split_changes.return_value,
                                                             expected_revision="b" * 64, record=record)

def test_desktop_sequence_suggestion_does_not_invoke_mutation(tmp_path):
    control = MagicMock()
    with patch("local_ai_hub.config.load_config", return_value={}), \
         patch("local_ai_hub.deterministic.DeterministicEngine") as engine, \
         patch("local_ai_hub.state_paths.configured_state_dir", return_value=tmp_path / "state"), \
         patch("local_ai_hub.change_commit_sequence.suggest_sequence", return_value={"success": True}) as suggest, \
         patch("local_ai_hub.change_commit_execution.execute_staged_commit") as execute:
        result = desktop.dispatch(control, {"op": "change_transaction", "args": {
            "root": str(tmp_path), "action": "sequence-suggest",
        }})
        assert result["success"]
        engine.return_value.split_changes.assert_called_once_with(str(tmp_path.resolve()), None)
        suggest.assert_called_once_with(engine.return_value.split_changes.return_value, None)
        execute.assert_not_called()

def test_desktop_verification_only_executes_configured_policy_after_exact_preview(tmp_path):
    control = MagicMock()
    common = {"root": str(tmp_path), "paths": ["a.py"], "expected_revision": "a" * 64,
              "expected_tree": "b" * 40, "sequence": [{"paths": ["a.py"], "message": "fix: a"}],
              "preview_digest": "d" * 64, "verification_manifest": {"environment_id": "c" * 64,
              "commands": [["/trusted/python", "-m", "pytest"]]}}
    preview = {"success": True, "preview_digest": "d" * 64}
    with patch("local_ai_hub.config.load_config", return_value={}), \
         patch("local_ai_hub.deterministic.DeterministicEngine"), \
         patch("local_ai_hub.leases.ScopeLeaseStore"), \
         patch("local_ai_hub.state_paths.configured_state_dir", return_value=tmp_path / "state"), \
         patch("local_ai_hub.change_commit_journal.CommitJournal"), \
         patch("local_ai_hub.change_commit_execution.execute_staged_commit", return_value=preview) as execute, \
         patch("local_ai_hub.change_tree_verification.commit_policy", return_value={"required": False}) as policy, \
         patch("local_ai_hub.change_tree_verification.verify_sequence", return_value={"success": True}) as verify, \
         patch("local_ai_hub.change_tree_verification.sequence_receipt_status", return_value={"success": True}) as status:
        with pytest.raises(ValueError, match="confirmation"):
            desktop.change_transaction(control, {**common, "action": "sequence-verify-policy"})
        execute.assert_not_called()
        with pytest.raises(ValueError, match="configured git_commit"):
            desktop.change_transaction(control, {**common, "action": "sequence-verify-policy", "confirmed": True})
        verify.assert_not_called()
        policy.return_value = {"required": True}
        with pytest.raises(ValueError, match="reviewed preview"):
            desktop.change_transaction(control, {**common, "action": "sequence-verify-policy",
                                                  "confirmed": True, "preview_digest": "e" * 64})
        verify.assert_not_called()
        assert desktop.change_transaction(control, {**common, "action": "sequence-status"})["success"]
        status.assert_called_once()
        verify.assert_not_called()
        assert desktop.change_transaction(control, {**common, "action": "sequence-verify-policy",
                                                     "confirmed": True})["success"]
        verify.assert_called_once()
        assert execute.call_args.kwargs["preview_only"] is True
        assert execute.call_args.kwargs["approved"] is False

def test_desktop_policy_template_is_read_only_and_root_scoped(tmp_path):
    control = MagicMock()
    with patch("local_ai_hub.config.load_config", return_value={}), \
         patch("local_ai_hub.state_paths.configured_state_dir", return_value=tmp_path / "state"), \
         patch("local_ai_hub.change_tree_verification.verification_manifest_template",
               return_value={"success": True, "commands_executed": False}) as template, \
         patch("local_ai_hub.change_commit_execution.execute_staged_commit") as execute:
        result = desktop.change_transaction(control, {"action": "verification-policy", "root": str(tmp_path)})
        assert result["success"] and not result["commands_executed"]
        template.assert_called_once_with(str(tmp_path.resolve()))
        execute.assert_not_called()

def test_desktop_task_create_builds_typed_verified_execution_contract(tmp_path):
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.post.return_value = {"success": True, "task": {"task_id": "task_verified", "status": "planned"}}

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
    client.post.return_value = {"success": True, "task": {"task_id": "task_session", "status": "planned", "context": {"session_id": "session-123"}}}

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

@pytest.mark.parametrize("scope,session_id", [("session", ""), ("session", " invalid")])
def test_desktop_task_create_rejects_missing_or_malformed_session_binding(scope, session_id, tmp_path):
    control = MagicMock()
    with pytest.raises(ValueError, match="session"):
        desktop.dispatch(control, {"op": "task_create", "args": {
            "root": str(tmp_path), "goal": "Review this session",
            "criteria": "source_review: review the change", "scope": scope,
            "session_id": session_id, "confirmed": True,
        }})
    control._client.assert_not_called()

@pytest.mark.parametrize("view", [
    "Overview", "Requests", "Active requests", "Async jobs", "Work orders",
    "Laya", "Commands", "Models & search", "Runtime health",
])
def test_status_views_use_canonical_process_scope(view):
    expected = "/api/live/status?scope=process" if view == "Commands" else "/api/live/status?light=1&scope=process"
    assert desktop.VIEWS[view] == expected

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

def test_trace_index_read_passes_and_encodes_page_offset():
    control = MagicMock()
    desktop.dispatch(control, {"op": "read", "args": {"view": "Trace index", "offset": 200}})
    control.read.assert_called_once_with("Trace index", "", "process", after=0, offset=200)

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
            "key": "features.coord", "value": True, "confirmed": True, "expected_revision": "a" * 64}})
        post.assert_called_once_with(control, "/api/config/update", {
            "action": "update", "settings": {"features.coord": True}, "expected_revision": "a" * 64})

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
            "action": "history", "root": str(tmp_path.resolve()), "task_id": "task-1", "offset": 0, "limit": 12,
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
            "action": "history", "root": str(tmp_path.resolve()), "task_id": "task-1", "offset": 12, "limit": 12,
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
    assert client.post.call_args_list[2] == call("/api/agent-state/verification", {
        "action": "history", "root": str(tmp_path.resolve()), "task_id": "task-critic",
        "offset": 0, "limit": 12,
    }, timeout=30.0)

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



def test_structural_route_project_config_read_is_scoped_and_keeps_settings(tmp_path):
    root=str(tmp_path.resolve());control=MagicMock()
    control.read.return_value={"dependency_status":{"accelerators":{"degraded":False}},
        "accelerators":{"openvino":{"available":True,"devices":["NPU.0","GPU.0","CPU","AUTO","CUDA","npu.0"]}}}
    config={"success":True,"root":root,"settings":{"model_profile":"high"},"config_revision":"missing"}
    old={"root":root,"root_available":True,"paused":False,"content_state":"indexed","rag_coverage_state":"available",
        "rag_active_profile":"legacy","rag_route_epoch":0,"rag_route_request":{"active_profile":"legacy","route_epoch":0,"recorded_status":"not_requested"}}
    with patch.object(desktop,"scoped_read",side_effect=[config,{"projects":[old]}]) as read:
        result=desktop.dispatch(control,{"op":"project_config","args":{"root":root}})
    assert result["settings"]==config["settings"] and result["config_revision"]=="missing"
    assert result["rag_route_project"]["eligible"] is True and result["rag_route_devices"]==["NPU.0","GPU.0","CPU"]
    assert read.call_args_list==[call(control,"/api/project/config",root),call(control,"/api/preprocess/status",root)]
    with patch.object(desktop,"scoped_read",side_effect=[config,{"projects":[{**old,"root":str(tmp_path.parent)}]}]):
        result=desktop.dispatch(control,{"op":"project_config","args":{"root":root}})
    assert result["settings"]==config["settings"] and result["rag_route_project"]=={"root":root,"available":False}
    # Old server, paused/metadata-only and missing device inventory are not actions.
    legacy={key:value for key,value in old.items() if key!="rag_route_request"}
    control.read.return_value={"dependency_status":{"accelerators":{"degraded":True}}}
    with patch.object(desktop,"scoped_read",side_effect=[config,{"projects":[legacy]}]):
        result=desktop.dispatch(control,{"op":"project_config","args":{"root":root}})
    assert not result["rag_route_project"]["available"] and result["rag_route_devices"] is None


def test_structural_route_desktop_actions_use_fresh_exact_observed_request(tmp_path):
    root=str(tmp_path.resolve());control=MagicMock();identity="a"*32
    control.read.return_value={"dependency_status":{"accelerators":{"degraded":False}},
        "accelerators":{"openvino":{"available":True,"devices":["NPU.0","CPU"]}}}
    def recorded(profile="legacy",epoch=0,status="not_requested",readiness=None,current=True):
        route={"active_profile":profile,"route_epoch":epoch,"recorded_status":status}
        if readiness:
            route.update(route_request_id=identity,readiness=readiness,source_revision_current=current,device="npu.0",target_files=2)
        return {"projects":[{"root":root,"root_available":True,"paused":False,"content_state":"indexed",
            "rag_active_profile":profile,"rag_route_epoch":epoch,"rag_route_request":route,"rag_coverage_state":"available"}]}
    def request(action,**fields):return {"op":"rag_route_action","args":{"root":root,"action":action,"confirmed":True,**fields}}
    stage=request("rag_route_stage",device="NPU.0");pending=recorded(status="pending",readiness="pending")
    ready=recorded(status="ready",readiness="recorded_ready");active=recorded("structural_e5",1,"ready","active")
    restored=recorded("legacy",2,"error","error")
    stage_receipt={"success":True,"route_request_id":identity,"active_profile":"legacy","status":"pending"}
    with patch.object(desktop,"scoped_read",side_effect=[recorded(),pending]),patch.object(desktop,"checked_post",return_value=stage_receipt) as post:
        result=desktop.dispatch(control,stage)
    post.assert_called_once_with(control,"/api/preprocess",{"root":root,"action":"rag_route_stage","device":"NPU.0","backend":"openvino"})
    assert result["rag_route_project"]["route"]["readiness"]=="pending" and result["rag_route_receipt"]==stage_receipt
    for action,before,after,profile,epoch in [("rag_route_activate",ready,active,"structural_e5",1),("rag_route_rollback",active,restored,"legacy",2)]:
        with patch.object(desktop,"scoped_read",side_effect=[before,after]),patch.object(desktop,"checked_post",return_value={"success":True,"route_request_id":identity,"active_profile":profile,"route_epoch":epoch}) as post:
            result=desktop.dispatch(control,request(action,route_request_id=identity))
        post.assert_called_once_with(control,"/api/preprocess",{"root":root,"action":action,"route_request_id":identity})
        assert result["rag_route_project"]["route"]["active_profile"]==profile
    for operation,observation in [(request("rag_route_stage",device="GPU.0"),recorded()),(stage,pending),
              (request("rag_route_activate",route_request_id="b"*32),ready),
              (request("rag_route_activate",route_request_id=identity),recorded(status="ready",readiness="stale",current=False)),
              (request("rag_route_rollback",route_request_id=identity),recorded("structural_e5",1,"ready","active",False))]:
        with patch.object(desktop,"scoped_read",return_value=observation),patch.object(desktop,"checked_post") as post:
            with pytest.raises(ValueError):desktop.dispatch(control,operation)
            post.assert_not_called()
    with patch.object(desktop,"scoped_read",side_effect=[ready,{"projects":[]}]),patch.object(desktop,"checked_post",return_value={"success":True,"route_request_id":identity,"active_profile":"structural_e5","route_epoch":1}) as post:
        result=desktop.dispatch(control,request("rag_route_activate",route_request_id=identity))
    assert result["rag_route_project"]=={"root":root,"available":False} and post.call_count==1
    with patch.object(desktop,"scoped_read",return_value=ready),patch.object(desktop,"checked_post",side_effect=desktop.DesktopOutcomeUnknownError("lost receipt")) as post:
        with pytest.raises(desktop.DesktopOutcomeUnknownError):desktop.dispatch(control,request("rag_route_activate",route_request_id=identity))
        assert post.call_count==1
    with patch.object(desktop,"checked_post") as post:
        stage["args"]["confirmed"]=False
        with pytest.raises(ValueError,match="Explicit confirmation"):desktop.dispatch(control,stage)
        post.assert_not_called()
