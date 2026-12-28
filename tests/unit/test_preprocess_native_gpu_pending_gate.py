"""A pending dedicated native route must not dispatch the foreground model or spend a card claim."""
import ast
import inspect
import textwrap
from types import SimpleNamespace

from local_ai_hub.background_gpu import IdleGPUWorker
from local_ai_hub.preprocess_cards import PreprocessCardsMixin
from local_ai_hub import preprocess_cards


MODEL = "qwen3.5:4b-q4_K_M"


def _worker(*, pending=True, ready=False, enabled=False, cpu=False, adopt=False):
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker.model = MODEL
    worker.config = {"preprocessing": {"model": MODEL}, "background_gpu": {"enabled": True}}
    worker.cfg = worker.config["background_gpu"]
    worker.enabled = enabled
    worker.cpu_fallback_enabled = cpu
    worker._native_gpu_artifacts_missing = pending
    worker.readiness_calls = 0
    worker.generation_calls = []

    def readiness():
        worker.readiness_calls += 1
        if adopt:
            worker.enabled = True
            worker._native_gpu_artifacts_missing = False
        return ready

    def generate(**kwargs):
        worker.generation_calls.append(kwargs)
        return {"success": False, "error_code": "fixture_dedicated_wait",
                "operation_not_started": True, "request_not_sent": True}

    worker.ready = readiness
    worker.generate = generate
    return worker


def _direct(worker, monkeypatch, *, model=MODEL, warm=False):
    from local_ai_hub import request_budget

    monkeypatch.setattr(request_budget, "current_execution_budget", lambda: object())
    foreground = []

    def generate(*args, **kwargs):
        foreground.append((args, kwargs))
        return {"success": False, "error_code": "fixture_foreground"}

    instance = SimpleNamespace(
        config={}, cfg={}, background_gpu=worker,
        _gpu_yield=lambda: False,
        _record_model_failure_trace=lambda *_args: None,
        services=SimpleNamespace(_generate=generate),
    )
    result = PreprocessCardsMixin._run_background_generate(
        instance, model, "fixture", "fixture system", {"type": "object"}, 64,
        "preprocess:file_card", resident_basalt_only=warm,
    )
    return result, foreground


def _claim_gate():
    # Execute the actual current _step_file_card gate and its immediately
    # following claim loop. The synthetic claim returns None before any
    # budget creation or storage; no file reference or real claim is made.
    original = textwrap.dedent(inspect.getsource(PreprocessCardsMixin._step_file_card))
    method = ast.parse(original).body[0]
    start = next(index for index, node in enumerate(method.body)
                 if isinstance(node, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "use_background_gpu" for t in node.targets))
    stop = next(index for index, node in enumerate(method.body[start:], start)
                if isinstance(node, ast.If)
                and isinstance(node.test, ast.UnaryOp)
                and isinstance(node.test.operand, ast.Name) and node.test.operand.id == "claimed_tasks")
    actual_nodes = method.body[start:stop + 1]
    assert any(isinstance(n, ast.For) and any(
        isinstance(c, ast.Attribute) and c.attr == "_claim_file_card_enrichment" for c in ast.walk(n)
    ) for n in actual_nodes)
    function = ast.parse(
        "def gate(self, warm_model, warm_only, progressed, background_model, pending_tasks, pending_meta): pass"
    ).body[0]
    function.body = actual_nodes
    namespace = vars(preprocess_cards).copy()
    exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])),
                 "<exact file-card gate and claim loop>", "exec"), namespace)
    return namespace["gate"]


def _batch(worker, *, warm=False, progress=False, model=MODEL):
    claims = []

    def claim(source_hash, selected_model):
        claims.append((source_hash, selected_model))
        return None

    instance = SimpleNamespace(
        background_gpu=worker,
        scheduler=SimpleNamespace(resident_basalt_context_hint=lambda *_: 8192 if warm else None),
        _claim_file_card_enrichment=claim,
    )
    before = len(claims)
    result = _claim_gate()(instance, "fixture-warm" if warm else "", False, progress, model,
                           [{}], [(None, "fixture-key", "fixture-hash", None)])
    assert result is progress
    return len(claims) - before


