"""Synthetic exact ordinary generation boundary: no native model or live Hub."""
from types import SimpleNamespace
import pytest
from local_ai_hub.budget import estimate_tokens
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
from tests.test_generation_execution_policy import _service

MODEL = "basalt:qwen4-35b-a3b-stq3"
SYSTEM = "Keep complete source evidence intact."


def service_case(tmp_path, *, qualified=True, explicit_saving=False, cpu=False):
    service, runtime, scheduler = _service(tmp_path)
    cfg = service.config
    cfg["models"] = {"fast_code": MODEL, "reasoning": MODEL, "general": MODEL, "heavy_code": MODEL}
    cfg["basalt"] = {"enabled": True, "models": {MODEL: {"pack": "fixture.basalt", "alias": "Fixture",
                     "executable": "fixture.exe", "python": "fixture-python.exe", "context_tokens": 262144}}}
    cfg["_hardware"]["profile"] = "high"
    cfg["_explicit_execution_budget_limits"] = []
    cfg["_explicit_token_saving_limits"] = ["max_local_input_tokens"] if explicit_saving else []
    cfg["_explicit_model_execution_limits"] = {tier: ["max_context_tokens", "max_prompt_tokens"] for tier in ("fast", "smart", "generic", "opencode")}
    cfg["model_execution"] = {tier: {"context_tokens": 65536, "large_context_tokens": 131072,
                                     "max_context_tokens": 262144, "max_prompt_tokens": 258048} for tier in ("fast", "smart", "generic", "opencode")}
    cfg["token_saving"] = {"max_local_input_tokens": 56000, "compress_local_input": False, "concise_local_output": False}
    cfg["_capability_evidence_path"] = "" # installed-policy marker, no external evidence read
    service.model_policy = ModelExecutionPolicy(cfg)
    observations = []
    def receipt(model):
        observations.append(model)
        return 262144 if qualified and model == MODEL else None
    runtime.basalt = SimpleNamespace(explicit_long_context_limit=receipt, supports=lambda model: model == MODEL)
    runtime.cpu_route_device_for_model = lambda model: "cpu" if cpu else "gpu"
    return service, runtime, scheduler, observations


def generate(service, prompt, *, source="delegate:reasoning", max_tokens=1024, use_cache=False, allow_fallback=False):
    return service._generate(MODEL, prompt, SYSTEM, max_tokens, 0.0, source=source, priority=5,
        route={"model": MODEL, "advisory_model": MODEL, "task_type": "reasoning", "local_only": True},
        semantic_query="synthetic-evidence-question", semantic_context_fingerprint="synthetic-archive-v1",
        allow_model_fallback=allow_fallback, use_cache=use_cache)


@pytest.mark.parametrize("count,expected_context", [(200, 65536), (60000, 131072), (71000, 131072), (140000, 262144), (230000, 262144)])
def test_ordinary_qualified_exact_native_input_not_truncated(tmp_path, count, expected_context):
    service, runtime, scheduler, observations = service_case(tmp_path)
    prompt = "A" * int(count * 3.4)
    assert estimate_tokens(prompt) >= count-1
    result = generate(service, prompt)
    assert result["success"], result
    assert len(runtime.calls) == len(scheduler.calls) == 1
    sent = runtime.calls[0]["payload"]
    assert sent["prompt"] == prompt and sent["system"] == SYSTEM
    assert sent["options"]["num_ctx"] == expected_context and sent["options"]["num_predict"] == 1024
    assert observations == [MODEL]


@pytest.mark.parametrize("condition", ["unknown", "explicit_saving", "cpu"])
def test_ordinary_unqualified_or_explicitly_capped_rejects_before_dispatch(tmp_path, condition):
    service, runtime, scheduler, observations = service_case(tmp_path, qualified=condition != "unknown",
        explicit_saving=condition == "explicit_saving", cpu=condition == "cpu")
    result=generate(service,"A"*int(71000*3.4))
    assert result["success"] is False and result["error_code"] == "context_budget_exceeded"
    assert not runtime.calls and not scheduler.calls
    assert observations == ([] if condition == "cpu" else [MODEL])


def test_ordinary_enclosing_aggregate_remains_explicit(tmp_path):
    service,runtime,scheduler,observations=service_case(tmp_path)
    budget=ExecutionBudget.from_request(service.config,{"execution_budget":{"max_input_tokens":60000}})
    with execution_budget_scope(budget):result=generate(service,"A"*int(71000*3.4))
    assert result["success"] is False and result["error_code"] == "execution_budget_exceeded"
    assert result["budget_reason"] == "input_tokens" and not runtime.calls and not scheduler.calls
    assert budget.limits["max_input_tokens"] == 60000 and observations == [MODEL]


