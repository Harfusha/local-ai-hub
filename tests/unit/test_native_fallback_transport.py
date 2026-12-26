from unittest.mock import Mock
import asyncio
import pytest

from local_ai_hub.client import HubClient, _TransportFailure


def test_passive_read_does_not_authorize_fallback_on_retryable_failure(monkeypatch):
    client = HubClient(auto_start=False)
    transport = Mock(side_effect=_TransportFailure(ConnectionRefusedError(), request_not_sent=True))
    monkeypatch.setattr(client, "_open", transport)
    start = Mock(side_effect=AssertionError("unexpected service startup"))
    monkeypatch.setattr(client, "ensure_server", start)
    try:
        response = client.get("/api/desktop/resources", timeout=1, desktop_monitor=True)
        assert response["request_not_sent"] is True
        assert not response.get("outcome_unknown")
        assert response["retryable"] is True
        assert not (response.get("terminal") is True and response.get("retryable") is False)
        assert transport.call_count == 1
        start.assert_not_called()
    finally:
        client.close()


@pytest.mark.parametrize("not_sent", [True, False])
@pytest.mark.parametrize("auto_start", [True, False])
def test_offline_nonmonitor_read_only_allows_fallback_after_proven_no_dispatch(monkeypatch, not_sent, auto_start):
    client = HubClient(auto_start=auto_start)
    transport = Mock(side_effect=_TransportFailure(ConnectionRefusedError(), request_not_sent=not_sent))
    monkeypatch.setattr(client, "_open", transport)
    start = Mock(return_value=False)
    monkeypatch.setattr(client, "ensure_server", start)
    try:
        response = client.get("/api/repo/status", timeout=1)
        permitted = (response.get("terminal") is True and response.get("retryable") is False
                     and response.get("request_not_sent") is True and not response.get("outcome_unknown"))
        assert permitted is not_sent
        assert transport.call_count == (2 if not_sent and not auto_start else 1)
        assert start.call_count == int(auto_start)
    finally:
        client.close()


def test_terminal_unsent_post_allows_separately_authorized_read(tmp_path, monkeypatch):
    client = HubClient(auto_start=False)
    transport = Mock(side_effect=_TransportFailure(ConnectionRefusedError(), request_not_sent=True))
    monkeypatch.setattr(client, "_open", transport)
    source = tmp_path / "source.txt"
    source.write_text("local evidence", encoding="utf-8")
    try:
        response = client.post("/api/repo/search", {"query": "local"})
        assert response["request_not_sent"] is True
        assert response["terminal"] is True and response["retryable"] is False
        # Native read permission is supplied independently by this fixture.
        result = source.read_text(encoding="utf-8")
        assert result == "local evidence"
    finally:
        client.close()


def test_ambiguous_transport_does_not_authorize_native_fallback(monkeypatch):
    client = HubClient(auto_start=False)
    transport = Mock(side_effect=_TransportFailure(ConnectionResetError(), request_not_sent=False))
    monkeypatch.setattr(client, "_open", transport)
    try:
        response = client.post("/api/command", {"command": "echo safe"})
        assert response.get("outcome_unknown") is True
        assert response.get("request_not_sent") is not True
        assert response.get("retryable") is False
        transport.assert_called_once()
    finally:
        client.close()


@pytest.mark.parametrize("not_sent", [True, False])
def test_mcp_repo_preserves_transport_evidence(tmp_path, monkeypatch, not_sent):
    from local_ai_hub import mcp_server

    client = HubClient(auto_start=False)
    transport = Mock(side_effect=_TransportFailure(
        ConnectionRefusedError(), request_not_sent=not_sent,
    ))
    monkeypatch.setattr(client, "_open", transport)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", None)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *a, **k: None)
    try:
        _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "search", "root": str(tmp_path), "query": "local", "search_mode": "lexical",
        }))
        assert result["retryable"] is False
        if not_sent:
            assert result["request_not_sent"] is True and result["terminal"] is True
            assert result.get("outcome_unknown") is False
        else:
            assert result["outcome_unknown"] is True
            # Terminal describes the client attempt, not the remote outcome.
            fallback_allowed = (result.get("terminal") is True and result.get("retryable") is False
                                and not result.get("outcome_unknown") and not result.get("in_progress"))
            assert not fallback_allowed
            # Search is explicitly replay-safe inside the client. Once the
            # final unknown outcome is returned, the host must not replay it.
            assert transport.call_count == 2
    finally:
        client.close()
