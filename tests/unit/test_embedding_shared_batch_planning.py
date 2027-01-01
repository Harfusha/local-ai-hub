"""The budgeted embedding caller does not retain redundant input batch plans."""

import sys
from types import SimpleNamespace

from local_ai_hub import embeddings as module


def _exercise(monkeypatch, *, mode, backend="sentence-transformers", device="cpu",
              texts=None, drift=False):
    model = module.EmbeddingModel.__new__(module.EmbeddingModel)
    model.backend = model.active_backend = backend
    model.device = model.active_device = device
    model.model_name = "nomic-ai/nomic-embed-text-v2-moe"
    model._model = SimpleNamespace(cleanup_event=None)
    model._execution_local = SimpleNamespace(qualification_id="fixture")
    model.config = {}
    model.cache_enabled = True
    model.batch_size = 2
    model.flight_group = object()
    texts = texts if texts is not None else ["one\r\nč", "two", "one\nč", "three", "four", "two"]
    expected = [str(text).replace("\r\n", "\n") for text in texts]
    clock = iter((10.0, 20.0 if mode == "timeout" else 10.25))
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    monkeypatch.setattr(module, "current_execution_budget", lambda: object())
    monkeypatch.setattr(module, "auxiliary_preflight", lambda *_a, **_kw: None)

    activity = {"dedup": 0, "cache_plan_slots": [], "worker_plan_slots": [],
                "token_batches": [], "request_keys": [], "budget_checks": [],
                "worker": [], "owned": []}
    target = module.EmbeddingModel.encode.__wrapped__
    hit = {"success": True, "cache_hits": len(texts), "embeddings": [[1.0, 2.0]] * len(texts)}

    def plan_slots(frame):
        return len(frame.f_locals.get("unique", ())) + sum(
            len(batch) for batch in frame.f_locals.get("batches", ()))

    def profile(frame, event, arg):
        if (event == "c_call" and frame.f_code is target.__code__
                and getattr(arg, "__name__", "") == "fromkeys"
                and getattr(arg, "__self__", None) is dict):
            activity["dedup"] += 1

    stamps = iter(("before", "after" if drift else "before"))
    model._local_cache_preflight_stamp = lambda: next(stamps)

    def cache_probe(clean, **kwargs):
        assert clean == expected and kwargs == {"query": True, "priority": 2, "cache_only": True}
        activity["cache_plan_slots"].append(plan_slots(sys._getframe(1)))
        if drift:
            # Sizing must use the backend/device observed before cache preflight.
            model.active_backend, model.active_device = (
                ("sentence-transformers", "cpu") if backend == "openvino" else ("openvino", "NPU.0"))
        return hit if mode == "warm" else None

    def request_key(clean, query):
        assert clean == expected and query is True
        activity["request_keys"].append(list(clean))
        return "fixture-key"

    def count_tokens(batch, query):
        assert query is True
        activity["token_batches"].append(list(batch))
        return sum(len(text.encode("utf-8")) + 32 for text in batch)

    def owned(clean, **kwargs):
        assert clean == expected
        activity["owned"].append([list(clean), kwargs])
        return {"success": True, "embeddings": [[3.0, 4.0]] * len(clean)}

    def shared(group, key, operation, **kwargs):
        assert group is model.flight_group
        activity["worker_plan_slots"].append(plan_slots(sys._getframe(1)))
        assert kwargs["drain_event"]() is None
        activity["worker"].append([key, {k: v for k, v in kwargs.items() if k != "drain_event"}])
        return operation()

    monkeypatch.setattr(module, "check_auxiliary_budget", activity["budget_checks"].append)
    monkeypatch.setattr(module, "run_auxiliary_shared", shared)
    model._encode_uncached = cache_probe
    model._encode_request_key = request_key
    model._embedding_input_tokens = count_tokens
    model._encode_owned = owned

    previous = sys.getprofile()
    sys.setprofile(profile)
    try:
        result = target(model, texts, query=True, priority=2, wait_timeout_seconds=1.0)
    finally:
        sys.setprofile(previous)
    return result, activity


