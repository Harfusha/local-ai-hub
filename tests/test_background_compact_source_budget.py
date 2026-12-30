from local_ai_hub.background_gpu import _fit_compact_source
from local_ai_hub.preprocess_cards import _compact_source_lines

from contextlib import nullcontext
import json

import pytest
from types import SimpleNamespace


def test_compact_source_budget_keeps_complete_original_citations():
    source = "\n".join(f"{n}: def function_{n}(): return value_{n}" for n in range(1, 200))
    prefix = "FILE: example.py\n\nCURRENT SOURCE (authority):\n"
    packed = _fit_compact_source(prefix, source, 128)
    assert packed is not None and not packed.truncated
    lines = _compact_source_lines(packed.text.removeprefix(prefix))
    original = _compact_source_lines(source)
    assert 0 < len(lines) < len(original)
    assert all(original[number] == line for number, line in lines.items())


def test_compact_source_budget_rejects_an_unfit_first_line():
    assert _fit_compact_source("FILE: x\n", "1: " + "x" * 5000, 64) is None


def test_compact_generation_dispatches_only_citable_lines(monkeypatch, tmp_path):
    from local_ai_hub import background_gpu, execution_admission, operational_mode
    from local_ai_hub.preprocess_contract import compact_file_card_schema

    monkeypatch.setattr(background_gpu, "_host_memory_admission", lambda: None)
    monkeypatch.setattr(background_gpu, "resource_device_for_model", lambda *a: "cpu")
    monkeypatch.setattr(execution_admission, "generation_boundary", lambda *a: nullcontext())
    monkeypatch.setattr(operational_mode, "load_operational_mode", lambda *a: SimpleNamespace(degraded=False, mode="active"))
    sent = []

    def request(endpoint, payload, *_args, **_kwargs):
        sent.append(payload)
        return {"done": True, "response": '{"purpose":{"text":"Defines functions","start_line":1,"end_line":1},"business_rules":[]}'}

    def apply(_model, payload, **_kwargs):
        return payload, SimpleNamespace(prompt_budget_tokens=400, cache_scope=lambda: {})

    policy = SimpleNamespace(profile=lambda *a, **k: SimpleNamespace(prompt_budget_tokens=400), apply_payload=apply)
    runtime = SimpleNamespace(request_interruptible=request)
    worker = SimpleNamespace(config={}, _bg_config={}, model="fixture", runtime=runtime, policy=policy,
                             request_timeout=5, supports_preprocessing_model=lambda m: True,
                             _foreground_requested=lambda: False)
    source = "\n".join(f"{n}: def function_{n}(): return value_{n}" for n in range(1, 200))
    prefix = "FILE: example.py\n\nCURRENT SOURCE (authority):\n"
    result = background_gpu.IdleGPUWorker._generate_one_admitted(worker, {
        "model": "fixture", "source": "preprocess:file-card", "_compact_semantic": True,
        "_file_card_path": "example.py", "_file_card_source": source, "prompt": prefix + source,
        "system": "Cite source lines.", "schema": compact_file_card_schema({}), "max_tokens": 128,
    }, preprocessing=True)
    assert result["success"] is True, result
    assert len(sent) == 1 and result["prompt_budget"]["source_excerpt"]
    lines = _compact_source_lines(sent[0]["prompt"].removeprefix(prefix))
    assert 0 < len(lines) < 199
    assert sent[0]["format"]["properties"]["purpose"]["properties"]["end_line"]["maximum"] == max(lines)


def _run_budget_case(monkeypatch, marker, model, schema, system, prompt, per_call, total, output_cap=128):
    from local_ai_hub import background_gpu, execution_admission, operational_mode
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope

    monkeypatch.setattr(background_gpu, "_host_memory_admission", lambda: None)
    monkeypatch.setattr(background_gpu, "resource_device_for_model", lambda *a: "gpu")
    monkeypatch.setattr(execution_admission, "generation_boundary", lambda *a: nullcontext())
    monkeypatch.setattr(operational_mode, "load_operational_mode", lambda *a: SimpleNamespace(degraded=False, mode="active"))
    sent = []

    def request(endpoint, payload, *_args, **_kwargs):
        sent.append((endpoint, payload))
        return {"error": "synthetic terminal transport result"}

    def apply(_model, payload, **_kwargs):
        payload["options"]["num_ctx"] = 8192
        return payload, SimpleNamespace(prompt_budget_tokens=4096, cache_scope=lambda: {})

    cfg = {marker: True} if marker else {}
    runtime = SimpleNamespace(
        request_interruptible=request,
        qualified_preprocessing_device=lambda: "CUDA0" if marker == "_preprocessing_cuda" else "SYCL0",
        cpu_route_device_for_model=lambda _: "none",
        managed_profile_status=lambda: {"managed": True},
    )
    policy = SimpleNamespace(profile=lambda *a, **k: SimpleNamespace(prompt_budget_tokens=4096), apply_payload=apply)
    worker = SimpleNamespace(
        config=cfg, _bg_config=cfg, model=model, runtime=runtime, policy=policy,
        request_timeout=5, supports_preprocessing_model=lambda m: True,
        _foreground_requested=lambda: False, _cpu_foreground_requested=lambda: False,
        _native_file_card_context=lambda *a: (True, 8192),
    )
    budget = ExecutionBudget({
        "timeout_seconds": 10, "max_model_calls": 1,
        "max_input_tokens_per_call": per_call, "max_input_tokens": total,
        "max_output_tokens": output_cap, "max_retries": 0, "max_model_switches": 0,
        "max_auxiliary_calls": 0, "max_auxiliary_input_tokens": 0,
    })
    task = {"model": model, "source": "preprocess:file-card", "prompt": prompt,
            "system": system, "schema": schema, "max_tokens": 128}
    return worker, budget, task, sent, execution_budget_scope


