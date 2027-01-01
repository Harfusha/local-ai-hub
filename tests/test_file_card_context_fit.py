from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from local_ai_hub import background_gpu
from local_ai_hub.budget import TRUNCATION_MARKER, estimate_tokens


@pytest.mark.parametrize("interrupted", [False, True])
def test_new_active_gpu_session_starts_one_card_before_parallel_dispatch(monkeypatch, interrupted):
    import threading
    from collections import Counter
    from concurrent.futures import ThreadPoolExecutor
    from local_ai_hub import operational_mode

    monkeypatch.setattr(background_gpu, "_host_memory_admission", lambda: None)
    monkeypatch.setattr(operational_mode, "load_operational_mode",
                        lambda _: SimpleNamespace(mode="active", degraded=False))
    worker = object.__new__(background_gpu.IdleGPUWorker)
    worker.config = worker._bg_config = {}
    worker.policy = worker.runtime = object()
    worker._active = 0
    worker._lock = threading.Lock()
    worker._setup_lock = threading.RLock()
    worker._stats = Counter(sessions=1)
    worker._first_card_session = object()
    worker.parallel = 4
    worker._configure_parallel_for_mode = worker._acquire_session = lambda: True
    worker._foreground_requested = lambda: False
    worker._cancel_idle_release_locked = worker._schedule_idle_release = lambda: None
    submitted = []

    def generate(task, **kwargs):
        submitted.append((task["id"], worker._active))
        if interrupted:
            return {"success": False, "terminal": True, "outcome_unknown": True, "retryable": False}
        return {"success": True, "id": task["id"]}

    worker._generate_one = generate
    with ThreadPoolExecutor(max_workers=4) as worker._executor:
        results = worker.generate_many([dict(_task("a"), id=i) for i in range(6)], preprocessing=True)
    assert submitted[0] == (0, 1)
    assert worker._active == 0
    if interrupted:
        assert len(submitted) == 1
        assert results[0]["outcome_unknown"] is True
        assert len(results) == 6 and all(item["operation_not_started"] for item in results[1:])
    else:
        assert sorted(submitted) == [(0, 1), (1, 4), (2, 4), (3, 4), (4, 4), (5, 1)]
        assert [r["id"] for r in results] == list(range(6))


def _task(source):
    return {
        "source": "preprocess:file-card",
        "prompt": f"FILE: demo.py\n\n{'optional notes ' * 200}\n\nCURRENT SOURCE (authority):\n{source}",
        "_file_card_path": "demo.py",
        "_file_card_source": source,
        "system": "Use the supplied source.",
        "schema": {"type": "object"},
        "max_tokens": 128,
    }


def _prepare(monkeypatch, task, budget=240):
    monkeypatch.setattr(background_gpu, "_host_memory_admission", lambda: None)
    seen = []

    def apply(model, payload, **kwargs):
        seen.append((payload, kwargs))
        # Stop before a real backend call. The final policy check must still apply.
        return payload, SimpleNamespace(prompt_budget_tokens=1)

    worker = SimpleNamespace(
        config={}, _bg_config={}, model="test", runtime=SimpleNamespace(),
        policy=SimpleNamespace(profile=lambda *a, **kw: SimpleNamespace(prompt_budget_tokens=budget),
                               apply_payload=apply),
        supports_preprocessing_model=lambda model: model == "test",
        _foreground_requested=lambda: False,
    )
    result = background_gpu.IdleGPUWorker._generate_one_admitted(worker, task, preprocessing=True)
    assert result["success"] is False
    return seen, result


@pytest.mark.parametrize("source", ["def run(): return 42", "začátek\n" + "žluťoučký 🐎\n" * 800 + "konec"],
                         ids=["drop-hints", "utf8-excerpt"])
