from types import SimpleNamespace

import pytest

from local_ai_hub import http_server, mcp_server
from local_ai_hub.http_post_tasks import _handle_agent_state_tasks_impl


@pytest.mark.parametrize(
    ("actor", "peer", "allowed"),
    [
        ("local", ("127.0.0.1", 1234), True),
        ("local", ("::1", 1234), True),
        ("unrecognized", ("127.0.0.1", 1234), False),
        ("local", ("192.0.2.1", 1234), False),
        ("local", None, False),
    ],
)
def test_language_annotation_requires_canonical_local_http_operator(monkeypatch, tmp_path, actor, peer, allowed):
    calls = []

    def handle(operation, **kwargs):
        calls.append((operation, kwargs))
        return {"success": True}

    app = SimpleNamespace(
        agent_tasks=SimpleNamespace(state_store=SimpleNamespace(enabled=True)),
        laya_candidates=SimpleNamespace(handle=handle), evidence=object(),
    )
    monkeypatch.setattr(http_server, "APP", app)
    responses = []
    handler = SimpleNamespace(
        _authorization_actor=actor, client_address=peer, _authorization_root=str(tmp_path),
        _agent=lambda: "agent",
        _send=lambda status, body: responses.append((status, body)),
    )
    operation = {"action": "annotate_language", "candidate_id": "candidate-1",
                 "language": "cs", "evidence_ids": ["ev-1"]}
    _handle_agent_state_tasks_impl(handler, {"action": "curate_dataset", "root": str(tmp_path),
                                            "laya_operation": operation})
    assert responses[0][0] == (200 if allowed else 403)
    assert len(calls) == int(allowed)
    if allowed:
        assert calls[0][0] == operation
        assert calls[0][1]["local_operator"] is True


def test_mcp_cannot_assert_operator_language(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    calls = []
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(post=lambda *a, **k: calls.append((a, k))))
    result = mcp_server.local_ai_coord(
        action="curate_dataset", root=str(tmp_path),
        laya_operation={"action": "annotate_language", "candidate_id": "candidate-1",
                        "language": "cs", "evidence_ids": ["ev-1"]},
    )
    assert result["success"] is False
    assert result["status_code"] == 403
    assert not calls
