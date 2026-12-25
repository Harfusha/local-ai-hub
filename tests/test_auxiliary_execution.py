from __future__ import annotations

import json
import hashlib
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

    runtime = SimpleNamespace(config={"models": {"embedding": "embedding"}})
    assert admit_auxiliary_attempt(runtime, {"model": "embedding", "input": [], "keep_alive": "5m"}, 1) is None
    assert admit_auxiliary_attempt(runtime, {"model": "embedding", "input": [], "keep_alive": 0}, 1) is None
    for payload in ({"model": "embedding", "input": [""]}, {"model": "embedding", "input": ""},
                    {"model": "embedding"}, {"model": "embedding", "input": [], "prompt": "inference"}):
        result = admit_auxiliary_attempt(runtime, payload, 1)
        assert result["error_code"] == "auxiliary_boundary_missing"


def test_ollama_embedding_can_start_before_device_placement_is_observed(monkeypatch):
    import local_ai_hub.auxiliary_execution as auxiliary
    import local_ai_hub.ollama as ollama
    from io import BytesIO

    config = {"models": {"embedding": "embedding"}}

    def unavailable(*args, **kwargs):
        raise OSError("optional inventory unavailable")

    runtime = SimpleNamespace(
        config=config, model_digest=lambda model: "a" * 64, version=lambda: "fixture-version",
        request=unavailable, loaded_model_details=unavailable,
    )
    payload = {"model": "embedding", "input": ["query"], "truncate": False}
    execution = auxiliary.ollama_auxiliary_execution(runtime, "embedding", payload, "embedding-v1")
    assert execution["device"] == ""
    assert execution["model_digest"] == "a" * 64
    with auxiliary.auxiliary_boundary(config, "query"):
        assert auxiliary.admit_auxiliary_attempt(runtime, payload, 1) is None
        runtime.model_digest = lambda model: None
        assert auxiliary.admit_auxiliary_attempt(runtime, payload, 1)["error_code"] == "auxiliary_identity_unavailable"

    runtime.model_digest = lambda model: "a" * 64
    cpu_payload = {**payload, "options": {"num_gpu": 0}}
    assert auxiliary.ollama_auxiliary_execution(runtime, "embedding", cpu_payload, "embedding-v1")["device"] == "cpu"

    transport = object.__new__(ollama.OllamaRuntime)
    transport.config = {**config, "ollama": {"enabled": True, "request_attempts": 1}}
    transport.base_url, transport.timeout = "http://fixture", 3
    transport.model_digest, transport.version = runtime.model_digest, runtime.version
    transport.loaded_model_details = unavailable
    requests = []

    def open_request(request, **kwargs):
        requests.append(request.full_url)
        return BytesIO(b'{"embeddings":[[0.5,0.5]]}')

    monkeypatch.setattr(ollama, "urlopen", open_request)
    with auxiliary.auxiliary_boundary(transport.config, "query"):
        assert transport.request("/api/embed", payload)["embeddings"] == [[0.5, 0.5]]
    assert requests == ["http://fixture/api/embed"]


def test_ollama_embedding_binds_vectors_to_observed_digest(tmp_path, monkeypatch):
    config = {
        "_execution_manifest": {}, "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "embedding", "embedding_backend": "ollama", "embedding_device": "cpu"},
        "cache": {"embeddings": False},
    }
    state = {"digest": "a" * 64, "change": False, "calls": 0}

    def request(endpoint, payload, **kwargs):
        assert endpoint == "/api/embed" and payload["options"]["num_gpu"] == 0
        state["calls"] += 1
        if state["change"]:
            state["digest"] = "b" * 64
        return {"embeddings": [[0.5, 0.5] for _ in payload["input"]]}

    runtime = SimpleNamespace(
        model_digest=lambda model, **kwargs: state["digest"], version=lambda: "fixture-version", request=request,
    )
    model = EmbeddingModel(config)
    model._auxiliary_ollama_runtime = runtime
    monkeypatch.setattr(model, "_claim_embedding_gpu", lambda: pytest.fail("CPU must not claim GPU"))
    first = model.encode(["hello"], query=True)
    assert first["success"] and first["model_digest"] == "a" * 64
    state["change"] = True
    changed = model.encode(["hello"], query=True)
    assert changed["success"] is False and changed["error_code"] == "embedding_model_changed"
    state["change"] = False
    second = model.encode(["hello"], query=True)
    assert second["success"] and second["model_digest"] == "b" * 64
    assert first["embedding_space_id"] != second["embedding_space_id"]
    assert state["calls"] == 3


