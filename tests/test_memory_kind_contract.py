from __future__ import annotations

import http.client
import json
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.agent_identity import AgentScope, MemoryKind
from local_ai_hub.agent_memory import MemoryRecord
from local_ai_hub.operational_mode import set_operational_mode
from tests.agent_fixture_support import bootstrap_project


INVALID_JSON_KINDS = (
    "not-a-memory-kind", "FACT", " fact ", "", None, False, 1, 1.25,
    ["fact"], {"kind": "fact"},
)


@pytest.mark.parametrize("kind", [*INVALID_JSON_KINDS, b"fact"])
def test_memory_record_create_rejects_noncanonical_kind(kind):
    with pytest.raises(ValueError):
        MemoryRecord.create(kind=kind, scope=AgentScope.GLOBAL, key="invalid", value="value")


@pytest.mark.parametrize("kind", list(MemoryKind))
@pytest.mark.parametrize("as_string", [False, True])
def test_memory_record_create_preserves_canonical_kind(kind, as_string):
    record = MemoryRecord.create(
        kind=kind.value if as_string else kind,
        scope=AgentScope.GLOBAL, key="canonical", value="value",
    )
    assert record.kind is kind
    assert record.to_dict()["kind"] == kind.value


@pytest.fixture
def memory_http(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    bootstrap_project(root)
    state = tmp_path / "state"
    set_operational_mode(state, "active")
    writes = []

    def record(value, **kwargs):
        writes.append(("record", value))
        return value

    def promote(record_id, target_scope, **kwargs):
        writes.append(("promote", record_id))
        return MemoryRecord.create(kind=MemoryKind.FACT, scope=target_scope, key="promoted")

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={"server": {"state_dir": str(state)}, "security": {"allowed_roots": [str(root)]}},
        agent_memory=SimpleNamespace(
            state_store=SimpleNamespace(enabled=True), record=record, promote=promote,
        ),
    ))

    class Handler(http_server.Handler):
        def _begin_trace(self, path):
            self._telemetry_finished = True
            self._debug_trace_finished = True

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()

    def post(payload):
        connection = http.client.HTTPConnection(*server.server_address, timeout=3)
        try:
            connection.request(
                "POST", "/api/agent-state/memory", json.dumps(payload),
                {"Content-Type": "application/json", "Connection": "close"},
            )
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    try:
        yield str(root), post, writes
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        assert not thread.is_alive()


@pytest.mark.parametrize("kind", INVALID_JSON_KINDS)
@pytest.mark.parametrize("nested", [False, True])
def test_memory_http_rejects_noncanonical_kind_before_write(memory_http, kind, nested):
    root, post, writes = memory_http
    record = {"kind": kind, "scope": "global", "key": "invalid-kind", "value": "value"}
    payload = {"action": "record", "root": root}
    payload.update({"record": record} if nested else record)

    status, result = post(payload)

    assert status == 400, result
    assert result["success"] is False
    assert result["terminal"] is True and result["retryable"] is False
    assert writes == []


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("kind", [None, "unknown"])
def test_memory_http_preserves_omitted_default_and_canonical_unknown(memory_http, nested, kind):
    root, post, writes = memory_http
    record = {"scope": "global", "key": "canonical-kind", "value": "value"}
    if kind is not None:
        record["kind"] = kind
    payload = {"action": "record", "root": root}
    payload.update({"record": record} if nested else record)

    status, result = post(payload)

    assert status == 200, result
    assert result["record"]["kind"] == ("fact" if kind is None else kind)
    assert len(writes) == 1 and writes[0][0] == "record"


@pytest.mark.parametrize("target_scope", ["not-a-scope", "", None, False, [], {}])
def test_memory_http_rejects_invalid_target_scope_without_promotion(memory_http, target_scope):
    root, post, writes = memory_http

    status, result = post({
        "action": "promote", "root": root, "scope": "global",
        "record_id": "record-must-not-be-promoted", "target_scope": target_scope,
    })

    assert status == 400, result
    assert result["success"] is False
    assert result["terminal"] is True and result["retryable"] is False
    assert writes == []
