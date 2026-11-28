import asyncio
import json

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.token_accounting import json_tokens


@pytest.mark.parametrize("limit", [128, 256, 512, 1024, 4096])
def test_artifact_get_returns_exact_or_paged_prefix(tmp_path, monkeypatch, limit):
    store = ArtifactStore(tmp_path)
    content = "ž🙂\\x\n" * 900
    artifact_id = store.put(content, kind="text")
    def post(path, payload, **kwargs):
        return store.get(payload["artifact_id"], offset=payload.get("offset", 0),
                         max_chars=payload.get("max_chars", 4000))
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = mcp_server.local_ai_artifact(action="get", artifact_id=artifact_id, max_response_tokens=limit)
    assert result["success"] is True
    assert content.startswith(result["text"])
    assert result["next_offset"] == len(result["text"])
    assert result["next_offset"] <= 4000
    if result["next_offset"] < 4000:
        assert result["partial"] is result["truncated"] is True
        assert result["complete"] is False


@pytest.mark.parametrize("limit", [128, 256, 1024, 4096])
def test_wire_projection_never_silently_corrupts_page(tmp_path, limit):
    store = ArtifactStore(tmp_path)
    artifact_id = store.put("ž🙂\\x\n" * 900, kind="text")
    page = store.get(artifact_id, max_chars=4000)
    content, result = mcp_server._mcp_budget_payload(
        "local_ai_artifact", {"action": "get", "max_response_tokens": limit}, page,
    )
    if result.get("success"):
        assert page["text"].startswith(result["text"])
        assert result["next_offset"] == result["offset"] + len(result["text"])
        if result["text"] != page["text"]:
            assert result["partial"] is result["truncated"] is True
            assert result["complete"] is False
        assert json.loads(content[0].text)["text"] == page["text"]
    else:
        assert result.get("status_code") != 500
    wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in content],
            "structuredContent": result, "isError": False}
    assert json_tokens(wire) <= limit


def test_small_page_succeeds_and_offset_tracks_exact_text(tmp_path, monkeypatch):
    store = ArtifactStore(tmp_path)
    text = "ž🙂" * 200
    artifact_id = store.put(text, kind="text")
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda path, payload, **kwargs: store.get(
        payload["artifact_id"], offset=payload.get("offset", 0), max_chars=payload.get("max_chars", 4000)))
    result = mcp_server.local_ai_artifact(action="get", artifact_id=artifact_id,
                                          offset=10, max_chars=40, max_response_tokens=1024)
    assert result["success"] is True
    assert result["text"] == text[10:50]
    assert result["next_offset"] == 50


@pytest.mark.parametrize(
    ("action", "multi"), [("slice", False), ("slice", True), ("get", True), (None, False)],
    ids=["slice-window", "slice-multiple", "get-multiple", "default-get"],
)
@pytest.mark.parametrize("limit", [384, 4096])
def test_mcp_artifact_call_returns_complete_payload_or_paged_prefix(tmp_path, monkeypatch, action, multi, limit):
    store = ArtifactStore(tmp_path)
    text = "a\u0301🙂\\n\n" * 400
    artifact_id = store.put(text, kind="text")
    if multi:
        request = {"slices": [{"offset": 25, "max_chars": 200}, {"offset": 1102, "max_chars": 150}]}
        page = store.get_slices(artifact_id, **request)
        exact_fields = ("slices", "truncated", "budget_limited")
    else:
        request = {"offset": 13, "max_chars": 350}
        page = store.get(artifact_id, **request)
        exact_fields = ("offset", "text", "next_offset")
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_args, **_kwargs: page)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    if action is not None:
        request["action"] = action

    content, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_artifact", {
        "artifact_id": artifact_id, "max_response_tokens": limit, **request,
    }))
    wire_text = json.loads(content[0].text)
    assert result["success"] is True, result
    assert wire_text["success"] is True
    if multi:
        assert result["slices"] == wire_text["slices"]
        assert result["slices"]
        assert result["truncated"] is True if limit == 384 else result["truncated"] == page["truncated"]
    else:
        assert page["text"].startswith(result["text"])
        assert result["offset"] == page["offset"]
        assert result["next_offset"] == result["offset"] + len(result["text"])
        assert result["text"] == wire_text["text"]
        if limit == 384:
            assert result["partial"] is result["truncated"] is True
    wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in content],
            "structuredContent": result, "isError": False}
    assert json_tokens(wire) <= limit


@pytest.mark.parametrize("limit", [128, 256, 1024, 4096])
def test_multi_slice_is_exact_or_rejected(tmp_path, monkeypatch, limit):
    store = ArtifactStore(tmp_path)
    text = "abcž🙂" * 600
    artifact_id = store.put(text, kind="text")
    requested = [{"offset": 0, "max_chars": 800}, {"offset": 1000, "max_chars": 800}]
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda path, payload, **kwargs: store.get_slices(
        payload["artifact_id"], slices=payload["slices"]))
    result = mcp_server.local_ai_artifact(action="slice", artifact_id=artifact_id,
                                          slices=requested, max_response_tokens=limit)
    if result.get("success"):
        assert len(result["slices"]) == len(requested)
        for actual, requested_slice in zip(result["slices"], requested):
            assert actual["offset"] == requested_slice["offset"]
            assert text[actual["offset"]:].startswith(actual["text"])
    else:
        assert result.get("status_code") != 500
        assert "output contract failed" not in result["error"]
