from __future__ import annotations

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