def test_embedding_retry_uses_transport_limit_without_requiring_work_budget(monkeypatch):
    import local_ai_hub.auxiliary_execution as auxiliary
    import local_ai_hub.ollama as ollama
    from io import BytesIO
    from urllib.error import HTTPError, URLError

    config = {"models": {"embedding": "embedding"}}
    runtime = SimpleNamespace(config=config)
    payload = {"model": "embedding", "input": ["query"]}
    identity = auxiliary_identity(model_digest="a" * 40, provider="ollama", device="cpu",
                                  runtime_version="test", payload=payload, contract="embedding-v1")
    monkeypatch.setattr(auxiliary, "ollama_auxiliary_execution", lambda *args: identity)
    monkeypatch.setattr(auxiliary, "current_execution_budget", lambda: None)
    with auxiliary.auxiliary_boundary(config, "query"):
        assert auxiliary.admit_auxiliary_attempt(runtime, payload, 2) is None

    transport = object.__new__(ollama.OllamaRuntime)
    transport.config = {**config, "ollama": {"enabled": True, "request_attempts": 2,
                                             "retry_delay_seconds": 0}}
    transport.base_url = "http://fixture"
    transport.timeout = 3
    calls = []

    def open_request(request, **kwargs):
        calls.append(request)
        if len(calls) == 1:
            raise URLError(ConnectionRefusedError("connection refused"))
        return BytesIO(b'{"embeddings":[[0.5,0.5]]}')

    monkeypatch.setattr(ollama, "urlopen", open_request)
    with auxiliary.auxiliary_boundary(config, "query"):
        result = transport.request("/api/embed", payload)
    assert result.get("embeddings") == [[0.5, 0.5]] and result.get("_lah_retry_count") == 1, result
    assert len(calls) == 2

    # A generic server error may follow physical inference; never replay it.
    calls.clear()
    def server_error(request, **kwargs):
        calls.append(request)
        raise HTTPError(request.full_url, 503, "busy", {}, BytesIO(b"busy"))
    monkeypatch.setattr(ollama, "urlopen", server_error)
    with auxiliary.auxiliary_boundary(config, "query"):
        failed = transport.request("/api/embed", payload)
    assert failed["error_code"] == "provider_http_error" and failed["retryable"] is False
    assert len(calls) == 1

    charges = []
    budget = SimpleNamespace(check=lambda stage: None, reserve=lambda *args, **kwargs:
                             charges.append((args, kwargs)) or SimpleNamespace(complete=lambda: None))
    monkeypatch.setattr(auxiliary, "current_execution_budget", lambda: budget)
    with auxiliary.auxiliary_boundary(config, "query"):
        assert auxiliary.admit_auxiliary_attempt(runtime, payload, 2) is None
    assert len(charges) == 1 and charges[0][1] == {"kind": "embedding", "retry": True}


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
        self.kwargs = []

    def encode(self, texts, **kwargs):
        self.calls.append(list(texts))
        self.kwargs.append(kwargs)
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


def test_embeddings_charge_batches_and_keep_actual_cache_after_qualification_expires(tmp_path, monkeypatch):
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
        cached_after_expiry = model.encode(["alpha"])
        assert cached_after_expiry["success"] is True and cached_after_expiry["computed"] == 0
        assert len(backend.calls) == 2
        fresh_after_expiry = model.encode(["delta"])
        assert fresh_after_expiry["success"] is True, fresh_after_expiry
        assert backend.calls == [["alpha", "beta"], ["gamma"], ["delta"]]


def test_missing_embedding_qualification_does_not_block_configured_backend(tmp_path, monkeypatch):
    model, backend, path = embedding(tmp_path, monkeypatch)
    path.write_text("{}", encoding="utf-8")

    result = model.encode(["query"], query=True)

    assert result["success"] is True, result
    assert backend.calls == [["query"]]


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
    assert result["success"] is True, result
    assert backend.calls == [["alpha"]]