def test_pending_native_main_role_is_proven_unsent_on_direct_generation(monkeypatch):
    worker = _worker()
    result, foreground = _direct(worker, monkeypatch)
    assert result["error_code"] == "background_capacity_deferred"
    assert result["operation_not_started"] is True and result["request_not_sent"] is True
    assert result["retryable"] is True and result["preempted"] is True
    assert foreground == [] and worker.generation_calls == []
    assert worker.readiness_calls == 1


def test_same_ready_observation_can_adopt_route_without_foreground_substitution(monkeypatch):
    worker = _worker(adopt=True)
    result, foreground = _direct(worker, monkeypatch)
    assert result["error_code"] == "fixture_dedicated_wait"
    assert foreground == [] and len(worker.generation_calls) == 1
    assert worker.readiness_calls == 1
    enabled, cpu, ready, pending = preprocess_cards._background_worker_state(worker, MODEL)
    assert (enabled, cpu, ready, pending) == (True, False, False, False)


def test_current_cpu_ready_and_explicit_resident_basalt_paths_stay_available(monkeypatch):
    cpu_worker = _worker(cpu=True, ready=True)
    result, foreground = _direct(cpu_worker, monkeypatch)
    assert result["error_code"] == "fixture_dedicated_wait"
    assert foreground == [] and len(cpu_worker.generation_calls) == 1

    warm_worker = _worker()
    result, foreground = _direct(warm_worker, monkeypatch, warm=True)
    assert result["error_code"] == "fixture_foreground"
    assert len(foreground) == 1 and foreground[0][1]["resident_basalt_only"] is True
    assert warm_worker.generation_calls == []

    cpu_wait = _worker(cpu=True)
    result, foreground = _direct(cpu_wait, monkeypatch)
    assert result["error_code"] == "background_capacity_deferred"
    assert "CPU" in result["error"] and foreground == []


def test_unrelated_or_ordinary_disabled_worker_retains_existing_explicit_path(monkeypatch):
    worker = _worker()
    result, foreground = _direct(worker, monkeypatch, model="fixture-other-model")
    assert result["error_code"] == "fixture_foreground" and len(foreground) == 1
    assert worker.generation_calls == []
    ordinary = _worker(pending=False)
    result, foreground = _direct(ordinary, monkeypatch)
    assert result["error_code"] == "fixture_foreground" and len(foreground) == 1


def test_pending_native_file_card_gate_defers_before_claim_and_keeps_progress():
    worker = _worker()
    assert _batch(worker, progress=True) == 0
    assert worker.readiness_calls == 1
    adopted = _worker(adopt=True)
    assert _batch(adopted) == 0  # newly adopted but still waiting for actual admission
    assert adopted.readiness_calls == 1

    # A real ready lane, ordinary disabled lane and explicit resident warm
    # path retain the previously allowed claim loop (the fixture returns None).
    assert _batch(_worker(ready=True)) == 1
    assert _batch(_worker(pending=False)) == 1
    assert _batch(_worker(), warm=True) == 1
    assert _batch(_worker(), model="fixture-other-model") == 1


def test_native_pending_is_current_exact_configured_main_model_only():
    worker = _worker()
    assert worker.native_gpu_artifact_pending(MODEL)
    assert not worker.native_gpu_artifact_pending("fixture-other-model")
    worker.cfg["enabled"] = False
    assert not worker.native_gpu_artifact_pending(MODEL)
    worker.cfg["enabled"] = True
    worker.config["background_gpu"] = {"enabled": False}
    assert not worker.native_gpu_artifact_pending(MODEL)
    worker.config["background_gpu"] = worker.cfg
    worker.config["preprocessing"]["model"] = "fixture-other-model"
    assert not worker.native_gpu_artifact_pending(MODEL)
    worker.config["preprocessing"]["model"] = MODEL
    worker.enabled = True
    assert not worker.native_gpu_artifact_pending(MODEL)
