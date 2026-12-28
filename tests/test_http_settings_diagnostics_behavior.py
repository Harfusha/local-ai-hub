"""Exercise project settings and code diagnostics through HTTP dispatch in a private tree."""

import json
from types import SimpleNamespace
from urllib.parse import urlencode

from local_ai_hub import http_server
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.config import load_config
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices


def _handler(monkeypatch, root):
    config = {"server": {"state_dir": str(root / "state")},
              "security": {"allowed_roots": [str(root)]}}
    services = object.__new__(LocalAIServices)
    services.code_index = CodeIndex(config, RepositoryTools(config))
    # Isolate cache infrastructure while retaining the actual diagnostics parser.
    services._repo_cached = lambda _operation, _root, _params, compute: compute()
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config=config, services=services))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    monkeypatch.setattr(http_server, "diagnostic_http_operation", lambda *_args: False)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.headers = {}
    handler._begin_trace = lambda *_args: None
    handler._validate_host_and_origin = lambda: True
    handler._require_authorized = lambda *_args, **_kwargs: True
    handler._validate_payload = lambda *_args: None
    responses = []
    handler._send = lambda status, result, **_kwargs: responses.append((status, result))
    return handler, responses


def _get(handler, responses, route, **query):
    handler.command = "GET"
    handler.path = route + "?" + urlencode(query)
    handler.do_GET()
    assert len(responses) == 1
    return responses.pop()


def _post(handler, responses, path, payload):
    handler.command = "POST"
    handler.path = path
    handler._read_json = lambda: dict(payload)
    handler.do_POST()
    assert len(responses) == 1
    return responses.pop()


def test_http_get_project_config_returns_effective_settings_and_revision(tmp_path, monkeypatch):
    (tmp_path / ".local-ai.toml").write_text(
        'entry_points = ["src/main.py"]\npinned_context = ["docs/start.md"]\n', encoding="utf-8",
    )
    handler, responses = _handler(monkeypatch, tmp_path)
    status, result = _get(handler, responses, "/api/project/config", root=str(tmp_path))
    assert status == 200 and result["success"] is True
    assert result["settings"]["entry_points"] == ["src/main.py"]
    assert result["settings"]["pinned_context"] == ["docs/start.md"]
    assert result["config_exists"] is True and result["config_revision"]


def test_http_post_project_config_persists_and_rejects_stale_revision(tmp_path, monkeypatch):
    handler, responses = _handler(monkeypatch, tmp_path)
    _, initial = _get(handler, responses, "/api/project/config", root=str(tmp_path))
    payload = {"root": str(tmp_path), "confirmed": True,
               "expected_revision": initial["config_revision"], "patch": {"model_profile": "high"}}
    status, result = _post(handler, responses, "/api/project/config", payload)
    assert status == 200 and result["success"] is True
    _, effective = _get(handler, responses, "/api/project/config", root=str(tmp_path))
    assert effective["settings"]["model_profile"] == "high"
    assert effective["config_revision"] != initial["config_revision"]
    status, conflict = _post(handler, responses, "/api/project/config", payload)
    assert status == 409 and conflict["error_code"] == "revision_conflict"


def test_http_get_code_diagnostics_reports_python_syntax_error(tmp_path, monkeypatch):
    (tmp_path / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    handler, responses = _handler(monkeypatch, tmp_path)
    status, result = _get(handler, responses, "/api/code/diagnostics",
                          root=str(tmp_path), path="broken.py")
    assert status == 200 and result["success"] is True
    assert result["clean"] is False and result["diagnostics_count"] == 1
    assert result["diagnostics"][0]["source"] == "python-ast"
    assert result["diagnostics"][0]["line"] == 1


def test_http_post_code_diagnostics_reports_clean_json_and_rejects_escape(tmp_path, monkeypatch):
    (tmp_path / "valid.json").write_text('{"value": 1}', encoding="utf-8")
    handler, responses = _handler(monkeypatch, tmp_path)
    status, result = _post(handler, responses, "/api/code/diagnostics",
                           {"root": str(tmp_path), "path": "valid.json"})
    assert status == 200 and result["clean"] is True and result["diagnostics"] == []
    _, escaped = _post(handler, responses, "/api/code/diagnostics",
                       {"root": str(tmp_path), "path": "../outside.json"})
    assert escaped["success"] is False and "escapes root" in escaped["error"]


def _settings_handler(monkeypatch, root):
    handler, responses = _handler(monkeypatch, root)
    config_path = root / "config.toml"
    config_path.write_text('[local_ai_hub]\nconfig_schema_version = 1\n', encoding="utf-8")
    http_server.APP.config = load_config(config_path, probe_hardware=False)
    return handler, responses


def test_http_get_config_returns_redacted_settings_provenance(tmp_path, monkeypatch):
    handler, responses = _settings_handler(monkeypatch, tmp_path)
    http_server.APP.config["security"]["api_key"] = "private-test-value"
    status, result = _get(handler, responses, "/api/config")
    assert status == 200 and result["success"] is True
    assert "private-test-value" not in json.dumps(result)
    provenance = result["settings_provenance"]
    assert provenance["available"] is True
    assert any(row["key"] == "hardware.profile" for row in provenance["entries"])
    assert provenance["revision"]


def test_http_post_config_update_persists_and_rejects_stale_revision(tmp_path, monkeypatch):
    handler, responses = _settings_handler(monkeypatch, tmp_path)
    _, initial = _get(handler, responses, "/api/config")
    revision = initial["settings_provenance"]["revision"]
    payload = {"settings": {"hardware.profile": "cpu"}, "expected_revision": revision}
    status, result = _post(handler, responses, "/api/config/update", payload)
    assert status == 200 and result["success"] is True and result["restart_required"] is True
    assert result["revision"] != revision
    assert load_config(tmp_path / "config.toml", probe_hardware=False)["hardware"]["profile"] == "cpu"
    status, conflict = _post(handler, responses, "/api/config/update", payload)
    assert status == 409 and conflict["error_code"] == "revision_conflict"