def test_missing_default_embedding_prompt_runs_with_unprefixed_input(tmp_path, monkeypatch):
    model, backend, _path = embedding(tmp_path, monkeypatch)
    backend.prompts = {"query": "Search for: "}
    backend.default_prompt_name = "missing-document-prompt"

    result = model.encode(["alpha"])

    assert result["success"] is True, result
    assert model._embedding_prompt(False) == ""
    assert backend.calls == [["alpha"]]
    assert backend.kwargs[0]["prompt"] == ""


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


def test_reranker_charges_actual_micro_batches_and_reuses_cache_without_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.auxiliary_execution.importlib.metadata.version", lambda _package: "test-runtime.1")
    config = configured(tmp_path)
    config["models"] = {"reranker": "rank", "reranker_backend": "torch", "reranker_device": "cpu"}
    model = Reranker(config)
    calls = []
    backend = SimpleNamespace(model=SimpleNamespace(config=SimpleNamespace(_commit_hash="a" * 40)),
        predict=lambda pairs, **_kwargs: calls.append(pairs) or [0.5 for _ in pairs])
    model._model = backend
    model.active_backend, model.active_device = "torch", "cpu"
    admissions = []
    admit_pairs = model._admit_pairs

    def record_admission(pairs, **kwargs):
        admissions.append(list(pairs))
        return admit_pairs(pairs, **kwargs)

    monkeypatch.setattr(model, "_admit_pairs", record_admission)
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
        assert len(admissions) == 2
        assert model.rerank("q", ["one", "two", "three"], qualification=qualification)["cache_hits"] == 3
        assert len(calls) == 2 and budget.snapshot()["usage"]["auxiliary_calls"] == 2
        path.write_text("{}", encoding="utf-8")
        cached = model.rerank("q", ["one"], qualification=qualification)
        assert cached["success"] and cached["cache_hits"] == 1
        assert len(calls) == 2 and budget.snapshot()["usage"]["auxiliary_calls"] == 2
        assert len(admissions) == 2
        assert len(calls) == 2


@pytest.mark.parametrize("backend,device,expected_pairs", [("torch", "cpu", 1), ("openvino", "NPU.0", 2)])
def test_rerank_physical_admission_and_reservation_share_exact_tokenization(tmp_path, monkeypatch, backend, device, expected_pairs):
    from contextlib import contextmanager
    import local_ai_hub.reranker as module

    model = Reranker({"server": {"state_dir": str(tmp_path)}, "models": {"reranker": "rank"},
                      "cpu_retrieval": {"reranker_batch_size": 2, "reranker_max_length": 128}})
    tokenized, predicted, admitted, reserved = [], [], [], []

    def encode(text, *, text_pair=None, add_special_tokens=True, truncation=False):
        assert add_special_tokens and not truncation
        tokenized.append((text, text_pair))
        return [1] * (len(text.split()) + len((text_pair or "").split()) + 2)

    model._model = SimpleNamespace(tokenizer=SimpleNamespace(encode=encode),
        predict=lambda pairs, **kwargs: predicted.append((pairs, kwargs)) or [0.75] * len(pairs),
        config=SimpleNamespace(_commit_hash="a" * 40))
    model.active_backend, model.active_device = backend, device
    monkeypatch.setattr(model, "_ensure_model", lambda **kwargs: True)
    def admit(_cfg, **kwargs):
        admitted.append(kwargs)
        return {"qualification": {"qualification_id": "same-admission"}}
    monkeypatch.setattr(module, "admit_auxiliary", admit)
    @contextmanager
    def reserve(**kwargs):
        reserved.append(kwargs)
        yield
    monkeypatch.setattr(module, "auxiliary_call", reserve)

    pairs = [("one", "two three")]
    assert model._predict(pairs, priority=3) == [0.75]
    assert tokenized == pairs * expected_pairs  # one exact physical-input traversal, including padding
    assert predicted[0][0] == pairs * expected_pairs
    assert len(admitted) == len(reserved) == 1
    assert admitted[0]["payload"]["input"] == predicted[0][0]
    assert admitted[0]["input_tokens"] == reserved[0]["input_tokens"] == expected_pairs * 5
    assert admitted[0]["resource_counts"] == {"candidates": expected_pairs}
    assert model._execution_local.qualification_id == "same-admission"
    with pytest.raises(AuxiliaryAdmissionError):
        model._predict([("one", "word " * 128)], priority=3)
    assert len(predicted) == len(admitted) == len(reserved) == 1

    def malformed_tokenizer(*_args, **_kwargs):
        raise ValueError("synthetic tokenizer failure")
    model._model.tokenizer.encode = malformed_tokenizer
    with pytest.raises(AuxiliaryAdmissionError):
        model._predict([("one", "x" * 128)], priority=3)
    assert len(predicted) == len(admitted) == len(reserved) == 1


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


