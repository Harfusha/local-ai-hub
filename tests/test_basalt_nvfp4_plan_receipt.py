"""Actual native plan parser/admission with pinned v0.11 capability schema."""
from dataclasses import replace
import json
from types import SimpleNamespace
import time
from unittest.mock import patch

import pytest

from local_ai_hub.basalt_runtime import BasaltRuntime, GIB, MIB, validate_plan, _safe_preparation_error
from test_basalt_runtime import config, plan

CAPS = {"supported":["fp16","int8","nvfp4","k8v4","k8v5"],
        "default":"fp16","experimental":["k8v5"]}
MISSING = object()

def qualified():
    cfg=replace(config(),context=262144,kv="nvfp4",spec=8,resident_budget_gib=3,
                prefill_chunk_tokens=4096,vram_reserve_mib=2560)
    native=plan()
    native["spec"]=8
    native["memory"].update(context=cfg.context,kv=cfg.kv)
    native["kv"]={k:list(v) if isinstance(v,list) else v for k,v in CAPS.items()}
    return cfg,native

@pytest.mark.parametrize("capabilities",[
    MISSING,None,[],
    {"supported":["nvfp4"]},
    {"supported":["nvfp4"],"experimental":[]},
    {"supported":["nvfp4"],"default":"nvfp4"},
    {"supported":["nvfp4"],"default":"nvfp4","experimental":"none"},
    {"supported":["nvfp4"],"default":"nvfp4","experimental":["nvfp4"]},
    {"supported":["nvfp4"],"default":"int8","experimental":[]},
    {"supported":["fp16","int8"],"default":"fp16","experimental":[]},
    {"supported":["fp16","nvfp4","nvfp4"],"default":"fp16","experimental":[]},
    {"supported":["fp16","nvfp4",None],"default":"fp16","experimental":[]},
    {"supported":["fp16","nvfp4"],"default":"fp16","experimental":["missing"]},
    {"supported":["fp16","nvfp4"],"default":"fp16","experimental":[False]},
    {"supported":["fp16","nvfp4","k8v5"],"default":"fp16","experimental":["k8v5","k8v5"]},
    {"supported":"nvfp4","default":"nvfp4","experimental":[]},
],ids=["missing","null","array","supported-only","no-default","no-experimental","experimental-string",
       "experimental-selection","default-not-supported","not-supported","duplicate-supported","malformed-supported",
       "foreign-experimental","malformed-experimental","duplicate-experimental","malformed-supported-set"])
def test_nvfp4_needs_explicit_valid_nonexperimental_native_mode(capabilities):
    cfg,native=qualified()
    if capabilities is MISSING:native.pop("kv")
    else:native["kv"]=capabilities
    with pytest.raises(RuntimeError,match="KV mode unsupported") as err:
        validate_plan(native,cfg,20*GIB)
    assert _safe_preparation_error("native_plan",err.value).preparation_reason=="native_kv_unsupported"

@pytest.mark.parametrize("context",[65536,131072,262144])
def test_registered_nvfp4_context_preserves_exact_native_mode_and_reserves(context):
    cfg,native=qualified()
    cfg=replace(cfg,context=context)
    native["memory"]["context"]=context
    validate_plan(native,cfg,20*GIB)
    assert BasaltRuntime(cfg)._entry(native)["kv"]=="nvfp4"
    assert BasaltRuntime(cfg)._entry(native)["max-context"]==context
    assert BasaltRuntime(cfg)._entry(native)["vram-reserve-mib"]==2560

@pytest.mark.parametrize("mode",["int8","fp16","fp8"])
def test_other_existing_modes_do_not_gain_unnecessary_explicit_kv_requirements(mode):
    cfg=replace(config(),kv=mode);native=plan();native["memory"]["kv"]=mode
    validate_plan(native,cfg,20*GIB)
    native["kv"]={"supported":[mode]};validate_plan(native,cfg,20*GIB)
    native["kv"]={"supported":["other"]}
    with pytest.raises(RuntimeError,match="KV mode unsupported"):validate_plan(native,cfg,20*GIB)

