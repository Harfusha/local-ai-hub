from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import urlencode

from local_ai_hub import http_server
from local_ai_hub.http_admin import HTTPAdminMixin


def test_project_config_post_is_registered_and_requires_write_authorization():
    route_ids = http_server.select_http_routes("POST", "/api/project/config")

    assert "post_project_config_1" in route_ids
    assert http_server.select_post_handler(route_ids) == "_handle_post_project_config"
    assert http_server._http_admin_action("POST", "/api/project/config") == "config.write"


def test_project_config_post_requires_confirmation_and_returns_new_revision(tmp_path):
    class Sink:
        status = None
        result = None

        def _bind_repository_root_payload(self, payload):
            payload["root"] = str(tmp_path.resolve())
            return True

        def _send(self, status, result):
            self.status = status
            self.result = result

    sink = Sink()
    HTTPAdminMixin._handle_post_project_config(sink, {
        "root": str(tmp_path), "confirmed": True,
        "expected_revision": "missing", "patch": {"model_profile": "high"},
    })

    assert sink.status == 200
    assert sink.result["success"] is True
    assert (tmp_path / ".local-ai.toml").is_file()

    rejected = Sink()
    HTTPAdminMixin._handle_post_project_config(rejected, {
        "root": str(tmp_path), "expected_revision": sink.result["revision"],
        "patch": {"model_profile": "max"},
    })
    assert rejected.status == 400
    assert rejected.result["error"] == "explicit confirmation required"


def test_project_config_get_returns_validated_relative_path_lists(tmp_path, monkeypatch):
    (tmp_path / ".local-ai.toml").write_text(
        'entry_points = ["src/main.py"]\n'
        'pinned_context = ["docs/start.md"]\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    monkeypatch.setattr(http_server, "diagnostic_http_operation", lambda *_args: False)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/project/config?" + urlencode({"root": str(tmp_path)})
    handler.headers = {}
    handler._reject_identity_fields = lambda *_args: True
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda *_args: None
    responses = []
    handler._send = lambda status, result, **_kwargs: responses.append((status, result))

    handler.do_GET()

    assert len(responses) == 1
    status, result = responses[0]
    assert status == 200
    assert result["settings"]["entry_points"] == ["src/main.py"]
    assert result["settings"]["pinned_context"] == ["docs/start.md"]