def test_laya_verified_fixture_runs_one_advisory_without_quality_probe(tmp_path):
    from test_laya_runtime import FakeAgent, candidate, lifecycle, make_checkpoint, request_and_evidence, REVISION
    from local_ai_hub.laya_runtime import LayaRuntimeAdapter

    config = configured(tmp_path)
    checkpoint = make_checkpoint(tmp_path)
    request, decision_input = request_and_evidence()
    fixture_digest = hashlib.sha256(b"fixture").hexdigest()
    calls = []
    agent = FakeAgent("cpu")
    original = agent.predict
    agent.predict = lambda *args: calls.append(args) or original(*args)
    adapter = LayaRuntimeAdapter(checkpoint_path=checkpoint, revision=REVISION,
        expected_sha256={"model.safetensors": fixture_digest, "tokenizer/tokenizer.json": fixture_digest},
        device_candidates=[candidate("cpu", "cpu", quality_passed=None)], loader=lambda *_a, **_k: agent)
    ledger = ExecutionBudget.from_request(config)
    with execution_budget_scope(ledger):
        outcome = adapter.evaluate_decision(request, decision_input, session_lifecycle=lifecycle())
    assert outcome.decision.success is True, outcome
    assert len(calls) == 1 and ledger.snapshot()["usage"]["auxiliary_calls"] == 1


def test_retrieval_preflight_rejects_non_retrieval_task(tmp_path):
    from local_ai_hub.auxiliary_execution import auxiliary_preflight

    config = configured(tmp_path)
    with pytest.raises(AuxiliaryAdmissionError) as error:
        auxiliary_preflight(config, kind="laya_advice", model="convaiinnovations/laya-multilingual",
            purpose="context_source")
    assert error.value.result()["error_code"] == "unsupported_auxiliary_task"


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


def test_unbudgeted_auxiliary_honors_inherited_and_explicit_cancellation():
    from local_ai_hub.auxiliary_execution import run_auxiliary_shared
    from local_ai_hub.cache import SingleFlightGroup
    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT
    from local_ai_hub.request_budget import BudgetExceededError

    group = SingleFlightGroup(default_timeout_seconds=2)
    cancelled = threading.Event()
    cancelled.set()
    calls = []

    def operation():
        calls.append(True)
        return {"success": True}

    token = CURRENT_REQUEST_CANCEL_EVENT.set(cancelled)
    try:
        with pytest.raises(BudgetExceededError):
            run_auxiliary_shared(group, "inherited", operation, model="test", kind="embedding", batch_input_tokens=[1])
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    result = run_auxiliary_shared(group, "explicit", operation, model="test", kind="embedding",
                                  batch_input_tokens=[1], cancel_event=cancelled)
    assert result.get("cancelled") is True
    assert not calls


def test_unbudgeted_auxiliary_timeout_cancels_owned_worker():
    from local_ai_hub.auxiliary_execution import run_auxiliary_shared
    from local_ai_hub.cache import SingleFlightGroup
    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT

    group = SingleFlightGroup(default_timeout_seconds=2)
    started, stopped = threading.Event(), threading.Event()

    def operation():
        stop = CURRENT_REQUEST_CANCEL_EVENT.get()
        assert stop is not None
        started.set()
        try:
            assert stop.wait(2)
            return {"success": False, "cancelled": True}
        finally:
            stopped.set()

    result = run_auxiliary_shared(group, "timeout", operation, model="test", kind="embedding",
                                  batch_input_tokens=[1], wait_timeout=0.1)
    assert started.is_set()
    assert result.get("timed_out") is True
    assert stopped.wait(2)