def test_actual_native_dry_plan_preserves_exact_context_kv_and_guard(tmp_path):
    cfg,native=qualified();runtime=BasaltRuntime(cfg);calls=[]
    def spawn(args,output):
        calls.append(args);output.write(json.dumps(native).encode())
        return SimpleNamespace(poll=lambda:0,returncode=0)
    with patch.object(runtime,"_spawn",side_effect=spawn),patch(
        "local_ai_hub.basalt_runtime.psutil.virtual_memory",return_value=SimpleNamespace(available=20*GIB)):
        receipt=runtime._plan(tmp_path,time.monotonic()+2,None)
    assert receipt==native and len(calls)==1
    assert calls[0][calls[0].index("--kv")+1]=="nvfp4"
    assert calls[0][calls[0].index("--max-context")+1]=="262144"
    assert calls[0][calls[0].index("--prefill")+1]=="4096"
    assert calls[0][calls[0].index("--vram-reserve-mib")+1]=="2560"
    assert "--gpu-plan" in calls[0]

def test_invalid_nvfp4_dry_plan_refused_before_guard_or_native_launch():
    cfg,native=qualified();native.pop("kv");runtime=BasaltRuntime(cfg);calls=[]
    def spawn(args,output):
        calls.append(args);output.write(json.dumps(native).encode())
        return SimpleNamespace(poll=lambda:0,returncode=0)
    with patch.object(runtime,"_validate_config"),patch.object(runtime,"_spawn",side_effect=spawn),patch(
        "local_ai_hub.basalt_runtime.psutil.virtual_memory",return_value=SimpleNamespace(available=20*GIB)),patch.object(
        runtime,"_prepare_resource_guard",side_effect=RuntimeError("unexpected physical guard")) as guard:
        with pytest.raises(RuntimeError) as err:runtime.start(timeout=3)
    assert err.value.preparation_reason=="native_kv_unsupported"
    assert err.value.operation_not_started is True and len(calls)==1 and "--gpu-plan" in calls[0]
    guard.assert_not_called()

@pytest.mark.parametrize("valid",[True,False])
def test_shared_elastic_dry_plan_requires_same_nvfp4_capability(tmp_path,valid):
    cfg,native=qualified();runtime=BasaltRuntime(cfg);calls=[]
    if not valid:native["kv"]["experimental"].append("nvfp4")
    def spawn(args,output):
        calls.append(args);output.write(json.dumps(native).encode())
        return SimpleNamespace(poll=lambda:0,returncode=0)
    with patch.object(runtime,"_spawn",side_effect=spawn),patch.object(
        runtime,"_retire_exited_windows_job",return_value=True),patch(
        "local_ai_hub.basalt_runtime.psutil.virtual_memory",return_value=SimpleNamespace(available=20*GIB)):
        if valid:
            receipt=runtime._plan(tmp_path,time.monotonic()+2,None,reserve_mib=3072,
                                  shared_model_budget=12*GIB,elastic=True)
            assert receipt==native
        else:
            with pytest.raises(RuntimeError,match="KV mode unsupported"):
                runtime._plan(tmp_path,time.monotonic()+2,None,reserve_mib=3072,
                              shared_model_budget=12*GIB,elastic=True)
    assert len(calls)==1 and "--vram-elastic" in calls[0] and "--gpu-plan" in calls[0]
    assert calls[0][calls[0].index("--vram-reserve-mib")+1]=="3072"


def test_positive_capability_does_not_override_actual_selected_mode():
    cfg,native=qualified()
    native["memory"]["kv"]="fp16"
    with pytest.raises(RuntimeError,match="device/context mismatch"):
        validate_plan(native,cfg,20*GIB)


def test_native_nonexperimental_empty_list_and_other_valid_default():
    cfg,native=qualified()
    native["kv"].update(default="int8",experimental=[])
    validate_plan(native,cfg,20*GIB)