@pytest.mark.parametrize(("marker", "model"), [
    ("_preprocessing_cuda", "qwen3.5:4b-q4_K_M"),
    ("_preprocessing_igpu", "gemma4:e2b-it-qat-q4_0"),
    ("_preprocessing_cpu", "gemma4:e2b-it-qat-q4_0"),
])
@pytest.mark.parametrize("compact", [False, True])
def test_native_preprocessing_reserves_canonical_final_payload_before_dispatch(monkeypatch, marker, model, compact):
    from local_ai_hub.background_gpu import IdleGPUWorker
    from local_ai_hub.budget import estimate_tokens
    from local_ai_hub.execution_admission import model_input_tokens
    from local_ai_hub.preprocess import CARD_SCHEMA, FILE_CARD_GENERATION_SCHEMA
    from local_ai_hub.preprocess_contract import COMPACT_FILE_CARD_SYSTEM, FILE_CARD_SYSTEM, compact_file_card_schema
    from local_ai_hub.request_budget import BudgetExceededError

    schema = compact_file_card_schema(CARD_SCHEMA["properties"]["process_flow"]) if compact else FILE_CARD_GENERATION_SCHEMA
    system = COMPACT_FILE_CARD_SYSTEM if compact else FILE_CARD_SYSTEM
    prompt = "FILE: fixture.py\n\nCURRENT SOURCE (authority):\n1: def add(x, y): return x + y"
    old = estimate_tokens(prompt) + estimate_tokens(system) + estimate_tokens(
        json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
    ) + 32
    canonical = model_input_tokens({"prompt": prompt, "system": system, "format": schema})
    assert canonical > old
    preemptible = marker != "_preprocessing_cpu"

    for per_call, total, output_cap, reason in [
        (canonical - 1, canonical, 128, "input_tokens_per_call"),
        (canonical, canonical - 1, 128, "input_tokens"),
        (canonical, canonical, 127, "output_tokens"),
    ]:
        worker, budget, task, sent, scope = _run_budget_case(
            monkeypatch, marker, model, schema, system, prompt, per_call, total, output_cap=output_cap)
        with scope(budget), pytest.raises(BudgetExceededError) as error:
            IdleGPUWorker._generate_one_admitted(worker, task, preprocessing=True, preemptible=preemptible)
        assert error.value.reason == reason
        assert sent == []
        assert budget.snapshot()["usage"]["physical_calls"] == 0

    worker, budget, task, sent, scope = _run_budget_case(
        monkeypatch, marker, model, schema, system, prompt, canonical, canonical)
    with scope(budget):
        IdleGPUWorker._generate_one_admitted(worker, task, preprocessing=True, preemptible=preemptible)
    assert len(sent) == 1
    endpoint, payload = sent[0]
    assert endpoint == "/api/generate"
    assert payload["prompt"] == prompt and payload["system"] == system and payload["format"] == schema
    assert payload["options"]["num_ctx"] == 8192 and payload["options"]["num_predict"] == 128
    usage = budget.snapshot()["usage"]
    assert usage["physical_calls"] == 1 and usage["input_tokens"] == canonical
    assert usage["physical_input_tokens"] == canonical and usage["output_tokens"] == 128


@pytest.mark.parametrize(("marker", "preprocessing"), [(None, True), ("_preprocessing_cuda", False)])
def test_non_native_or_non_preprocessing_budget_is_unchanged(monkeypatch, marker, preprocessing):
    from local_ai_hub.background_gpu import IdleGPUWorker
    from local_ai_hub.budget import estimate_tokens
    from local_ai_hub.execution_admission import model_input_tokens
    from local_ai_hub.preprocess import FILE_CARD_GENERATION_SCHEMA

    schema, system, prompt = FILE_CARD_GENERATION_SCHEMA, "Describe the source.", "def add(x, y): return x + y"
    old = estimate_tokens(prompt) + estimate_tokens(system) + estimate_tokens(
        json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
    ) + 32
    assert model_input_tokens({"prompt": prompt, "system": system, "format": schema}) > old
    worker, budget, task, sent, scope = _run_budget_case(
        monkeypatch, marker, "qwen3.5:4b-q4_K_M", schema, system, prompt, old, old)
    with scope(budget):
        IdleGPUWorker._generate_one_admitted(worker, task, preprocessing=preprocessing)
    assert len(sent) == 1 and budget.snapshot()["usage"]["input_tokens"] == old


def test_native_preprocessing_never_reduces_the_existing_conservative_charge(monkeypatch):
    from local_ai_hub.background_gpu import IdleGPUWorker
    from local_ai_hub.budget import estimate_tokens
    from local_ai_hub.execution_admission import model_input_tokens

    schema, system, prompt = {"type": "object"}, "Describe source.", "a\x00" * 1000
    old = estimate_tokens(prompt) + estimate_tokens(system) + estimate_tokens(
        json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
    ) + 32
    worker, budget, task, sent, scope = _run_budget_case(
        monkeypatch, "_preprocessing_cpu", "gemma4:e2b-it-qat-q4_0", schema, system, prompt, old, old)
    with scope(budget):
        IdleGPUWorker._generate_one_admitted(worker, task, preprocessing=True, preemptible=False)
    assert len(sent) == 1 and sent[0][1]["prompt"] == prompt.replace("\x00", "")
    assert model_input_tokens(sent[0][1]) < old
    assert budget.snapshot()["usage"]["input_tokens"] == old
