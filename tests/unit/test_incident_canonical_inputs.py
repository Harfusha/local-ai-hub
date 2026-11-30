"""Deferred canonical-input fixtures for incident HTTP and MCP actions."""
from __future__ import annotations

from local_ai_hub import http_server, mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.operation_contracts import operation_parameters_schema, validate_operation_arguments


FINGERPRINT = {
    "error_class": "TimeoutError",
    "operation_class": "command",
    "signature_hash": "a" * 64,
}


def _activate_coord(monkeypatch):
    from local_ai_hub.operational_mode import OperationalModeSnapshot

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server.FEATURES, "agent_os", True)
    snapshot = OperationalModeSnapshot("active", 1, None)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _state_dir: snapshot)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *_args, **_kwargs: None)


def _implementation():
    implementation = mcp_server.local_ai_coord
    while hasattr(implementation, "__wrapped__"):
        implementation = implementation.__wrapped__
    return implementation


class _FakeClient:
    def __init__(self):
        self.calls = []

    def post(self, path, payload, **kwargs):
        self.calls.append(("post", path, payload))
        return {"success": True}

    def coord(self, **payload):
        self.calls.append(("coord", payload))
        return {"success": True}


def test_http_incident_aliases_rejected_even_with_canonical_fields():
    payloads = [
        {"action": "decision", "fingerprint": FINGERPRINT, "state_revision": "r1", "revision": "old"},
        {"action": "record", "operation_class": "command", "root_cause": "cause", "reason": "old"},
        {"action": "record", "operation_class": "command", "description": "old"},
        {"action": "record", "operation_class": "command", "fix": "old"},
        {"action": "record", "error_class": "old"},
        {"action": "record", "paths": ["src/a.py"]},
        {"action": "find", "query": "timeout", "limit": 10, "key": "old"},
    ]
    for payload in payloads:
        payload.update(root=".")
        try:
            http_server.Handler._validate_payload("/api/agent-state/incidents", payload)
        except http_server.RequestBodyError:
            continue
        raise AssertionError(f"legacy incident fields were accepted: {payload}")


def test_http_incident_canonical_payload_shapes_are_accepted():
    payloads = [
        {"action": "decision", "fingerprint": FINGERPRINT, "state_revision": "rev-7"},
        {
            "action": "record", "operation_class": "command", "message": "failed",
            "root_cause": "cause", "verified_fix": "fix", "exit_code": 1,
            "state_revision": "rev-7", "evidence_ids": ["ev-1"], "affected_paths": ["src/a.py"],
        },
        {"action": "find", "query": "timeout", "limit": 25},
    ]
    for payload in payloads:
        payload.update(root=".")
        http_server.Handler._validate_payload("/api/agent-state/incidents", payload)


def test_http_incident_accepts_windows_access_violation_exit_codes():
    for exit_code in (3221225477, -1073741819):
        http_server.Handler._validate_payload("/api/agent-state/incidents", {
            "action": "record", "operation_class": "command", "exit_code": exit_code,
            "root": ".",
        })


def test_http_incident_fields_reject_coercion_and_unbounded_find():
    invalid_payloads = [
        {"action": "decision", "fingerprint": {**FINGERPRINT, "error_class": 12}},
        {"action": "record", "exit_code": "1"},
        {"action": "record", "exit_code": True},
        {"action": "record", "evidence_ids": "evidence-1"},
        {"action": "find", "query": "timeout", "limit": True},
        {"action": "find", "query": "timeout", "limit": 101},
    ]
    for payload in invalid_payloads:
        payload.update(root=".")
        try:
            http_server.Handler._validate_payload("/api/agent-state/incidents", payload)
        except http_server.RequestBodyError:
            continue
        raise AssertionError(f"invalid incident payload was accepted: {payload}")


def test_mcp_incident_actions_send_canonical_scoped_payloads(monkeypatch, tmp_path):
    _activate_coord(monkeypatch)
    client = _FakeClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    class Store:
        def __init__(self, _root): pass
        def manifest(self): return ({"project_id": "5dfda9b4-7441-4d15-9145-04d26d1ed5e4"}, "")
    monkeypatch.setattr("local_ai_hub.repo_knowledge.RepoKnowledgeStore", Store)
    implementation = _implementation()

    implementation(
        action="negative_knowledge_preview", root=str(tmp_path),
        record={"operation_class": "command", "error_class": "RuntimeError",
                "signature_hash": "a" * 16, "resolved": False, "redacted_message": "failed"},
    )
    implementation(
        action="negative_knowledge_find", root=str(tmp_path),
        query="timeout", limit=25,
    )
    implementation(
        action="negative_knowledge_find", root=str(tmp_path),
        query="default limit",
    )
    implementation(
        action="incident_decision", root=str(tmp_path),
        fingerprint=FINGERPRINT, state_revision="rev-7",
    )

    assert client.calls[0][0:2] == ("post", "/api/repo/knowledge/manage")
    preview = client.calls[0][2]
    assert preview["action"] == "preview_batch" and preview["root"] == str(tmp_path)
    canonical = preview["records"][0]["record"]
    assert canonical["kind"] == "incident" and canonical["payload"]["redacted_message"] == "failed"
    assert client.calls[1:] == [
        ("post", "/api/agent-state/incidents", {
            "action": "find", "root": str(tmp_path),
            "query": "timeout", "limit": 25,
        }),
        ("post", "/api/agent-state/incidents", {
            "action": "find", "root": str(tmp_path),
            "query": "default limit", "limit": 100,
        }),
        ("coord", {
            "action": "incident_decision", "fingerprint": FINGERPRINT,
            "state_revision": "rev-7", "root": str(tmp_path),
        }),
    ], client.calls


