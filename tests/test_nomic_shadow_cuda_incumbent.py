from copy import deepcopy
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub import nomic_candidate_execution as candidate
from local_ai_hub import nomic_managed_owner as native
from local_ai_hub import request_budget as budget
from local_ai_hub.nomic_retrieval_config import nomic_cuda_runtime_fingerprint
from tests.test_nomic_cuda_retrieval_config import configured_nomic
from tests.test_nomic_runtime_candidate import GEN, TOKEN, VirtualEmbedder, budget as make_budget

BGE = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"


class _Incumbent(VirtualEmbedder):
    def __init__(self):
        super().__init__()
        self.config = configured_nomic()
        self.config.pop("nomic_retrieval")
        self.config["models"].update(embedding=BGE, embedding_backend="sentence-transformers",
                                     embedding_device="cuda")
        self.config["models"].pop("embedding_url", None)
        self.config["nomic_shadow"] = {
            "enabled": True, "device": "cuda:0", "model_dir": r"C:\AI\synthetic-models",
            "url": "http://127.0.0.1:19001",
            "runtime_fingerprint": nomic_cuda_runtime_fingerprint(),
        }
        self.model_name, self.backend, self.device = BGE, "sentence-transformers", "cuda"
        self.flight_group = SimpleNamespace(stats=lambda: {"inflight": 0})
        self.drift_on_claim = False

    def _claim_nomic_shadow_gpu(self, projected_config):
        assert self._gpu_reservation_store.thread is None
        self.events.append("shadow_claim")
        self.projected = deepcopy(projected_config)
        if self.drift_on_claim:
            self.config["nomic_shadow"]["enabled"] = False
        return TOKEN, GEN

    def _claim_nomic_measurement_gpu(self, *args):
        pytest.fail("measurement reservation must not be used")

    def _claim_embedding_gpu(self, **kwargs):
        pytest.fail("ordinary embedding reservation must not be used")


@pytest.fixture
def case(monkeypatch):
    incumbent = _Incumbent()
    store = incumbent._gpu_reservation_store
    events = incumbent.events
    store.events = events
    made = []

    class Native:
        def __init__(self, config, lease):
            assert lease.current() and store.thread == threading.get_ident()
            self.cleanup_event = threading.Event()
            self.cleanup_event.set()
            self.config = deepcopy(config)
            self.terminal = {"cleanup_confirmed": True, "schema": "fixture-terminal"}
            made.append(self)
            events.append("native_construct")

        def candidate_shadow_terminal_receipt(self):
            return self.terminal

        def close(self):
            self.cleanup_event.set()
            return True

    monkeypatch.setattr(native, "NomicManagedOwner", Native)
    return incumbent, events, made


def _call(incumbent, events):
    def callback(owner, *, deadline, should_stop):
        assert not should_stop()
        events.append("callback")
        return {"success": True, "owner_terminal_receipt": dict(owner.terminal)}

    with budget.execution_budget_scope(make_budget()):
        return candidate.run_nomic_shadow_index_candidate(
            incumbent, priority=3, wait_timeout_seconds=10.0,
            cancel_event=threading.Event(), callback=callback)


def test_shadow_cuda_uses_private_owner_without_changing_bge(case):
    incumbent, events, made = case
    before = deepcopy(incumbent.config)
    result = _call(incumbent, events)
    assert result["success"] is True, result
    assert result["candidate_only"] is True
    assert result["production_authorized"] is False
    assert result["activation_allowed"] is False
    assert events == ["shadow_claim", "keepalive_enter", "native_construct", "callback",
                      "keepalive_exit", "parent_release"]
    assert incumbent.config == before
    assert len(made) == 1
    settings = made[0].config["llama_cpp"]
    assert settings["backend"] == "cuda"
    assert settings["allow_cpu_fallback"] is False
    assert settings["fallback_to_ollama"] is False
    assert settings["managed_with_ollama"] is False
    assert incumbent._nomic_candidate_active is False
    assert incumbent._nomic_candidate_hold is False
    assert incumbent._nomic_candidate_owner is None


@pytest.mark.parametrize("reason", ["loaded", "pin", "inflight", "disabled", "missing", "drift"])
def test_shadow_cuda_denies_unsafe_incumbent_without_callback(case, reason):
    incumbent, events, made = case
    if reason == "loaded":
        incumbent._model = object()
    elif reason == "pin":
        incumbent._snapshot_pin = object()
    elif reason == "inflight":
        incumbent.flight_group = SimpleNamespace(stats=lambda: {"inflight": 1})
    elif reason == "disabled":
        incumbent.config["nomic_shadow"]["enabled"] = False
    elif reason == "missing":
        incumbent.config.pop("nomic_shadow")
    else:
        incumbent.drift_on_claim = True
    result = _call(incumbent, events)
    assert result["success"] is False, result
    assert "callback" not in events and not made
    if reason == "drift":
        assert events == ["shadow_claim", "keepalive_enter", "keepalive_exit", "parent_release"]
    else:
        assert not events
