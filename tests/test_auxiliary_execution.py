from __future__ import annotations

import json
import threading
import time
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from capability_evidence_support import config as evidence_config, evidence, sync_host_result_task_identity
from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError, admit_auxiliary, auxiliary_identity
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
from local_ai_hub.reranker import Reranker


def test_embedding_preload_exempts_only_an_empty_input_list():
    from local_ai_hub.auxiliary_execution import admit_auxiliary_attempt

    runtime = SimpleNamespace(config={"_execution_manifest": {}})
    assert admit_auxiliary_attempt(runtime, {"model": "embedding", "input": [], "keep_alive": "5m"}, 1) is None
    assert admit_auxiliary_attempt(runtime, {"model": "embedding", "input": [], "keep_alive": 0}, 1) is None
    for payload in ({"model": "embedding", "input": [""]}, {"model": "embedding", "input": ""},
                    {"model": "embedding"}, {"model": "embedding", "input": [], "prompt": "inference"}):
        result = admit_auxiliary_attempt(runtime, payload, 1)
        assert result["error_code"] == "model_task_not_qualified"


def configured(tmp_path):
    return {**evidence_config(), "_execution_manifest": {},
            "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 30},
            "models": {}, "cache": {"embeddings": True, "reranker": True}}


def qualify(config, *, kind, model, purpose, payload, execution, count, domain="retrieval", language="en"):
    source = evidence()
    for row in (source["installed"][0], source["qualifications"][0], source["host_results"][0]):
        row.update(execution)
        row.update(model=model, max_context_tokens=4096, max_input_tokens=4096,
                   max_output_tokens=0, context_reserve_tokens=0)
        row["max_" + count] = 128 if count != "payload_bytes" else 65536
    source["installed"][0]["provider_max_context_tokens"] = 4096
    source["host_results"][0]["p95_total_ms"] = 1
    qualification = source["qualifications"][0]
    qualification.update(task_kind=kind, purpose=purpose, domain=domain, language=language,
        modality={"embedding": "embedding", "reranking": "ranking"}.get(kind, "text"))
    sync_host_result_task_identity(source)
    from pathlib import Path

    path = Path(config["server"]["state_dir"]) / "model-capability-evidence.json"
    path.write_text(json.dumps(source), encoding="utf-8")
    return path


def test_auxiliary_admission_matches_final_settings_device_and_immutable_revision(tmp_path):
    config = configured(tmp_path)
    payload = {"input": ["query"], "options": {"normalize_embeddings": True}}
    execution = auxiliary_identity(model_digest="a" * 40, provider="torch", device="cpu",
        runtime_version="test-runtime.1", payload=payload, contract="embedding-v1")
    qualify(config, kind="embedding", model="embed", purpose="query", payload=payload,
            execution=execution, count="items")
    kwargs = dict(kind="embedding", model="embed", purpose="query", payload=payload,
                  execution=execution, input_tokens=8, resource_counts={"items": 1})
    assert admit_auxiliary(config, **kwargs)["success"] is True
    for field, value in (("device", "cuda:0"), ("runtime_version", "changed"), ("model_digest", "b" * 40)):
        with pytest.raises(AuxiliaryAdmissionError):
            admit_auxiliary(config, **{**kwargs, "execution": {**execution, field: value}})
    with pytest.raises(AuxiliaryAdmissionError):
        admit_auxiliary(config, **{**kwargs, "payload": {**payload, "options": {"normalize_embeddings": False}}})


class Embedder:
    config = SimpleNamespace(_commit_hash="a" * 40)
    prompts = {}

    def __init__(self):
        self.calls = []

    def encode(self, texts, **_kwargs):
        self.calls.append(list(texts))
        return [[float(len(text)), 1.0] for text in texts]


