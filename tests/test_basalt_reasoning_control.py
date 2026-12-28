import json
import time
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import pytest
from local_ai_hub.basalt_transport import parse_chat_stream
from local_ai_hub.basalt_runtime import BasaltConfig, BasaltRuntime
from local_ai_hub.basalt_provider import BasaltProvider, BasaltRoute

RID = "chatcmpl-" + "a" * 24
OTHER = "chatcmpl-" + "b" * 24
BLOCK = "A distinct hypothesis is tested against its evidence, then compared with an alternative. " * 4
REPEATED = BLOCK * 20
USAGE = {"prompt_tokens": 9, "completion_tokens": 1000}


def event(delta=None, *, finish=None, usage=None, rid=RID):
    row = {"id": rid, "model": "native", "choices": [] if delta is None and finish is None else [
        {"index": 0, "delta": delta or {}, "finish_reason": finish}]}
    if usage is not None:
        row["usage"] = usage
    return "data: " + json.dumps(row)


def run(lines, control, **kwargs):
    return parse_chat_stream(lines, model="logical", endpoint="/api/chat", alias="native",
                             request_id=RID, answer_now=control, allowed_tool_names=frozenset({"inspect"}), **kwargs)


def terminal():
    return [event({"content": "verified answer"}), event(finish="stop"), event(usage=USAGE), "data: [DONE]"]


@pytest.mark.parametrize("chunk_size", [1, 17, 256, len(REPEATED)])
def test_repeated_hidden_block_steers_once_and_keeps_original_terminal_answer(chunk_size):
    control = Mock(return_value="acknowledged")
    chunks = [event({"reasoning_content": REPEATED[i:i + chunk_size]})
              for i in range(0, len(REPEATED), chunk_size)]
    result = run([*chunks, *terminal()], control)
    assert result["done"] and result["response"] == "verified answer"
    control.assert_called_once_with()
    assert result["reasoning_control"]["outcome"] == "acknowledged"
    assert "hypothesis" not in json.dumps(result)


@pytest.mark.parametrize("thinking", [
    " ".join(f"Hypothesis {i} has independent evidence {i * i + 17}." for i in range(1200)),
    "---\n" * 3000,
    "\n" * 4500,
], ids=["diverse", "punctuation", "whitespace"])
def test_long_reasoning_without_repeated_meaningful_block_is_not_cut(thinking):
    control = Mock(return_value="acknowledged")
    result = run([event({"reasoning_content": thinking}), *terminal()], control)
    assert result["done"]
    control.assert_not_called()


@pytest.mark.parametrize("before", [
    event({"content": "already answering"}),
    event({"tool_calls": [{"index": 0, "id": "call", "function": {"name": "inspect", "arguments": "{}"}}]}),
    event({"reasoning_content": "reason"}, rid=OTHER),
    event({"reasoning_content": "reason"}, rid=None),
])
def test_visible_tool_or_unverified_request_identity_never_steers(before):
    control = Mock(return_value="acknowledged")
    run([before, event({"reasoning_content": REPEATED}), *terminal()], control)
    control.assert_not_called()


@pytest.mark.parametrize("outcome", ["refused", "not_found", "unconfirmed", "not_sent"])
def test_control_failure_never_retries_and_original_stream_remains_authoritative(outcome):
    control = Mock(return_value=outcome)
    result = run([event({"reasoning_content": REPEATED}), event({"reasoning_content": REPEATED}), *terminal()], control)
    assert result["done"] and result["response"] == "verified answer"
    control.assert_called_once_with()
    assert result["reasoning_control"]["outcome"] == outcome


def test_wrap_without_real_terminal_answer_is_not_success():
    control = Mock(return_value="acknowledged")
    result = run([event({"reasoning_content": REPEATED}), event(finish="stop"), event(usage=USAGE), "data: [DONE]"], control)
    assert result["success"] is False and result["_lah_backend_completed"] is True
    assert result["retryable"] is False and result["_lah_repetition_loop_detected"] is True
    control.assert_called_once_with()
    incomplete = run([event({"reasoning_content": REPEATED}), event({"content": "partial"})], Mock(return_value="acknowledged"))
    assert incomplete["success"] is False and not incomplete.get("_lah_backend_completed")


def test_cancelled_stream_does_not_send_control():
    control = Mock(return_value="acknowledged")
    result = run([event({"reasoning_content": REPEATED})], control, should_stop=lambda: True)
    assert result["preempted"] is True and result["success"] is False
    control.assert_not_called()


def runtime():
    r = BasaltRuntime(BasaltConfig(Path("exe"), Path("py"), Path("pack"), "native"))
    r._ready = Mock(); r._process = Mock(); r._process.poll.return_value = None
    r._process_created_at = 17.0; r._port = 32001; r._key = "test-key"
    return r