def test_find_limit_schema_is_action_scoped():
    schema = operation_parameters_schema("local_ai_coord")
    condition = next(
        item for item in schema["allOf"]
        if item.get("if", {}).get("properties", {}).get("action", {}).get("const") == "negative_knowledge_find"
    )
    assert condition["then"]["properties"]["limit"] == {
        "type": "integer", "minimum": 1, "maximum": 100, "default": 100,
    }


def test_mcp_incident_decision_rejects_ignored_outcome_alias(monkeypatch, tmp_path):
    _activate_coord(monkeypatch)
    client = _FakeClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)

    result = _implementation()(
        action="incident_decision", root=str(tmp_path),
        fingerprint=FINGERPRINT, state_revision="rev-7",
        tool_outcome={"error": "ignored legacy field"},
    )

    assert result["success"] is False
    assert client.calls == []


def test_mcp_negative_knowledge_rejects_legacy_fields(monkeypatch, tmp_path):
    _activate_coord(monkeypatch)
    client = _FakeClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)

    record_result = _implementation()(
        action="negative_knowledge_preview", root=str(tmp_path),
        record={"operation_class": "command", "message": "failed"}, reason="legacy",
    )
    find_result = _implementation()(
        action="negative_knowledge_find", root=str(tmp_path),
        query="timeout", limit=10, key="legacy",
    )

    assert record_result["success"] is False
    assert find_result["success"] is False
    assert client.calls == []


def test_mcp_negative_knowledge_rejects_nested_record_aliases(monkeypatch, tmp_path):
    _activate_coord(monkeypatch)
    client = _FakeClient()
    monkeypatch.setattr(mcp_server, "CLIENT", client)

    aliases = {
        "paths": ["src/a.py"],
        "description": "failure",
        "reason": "cause",
        "fix": "repair",
        "error_class": "ValueError",
    }
    for field, value in aliases.items():
        result = _implementation()(
            action="negative_knowledge_record", root=str(tmp_path),
            record={field: value},
        )
        assert result["success"] is False, field

    top_level_paths = _implementation()(
        action="negative_knowledge_record", root=str(tmp_path),
        record={"message": "failed"}, paths=["src/a.py"],
    )
    assert top_level_paths["success"] is False
    assert client.calls == []


def test_sdk_coord_forwards_canonical_incident_scope_and_revision():
    client = object.__new__(HubClient)
    calls = []
    client.post = lambda path, payload: calls.append((path, payload)) or {"success": True}

    HubClient.coord(
        client, action="incident_decision", fingerprint=FINGERPRINT,
        state_revision="rev-7", root="C:/repo",
    )

    assert calls == [(
        "/api/agent-state/incidents", {
            "action": "decision", "fingerprint": FINGERPRINT,
            "state_revision": "rev-7", "root": "C:/repo",
        },
    )]


def test_sdk_coord_previews_canonical_incidents_in_git(monkeypatch):
    client = object.__new__(HubClient)
    calls = []
    client.post = lambda path, payload: calls.append((path, payload)) or {"success": True}
    class Store:
        def __init__(self, _root): pass
        def manifest(self): return ({"project_id": "5dfda9b4-7441-4d15-9145-04d26d1ed5e4"}, "")
    monkeypatch.setattr("local_ai_hub.repo_knowledge.RepoKnowledgeStore", Store)

    HubClient.coord(
        client, action="negative_knowledge_preview",
        record={"operation_class": "command", "error_class": "RuntimeError",
                "signature_hash": "a" * 16, "resolved": False, "redacted_message": "failed"},
        root="C:/repo",
    )
    HubClient.coord(
        client, action="negative_knowledge_find", query="timeout", limit=25,
        root="C:/repo",
    )

    assert calls[0][0] == "/api/repo/knowledge/manage"
    assert calls[0][1]["action"] == "preview_batch"
    assert calls[0][1]["records"][0]["record"]["kind"] == "incident"
    assert calls[1] == ("/api/agent-state/incidents", {
            "action": "find", "query": "timeout", "limit": 25,
            "root": "C:/repo",
        })


