"""Archive previews observe one explicit project without starting work."""
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import pytest

from tools import desktop


ARCHIVES = "Project and diagnostics archives"


def test_export_readiness_reads_only_the_selected_project_without_inference(tmp_path):
    root = tmp_path / "project & worktree"
    root.mkdir()
    observed = {
        "success": True, "enabled": True, "paused": False,
        "projects": [{"root": str(root.resolve()), "status": "running", "files": 14, "file_cards": 0}],
    }
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = observed

        result = desktop.HubControl().read(ARCHIVES, str(root))

        assert result is observed
        assert result["projects"][0]["file_cards"] == 0
        assert "rag_files" not in result["projects"][0]
        assert "ready" not in result
        assert result["desktop_project_scope"] == {
            "selected_root": str(root), "resolved_root": str(root.resolve()),
        }
        client.get.assert_called_once()
        url = urlsplit(client.get.call_args.args[0])
        assert url.path == "/api/preprocess/status"
        assert parse_qs(url.query) == {"root": [str(root.resolve())]}
        assert client.get.call_args.kwargs == {"timeout": 15.0, "requires_heavy_work": False}
        client.post.assert_not_called()
        client.close.assert_called_once()
        assert factory.call_args.kwargs["auto_start"] is False


@pytest.mark.parametrize("root", ["", " "])
def test_export_readiness_never_falls_back_to_a_global_inventory(root):
    with patch.object(desktop, "HubClient") as factory:
        with pytest.raises(ValueError, match="explicit repository root"):
            desktop.HubControl().read(ARCHIVES, root)
        factory.assert_not_called()


def test_export_readiness_requires_a_directory_before_opening_the_client(tmp_path):
    root = tmp_path / "file"
    root.write_text("not a directory", encoding="utf-8")
    with patch.object(desktop, "HubClient") as factory:
        with pytest.raises(ValueError, match="directory"):
            desktop.HubControl().read(ARCHIVES, str(root))
        factory.assert_not_called()


def test_export_readiness_preserves_the_selected_spelling_and_resolved_identity(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    selected = str(root / ".." / "project")
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = {"success": True, "projects": [{"root": str(root.resolve())}]}
        result = desktop.HubControl().read(ARCHIVES, selected)
        assert result["desktop_project_scope"] == {
            "selected_root": selected, "resolved_root": str(root.resolve()),
        }
        assert parse_qs(urlsplit(client.get.call_args.args[0]).query) == {
            "root": [str(root.resolve())],
        }
        client.get.assert_called_once()
        client.post.assert_not_called()


def test_export_readiness_offline_state_never_starts_or_queries_the_hub(tmp_path):
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = False
        client._readiness_local.retryable = None
        with pytest.raises(RuntimeError, match="not reachable"):
            desktop.HubControl().read(ARCHIVES, str(tmp_path))
        client.get.assert_not_called()
        client.post.assert_not_called()
        client.close.assert_called_once()
        assert factory.call_args.kwargs["auto_start"] is False


def test_health_fallback_keeps_read_only_view_available_when_not_ready():
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = False
        client._readiness_local.retryable = True
        client.get.return_value = {"success": True, "hub_online": True}

        assert desktop.HubControl().online() is True

        client.get.assert_called_once_with(
            "/health", timeout=2.0, requires_heavy_work=False,
            startup_preflight_complete=True,
        )
        client.close.assert_called_once()


@pytest.mark.parametrize("retryable", [None, False])
def test_health_fallback_is_not_used_for_terminal_readiness_failure(retryable):
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = False
        client._readiness_local.retryable = retryable

        assert desktop.HubControl().online() is False

        client.get.assert_not_called()
        client.close.assert_called_once()


@pytest.mark.parametrize("response", [
    {"success": False, "error": "index unavailable"},
    {"success": True, "outcome_unknown": True, "projects": []},
    {"success": True},
    {"projects": []},
    {"success": True, "projects": {}},
])
def test_export_readiness_rejects_unavailable_or_malformed_inventory(tmp_path, response):
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = response
        with pytest.raises(RuntimeError):
            desktop.HubControl().read(ARCHIVES, str(tmp_path))
        client.get.assert_called_once()
        client.post.assert_not_called()
        client.close.assert_called_once()


def test_export_readiness_preserves_a_successful_empty_registration_list(tmp_path):
    response = {"success": True, "projects": []}
    with patch.object(desktop, "HubClient") as factory:
        client = factory.return_value
        client._online.return_value = True
        client.get.return_value = response
        assert desktop.HubControl().read(ARCHIVES, str(tmp_path)) is response
        client.post.assert_not_called()
