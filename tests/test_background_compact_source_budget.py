from local_ai_hub.background_gpu import _fit_compact_source
from local_ai_hub.preprocess_cards import _compact_source_lines

from contextlib import nullcontext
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