def test_warm_budgeted_embedding_has_no_unused_batch_plan(monkeypatch):
    texts = [f"synthetic {i}\r\nč" for i in range(512)]
    result, activity = _exercise(monkeypatch, mode="warm", texts=texts)
    assert result["success"] and result["cache_hits"] == len(texts)
    assert activity["budget_checks"] == ["cached embedding"]
    assert activity["token_batches"] == activity["worker"] == activity["owned"] == []
    assert activity["dedup"] == 0 and activity["cache_plan_slots"] == [0]


def test_miss_preserves_distinct_order_sizing_and_worker_receipt(monkeypatch):
    for backend, device, width in (("sentence-transformers", "cpu", 2), ("openvino", "NPU.0", 1)):
        result, activity = _exercise(monkeypatch, mode="miss", backend=backend, device=device, drift=True)
        assert result["success"] and result["embeddings"] == [[3.0, 4.0]] * 6
        unique = ["one\nč", "two", "three", "four"]
        expected_batches = [unique[i:i + width] for i in range(0, len(unique), width)]
        assert activity["token_batches"] == expected_batches
        key, worker = activity["worker"][0]
        assert key == module.stable_hash({"request": "fixture-key", "qualification": "fixture"})
        assert worker == {"model": "nomic-ai/nomic-embed-text-v2-moe", "kind": "embedding",
                          "batch_input_tokens": [sum(len(text.encode("utf-8")) + 32 for text in batch)
                                                 for batch in expected_batches],
                          "wait_timeout": 0.75}
        assert activity["owned"][0][1] == {"query": True, "priority": 2, "cache_preflight": None}
        assert activity["request_keys"] == [activity["owned"][0][0]]
        assert activity["dedup"] == 1
        assert activity["cache_plan_slots"] == activity["worker_plan_slots"] == [0]


def test_expired_budgeted_embedding_does_not_count_or_dispatch_batches(monkeypatch):
    result, activity = _exercise(monkeypatch, mode="timeout")
    assert result == {"success": False, "timed_out": True, "terminal": True,
                      "retryable": False, "operation_not_started": True, "request_not_sent": True}
    assert activity["token_batches"] == activity["worker"] == activity["owned"] == []
    assert activity["cache_plan_slots"] == [0]


def test_direct_and_qualified_embedding_inputs_match_canonical_cache_identity(monkeypatch):
    from local_ai_hub import async_jobs, client, monotonic_deadline

    model = module.EmbeddingModel.__new__(module.EmbeddingModel)
    model.backend = model.active_backend = "sentence-transformers"
    model.device = model.active_device = "cpu"
    model.model_name = "fixture-model"
    model.config = {}
    model._active_cache_identity = None
    model._configured_embedding_dimension = lambda: 2
    model._embedding_normalized = lambda _identity: True
    model._embedding_input_protocol = lambda _identity: None
    model._embedding_precision_protocol = lambda _identity: None
    model._execution_local = SimpleNamespace(qualification_id="fixture")
    monkeypatch.setattr(module, "current_execution_budget", lambda: None)
    monkeypatch.setattr(client, "CURRENT_REQUEST_CANCEL_EVENT", SimpleNamespace(get=lambda: None))
    monkeypatch.setattr(async_jobs, "capture_job_cancellation", lambda: None)
    monkeypatch.setattr(monotonic_deadline, "current_deadline", lambda: None)
    seen = []

    def owned(payload, *, query, priority, **_kwargs):
        seen.append((payload, model._encode_request_key(payload, query),
                     [model._embedding_key_for_space("space", query, text) for text in payload], priority))
        return {"success": True}

    model._encode_owned = owned
    target = module.EmbeddingModel.encode.__wrapped__
    raw = ["a\r\nč", "b\rc", "a\nč", " ", ""]
    canonical = ["a\nč", "b\rc", "a\nč", " ", ""]
    assert target(model, canonical, query=True, priority=2)["success"]
    assert target(model, raw, query=True, priority=2)["success"]
    model._execution_local.qualified_pin_digest = "fixture-pin"
    assert target(model, raw, query=True, priority=2, wait_timeout_seconds=1.0)["success"]
    assert seen[0] == seen[1] == seen[2]
    assert seen[0][0] == canonical
    assert raw == ["a\r\nč", "b\rc", "a\nč", " ", ""]