def embedding(tmp_path, monkeypatch, *, language="en"):
    monkeypatch.setattr("local_ai_hub.auxiliary_execution.importlib.metadata.version", lambda _package: "test-runtime.1")
    config = configured(tmp_path)
    config["models"] = {"embedding": "embed", "embedding_backend": "sentence-transformers", "embedding_device": "cpu"}
    config["cpu_retrieval"] = {"embedding_batch_size": 2, "embedding_max_seq_length": 256}
    model = EmbeddingModel(config)
    backend = Embedder()
    model._model = backend
    model.active_backend, model.active_device = "sentence-transformers", "cpu"
    model._active_cache_identity = "sentence-transformers:cpu:embed"
    model._record_model_provenance(model._active_cache_identity, model=backend)
    payload = {"input": ["alpha", "beta"], "options": {"batch_size": 2, "max_seq_length": 256,
        "normalize_embeddings": True, "prompt": "", "static_batch_size": None}}
    execution = auxiliary_identity(model_digest="a" * 40, provider="sentence-transformers", device="cpu",
        runtime_version="test-runtime.1", payload=payload, contract="embedding-v1")
    path = qualify(config, kind="embedding", model="embed", purpose="document", payload=payload,
        execution=execution, count="items", language=language)
    return model, backend, path


@pytest.mark.parametrize("language", ["en", "cs"])
def test_qualified_embedding_with_request_budget_keeps_the_snapshot_lock_on_the_encoder_thread(tmp_path, monkeypatch, language):
    model, backend, _path = embedding(tmp_path, monkeypatch, language=language)
    digest = "a" * 64
    model._snapshot_pin = SimpleNamespace(digest=digest)
    budget = ExecutionBudget.from_request(model.config, {"execution_budget": {"timeout_seconds": 2}})
    with execution_budget_scope(budget):
        result = model.encode_qualified(["alpha"], expected_model_digest=digest, language=language)

    assert result["success"] is True, result
    assert backend.calls == [["alpha"]]
    assert budget.snapshot()["usage"]["auxiliary_calls"] == 1


def test_embeddings_charge_batches_and_recheck_qualification_before_cached_vectors(tmp_path, monkeypatch):
    model, backend, path = embedding(tmp_path, monkeypatch)
    budget = ExecutionBudget.from_request(model.config)
    with execution_budget_scope(budget):
        result = model.encode(["alpha", "beta", "gamma"])
        assert result["success"] is True, result
        assert len(backend.calls) == 2
        assert budget.snapshot()["usage"]["auxiliary_calls"] == 2
        assert budget.snapshot()["usage"]["model_calls"] == 0
        assert result["physical_execution_budget"]["usage"]["physical_calls"] == 2
        cached = model.encode(["alpha", "beta", "gamma"])
        assert cached["success"] is True and cached["computed"] == 0
        assert len(backend.calls) == 2
        assert budget.snapshot()["usage"]["auxiliary_calls"] == 2
        path.write_text("{}", encoding="utf-8")
        refused = model.encode(["alpha"])
        assert refused["error_code"] == "model_task_not_qualified"
        assert len(backend.calls) == 2


def test_unqualified_embeddings_never_load_or_infer(tmp_path, monkeypatch):
    config = configured(tmp_path)
    config["models"] = {"embedding": "unknown", "embedding_backend": "sentence-transformers"}
    model = EmbeddingModel(config)
    monkeypatch.setattr(model, "_ensure_model", lambda: pytest.fail("unqualified model was loaded"))
    result = model.encode(["query"], query=True)
    assert result["error_code"] == "model_task_not_qualified"


def test_exhausted_auxiliary_allowance_prevents_shared_backend_handoff(tmp_path, monkeypatch):
    model, backend, _path = embedding(tmp_path, monkeypatch)
    budget = ExecutionBudget.from_request(model.config, {"execution_budget": {"max_auxiliary_calls": 0}})
    with execution_budget_scope(budget):
        result = model.encode(["alpha"])
    assert result["error_code"] == "execution_budget_exceeded"
    assert backend.calls == []


def test_default_embedding_prompt_is_part_of_admission_and_token_envelope(tmp_path, monkeypatch):
    model, backend, _path = embedding(tmp_path, monkeypatch)
    backend.prompts = {"document": "Classify this source: ", "query": "Search for: "}
    backend.default_prompt_name = "document"
    assert model._embedding_prompt(False) == "Classify this source: "
    assert model._embedding_prompt(True) == "Search for: "
    assert model._embedding_input_tokens(["a"], False) > len("a") + 32
    result = model.encode(["alpha"])
    assert result["error_code"] == "model_task_not_qualified"
    assert backend.calls == []


