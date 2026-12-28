import json
import pytest
from local_ai_hub.basalt_transport import build_chat_payload, parse_chat_stream


def event(delta=None, *, finish=None, usage=None, model="native"):
    row = {"model": model, "choices": [] if delta is None and finish is None else [{"index": 0, "delta": delta or {}, "finish_reason": finish}]}
    if usage is not None:
        row["usage"] = usage
    return "data: " + json.dumps(row)


USAGE = {"prompt_tokens": 9, "completion_tokens": 12}
DONE = "data: [DONE]"


def test_payload_preserves_effort_and_openai_schema_without_fake_limit():
    p = build_chat_payload("/api/generate", {"prompt": "test", "system": "rules", "options": {"num_ctx": 32768, "num_predict": -1, "repeat_penalty": 1.1}, "format": {"type": "object"}, "think": True}, "native", context=32768, effort="max")
    assert p["reasoning_effort"] == "max"
    assert p["max_tokens"] == -1
    assert p["repetition_penalty"] == 1.1
    assert p["messages"] == [{"role": "system", "content": "rules"}, {"role": "user", "content": "test"}]
    assert p["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert p["stream_options"]["include_usage"] is True


def test_explicit_thinking_off_overrides_effort():
    p = build_chat_payload("/api/generate", {"prompt": "x", "think": False}, "native", context=4096, effort="max")
    assert p["reasoning_effort"] == "none"


@pytest.mark.parametrize("payload", [{"raw": True}, {"options": {"num_ctx": 8192}}, {"tools": [{"type": "function"}]}, {"images": ["YQ=="]}])
def test_reject_unqualified_capabilities(payload):
    with pytest.raises(ValueError):
        build_chat_payload("/api/generate", {"prompt": "x", **payload}, "native", context=4096)


def test_tool_history_convert_and_require_identity():
    messages = [{"role": "assistant", "content": "", "tool_calls": [{"id": "call1", "function": {"name": "inspect", "arguments": {"k": 1}}}]}, {"role": "tool", "tool_call_id": "call1", "content": "ok"}]
    p = build_chat_payload("/api/chat", {"messages": messages}, "native", context=4096, allow_tools=True)
    assert json.loads(p["messages"][0]["tool_calls"][0]["function"]["arguments"]) == {"k": 1}
    messages[1]["tool_call_id"] = "foreign"
    with pytest.raises(ValueError):
        build_chat_payload("/api/chat", {"messages": messages}, "native", context=4096, allow_tools=True)


def test_stream_keeps_reasoning_separate_and_measured_usage():
    text, think = [], []
    r = parse_chat_stream([event({"reasoning_content": "reason"}), event({"content": "answer"}), event(finish="stop"), event(usage=USAGE), DONE], model="logical", endpoint="/api/chat", alias="native", on_chunk=text.append, on_thinking=think.append)
    assert r["done"] and r["eval_count"] == 12 and r["prompt_eval_count"] == 9
    assert r["response"] == "answer" and text == ["answer"] and think == ["reason"]
    assert r["_lah_provider"] == "basalt-cuda"


def test_tool_stream_accumulates_only_complete_calls():
    first = event({"tool_calls": [{"index": 0, "id": "call", "function": {"name": "read", "arguments": '{"name":'}}]})
    second = event({"tool_calls": [{"index": 0, "function": {"arguments": '"test"}'}}]})
    r = parse_chat_stream([first, second, event(finish="tool_calls"), event(usage=USAGE), DONE], model="logical", endpoint="/api/chat", alias="native", allowed_tool_names=frozenset({"read"}))
    assert r["message"]["tool_calls"][0]["function"]["arguments"] == {"name": "test"}
    for tail in ([event(finish="length"), event(usage=USAGE), DONE], [event(finish="tool_calls"), event(usage=USAGE), DONE]):
        bad = parse_chat_stream([first, *tail], model="logical", endpoint="/api/chat", alias="native", allowed_tool_names=frozenset({"read"}))
        assert bad["success"] is False and "message" not in bad and not bad["retryable"]


@pytest.mark.parametrize("lines", [[event({"content": "x"}), event(finish="stop"), DONE], [event(finish="stop"), event(usage=USAGE)], [event({"content": "x"}, model="other"), DONE], ["data: bad json"]])
def test_fail_closed_on_unverified_terminal_or_wrong_identity(lines):
    r = parse_chat_stream(lines, model="logical", endpoint="/api/chat", alias="native")
    assert r["success"] is False and not r["retryable"]


@pytest.mark.parametrize("value",["https://example.invalid/a.png","file:///C:/private.png","C:/private.png"])
def test_vision_transport_rejects_file_and_remote_urls(value):
    with pytest.raises(ValueError):
        build_chat_payload("/api/generate",{"prompt":"describe","images":[value]},"native",context=4096,allow_images=True)
    with pytest.raises(ValueError):
        build_chat_payload("/api/chat",{"messages":[{"role":"user","content":[{"type":"image_url","image_url":{"url":value}}]}]},"native",context=4096,allow_images=True)