@pytest.mark.parametrize("status,expected", [(200, "acknowledged"), (404, "not_found"), (409, "refused"), (500, "unconfirmed")])
def test_exact_owned_answer_now_control_is_one_authenticated_post(status, expected):
    r = runtime(); calls = []
    original = Mock(headers={"X-Request-Id": RID}, _lah_basalt_stream_owner=r._stream_owner())
    @contextmanager
    def fake_open(req, deadline, should_stop, before_send, on_dispatch):
        assert req.full_url == "http://127.0.0.1:32001/v1/answer_now"
        assert req.get_header("Authorization") == "Bearer test-key"
        assert json.loads(req.data) == {"request_id": RID}
        before_send(req.full_url, ("127.0.0.1", 32001))
        calls.append(req.full_url)
        if status != 200:
            raise HTTPError(req.full_url, status, "synthetic", {}, BytesIO())
        yield BytesIO(json.dumps({"object": "answer_now", "request_id": RID, "state": "thinking"}).encode())
    with patch.object(r, "_owns_listener", return_value=True), patch("local_ai_hub.basalt_runtime._open_interruptible_response", fake_open):
        control = r.answer_now_for(original, RID, deadline=time.monotonic() + 10)
        assert control() == expected
        assert control() == "not_sent" and len(calls) == 1


def test_answer_now_rejects_bad_header_changed_owner_and_cancelled():
    r = runtime(); original = Mock(headers={"X-Request-Id": RID}, _lah_basalt_stream_owner=r._stream_owner())
    with patch.object(r, "_open") as open_response:
        assert r.answer_now_for(original, OTHER, deadline=time.monotonic()+10) is None
        assert r.answer_now_for(Mock(headers={"X-Request-Id": "bad"}), "bad", deadline=time.monotonic()+10) is None
        control = r.answer_now_for(original, RID, deadline=time.monotonic()+10)
        r._process_created_at = 18.0
        assert control() == "not_sent"
        original._lah_basalt_stream_owner = r._stream_owner()
        control = r.answer_now_for(original, RID, deadline=time.monotonic()+10, should_stop=lambda: True)
        assert control() == "not_sent"
        open_response.assert_not_called()


def test_provider_uses_exact_live_original_stream_and_single_owned_control(caplog):
    r = runtime(); sent = []
    caplog.set_level("INFO", logger="local_ai_hub.basalt_transport")

    class Stream(list):
        headers = {"X-Request-Id": RID}
        def close(self):
            pass

    original = Stream([event({"reasoning_content": REPEATED}), *terminal()])

    @contextmanager
    def fake_open(req, deadline, should_stop, before_send, on_dispatch):
        before_send(req.full_url, ("127.0.0.1", 32001))
        assert req.get_header("Authorization") == "Bearer test-key"
        sent.append(req.full_url.rsplit("/", 1)[-1])
        if req.full_url.endswith("/chat/completions"):
            if on_dispatch:
                on_dispatch(time.monotonic())
            yield original
        else:
            assert json.loads(req.data) == {"request_id": RID}
            yield BytesIO(json.dumps({"object": "answer_now", "request_id": RID, "state": "thinking"}).encode())

    with patch.object(r, "_owns_listener", return_value=True), patch("local_ai_hub.basalt_runtime._open_interruptible_response", fake_open):
        provider = BasaltProvider(BasaltRoute("logical", r.config), runtime=r)
        result = provider.request_stream("/api/generate", {"model": "logical", "prompt": "test"}, deadline=time.monotonic()+10)
        assert result["done"] and result["response"] == "verified answer"
        assert sent == ["completions", "answer_now"]
        assert r.answer_now_for(original, RID, deadline=time.monotonic()+10) is None
        assert "outcome=acknowledged" in caplog.text
        assert "hypothesis" not in caplog.text and RID not in caplog.text


def test_control_callback_cannot_outlive_the_original_stream():
    r = runtime(); original = Mock(headers={"X-Request-Id": RID})

    @contextmanager
    def fake_open(req, deadline, should_stop, before_send, on_dispatch):
        assert req.full_url.endswith("/chat/completions")
        before_send(req.full_url, ("127.0.0.1", 32001))
        yield original

    with patch.object(r, "_owns_listener", return_value=True), patch("local_ai_hub.basalt_runtime._open_interruptible_response", fake_open):
        with r.open_stream("/v1/chat/completions", {"model": "native"}, deadline=time.monotonic()+10) as stream:
            control = r.answer_now_for(stream, RID, deadline=time.monotonic()+10)
            assert control is not None
        assert control() == "not_sent"


def test_control_owner_changed_immediately_before_send_is_refused():
    r = runtime(); original = Mock(headers={"X-Request-Id": RID}, _lah_basalt_stream_owner=r._stream_owner())
    wire = []

    @contextmanager
    def fake_open(req, deadline, should_stop, before_send, on_dispatch):
        r._process_created_at += 1
        before_send(req.full_url, ("127.0.0.1", 32001))
        wire.append(req)
        yield BytesIO(b"{}")

    with patch.object(r, "_owns_listener", return_value=True), patch("local_ai_hub.basalt_runtime._open_interruptible_response", fake_open):
        control = r.answer_now_for(original, RID, deadline=time.monotonic()+10)
        assert control() == "unconfirmed" and not wire
        assert control() == "not_sent"
