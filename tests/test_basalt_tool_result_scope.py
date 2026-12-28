"""Actual Hub router/provider/transport with synthetic owned native SSE responses."""
from contextlib import contextmanager
from io import BytesIO
import json
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from local_ai_hub.basalt_provider import BasaltProvider, BasaltProviderRouter, BasaltRoute
from local_ai_hub.basalt_runtime import BasaltConfig, BasaltRuntime
from local_ai_hub.basalt_transport import build_chat_payload, parse_chat_stream
from local_ai_hub.basalt_profiles import MINICPM_MODEL
from test_basalt_minicpm_experimental import pinned_mini

RID = "chatcmpl-" + "a" * 24
DONE = "data: [DONE]"
USAGE = {"prompt_tokens": 9, "completion_tokens": 2}
INSPECT = {"type":"function","function":{"name":"inspect","parameters":{"type":"object"}}}
READ = {"type":"function","function":{"name":"read","parameters":{"type":"object"}}}

def event(alias, delta=None, *, finish=None, usage=None):
    row={"id":RID,"model":alias,"choices":[] if delta is None and finish is None else [
        {"index":0,"delta":delta or {},"finish_reason":finish}]}
    if usage is not None:row["usage"]=usage
    return "data: "+json.dumps(row)

def tool_frames(alias, name="inspect"):
    return [event(alias,{"tool_calls":[{"index":0,"id":"call-1","type":"function",
             "function":{"name":name,"arguments":"{}"}}]}),event(alias,finish="tool_calls"),
             event(alias,usage=USAGE),DONE]

def text_frames(alias):
    return [event(alias,{"content":"ok"}),event(alias,finish="stop"),event(alias,usage=USAGE),DONE]

def request(endpoint, **extra):
    if endpoint=="/api/chat":
        return {"messages":[{"role":"user","content":"synthetic"}],**extra}
    return {"prompt":"synthetic",**extra}

def owned(endpoint, *, allowed, request_extra=None, returned="tool", name="inspect", mini=None, mutate=None):
    cfg,proof,receipt=mini if mini is not None else (BasaltConfig(Path("exe"),Path("py"),Path("pack"),"native"),None,None)
    logical=MINICPM_MODEL if mini is not None else "logical"
    runtime=BasaltRuntime(cfg)
    runtime._ready=SimpleNamespace(alias=cfg.alias,context=cfg.context,plan={})
    runtime._process=Mock();runtime._process.poll.return_value=None
    runtime._process_created_at=1.0;runtime._port=32001;runtime._key="fixture"
    provider=BasaltProvider(BasaltRoute(logical,cfg,allow_tools=allowed,identity_proof=receipt),runtime=runtime)
    if proof is not None:
        provider._loaded_proof_binding=(runtime.ready,provider._proof_identity(proof))
    router=BasaltProviderRouter([provider])
    calls=[];bodies=[];visible=[]
    class Stream(list):
        headers={"X-Request-Id":RID}
    @contextmanager
    def open_response(req,deadline,should_stop,before_send,on_dispatch):
        before_send(req.full_url,("127.0.0.1",32001))
        if req.full_url.endswith("/health"):
            calls.append("health")
            yield BytesIO(json.dumps({"loaded":True,"model":cfg.alias}).encode())
            return
        assert req.full_url.endswith("/v1/chat/completions")
        calls.append("chat");bodies.append(json.loads(req.data))
        on_dispatch(time.monotonic())
        if mutate is not None:mutate()
        yield Stream(tool_frames(cfg.alias,name) if returned=="tool" else text_frames(cfg.alias))
    with patch.object(runtime,"_owns_listener",return_value=True),patch(
        "local_ai_hub.basalt_runtime._open_interruptible_response",open_response):
        result=router.request_stream(endpoint,{"model":logical,**request(endpoint,**(request_extra or {}))},
                                     deadline=time.monotonic()+3,on_chunk=visible.append)
    return result,calls,bodies,visible

@pytest.mark.parametrize("extra",[
    {"tools":[INSPECT]},
    {"tools":[INSPECT],"tool_choice":"none"},
    {"tool_choice":"none"},
    {"tool_choice":"auto"},
])
def test_generate_tool_builder_rejects_unrepresentable_request(extra):
    with pytest.raises(ValueError,match="/api/chat"):
        build_chat_payload("/api/generate",request("/api/generate",**extra),"native",context=8192,allow_tools=True)


@pytest.mark.parametrize("extra",[
    {"tools":[INSPECT]},
    {"tools":[INSPECT],"tool_choice":"none"},
    {"tool_choice":"none"},
    {"tool_choice":"auto"},
])
def test_generate_tool_contract_rejected_before_native_dispatch(extra):
    result,calls,bodies,visible=owned("/api/generate",allowed=True,request_extra=extra)
    assert result["request_not_sent"] and result["operation_not_started"]
    assert result["outcome_unknown"] is False and not result["retryable"]
    assert calls==["health"] and not bodies and not visible

