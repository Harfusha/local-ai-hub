from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time

import pytest

from local_ai_hub.magnitude_transport import admitted_stream_opener, build_payload, request_stream


def event(**fields):
    return ("data: " + json.dumps(fields) + "\n").encode()


def test_text_translation_preserves_context_and_options():
    body = build_payload("/api/chat", {
        "model": "nemo95", "messages": [{"role": "user", "content": "Hello"}],
        "options": {"num_ctx": 4096, "num_predict": 32, "temperature": 0.1},
    }, alias="native", context=8192)
    assert body["model"] == "native"
    assert body["messages"] == [{"role": "user", "content": "Hello"}]
    assert body["max_tokens"] == 32
    assert body["stream_options"] == {"include_usage": True}


def test_native_option_names_are_translated():
    body = build_payload("/api/chat", {"model": "nemo95", "messages": [], "think": False,
                                     "options": {"repeat_penalty": 1.12}}, alias="native", context=8192)
    assert body["repetition_penalty"] == 1.12 and body["enable_thinking"] is False
    assert "repeat_penalty" not in body and "reasoning_effort" not in body


@pytest.mark.parametrize("fmt,expected", [
    ("json", {"type": "json_object"}),
    ({"type": "object", "properties": {"answer": {"type": "string"}}},
     {"type": "json_schema", "json_schema": {"name": "hub_response", "strict": True,
       "schema": {"type": "object", "properties": {"answer": {"type": "string"}}}}}),
])
def test_native_structured_text_format_preserves_schema(fmt, expected):
    body = build_payload("/api/chat", {"model": "nemo95", "messages": [], "format": fmt},
                         alias="native", context=8192)
    assert body["response_format"] == expected


def test_unqualified_grammar_and_conflicting_formats_are_rejected():
    for fields in ({"response_format": {"type": "grammar", "grammar": "root ::= x"}},
                   {"format": "json", "response_format": {"type": "text"}}):
        with pytest.raises(ValueError):
            build_payload("/api/chat", {"model": "nemo95", "messages": [], **fields},
                          alias="native", context=8192)


def test_policy_generated_text_and_json_request_reaches_native_contract():
    from local_ai_hub.model_policy import ModelExecutionPolicy

    config = {"magnitude": {"enabled": True, "model": "nemo95", "context_tokens": 8192}}
    payload, _ = ModelExecutionPolicy(config).apply_payload("nemo95", {
        "model": "nemo95", "messages": [{"role": "user", "content": "Hello"}], "format": "json",
    })
    assert "repeat_last_n" not in payload["options"]
    body = build_payload("/api/chat", payload, alias="native", context=8192)
    assert body["response_format"] == {"type": "json_object"}
    assert body["repetition_penalty"] == payload["options"]["repeat_penalty"]


def test_thinking_budget_is_preserved_and_conflicts_are_rejected():
    payload = {"model": "nemo95", "messages": [], "think": True, "thinking_budget_tokens": 128}
    body = build_payload("/api/chat", payload, alias="native", context=8192)
    assert body["enable_thinking"] is True and body["thinking_budget_tokens"] == 128
    with pytest.raises(ValueError):
        build_payload("/api/chat", {**payload, "think": False}, alias="native", context=8192)


@pytest.mark.parametrize("extra", [
    {"tools": []}, {"think": "high"}, {"images": ["data"]},
    {"options": {"num_ctx": 8193}}, {"options": {"unknown": 1}},
    {"messages": [{"role": "user", "content": "x", "images": []}]},
])
def test_unqualified_requests_are_not_sent(extra):
    def forbidden(*args, **kwargs):
        pytest.fail("Unqualified request was dispatched")

    result = request_stream("/api/chat", {"model": "nemo95", **extra}, alias="native",
                            context=8192, open_stream=forbidden, deadline=time.monotonic() + 10)
    assert result["request_not_sent"] and result["operation_not_started"]


def test_stream_preserves_usage_and_provider_identity():
    @contextmanager
    def opener(path, body, *, on_dispatch, **kwargs):
        assert path == "/v1/chat/completions" and body["model"] == "native"
        on_dispatch(time.monotonic())
        yield iter([
            event(model="native", choices=[{"index": 0, "delta": {"content": "Hi"}}]),
            event(model="native", choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}],
                  usage={"prompt_tokens": 3, "completion_tokens": 1}),
            b"data: [DONE]\n",
        ])

    chunks = []
    result = request_stream("/api/chat", {"model": "nemo95", "messages": []},
                            alias="native", context=8192, open_stream=opener,
                            deadline=time.monotonic() + 10, on_chunk=chunks.append)
    assert result["done"] and result["message"]["content"] == "Hi"
    assert result["_lah_provider"] == "magnitude" and result["eval_count"] == 1
    assert chunks == ["Hi"]