def test_unbudgeted_auxiliary_preserves_request_trace():
    from local_ai_hub.auxiliary_execution import run_auxiliary_shared
    from local_ai_hub.cache import SingleFlightGroup
    from local_ai_hub.trace_context import current, scoped_context

    group = SingleFlightGroup(default_timeout_seconds=2)
    with scoped_context(request_id="req_test", trace_id="trace_test", agent="test"):
        result = run_auxiliary_shared(group, "trace", lambda: {"success": True, "trace": current()},
                                      model="test", kind="embedding", batch_input_tokens=[1])
    assert result["trace"]["request_id"] == "req_test"
    assert result["trace"]["trace_id"] == "trace_test"


def test_portable_embedding_wait_timeout_does_not_cancel_other_subscriber(tmp_path, monkeypatch):
    model, backend, _path = embedding(tmp_path, monkeypatch)
    entered, finish = threading.Event(), threading.Event()
    original = backend.encode

    def slow(texts, **kwargs):
        entered.set()
        assert finish.wait(3)
        return original(texts, **kwargs)

    backend.encode = slow
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(model.encode, ["alpha"], wait_timeout_seconds=0.2)
        assert entered.wait(1)
        second = pool.submit(model.encode, ["alpha"], wait_timeout_seconds=2)
        try:
            short = first.result(timeout=1)
            assert short["success"] is False and short.get("timed_out") is True
        finally:
            finish.set()
        assert second.result(timeout=2)["success"] is True
    assert backend.calls == [["alpha"]]


@pytest.mark.parametrize("cold", [False, True])
def test_portable_embedding_inherits_parent_deadline(tmp_path, monkeypatch, cold):
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope

    model, backend, _path = embedding(tmp_path, monkeypatch)
    entered, finish, exited = threading.Event(), threading.Event(), threading.Event()
    original = backend.encode

    def slow(*args, **kwargs):
        entered.set()
        try:
            assert finish.wait(3)
            return True if cold else original(*args, **kwargs)
        finally:
            exited.set()

    if cold:
        model._model = None
        monkeypatch.setattr(model, "_ensure_model", slow)
    else:
        monkeypatch.setattr(backend, "encode", slow)
    try:
        with deadline_scope(MonotonicDeadline.from_timeout(0.2)):
            result = model.encode(["alpha"])
        assert entered.is_set()
        assert result["success"] is False and result.get("timed_out") is True
    finally:
        finish.set()
        assert exited.wait(3)


@pytest.mark.parametrize("cold", [False, True])
def test_portable_embedding_inherits_request_cancellation(tmp_path, monkeypatch, cold):
    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT

    model, backend, _path = embedding(tmp_path, monkeypatch)
    entered, finish, exited, cancel = (threading.Event() for _ in range(4))
    original = backend.encode

    def slow(*args, **kwargs):
        entered.set()
        try:
            assert finish.wait(3)
            return True if cold else original(*args, **kwargs)
        finally:
            exited.set()

    if cold:
        model._model = None
        monkeypatch.setattr(model, "_ensure_model", slow)
    else:
        monkeypatch.setattr(backend, "encode", slow)

    def call():
        token = CURRENT_REQUEST_CANCEL_EVENT.set(cancel)
        try:
            return model.encode(["alpha"])
        finally:
            CURRENT_REQUEST_CANCEL_EVENT.reset(token)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(call)
        try:
            assert entered.wait(1)
            cancel.set()
            result = future.result(timeout=1)
            assert result["success"] is False and result.get("cancelled") is True
        finally:
            finish.set()
            assert exited.wait(3)