def test_owned_embedding_transport_cannot_split_one_admitted_physical_batch(monkeypatch):
    from local_ai_hub import owned_model

    model = object.__new__(owned_model.OwnedNLPModel)
    model._transport = SimpleNamespace(request=lambda *_a, **_k: pytest.fail("an unadmitted child batch was started"))
    monkeypatch.setattr(owned_model, "_INPUT_LIMIT", 240)
    with execution_budget_scope(ExecutionBudget.from_request({})), pytest.raises(ValueError, match="physical embedding batch"):
        model.encode(["x" * 80, "y" * 80])


def test_cancelled_embeddings_do_not_load_or_read_cached_outputs(tmp_path, monkeypatch):
    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT

    model, backend, _path = embedding(tmp_path, monkeypatch)
    cancelled = threading.Event()
    cancelled.set()
    token = CURRENT_REQUEST_CANCEL_EVENT.set(cancelled)
    try:
        result = model.encode(["alpha"])
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert result["error_code"] == "execution_budget_exceeded"
    assert result["budget_reason"] == "cancelled" and backend.calls == []


def test_reranker_charges_actual_micro_batches_and_keeps_warm_cache_qualified(tmp_path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.auxiliary_execution.importlib.metadata.version", lambda _package: "test-runtime.1")
    config = configured(tmp_path)
    config["models"] = {"reranker": "rank", "reranker_backend": "torch", "reranker_device": "cpu"}
    model = Reranker(config)
    calls = []
    backend = SimpleNamespace(model=SimpleNamespace(config=SimpleNamespace(_commit_hash="a" * 40)),
        predict=lambda pairs, **_kwargs: calls.append(pairs) or [0.5 for _ in pairs])
    model._model = backend
    model.active_backend, model.active_device = "torch", "cpu"
    qualification = {
        "generation_id": "synthetic-test-generation",
        "model": model.model_name,
        "model_digest": "b" * 64,
        "receipt_id": "synthetic-test-receipt",
        "host_fingerprint": "synthetic-test-host",
        "runtime_fingerprint": model._runtime_fingerprint("torch", "cpu"),
        "backend": "torch",
        "device": "cpu",
        "max_candidates": 8,
        "max_length": model.max_length,
    }
    model._configured_qualification = lambda: qualification
    model._snapshot_digest_value = qualification["model_digest"]
    model._runtime_fingerprint_value = qualification["runtime_fingerprint"]
    payload = model._prediction_payload([("q", "one"), ("q", "two")])
    execution = auxiliary_identity(model_digest="a" * 40, provider="torch", device="cpu",
        runtime_version="test-runtime.1", payload=payload, contract="reranking-v1")
    path = qualify(config, kind="reranking", model="rank", purpose="relevance", payload=payload,
        execution=execution, count="candidates")
    budget = ExecutionBudget.from_request(config)
    with execution_budget_scope(budget):
        result = model.rerank("q", ["one", "two", "three"], qualification=qualification)
        assert result["success"] is True, result
        assert len(calls) == 2 and budget.snapshot()["usage"]["auxiliary_calls"] == 2
        assert model.rerank("q", ["one", "two", "three"], qualification=qualification)["cache_hits"] == 3
        assert len(calls) == 2 and budget.snapshot()["usage"]["auxiliary_calls"] == 2
        path.write_text("{}", encoding="utf-8")
        assert model.rerank("q", ["one"], qualification=qualification)["error_code"] == "model_task_not_qualified"
        assert len(calls) == 2


def test_short_embedding_subscriber_does_not_cancel_long_subscriber(tmp_path, monkeypatch):
    model, backend, _path = embedding(tmp_path, monkeypatch)
    entered, finish = threading.Event(), threading.Event()
    original = backend.encode
    def slow(texts, **kwargs):
        entered.set()
        assert finish.wait(2)
        return original(texts, **kwargs)
    backend.encode = slow
    ledgers = [ExecutionBudget.from_request(model.config) for _ in range(2)]
    def run(index, timeout):
        with execution_budget_scope(ledgers[index]):
            return model.encode(["alpha"], wait_timeout_seconds=timeout)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run, 0, 0.2)
        assert entered.wait(1)
        second = pool.submit(run, 1, 2)
        limit = time.monotonic() + 1
        while model.flight_group.coalesced_calls < 1 and time.monotonic() < limit:
            time.sleep(0.001)
        assert model.flight_group.coalesced_calls >= 1
        short = first.result(timeout=1)
        assert short["success"] is False and short["timed_out"] is True
        finish.set()
        long = second.result(timeout=2)
    assert long["success"] is True, long
    assert backend.calls == [["alpha"]]
    assert [ledger.snapshot()["usage"]["auxiliary_calls"] for ledger in ledgers] == [1, 1]
    assert long["physical_execution_budget"]["usage"]["physical_calls"] == 1


