"""Shared native SSE parser keeps exact provider and tool capabilities."""
from contextlib import contextmanager
import json
import time

import pytest

from local_ai_hub.basalt_transport import PROVIDER, parse_chat_stream
from local_ai_hub.magnitude_transport import request_stream


def frame(delta=None, *, finish=None, usage=None):
    row = {"model": "native", "choices": [{"index": 0, "delta": delta or {}}]}
    if finish is not None:
        row["choices"][0]["finish_reason"] = finish
    if usage is not None:
        row["usage"] = usage
    return "data: " + json.dumps(row)


USAGE = {"prompt_tokens": 3, "completion_tokens": 2}
DONE = "data: [DONE]"
TOOL = {"index": 0, "id": "tool-1", "type": "function",
        "function": {"name": "read", "arguments": "{}"}}


@pytest.mark.parametrize(("provider_args", "expected_provider", "label"), [
    ({}, PROVIDER, "Basalt"),
    ({"provider": "magnitude", "provider_name": "Magnitude", "allow_tool_calls": False},
     "magnitude", "Magnitude"),
])
def test_shared_native_parser_retains_provider_on_success_and_failure(provider_args, expected_provider, label):
    valid = [frame({"content": "answer"}), frame(finish="stop", usage=USAGE), DONE]
    complete = parse_chat_stream(valid, model="logical", endpoint="/api/chat", alias="native", **provider_args)
    assert complete["done"] is True
    assert complete["message"]["content"] == "answer"
    assert complete["prompt_eval_count"] == 3 and complete["eval_count"] == 2
    assert complete["_lah_provider"] == expected_provider
    incomplete = parse_chat_stream(valid[:-1], model="logical", endpoint="/api/chat", alias="native", **provider_args)
    assert incomplete["success"] is False and incomplete["incomplete_stream"] is True
    assert incomplete["_lah_provider"] == expected_provider and label in incomplete["error"]
    assert incomplete["retryable"] is False and "message" not in incomplete


def test_explicit_magnitude_tool_prohibition_precedes_all_callbacks_even_with_allowed_name():
    visible, thinking = [], []
    result = parse_chat_stream(
        [frame({"content": "not admitted", "reasoning_content": "not admitted", "tool_calls": [TOOL]}),
         frame(finish="tool_calls", usage=USAGE), DONE],
        model="logical", endpoint="/api/chat", alias="native", provider="magnitude",
        provider_name="Magnitude", allow_tool_calls=False, allowed_tool_names=frozenset({"read"}),
        on_chunk=visible.append, on_thinking=thinking.append,
    )
    assert result["success"] is False and result["_lah_provider"] == "magnitude"
    assert result["error_code"] == "magnitude_tool_result_unqualified"
    assert result["_lah_partial_response"] is False and result["retryable"] is False
    assert not visible and not thinking and "message" not in result


def test_actual_magnitude_transport_rejects_unexpected_tool_call_without_replay():
    dispatches, visible = [], []

    @contextmanager
    def opener(path, body, *, on_dispatch, **kwargs):
        dispatches.append((path, body["model"]))
        on_dispatch(time.monotonic())
        yield iter([frame({"content": "not admitted", "tool_calls": [TOOL]}),
                    frame(finish="tool_calls", usage=USAGE), DONE])

    result = request_stream(
        "/api/chat", {"model": "logical", "messages": []}, alias="native", context=8192,
        open_stream=opener, deadline=time.monotonic() + 10, on_chunk=visible.append,
    )
    assert dispatches == [("/v1/chat/completions", "native")]
    assert result["success"] is False and result["_lah_provider"] == "magnitude"
    assert result["error_code"] == "magnitude_tool_result_unqualified"
    assert result["outcome_unknown"] is True and result["retryable"] is False
    assert result["operation_not_started"] is False and not visible and "message" not in result
