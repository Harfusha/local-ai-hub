import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL
from local_ai_hub.nomic_managed_owner import NomicManagedOwner, NomicOwnerError
from local_ai_hub.request_budget import BudgetExceededError, ExecutionBudget, execution_budget_scope
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256, NomicManagedPreset
from local_ai_hub.nomic_shadow_producer import _CandidateServices, _shadow_identity_from_startup


def _managed_services(device):
    owner = object.__new__(NomicManagedOwner)
    owner._lock = threading.RLock()
    owner.config = {"models": {"embedding": NOMIC_V2_MOE_MODEL}}
    owner.lease = SimpleNamespace(lost=threading.Event())
    owner.cpu_selected = device == "cpu"
    owner._session_guard_active = True
    owner._session_deadline = time.monotonic() + 30
    owner._session_should_stop = None
    owner._receipt = {
        "model": NOMIC_V2_MOE_MODEL, "model_digest": NOMIC_Q5_SHA256,
        "device": "cpu" if owner.cpu_selected else "CUDA0",
        "runtime_fingerprint": "a" * 64, "native_process_identity": (123, 456),
        "candidate_shadow_session_id": "b" * 32, "build_info": "30b3543c",
    }
    owner.preset = NomicManagedPreset(NOMIC_V2_MOE_MODEL, "fixture", "http://127.0.0.1:18776")
    # Resource/process checks and HTTP are native boundaries. No real owner
    # constructor, runtime, files, network or process is used by this fixture.
    owner._current = lambda *args: None
    calls = []

    def request(path, payload, *args):
        calls.append((path, payload))
        if path == "/tokenize":
            return {"tokens": [1, 2, 3]}
        assert path == "/v1/embeddings"
        return {"model": owner.preset.alias, "object": "list", "data": [
            {"object": "embedding", "index": i, "embedding": [0.0] * i + [2.0] + [0.0] * (767 - i)}
            for i in reversed(range(len(payload["input"])))]}

    owner._request = request
    identity = _shadow_identity_from_startup(owner._receipt)
    services = _CandidateServices(owner, identity, None, dict(owner._receipt))
    return services, calls


def _budget(calls, tokens):
    return ExecutionBudget({"timeout_seconds": 30, "max_model_calls": 0, "max_input_tokens_per_call": 0,
                            "max_input_tokens": 0, "max_output_tokens": 0, "max_retries": 0,
                            "max_model_switches": 0, "max_auxiliary_calls": calls,
                            "max_auxiliary_input_tokens": tokens})


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_managed_embed_projects_candidate_batch_without_native_runner(device):
    services, calls = _managed_services(device)
    identity = services.identity
    with execution_budget_scope(_budget(1, 1024)) as budget:
        result = services.embed(["alpha", "beta"], language="en")
    assert budget.snapshot()["usage"]["auxiliary_calls"] == 1
    assert budget.snapshot()["usage"]["auxiliary_input_tokens"] == 1024
    assert result["success"] is True, result
    assert result["device"] == device
    assert result["embedding_space_id"] == identity["embedding_space_id"]
    assert result["candidate_only"] is True and result["production_authorized"] is False
    assert len(result["embeddings"]) == 2
    assert result["embeddings"] == [[1.0] + [0.0] * 255, [0.0, 1.0] + [0.0] * 254]
    assert [path for path, _ in calls] == ["/tokenize", "/tokenize", "/v1/embeddings"]
    assert calls[-1][1]["input"] == ["search_document: alpha", "search_document: beta"]


@pytest.mark.parametrize("device,limit", [("cpu", 8), ("cuda:0", 64)])
def test_physical_shadow_batches_stop_before_second_unfunded_dispatch(device, limit):
    services, calls = _managed_services(device)
    with execution_budget_scope(_budget(1, 512 * (limit + 1))) as budget:
        with pytest.raises(BudgetExceededError):
            services.embed(["document"] * (limit + 1))
    assert [len(row["input"]) for path, row in calls if path == "/v1/embeddings"] == [limit]
    assert budget.snapshot()["usage"]["auxiliary_input_tokens"] == 512 * limit


def test_shadow_budget_must_be_present_and_cover_every_input():
    services, calls = _managed_services("cpu")
    with pytest.raises(NomicOwnerError):
        services.embed(["one"])
    assert calls == []
    with execution_budget_scope(_budget(1, 1023)):
        with pytest.raises(BudgetExceededError):
            services.embed(["one", "two"])
    assert not any(path == "/v1/embeddings" for path, _ in calls)


def test_failed_dispatch_keeps_the_reserved_charge():
    services, _ = _managed_services("cuda:0")
    original = services.owner._request

    def failing_request(path, *args):
        if path == "/v1/embeddings":
            raise NomicOwnerError("offline fixture")
        return original(path, *args)

    services.owner._request = failing_request
    with execution_budget_scope(_budget(1, 512)) as budget:
        with pytest.raises(NomicOwnerError, match="offline fixture"):
            services.embed(["one"])
    assert budget.snapshot()["usage"]["auxiliary_calls"] == 1
    assert budget.snapshot()["usage"]["auxiliary_input_tokens"] == 512