def test_admitted_file_card_prioritizes_source_and_marks_omissions(monkeypatch, source):
    task = _task(source)
    seen, result = _prepare(monkeypatch, task, 400)
    assert len(seen) == 1, result
    payload, profile = seen[0]
    assert payload["system"] == task["system"] and payload["format"] == task["schema"]
    assert profile["input_tokens"] <= 400 and profile["output_tokens"] == 128
    assert payload["prompt"].startswith("FILE: demo.py\n\nCURRENT SOURCE (authority):\n")
    assert "optional notes" not in payload["prompt"]
    if estimate_tokens(source) > 400:
        assert TRUNCATION_MARKER in payload["prompt"]
        assert "začátek" in payload["prompt"] and payload["prompt"].endswith("konec")
    else:
        assert payload["prompt"].endswith(source)
    assert "selected context" in result["error"]


def test_tight_context_keeps_source_start_and_marks_missing_tail(monkeypatch):
    seen, _ = _prepare(monkeypatch, _task("first line\n" + "漢字" * 800))
    payload, profile = seen[0]
    assert profile["input_tokens"] <= 240
    assert "first line" in payload["prompt"] and payload["prompt"].endswith(TRUNCATION_MARKER)


@pytest.mark.parametrize("override", [
    {"source": "preprocess:project"}, {"_file_card_path": "wrong.py"},
    {"_file_card_source": "unrelated"}, {"_file_card_source": ""}, {"_file_card_source": None},
])
def test_untrusted_or_unrelated_prompts_stay_rejected(monkeypatch, override):
    seen, result = _prepare(monkeypatch, {**_task("source"), **override})
    assert not seen and result["error_code"] == "context_budget_exceeded"


def test_small_card_preserves_hints_and_impossible_context_stays_closed(monkeypatch):
    task = _task("pass")
    seen, _ = _prepare(monkeypatch, task, 4096)
    assert seen[0][0]["prompt"] == task["prompt"]
    seen, result = _prepare(monkeypatch, task, 64)
    assert not seen and result["error_code"] == "context_budget_exceeded"


@pytest.mark.parametrize("source, excerpt", [("pass", False), ("a" * 8000, True)], ids=["hints", "excerpt"])
def test_completed_card_reports_actual_input_reduction(monkeypatch, source, excerpt):
    task = _task(source)
    monkeypatch.setattr(background_gpu, "_host_memory_admission", lambda: None)
    monkeypatch.setattr("local_ai_hub.operational_mode.load_operational_mode",
                        lambda _: SimpleNamespace(mode="active", degraded=False))
    monkeypatch.setattr("local_ai_hub.execution_admission.generation_boundary", lambda *args: nullcontext())
    monkeypatch.setattr(background_gpu, "inference_attempt_callback", lambda *args, **kw: None)
    profile = SimpleNamespace(prompt_budget_tokens=400, cache_scope=lambda: {})
    sent = []

    def request(endpoint, payload, *args, **kwargs):
        sent.append(payload["prompt"])
        return {"done": True, "response": '{"purpose":"example"}'}

    worker = SimpleNamespace(
        config={}, _bg_config={}, model="test", request_timeout=5,
        runtime=SimpleNamespace(request_interruptible=request),
        policy=SimpleNamespace(profile=lambda *a, **kw: profile,
                               apply_payload=lambda model, payload, **kw: (payload, profile)),
        supports_preprocessing_model=lambda model: model == "test",
        _paired_qwen_owner_prefill=lambda response, model: None,
        _foreground_requested=lambda: False,
    )
    result = background_gpu.IdleGPUWorker._generate_one_admitted(worker, task, preprocessing=True)
    assert result["success"] and len(sent) == 1
    assert result["load_duration_ns"] is None
    assert result["prompt_eval_count"] is None and result["eval_count"] is None
    assert result["prompt_budget"] == {
        "estimated_tokens": estimate_tokens(sent[0]), "original_estimated_tokens": estimate_tokens(task["prompt"]),
        "truncated": True, "source_excerpt": excerpt,
    }