@pytest.mark.parametrize("endpoint,allowed,extra,name",[
    ("/api/generate",False,{},"inspect"),
    ("/api/generate",True,{},"inspect"),
    ("/api/chat",False,{},"inspect"),
    ("/api/chat",True,{},"inspect"),
    ("/api/chat",True,{"tools":[INSPECT],"tool_choice":"none"},"inspect"),
    ("/api/chat",True,{"tools":[INSPECT],"tool_choice":{"type":"none"}},"inspect"),
    ("/api/chat",True,{"tools":[INSPECT]},"FOREIGN_TOOL"),
    ("/api/chat",True,{"tools":[INSPECT,READ],"tool_choice":{"type":"function","function":{"name":"inspect"}}},"read"),
])
def test_owned_native_return_call_requires_representable_declared_permission(endpoint,allowed,extra,name):
    result,calls,bodies,visible=owned(endpoint,allowed=allowed,request_extra=extra,name=name)
    assert result["success"] is False and result["outcome_unknown"] is True
    assert result["native_transport_phase"]=="dispatched" and not result["retryable"]
    assert not result["request_not_sent"] and "message" not in result and "FOREIGN_TOOL" not in json.dumps(result)
    assert calls==["health","chat"] and len(bodies)==1 and not visible

@pytest.mark.parametrize("choice", [None, "auto", "required", {"type":"function","function":{"name":"inspect"}},
    {"type":"function","name":"inspect"}, {"type":"auto"}, {"type":"any"}, {"type":"required"},
    {"type":"tool","name":"inspect"}, {"type":"custom","name":"inspect"}])
def test_valid_chat_tools_return_actual_declared_call(choice):
    extra={"tools":[INSPECT,READ]}
    if choice is not None:extra["tool_choice"]=choice
    result,calls,bodies,visible=owned("/api/chat",allowed=True,request_extra=extra)
    assert result["done"] and result["done_reason"]=="tool_calls"
    assert result["message"]["tool_calls"][0]["function"]=={"name":"inspect","arguments":{}}
    assert bodies[0]["tools"]==[INSPECT,READ] and calls==["health","chat"] and not visible

@pytest.mark.parametrize("endpoint,extra",[
    ("/api/generate",{}),("/api/generate",{"tools":[]}),
    ("/api/chat",{}),("/api/chat",{"tools":[INSPECT],"tool_choice":"none"}),
    ("/api/chat",{"tools":[INSPECT],"tool_choice":{"type":"none"}}),
])
def test_ordinary_text_and_explicit_chat_none_unchanged(endpoint,extra):
    result,calls,bodies,visible=owned(endpoint,allowed=True,request_extra=extra,returned="text")
    assert result["done"] and result["response"]=="ok" and result["done_reason"]=="stop"
    assert calls==["health","chat"] and len(bodies)==1 and visible==["ok"]

def test_experimental_mini_plain_generate_cannot_certify_unrepresentable_call(pinned_mini):
    result,calls,bodies,visible=owned("/api/generate",allowed=False,mini=pinned_mini)
    assert result["success"] is False and result["outcome_unknown"] is True and not result["retryable"]
    assert calls==["health","chat"] and len(bodies)==1 and not visible and "message" not in result

def test_direct_parser_generate_never_drops_complete_tool_call():
    result=parse_chat_stream(tool_frames("native"),model="logical",endpoint="/api/generate",
                             alias="native",request_id=RID)
    assert result["success"] is False and "response" not in result


@pytest.mark.parametrize("tool",[
    {"name":"inspect","parameters":{"type":"object"}},
    {"type":"function","name":"inspect","parameters":{"type":"object"}},
    {"name":"inspect","inputSchema":{"type":"object"}},
])
def test_actual_native_flat_function_and_mcp_tool_shapes_unchanged(tool):
    result,calls,bodies,_=owned("/api/chat",allowed=True,request_extra={"tools":[tool]})
    assert result["done"] and result["message"]["tool_calls"][0]["function"]["name"]=="inspect"
    assert calls==["health","chat"] and bodies[0]["tools"]==[tool]

def test_actual_native_namespaced_named_tool_choice():
    tool={"name":"scope.inspect","parameters":{"type":"object"}}
    choice={"type":"function","name":"inspect","namespace":"scope"}
    result,calls,bodies,_=owned("/api/chat",allowed=True,request_extra={"tools":[tool],"tool_choice":choice},name="scope.inspect")
    assert result["done"] and result["message"]["tool_calls"][0]["function"]["name"]=="scope.inspect"
    assert calls==["health","chat"] and bodies[0]["tool_choice"]==choice

def test_wire_tool_names_and_choice_are_frozen_at_payload_construction():
    tools=[{"type":"function","function":{"name":"inspect","parameters":{"type":"object"}}}]
    choice={"type":"function","function":{"name":"inspect"}}
    body=build_chat_payload("/api/chat",request("/api/chat",tools=tools,tool_choice=choice),"native",context=8192,allow_tools=True)
    tools[0]["function"]["name"]="read"
    tools[0]["function"]["parameters"]["type"]="string"
    choice["function"]["name"]="read"
    assert body["tools"][0]["function"]=={"name":"inspect","parameters":{"type":"object"}}
    assert body["tool_choice"]["function"]["name"]=="inspect"


@pytest.mark.parametrize("returned_name",["inspect","read"])
def test_postdispatch_caller_mutation_never_rebinds_exact_wire_tool_scope(returned_name):
    tools=[{"type":"function","function":{"name":"inspect","parameters":{"type":"object"}}}]
    extra={"tools":tools}
    def mutate():tools[0]["function"]["name"]="read"
    result,calls,bodies,_=owned("/api/chat",allowed=True,request_extra=extra,
                               name=returned_name,mutate=mutate)
    assert calls==["health","chat"] and bodies[0]["tools"][0]["function"]["name"]=="inspect"
    if returned_name=="inspect":
        assert result["done"] and result["message"]["tool_calls"][0]["function"]["name"]=="inspect"
    else:
        assert result["success"] is False and result["outcome_unknown"] is True and not result["retryable"]
