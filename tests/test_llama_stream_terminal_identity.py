"""Synthetic in-memory transport witnesses; no inference/server process."""
import json
import time
from contextlib import nullcontext
from io import BytesIO

import pytest
from local_ai_hub import llama_cpp as module


def _call(monkeypatch, events, *, raw=False):
    router = module.LlamaCppRouter({"llama_cpp": {"mode": "on", "models": {
        "logical": {"url": "http://127.0.0.1:12438", "served_model": "served"},
    }}})
    monkeypatch.setattr(router, "ensure_model", lambda *a, **k: True)
    dispatch, attempts = [], []
    def response(req, *args, **kwargs):
        dispatch.append(json.loads(req.data))
        if callback := kwargs.get("on_dispatch"):
            callback(time.monotonic())
        return BytesIO(b"".join(b"data: " + (event.encode() if isinstance(event, str) else json.dumps(event).encode()) + b"\n\n" for event in events))
    monkeypatch.setattr(module, "_open_interruptible_response", response)
    monkeypatch.setattr(module, "_cancel_response_on_stop", lambda *a, **k: nullcontext())
    chunks, reasoning = [], []
    result = router.request_stream("/api/generate", {"model": "logical", "prompt": "x", "raw": raw}, chunks.append,
                                   on_thinking=reasoning.append, on_request_attempt=lambda *args: attempts.append(args))
    assert len(dispatch) == len(attempts) == 1 and dispatch[0]["model"] == "served"
    assert attempts[0][1] == (result.get("done") is True and result.get("done_reason") != "length")
    return result, chunks, reasoning


def _frame(content=None, *, finish=None, model="served", rid="request-one", raw=False):
    delta = {} if content is None else {"content": content}
    choice = {"index": 0, "finish_reason": finish, **({"text": content or ""} if raw else {"delta": delta})}
    return {"id": rid, "model": model, "choices": [choice]}


def _usage(**kw):
    return {"id": "request-one", "model": "served", "choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2}, **kw}


@pytest.mark.parametrize("bad", [
    _frame("foreign", model="another-model"),
    _frame("foreign", rid="request-two"),
    {"model": "served", "choices": [{"index": 0, "delta": {"content": "foreign"}}]},
    _frame("foreign", finish="unknown"),
    {"id": "request-one", "model": "served", "choices": [{"index": False, "delta": {"content": "foreign"}}]},
    {"id": "request-one", "model": "served", "choices": [{"index": 0, "delta": {"content": "foreign"}}, {"index": 1, "delta": {"content": "other"}}]},
    {"id": "request-one", "model": "served", "choices": [{"index": 1, "delta": {"content": "foreign"}}]},
])
def test_foreign_or_multiple_choice_never_reaches_callbacks(monkeypatch, bad):
    result, chunks, thought = _call(monkeypatch, [_frame("local"), bad, _frame(finish="stop"), "[DONE]"])
    assert chunks == ["local"] and thought == []
    assert result["success"] is False and result["outcome_unknown"] is True
    assert result["terminal"] is True and result["retryable"] is False and not result.get("done")
    assert "response" not in result


@pytest.mark.parametrize("tail", [
    [_frame("late")], [_frame(finish="length")], [_usage(), _usage()],
    [{"id": "request-one", "model": "served", "choices": [{"index": 0, "delta": {"reasoning": "late"}}]}],
    [_usage(model="foreign-model")],
    [_usage(usage={"prompt_tokens": True, "completion_tokens": 9})],
    [{"id": "request-one", "model": "served", "error": "synthetic private diagnostic"}],
])
def test_only_one_terminal_usage_frame_permitted(monkeypatch, tail):
    result, chunks, thought = _call(monkeypatch, [_frame("local", finish="stop"), *tail, "[DONE]"])
    assert chunks == ["local"] and thought == []
    assert result["success"] is False and result["outcome_unknown"] is True
    assert result["terminal"] is True and result["retryable"] is False and not result.get("done")
    assert "response" not in result
    assert "synthetic private diagnostic" not in repr(result)


def test_first_foreign_frame_never_reaches_callback(monkeypatch):
    result, chunks, thought = _call(monkeypatch, [_frame("foreign", model="another-model", finish="stop"), "[DONE]"])
    assert chunks == thought == []
    assert result["success"] is False and result["outcome_unknown"] is True
    assert result["terminal"] is True and result["retryable"] is False


@pytest.mark.parametrize("raw", [False, True])
def test_valid_identity_and_usage_follow_terminal_receipt(monkeypatch, raw):
    result, chunks, thought = _call(monkeypatch, [_frame("ok", raw=raw), _frame("!", finish="stop", raw=raw), _usage(), "[DONE]"], raw=raw)
    assert chunks == ["ok", "!"] and thought == []
    assert result["done"] is True and result["model"] == "logical" and result["response"] == "ok!"
    assert result["done_reason"] == "stop" and result["prompt_eval_count"] == 9 and result["eval_count"] == 2


@pytest.mark.parametrize("marker", ["[DONE]", {"choices": [{"delta": {}, "finish_reason": "stop"}]}])
def test_existing_missing_identity_legacy_completion_contract(monkeypatch, marker):
    result, chunks, thought = _call(monkeypatch, [{"choices": [{"delta": {"content": "ok"}}]}, marker])
    assert result["done"] is True and result["response"] == "ok" and chunks == ["ok"] and thought == []


def test_foreign_error_is_not_exposed(monkeypatch):
    result, chunks, thought = _call(monkeypatch, [{"id": "request-one", "model": "foreign-model", "error": "synthetic private diagnostic"}])
    assert chunks == thought == []
    assert result["success"] is False and result["outcome_unknown"] is True
    assert result["terminal"] is True and result["retryable"] is False
    assert "synthetic private diagnostic" not in repr(result)


def test_usage_on_finish_frame_is_valid_but_cannot_be_overwritten(monkeypatch):
    final = {**_frame("ok", finish="stop"), "usage": {"prompt_tokens": 9, "completion_tokens": 2}}
    result, chunks, _ = _call(monkeypatch, [final, "[DONE]"])
    assert result["done"] and result["eval_count"] == 2 and chunks == ["ok"]
    invalid, chunks, _ = _call(monkeypatch, [final, _usage(), "[DONE]"])
    assert invalid["success"] is False and invalid["outcome_unknown"] is True and chunks == ["ok"]
