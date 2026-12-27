"""Known native SSE turn and terminal receipt, using no real model."""
from contextlib import contextmanager
import json
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from local_ai_hub.basalt_provider import BasaltProvider, BasaltRoute
from local_ai_hub.basalt_runtime import BasaltConfig, BasaltRuntime
from local_ai_hub.basalt_transport import parse_chat_stream

RID = "chatcmpl-" + "a" * 24
OTHER = "chatcmpl-" + "b" * 24
USAGE = {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11}
DONE = "data: [DONE]"

def event(delta=None, *, finish=None, usage=None, rid=RID, choices=None, model="native"):
    row = {"id": rid, "object": "chat.completion.chunk", "model": model,
           "created": 123, "choices": choices if choices is not None else (
               [] if delta is None and finish is None else [
                   {"index": 0, "delta": delta or {}, "finish_reason": finish}])}
    if usage is not None:
        row["usage"] = usage
    return "data: " + json.dumps(row)

def parse(lines, **kwargs):
    return parse_chat_stream(lines, model="logical", endpoint="/api/chat", alias="native",
                             request_id=RID, allowed_tool_names=frozenset({"inspect"}), **kwargs)

def call(index, identifier):
    return {"index": index, "id": identifier, "type": "function",
            "function": {"name": "inspect", "arguments": "{}"}}

@pytest.mark.parametrize("foreign", [
    event({"content":"FOREIGN"}, rid=OTHER),
    event({"reasoning_content":"FOREIGN"}, rid=OTHER),
    event({"content":"FOREIGN"}, rid=None),
    event(finish="stop", rid=OTHER),
    event(usage=USAGE, rid=OTHER),
    event({"content":"FOREIGN"}, model=None),
    event({"content":"FOREIGN"}, model="other"),
], ids=["content","reasoning","missing-id","finish","usage","missing-model","wrong-model"])
def test_foreign_request_frame_never_reaches_result_or_callback(foreign):
    visible, reasoning = [], []
    control = Mock(return_value="acknowledged")
    result = parse([event({"content":"verified"}), foreign, event(finish="stop"), event(usage=USAGE), DONE],
                   on_chunk=visible.append, on_thinking=reasoning.append, answer_now=control)
    assert result["success"] is False and result["retryable"] is False
    assert result["_lah_partial_response"] is True and "message" not in result
    assert "FOREIGN" not in json.dumps(result) and visible==["verified"] and not reasoning
    control.assert_not_called()

@pytest.mark.parametrize("frames", [
    [event({"content":"late"})],
    [event(finish="length")],
    [event({"reasoning_content":"late"})],
    [event({"tool_calls":[call(0,"late")]})],
    [event(usage=USAGE), event(usage={**USAGE,"completion_tokens":7})],
], ids=["late-content","finish-overwrite","late-thinking","late-tool","usage-overwrite"])
def test_terminal_has_no_second_choice_or_usage(frames):
    visible, reasoning = [], []
    result = parse([event({"content":"verified"}), event(finish="stop"), *frames,
                    event(usage=USAGE), DONE], on_chunk=visible.append, on_thinking=reasoning.append)
    assert result["success"] is False and not result["retryable"]
    assert visible==["verified"] and not reasoning and "message" not in result

@pytest.mark.parametrize("lines", [
    [event({"content":"x"},usage=USAGE), event(finish="stop"), DONE],
    [event({"content":"x"}), event(finish="invented"), event(usage=USAGE), DONE],
    [event({"tool_calls":[call(0,"dup"),call(1,"dup")]}),event(finish="tool_calls"),event(usage=USAGE),DONE],
    [event({"tool_calls":[call(1,"gap")]}),event(finish="tool_calls"),event(usage=USAGE),DONE],
    [event(choices=[{"index":0,"delta":{"content":"a"}},{"index":0,"delta":{"content":"b"}}]),event(finish="stop"),event(usage=USAGE),DONE],
], ids=["early-usage","unknown-finish","duplicate-tool-id","missing-tool-index","duplicate-choice"])
def test_invalid_terminal_accounting_or_tool_identity_never_success(lines):
    assert parse(lines)["success"] is False

@pytest.mark.parametrize("combined_usage",[False,True])
def test_actual_native_usage_variants_heartbeat_and_fragmented_tools(combined_usage):
    lines = [event({"role":"assistant","content":""}), ": keep-alive", event({}),
             event({"reasoning_content":"check"}), event({"tool_calls":[{"index":0,"id":"one","type":"function",
                      "function":{"name":"inspect","arguments":'{"x":'}}]}),
             event({"tool_calls":[{"index":0,"function":{"arguments":"1}"}}]}),
             event({"tool_calls":[call(1,"two")]}),
             event(finish="tool_calls",usage=USAGE if combined_usage else None)]
    if not combined_usage: lines.append(event(usage=USAGE))
    result=parse([*lines,DONE])
    assert result["done"] and result["done_reason"]=="tool_calls"
    assert result["prompt_eval_count"]==9 and result["eval_count"]==2
    assert [c["id"] for c in result["message"]["tool_calls"]]==["one","two"]
    assert result["message"]["tool_calls"][0]["function"]["arguments"]=={"x":1}

def test_full_owned_provider_foreign_frame_is_dispatched_unknown_no_retry():
    r=BasaltRuntime(BasaltConfig(Path("exe"),Path("py"),Path("pack"),"native"))
    r._ready=SimpleNamespace(alias="native")
    r._process=Mock();r._process.poll.return_value=None
    r._process_created_at=1.0;r._port=32001;r._key="fixture"
    visible, calls = [], []
    class Stream(list):
        headers={"X-Request-Id": RID}
    @contextmanager
    def open_response(req,deadline,should_stop,before_send,on_dispatch):
        before_send(req.full_url,("127.0.0.1",32001));calls.append(req.full_url)
        on_dispatch(time.monotonic())
        yield Stream([event({"content":"verified"}),event({"content":"FOREIGN"},rid=OTHER),
                      event(finish="stop"),event(usage=USAGE),DONE])
    p=BasaltProvider(BasaltRoute("logical",r.config),runtime=r)
    with patch.object(r,"_owns_listener",return_value=True),patch(
        "local_ai_hub.basalt_runtime._open_interruptible_response",open_response):
        result=p.request_stream("/api/generate",{"model":"logical","prompt":"synthetic"},
                                deadline=time.monotonic()+2,on_chunk=visible.append)
    assert len(calls)==1 and visible==["verified"]
    assert result["success"] is False and result["native_transport_phase"]=="dispatched"
    assert result["outcome_unknown"] is True and result["retryable"] is False and not result["request_not_sent"]


def test_length_is_explicit_valid_terminal_not_ordinary_stop():
    result=parse([event({"content":"bounded"}),event(finish="length"),event(usage=USAGE),DONE])
    assert result["done"] and result["done_reason"]=="length"
    assert result["response"]=="bounded" and result["eval_count"]==2