@pytest.mark.parametrize("requested,expected", [(None, 0.5), (0.1, 0.1)])
def test_embedding_service_clamps_scheduler_wait_to_parent_deadline(requested, expected):
    from types import SimpleNamespace
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
    from local_ai_hub.service_repository import ServiceRepositoryMixin

    waits = []

    def submit(*args, **kwargs):
        waits.append(kwargs["wait_timeout"])
        return {"success": True, "embeddings": [[1.0, 0.0]]}

    service = ServiceRepositoryMixin()
    service.config = {"models": {"embedding": "fixture", "embedding_backend": "ollama"}}
    service.scheduler = SimpleNamespace(submit=submit)
    with deadline_scope(MonotonicDeadline.from_timeout(0.5)):
        result = service.embed(["text"], wait_timeout=requested)
    assert result["success"] is True
    assert len(waits) == 1 and 0 < waits[0] <= expected


def test_embedding_scheduler_timeout_preserves_unknown_outcome():
    from types import SimpleNamespace
    from local_ai_hub.scheduler import SchedulerTimeoutError
    from local_ai_hub.service_repository import ServiceRepositoryMixin

    def submit(*args, **kwargs):
        raise SchedulerTimeoutError(SimpleNamespace(id=42), "running", 0.1)

    service = ServiceRepositoryMixin()
    service.config = {"models": {"embedding": "fixture", "embedding_backend": "ollama"}}
    service.scheduler = SimpleNamespace(submit=submit)
    result = service.embed(["text"], wait_timeout=0.1)
    assert result["success"] is False and result["timed_out"] is True
    assert result["outcome_unknown"] is True and result["cleanup_unconfirmed"] is True
    assert not result.get("operation_not_started")


def test_auxiliary_runtime_version_reuses_static_distribution_per_provider(monkeypatch):
    from local_ai_hub import auxiliary_execution as module

    calls = []
    versions = {"sentence-transformers": "st-fixture.1", "torch": "torch-fixture.2"}

    def lookup(package):
        calls.append(package)
        return versions[package]

    monkeypatch.setattr(module.importlib.metadata, "version", lookup)
    payload = {"input": ["synthetic"], "options": {"batch_size": 1}}

    def identity(provider, digest="a" * 64, **kw):
        return auxiliary_identity(model_digest=digest, provider=provider, device="cpu",
                                  payload=payload, contract="embedding-v1", **kw)

    first = identity("sentence-transformers")
    assert first["runtime_version"] == "st-fixture.1"
    assert identity("sentence-transformers") == first
    # Same process runtime, independent model identity still changes.
    replaced = identity("sentence-transformers", "b" * 64)
    assert replaced["runtime_version"] == first["runtime_version"]
    assert replaced["execution_envelope_sha256"] != first["execution_envelope_sha256"]
    assert identity("torch")["runtime_version"] == "torch-fixture.2"
    assert identity("torch")["runtime_version"] == "torch-fixture.2"
    assert calls == ["sentence-transformers", "torch"]
    assert identity("sentence-transformers", runtime_version="caller-verified")['runtime_version'] == "caller-verified"
    assert calls == ["sentence-transformers", "torch"]


def test_auxiliary_runtime_version_missing_distribution_and_ort_module_are_not_stale(monkeypatch):
    from local_ai_hub import auxiliary_execution as module

    calls = []

    def lookup(package):
        calls.append(package)
        if len(calls) == 1:
            raise module.importlib.metadata.PackageNotFoundError(package)
        return "installed-fixture"

    monkeypatch.setattr(module.importlib.metadata, "version", lookup)
    args = {"model_digest": "a" * 64, "device": "cpu", "payload": {"input": ["synthetic"], "options": {}},
            "contract": "embedding-v1"}
    assert auxiliary_identity(provider="openvino", **args)["runtime_version"] is None
    assert auxiliary_identity(provider="openvino", **args)["runtime_version"] == "installed-fixture"
    assert auxiliary_identity(provider="openvino", **args)["runtime_version"] == "installed-fixture"
    assert calls == ["openvino", "openvino"]
    module_obj = SimpleNamespace(__version__="ort-loaded-A")
    monkeypatch.setitem(sys.modules, "onnxruntime", module_obj)
    assert auxiliary_identity(provider="onnx-directml", **args)["runtime_version"] == "ort-loaded-A"
    module_obj.__version__ = "ort-loaded-B"
    assert auxiliary_identity(provider="onnx-directml", **args)["runtime_version"] == "ort-loaded-B"
    assert calls == ["openvino", "openvino"]