def test_sdk_incident_actions_reject_ignored_aliases_before_dispatch():
    client = object.__new__(HubClient)
    calls = []
    client.post = lambda path, payload: calls.append((path, payload)) or {"success": True}

    invalid = [
        {"action": "incident_decision", "fingerprint": FINGERPRINT, "state_revision": "r1", "revision": "old"},
        {"action": "negative_knowledge_find", "query": "timeout", "key": "old"},
<<<<<<< HEAD
<<<<<<< HEAD
        {"action": "negative_knowledge_preview", "record": {"message": "x", "reason": "old"}},
=======
        {"action": "negative_knowledge_record", "record": {"message": "x", "reason": "old"}},
        {"action": "negative_knowledge_record", "record": {"description": "old"}},
        {"action": "negative_knowledge_record", "record": {"fix": "old"}},
        {"action": "negative_knowledge_record", "record": {"error_class": "old"}},
        {"action": "negative_knowledge_record", "record": {"paths": ["src/a.py"]}},
        {"action": "negative_knowledge_record", "record": {"message": "x"}, "paths": ["src/a.py"]},
>>>>>>> origin/feat/verified-execution-engine
=======
        {"action": "negative_knowledge_preview", "record": {"message": "x", "reason": "old"}},
>>>>>>> codex/pr9-v4-clean-publish
    ]
    for arguments in invalid:
        result = HubClient.coord(client, **arguments)
        assert result["success"] is False
        assert result["status_code"] == 400
    assert calls == []


def test_incident_preview_requires_canonical_fields_and_rejects_old_aliases():
    schema = operation_parameters_schema("local_ai_coord")
    assert schema["properties"]["record"] == {"type": "object"}
    record_condition = next(
        item for item in schema["allOf"]
        if item.get("if", {}).get("properties", {}).get("action", {}).get("const") == "negative_knowledge_preview"
    )
    record_schema = record_condition["then"]["properties"]["record"]
    assert record_schema["required"] == ["operation_class", "error_class", "signature_hash", "resolved"]
    canonical = {
        "operation_class": "command", "error_class": "TimeoutError",
        "signature_hash": "a" * 16, "resolved": False,
    }
    assert validate_operation_arguments("local_ai_coord", "negative_knowledge_preview", {
        "root": ".", "record": canonical,
    }) is None
    for alias in ({"message": "failure"}, {"exit_code": 1}, {"reason": "old"}, {"fix": "old"}):
        assert validate_operation_arguments("local_ai_coord", "negative_knowledge_preview", {
            "root": ".", "record": {**canonical, **alias},
        }) is not None


def test_global_coord_record_schema_does_not_restrict_other_action_objects():
    properties = operation_parameters_schema("local_ai_coord")["properties"]
    assert properties["record"] == {"type": "object"}


def test_negative_knowledge_find_requires_nonempty_scope_and_query():
    valid = {"root": ".", "query": "timeout", "limit": 100}
    assert validate_operation_arguments("local_ai_coord", "negative_knowledge_find", valid) is None

    for field, value in (
        ("root", " "), ("tenant", None), ("tenant", ""),
        ("query", "  "), ("query", "timeout\x00extra"),
    ):
        invalid = {**valid, field: value}
        assert validate_operation_arguments("local_ai_coord", "negative_knowledge_find", invalid) is not None


def test_http_incident_find_requires_exact_scope_and_bounded_inputs():
    valid = {"action": "find", "root": ".", "query": "timeout", "limit": 100}
    http_server.Handler._validate_payload("/api/agent-state/incidents", valid)
    defaulted = {key: value for key, value in valid.items() if key != "limit"}
    http_server.Handler._validate_payload("/api/agent-state/incidents", defaulted)

    invalid_payloads = [
        {**valid, "query": "  "},
        {**valid, "query": "timeout\x00extra"},
        {**valid, "limit": True},
        {**valid, "limit": 101},
        {**valid, "limit": 1.5},
        {key: value for key, value in valid.items() if key != "root"},
        {**valid, "tenant": " tenant-x"},
    ]
    for payload in invalid_payloads:
        try:
            http_server.Handler._validate_payload("/api/agent-state/incidents", payload)
        except http_server.RequestBodyError:
            continue
        raise AssertionError(f"invalid incident find payload was accepted: {payload}")


def test_http_incident_list_has_exact_scope_and_no_search_query():
    valid = {"action": "inventory", "root": ".", "limit": 25}
    http_server.Handler._validate_payload("/api/agent-state/incidents", valid)
    for payload in (
        {**valid, "query": "timeout"},
        {key: value for key, value in valid.items() if key != "root"},
        {**valid, "root": "repo\x00bad"},
        {**valid, "limit": True},
        {**valid, "limit": 101},
    ):
        try:
            http_server.Handler._validate_payload("/api/agent-state/incidents", payload)
        except http_server.RequestBodyError:
            continue
        raise AssertionError(f"invalid incident list payload was accepted: {payload}")