def test_laya_installed_receipt_uses_one_advisory_without_hidden_quality_probes(tmp_path, monkeypatch):
    from test_laya_runtime import FakeAgent, candidate, lifecycle, make_checkpoint, request_and_evidence, REVISION
    from local_ai_hub.laya_runtime import LayaRuntimeAdapter

    config = configured(tmp_path)
    checkpoint = make_checkpoint(tmp_path)
    request, decision_input = request_and_evidence()
    state, questions = LayaRuntimeAdapter._decision_input(request, decision_input)
    payload = {"state": state, "questions": questions, "options": {"advisory": True}}
    from local_ai_hub.auxiliary_execution import canonical_json

    execution = auxiliary_identity(model_digest="a" * 64, provider="torch", device="cpu",
        tokenizer_digest="b" * 64, runtime_version="2.11.0", payload=payload,
        contract="laya-advice-v1", prompt=canonical_json(questions))
    qualify(config, kind="laya_advice", model="convaiinnovations/laya-multilingual",
        purpose=request.category.value, payload=payload, execution=execution, count="payload_bytes", domain="coordination")
    from local_ai_hub.auxiliary_execution import auxiliary_preflight

    auxiliary_preflight(config, kind="laya_advice", model="convaiinnovations/laya-multilingual",
        purpose=request.category.value)
    calls = []
    agent = FakeAgent("cpu")
    original = agent.predict
    agent.predict = lambda *args: calls.append(args) or original(*args)
    adapter = LayaRuntimeAdapter(checkpoint_path=checkpoint, revision=REVISION,
        expected_sha256={"model.safetensors": "a" * 64, "tokenizer/tokenizer.json": "b" * 64},
        device_candidates=[candidate("cpu", "cpu", quality_passed=None)], loader=lambda *_a, **_k: agent,
        qualify_devices=True, config=config)
    monkeypatch.setattr(adapter, "_qualify_prediction", lambda *_a: pytest.fail("hidden quality inference"))
    ledger = ExecutionBudget.from_request(config)
    with execution_budget_scope(ledger):
        outcome = adapter.evaluate_decision(request, decision_input, session_lifecycle=lifecycle())
    assert outcome.decision.success is True, outcome
    assert len(calls) == 1 and ledger.snapshot()["usage"]["auxiliary_calls"] == 1


def test_laya_auxiliary_preflight_requires_installed_receipt(tmp_path):
    from local_ai_hub.auxiliary_execution import auxiliary_preflight

    config = configured(tmp_path)
    with pytest.raises(AuxiliaryAdmissionError) as error:
        auxiliary_preflight(config, kind="laya_advice", model="convaiinnovations/laya-multilingual",
            purpose="context_source")
    assert error.value.result()["error_code"] == "model_task_not_qualified"


@pytest.mark.parametrize("cancel", [False, True])
def test_owned_model_honors_parent_deadline_and_cancellation_and_confirms_exit(cancel):
    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT
    from local_ai_hub.owned_model import _ModelProcess
    from local_ai_hub.request_budget import BudgetExceededError

    process = _ModelProcess([sys.executable, "-u", "-c", "import sys,time;sys.stdin.readline();time.sleep(30)"])
    event = threading.Event()
    token = CURRENT_REQUEST_CANCEL_EVENT.set(event)
    ledger = ExecutionBudget.from_request({}, {"execution_budget": {"timeout_seconds": 0.2 if not cancel else 5}})
    timer = threading.Timer(0.1, event.set) if cancel else None
    if timer is not None:
        timer.start()
    started = time.monotonic()
    try:
        with execution_budget_scope(ledger), pytest.raises((BudgetExceededError, TimeoutError)):
            process.request({"operation": "predict"}, timeout=60)
        assert time.monotonic() - started < 2
        assert process.process.poll() is not None and process.closed_event.is_set()
    finally:
        if timer is not None:
            timer.cancel()
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
        process.close()