def test_native_ordinary_strict_output_budget_does_not_inherit_proxy_fit(tmp_path):
    service, runtime, scheduler, observations=service_case(tmp_path)
    result=generate(service,"A"*int(250000*3.4),max_tokens=20000)
    assert result["success"] is False and result["error_code"]=="context_budget_exceeded"
    assert not runtime.calls and not scheduler.calls and observations == [MODEL]
    # The existing explicit proxy-only output-fit allowance is preserved.
    profile=service.model_policy.profile(MODEL,role="proxy",task_strategy="generic",requested_ctx=262144,
        input_tokens=250000,output_tokens=20000,explicit_native_context_limit=262144)
    ordinary=service.model_policy.profile(MODEL,role="reasoning",task_strategy="generic",requested_ctx=262144,
        input_tokens=250000,output_tokens=20000,explicit_native_context_limit=262144,native_output_fit_allowed=False)
    assert profile.num_ctx==ordinary.num_ctx==262144
    assert profile.prompt_budget_tokens>=250000>ordinary.prompt_budget_tokens


def test_native_operator_tier_maximum_is_preserved(tmp_path):
    service,runtime,scheduler,observations=service_case(tmp_path)
    for tier in service.config["model_execution"].values():
        tier.update(context_tokens=32768,large_context_tokens=32768,max_context_tokens=32768,max_prompt_tokens=30000)
    service.model_policy=ModelExecutionPolicy(service.config)
    result=generate(service,"A"*int(40000*3.4))
    assert result["success"] is False and result["error_code"]=="context_budget_exceeded"
    assert not runtime.calls and not scheduler.calls and observations==[MODEL]


def test_explicit_saving_ceiling_includes_fixed_system_input(tmp_path):
    service,runtime,scheduler,observations=service_case(tmp_path,explicit_saving=True)
    prompt="A"*int(55999*3.4)
    assert estimate_tokens(prompt)<56000<estimate_tokens(prompt)+estimate_tokens(SYSTEM)
    result=generate(service,prompt)
    assert result["success"] is False and result["error_code"]=="context_budget_exceeded"
    assert not runtime.calls and not scheduler.calls and observations==[MODEL]


def test_qualified_primary_receipt_does_not_widen_unqualified_fallback(tmp_path):
    service,runtime,scheduler,observations=service_case(tmp_path)
    fallback="basalt:unqualified-fixture"
    service.config["basalt"]["models"]={MODEL:dict(service.config["basalt"]["models"][MODEL]),fallback:{"pack":"other.basalt","alias":"Other","executable":"fixture.exe","python":"fixture-python.exe","context_tokens":262144}}
    service.config["models"]["general"]=fallback
    service.model_policy=ModelExecutionPolicy(service.config)
    service._fallback_models=lambda model:[fallback]
    runtime.behavior=lambda **kwargs: {"error":"connection refused"}
    result=generate(service,"A"*int(71000*3.4),allow_fallback=True)
    assert result["success"] is False
    assert [call["payload"]["model"] for call in runtime.calls]==[MODEL]
    assert len(scheduler.calls)==1 and observations==[MODEL,fallback]


def test_shared_qualified_work_keeps_logical_and_physical_reservations_scoped(tmp_path):
    service,runtime,scheduler,observations=service_case(tmp_path)
    prompt="A"*int(71000*3.4)
    result=generate(service,prompt,use_cache=True)
    assert result["success"],result
    assert len(runtime.calls)==len(scheduler.calls)==1
    assert runtime.calls[0]["payload"]["prompt"]==prompt
    assert runtime.calls[0]["budget"].limits["max_input_tokens_per_call"] >= estimate_tokens(prompt)
    again=generate(service,prompt,use_cache=True)
    assert again["success"] and len(runtime.calls)==1
    assert observations==[MODEL,MODEL]


def test_loaded_operator_token_saving_provenance_includes_runtime_overlay(tmp_path):
    from pathlib import Path
    import local_ai_hub
    from local_ai_hub.config import load_config
    # The isolated source overlay contains only changed Python modules; use
    # the exact predecessor wheel's unchanged packaged defaults in this fixture.
    (tmp_path/"defaults.toml").write_bytes((Path(local_ai_hub.__file__).parent/"defaults.toml").read_bytes())
    path=tmp_path/"config.toml";state=(tmp_path/"state").as_posix()
    base="[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir="+repr(state)+"\n"
    # repr emits a single-quoted valid TOML literal for this private synthetic path.
    path.write_text(base,encoding="utf-8")
    cfg=load_config(path,probe_hardware=False,include_capability_evidence=False)
    assert cfg["_explicit_token_saving_limits"]==[]
    assert cfg["token_saving"]["max_local_input_tokens"]>0
    (tmp_path/"config.runtime.toml").write_text("[local_ai_hub]\nconfig_schema_version=1\n[token_saving]\nmax_local_input_tokens=56000\n",encoding="utf-8")
    cfg=load_config(path,probe_hardware=False,include_capability_evidence=False)
    assert cfg["_explicit_token_saving_limits"]==["max_local_input_tokens"] and cfg["token_saving"]["max_local_input_tokens"]==56000
