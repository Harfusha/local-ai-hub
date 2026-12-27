"""Synthetic checkout-only project configuration metadata receipts."""
from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import urlencode

from local_ai_hub import http_server, project_config
from tools import desktop_dispatch_coordination, desktop_dispatch_observability


def test_metadata_preview_observes_two_local_markers_without_loading_settings(tmp_path, monkeypatch):
    root = str(tmp_path.resolve())
    def forbidden(*args, **kwargs):
        raise AssertionError("metadata preview opened TOML or invoked Git")
    for name in ("_git_common_dir", "_read_layer", "_read_project_config_bytes"):
        monkeypatch.setattr(project_config, name, forbidden)
    assert project_config.project_config_metadata_preview(root) == {
        "success": True, "scope": "checkout_config_metadata", "root": root,
        "project_layer": "missing", "worktree_layer": "missing",
        "effective_settings_checked": False,
    }
    # Invalid TOML is deliberately not opened or represented as a valid configuration.
    (tmp_path / ".local-ai.toml").write_bytes(b"synthetic invalid TOML [")
    (tmp_path / ".local-ai.worktree.toml").mkdir()
    preview = project_config.project_config_metadata_preview(root)
    assert preview["project_layer"] == "present"
    assert preview["worktree_layer"] == "nonregular"
    assert preview["effective_settings_checked"] is False
    with (tmp_path / ".local-ai.toml").open("wb") as stream:
        stream.truncate(project_config._MAX_CONFIG_BYTES + 1)
    assert project_config.project_config_metadata_preview(root)["project_layer"] == "over_limit"


def test_metadata_preview_get_requires_exact_root_and_does_not_expose_settings(tmp_path, monkeypatch):
    root = str(tmp_path.resolve())
    calls = []
    drift = False
    def authorize(_config, request_root):
        calls.append(request_root)
        if request_root != root:
            raise http_server.RepositoryScopeError("root not allowed", "root_not_allowed", 403)
        if drift and len(calls) == 3:
            return root + "-changed"
        return root
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    monkeypatch.setattr(http_server, "diagnostic_http_operation", lambda *_args: False)
    monkeypatch.setattr(http_server, "authorized_repository_root", authorize)
    def get(query):
        handler = http_server.Handler.__new__(http_server.Handler)
        handler.path = "/api/project/config?" + urlencode(query)
        handler.headers = {}
        handler._reject_identity_fields = lambda *_args: True
        handler._require_authorized = lambda: True
        handler._begin_trace = lambda *_args: None
        responses = []
        handler._send = lambda status, result, **_kwargs: responses.append((status, result))
        handler.do_GET()
        assert len(responses) == 1
        return responses[0]
    status, receipt = get({"root": root, "metadata_preview": "true"})
    # The existing repository binder authorizes once; the metadata endpoint
    # then verifies canonical root ownership before and after the read.
    assert status == 200 and calls == [root, root, root]
    assert set(receipt) == {"success", "scope", "root", "project_layer", "worktree_layer",
                            "effective_settings_checked"}
    assert receipt["root"] == root
    calls.clear()
    assert get({"root": root, "metadata_preview": "false"})[0] == 400
    assert calls == [root]
    calls.clear()
    assert get({"root": root + "-foreign", "metadata_preview": "true"})[0] == 403
    assert calls == [root + "-foreign"]
    calls.clear()
    drift = True
    status, rejected = get({"root": root, "metadata_preview": "true"})
    assert status == 503 and calls == [root, root, root]
    assert "project_layer" not in rejected and "worktree_layer" not in rejected


def test_bridge_metadata_preview_requests_one_read_and_never_rag_or_editor(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    calls = []
    receipt = {"success": True, "scope": "checkout_config_metadata", "root": root,
               "project_layer": "present", "worktree_layer": "missing",
               "effective_settings_checked": False}
    def checked_get(control, path):
        calls.append(path)
        return receipt
    def forbidden(*args, **kwargs):
        raise AssertionError("metadata preview requested full settings or RAG")
    bridge = SimpleNamespace(explicit_root=lambda value: value, scoped_read=forbidden)
    monkeypatch.setattr(desktop_dispatch_observability, "checked_get", checked_get)
    monkeypatch.setattr(desktop_dispatch_coordination, "_rag_route_project", forbidden)
    result = desktop_dispatch_coordination.dispatch_coordination(
        bridge, None, "project_config", {"root": root, "metadata_preview": True})
    assert result == receipt and len(calls) == 1
    assert calls[0].startswith("/api/project/config?") and "metadata_preview=true" in calls[0]
