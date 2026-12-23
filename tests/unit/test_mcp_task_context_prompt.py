from types import SimpleNamespace

import local_ai_hub
from local_ai_hub.mcp_task_context import _load_task_context, _attach_task_context_receipt


def test_task_context_identity_stays_in_response_metadata(monkeypatch):
    raw = {"success": True, "complete": True, "task_context": {
        "success": True, "complete": True, "text": "bounded task facts",
        "context_id": "context-123", "etag": "revision-456", "evidence_ids": ["evidence-789"],
    }}
    client = SimpleNamespace(post=lambda *args, **kwargs: raw)
    services = SimpleNamespace(CLIENT=client, _client_root=lambda root: root, _timeout=lambda kind: 1)
    monkeypatch.setattr(local_ai_hub, "mcp_server", services, raising=False)
    prompt, metadata = _load_task_context(task_id="task", root="root", context="user input")
    assert "bounded task facts" in prompt and "evidence-789" in prompt
    assert "context-123" not in prompt and "revision-456" not in prompt
    result = _attach_task_context_receipt({"success": True}, metadata)
    assert result["task_context_id"] == "context-123"
    assert result["task_context_etag"] == "revision-456"
    assert result["task_context_evidence_ids"] == ["evidence-789"]
