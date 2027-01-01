import json

import pytest

from local_ai_hub import recipe_llama_measurement as m


def event(content=None, finish=None, model="owned", usage=None):
    choices = [] if usage is not None and content is None and finish is None else [
        {"index": 0, "delta": {"content": content}, "finish_reason": finish}]
    return b"data: " + json.dumps({"model": model, "choices": choices, "usage": usage}).encode() + b"\n"


class Connection:
    def __init__(self, lines):
        self.lines = iter(lines)
        self.status = 200
        self.closed = False
        self.body = None

    def request(self, method, path, body, headers):
        assert (method, path) == ("POST", "/v1/chat/completions")
        self.body = json.loads(body)

    def getresponse(self):
        return self

    def readline(self, limit):
        return next(self.lines, b"")

    def close(self):
        self.closed = True


def setup(monkeypatch, lines):
    conn = Connection(lines)
    monkeypatch.setattr(m.http.client, "HTTPConnection", lambda *a, **k: conn)
    args = dict(port=12345, model_alias="owned", identity={k: "a" * 64 for k in m._IDENTITY},
                prompt={"id": "1", "language": "cs", "phase": "warm",
                        "messages": [{"role": "user", "content": "source"}]},
                seed=3, max_tokens=40, timeout_seconds=10, current=lambda: True,
                sample_memory=lambda: (123, 0))
    return conn, args


def test_stream_measures_complete_output_and_closes(monkeypatch):
    conn, args = setup(monkeypatch, [event('{"x":'), event('1}'), event(finish="stop"),
                                     event(usage={"completion_tokens": 4}), b"data: [DONE]\n"])
    result = m.measure_owned_llama_chat(**args)
    assert result["text"] == '{"x":1}' and result["complete"]
    assert result["output_tokens"] == 4 and result["ram_bytes"] == 123
    assert result["energy_j"] is None
    assert 0 <= result["ttft_ms"] <= result["elapsed_ms"]
    assert conn.closed and conn.body["seed"] == 3 and conn.body["temperature"] == 0
    assert result["input_sha256"] == m._digest(args["prompt"])


def test_terminal_usage_may_share_the_finish_frame(monkeypatch):
    conn, args = setup(monkeypatch, [event('{"x":'), event('1}', finish="stop",
                                                          usage={"completion_tokens": 4}),
                                     b"data: [DONE]\n"])
    result = m.measure_owned_llama_chat(**args)
    assert result["text"] == '{"x":1}' and result["complete"]
    assert result["output_tokens"] == 4 and conn.closed


def test_length_is_incomplete(monkeypatch):
    conn, args = setup(monkeypatch, [event("partial"), event(finish="length"),
                                     event(usage={"completion_tokens": 40}), b"data: [DONE]\n"])
    assert not m.measure_owned_llama_chat(**args)["complete"]
    assert conn.closed


@pytest.mark.parametrize("lines", [
    [event("wrong", model="other")],
    [event("partial"), b"data: [DONE]\n"],
    [event("partial"), event(finish="stop"), b"data: [DONE]\n"],
    # Usage before the finish cannot account for the complete output.
    [event('{"x":'), event(usage={"completion_tokens": 2}), event("1}"),
     event(finish="stop"), b"data: [DONE]\n"],
    [event('{"x":', usage={"completion_tokens": 2}), event("1}"),
     event(finish="stop"), b"data: [DONE]\n"],
    # A generation/empty metadata frame after finish is not a usage receipt.
    [event('{"x":1}'), event(finish="stop"), event(),
     event(usage={"completion_tokens": 4}), b"data: [DONE]\n"],
    [event('{"x":1}'), event(finish="stop"),
     b'data: {"model":"owned","choices":[],"usage":null}\n',
     event(usage={"completion_tokens": 4}), b"data: [DONE]\n"],
    [event('{"x":1}'), event(finish="stop"), event(usage={"completion_tokens": 4}),
     event(usage={"completion_tokens": 4}), b"data: [DONE]\n"],
])
def test_invalid_stream_fails_closed(monkeypatch, lines):
    conn, args = setup(monkeypatch, lines)
    with pytest.raises(ValueError):
        m.measure_owned_llama_chat(**args)
    assert conn.closed


def test_lost_owner_never_dispatches(monkeypatch):
    conn, args = setup(monkeypatch, [])
    args["current"] = lambda: False
    with pytest.raises(RuntimeError, match="owner_lost"):
        m.measure_owned_llama_chat(**args)
    assert conn.body is None
