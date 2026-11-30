from __future__ import annotations

import copy
import json
import threading
import urllib.error
import urllib.request

import pytest


@pytest.fixture
def dashboard_server(tmp_path, monkeypatch):
    from local_ai_hub.app import LocalAIApp
    import local_ai_hub.http_server as module
    config = tmp_path / "config.toml"
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir=' + json.dumps(str(tmp_path / "state")) +
        '\nauto_start_ollama=false' +
        '\n[security]\nallowed_roots=[' + json.dumps(str(tmp_path)) +
        ']\n[hardware]\nprofile="cpu"\n[prewarm]\nenabled=false\n[headless]\nmanage_ollama=false' +
        '\n[code_intelligence]\nenabled=false\nserena_enabled=false\npreprocess_serena=false' +
        '\n[setup]\ninstall_optional_tools=false\ninstall_dir=' + json.dumps(str(tmp_path / "optional-tools")) +
        '\n[models]\nallow_hf_downloads=false\n', encoding="utf-8")
    app = LocalAIApp(str(config))
    monkeypatch.setattr(module, "APP", app)
    server = module.LocalAIHTTPServer(("127.0.0.1", 0), module.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", config
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)
    app.close()


@pytest.mark.parametrize("value", [0, 1, [], {}])
def test_dashboard_telemetry_mode_rejects_non_enum_values(dashboard_server, value):
    endpoint, config = dashboard_server
    request = urllib.request.Request(endpoint + "/api/config/update", method="POST",
        data=json.dumps({"settings": {"telemetry.mode": value}}).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        with exc:
            status = exc.code
    except (OSError, __import__("http.client").client.HTTPException):
        status = 0
    assert status == 400
    assert not config.with_name("config.runtime.toml").exists()


<<<<<<< HEAD
def test_dashboard_memory_options_match_the_canonical_enums():
    from local_ai_hub.agent_identity import AgentScope
    from local_ai_hub.agent_memory import MemoryKind
    from local_ai_hub.dashboard import DASHBOARD_HTML
    class Options(HTMLParser):
        current = ""
        values = {}
        def handle_starttag(self, tag, attrs):
            attributes = dict(attrs)
            if tag == "select":
                self.current = attributes.get("id", "")
                self.values[self.current] = set()
            if tag == "option" and self.current:
                self.values[self.current].add(attributes.get("value", ""))
        def handle_endtag(self, tag):
            if tag == "select":
                self.current = ""
    parser = Options()
    parser.feed(DASHBOARD_HTML)
    assert parser.values["agentOsMemScope"] == {"", *(scope.value for scope in AgentScope)}
    assert parser.values["agentOsMemKind"] == {"", *(kind.value for kind in MemoryKind)}
    modal = re.search(r"function openRecordMemoryModal\(\)\{.*?innerHTML=`(.*?)`;", DASHBOARD_HTML, re.S)
    assert modal, "record-memory modal template must remain inspectable"
    parser.feed(modal.group(1))
    assert parser.values["newMemScope"] == {scope.value for scope in AgentScope if scope is not AgentScope.REPOSITORY}
    assert parser.values["newMemKind"] == {kind.value for kind in MemoryKind}
=======
@pytest.mark.parametrize("requested, error", [
    (None, "settings must be an object"),
    ([("features.tasks", True)], "settings must be an object"),
    ({1: True}, "setting names must be strings"),
    ({"hardware.profile": "turbo"}, "unsupported or invalid setting: hardware.profile"),
    ({"telemetry.mode": True}, "unsupported or invalid setting: telemetry.mode"),
    ({"features.tasks": 1}, "unsupported or invalid setting: features.tasks"),
    ({"features.dashboard": True}, "unsupported or invalid setting: features.dashboard"),
    ({"features.tasks": False, "security.token": "private-token"},
     "unsupported or invalid setting: security.token"),
])
def test_operator_settings_patch_rejects_invalid_requests_without_mutation(requested, error):
    from local_ai_hub.operator_settings_contracts import operator_settings_patch

    original = copy.deepcopy(requested)
    with pytest.raises(ValueError) as rejected:
        operator_settings_patch(requested)

    assert str(rejected.value) == error
    assert requested == original
>>>>>>> origin/feat/native-desktop-hub


def test_operator_settings_patch_groups_typed_values_without_losing_false_toggles():
    from local_ai_hub.operator_settings_contracts import operator_settings_patch

    requested = {
        "hardware.profile": "cpu",
        "telemetry.mode": "off",
        "features.tasks": True,
        "features.commands": False,
        "preprocessing.enabled": False,
        "code_intelligence.enabled": True,
        "code_intelligence.serena_enabled": False,
    }
    original = copy.deepcopy(requested)
    assert operator_settings_patch(requested) == {
        "hardware": {"profile": "cpu"},
        "telemetry": {"mode": "off"},
        "features": {"tasks": True, "commands": False},
        "preprocessing": {"enabled": False},
        "code_intelligence": {"enabled": True, "serena_enabled": False},
    }
    assert requested == original
    assert operator_settings_patch({}) == {}


@pytest.mark.parametrize("key, default, current, user, runtime, source", [
    ("hardware.profile", "auto", "high", {"hardware": {"profile": "cpu"}},
     {"hardware": {"profile": "high"}}, "runtime overrides"),
    ("features.tasks", True, False, {"features": {"tasks": False}},
     {"features": {"tasks": True}}, "file changed since Hub load"),
    ("preprocessing.enabled", True, False, {"preprocessing": {"enabled": False}},
     {}, "user config"),
    ("telemetry.mode", "minimal", "full", {"telemetry": {"mode": "off"}},
     {}, "file changed since Hub load"),
    ("code_intelligence.enabled", True, True, {}, {}, "defaults"),
    ("features.tasks", True, False, {}, {}, "hardware profile"),
    ("telemetry.mode", "minimal", "off", {}, {}, "active runtime"),
])
def test_operator_settings_provenance_reports_effective_source_and_layer_priority(
    key, default, current, user, runtime, source,
):
    from local_ai_hub.operator_settings_contracts import operator_settings_provenance

    table, name = key.split(".")
    defaults = {table: {name: default}}
    effective = {table: {name: current}}
    originals = copy.deepcopy((defaults, user, runtime, effective))
    assert operator_settings_provenance(
        defaults=defaults, user=user, runtime=runtime, effective=effective,
    ) == {
        "available": True,
        "entries": [{"key": key, "default": default, "effective": current, "source": source}],
    }
    assert (defaults, user, runtime, effective) == originals


@pytest.mark.parametrize("layer", ["user", "runtime"])
@pytest.mark.parametrize("file_value", [0, 0.0])
def test_operator_settings_provenance_detects_file_type_changes(layer, file_value):
    from local_ai_hub.operator_settings_contracts import operator_settings_provenance

    sources = {"user": {}, "runtime": {}}
    sources[layer] = {"features": {"tasks": file_value}}
    result = operator_settings_provenance(
        defaults={"features": {"tasks": True}},
        effective={"features": {"tasks": False}},
        **sources,
    )

    assert result == {
        "available": True,
        "entries": [{
            "key": "features.tasks", "default": True, "effective": False,
            "source": "file changed since Hub load",
        }],
    }


def test_operator_settings_provenance_omits_invalid_missing_and_private_settings():
    from local_ai_hub.operator_settings_contracts import operator_settings_provenance

    result = operator_settings_provenance(
        defaults={
            "hardware": {"profile": "auto"},
            "telemetry": {"mode": "minimal"},
            "features": {"tasks": True, "repo": True, "commands": "enabled"},
            "preprocessing": {"enabled": True},
            "code_intelligence": {"enabled": False, "serena_enabled": None},
            "security": {"token": "private-default"},
        },
        effective={
            "hardware": {"profile": "cpu"},
            "telemetry": {"mode": False},
            "features": {"repo": 0, "commands": True, "agent_os": True},
            "preprocessing": False,
            "code_intelligence": {"enabled": False, "serena_enabled": True},
            "security": {"token": "private-effective"},
        },
        user={"security": {"token": "private-user"}},
        runtime={"security": {"token": "private-runtime"}},
    )

    assert result["available"] is True
    assert {entry["key"]: entry for entry in result["entries"]} == {
        "hardware.profile": {
            "key": "hardware.profile", "default": "auto", "effective": "cpu",
            "source": "active runtime",
        },
        "code_intelligence.enabled": {
            "key": "code_intelligence.enabled", "default": False, "effective": False,
            "source": "defaults",
        },
    }
    assert "private-" not in json.dumps(result)