def test_dispatched_incomplete_stream_has_unknown_outcome():
    @contextmanager
    def opener(path, body, *, on_dispatch, **kwargs):
        on_dispatch(time.monotonic())
        yield iter([event(model="different", choices=[])])

    result = request_stream("/api/chat", {"model": "nemo95", "messages": []},
                            alias="native", context=8192, open_stream=opener,
                            deadline=time.monotonic() + 10)
    assert result["outcome_unknown"] and not result["request_not_sent"]
    assert result["_lah_provider"] == "magnitude"


@pytest.mark.parametrize("endpoint", ["/api/chat", "/api/generate"])
def test_unqualified_tool_output_is_rejected(endpoint):
    @contextmanager
    def opener(path, body, *, on_dispatch, **kwargs):
        on_dispatch(time.monotonic())
        yield iter([event(model="native", choices=[{"index": 0, "delta": {
            "tool_calls": [{"index": 0, "id": "call", "function": {"name": "x", "arguments": "{}"}}]
        }}])])

    result = request_stream(endpoint, {"model": "nemo95"}, alias="native", context=8192,
                            open_stream=opener, deadline=time.monotonic() + 10)
    assert not result.get("done") and "unqualified tool calls" in result["error"]


@pytest.mark.parametrize("redirect", [False, True])
def test_owned_loopback_transport_never_redirects_or_sends_without_guard(monkeypatch, redirect):
    from local_ai_hub import llama_cpp

    monkeypatch.setattr(llama_cpp, "_http_proxy_for_url", lambda _url: None)
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers["Authorization"], body))
            if redirect:
                self.send_response(307)
                self.send_header("Location", "/elsewhere")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(event(model="native", choices=[{
                "index": 0, "delta": {"content": "Hi"}, "finish_reason": "stop",
            }], usage={"prompt_tokens": 2, "completion_tokens": 1}) + b"data: [DONE]\n")

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    try:
        for allowed in (False, {"state": "rejected"}, True):
            opener = admitted_stream_opener(origin, token="test-token",
                                            verify_owner_and_admission=lambda _peer: allowed)
            result = request_stream("/api/chat", {"model": "nemo95", "messages": []},
                                    alias="native", context=8192, open_stream=opener,
                                    deadline=time.monotonic() + 5)
            if allowed is not True:
                assert result["request_not_sent"] and received == []
            elif redirect:
                assert result["outcome_unknown"] and len(received) == 1
            else:
                assert result["done"] and result["response"] == "Hi"
                assert received[0][0:2] == ("/v1/chat/completions", "Bearer test-token")
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("origin", [
    "https://127.0.0.1:1234", "http://localhost:1234", "http://192.0.2.1:1234",
    "http://127.0.0.1:1234/path", "http://user@127.0.0.1:1234",
])
def test_rejects_nonliteral_or_nonlocal_origins(origin):
    with pytest.raises(ValueError):
        admitted_stream_opener(origin, token="test", verify_owner_and_admission=lambda _: True)


def test_loopback_stream_cancellation_interrupts_blocked_read(monkeypatch):
    from local_ai_hub import llama_cpp

    monkeypatch.setattr(llama_cpp, "_http_proxy_for_url", lambda _url: None)
    stop = threading.Event()
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(event(model="native", choices=[{
                "index": 0, "delta": {"content": "first"},
            }]))
            self.wfile.flush()
            release.wait(5)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        opener = admitted_stream_opener(f"http://127.0.0.1:{server.server_port}", token="test",
                                        verify_owner_and_admission=lambda _: True)
        started = time.monotonic()
        result = request_stream("/api/chat", {"model": "nemo95", "messages": []},
                                alias="native", context=8192, open_stream=opener,
                                deadline=started + 4, should_stop=stop.is_set,
                                on_chunk=lambda _: stop.set())
        assert stop.is_set() and result["outcome_unknown"]
        assert time.monotonic() - started < 3
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join()
