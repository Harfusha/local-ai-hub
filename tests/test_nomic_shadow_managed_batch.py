import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL
from local_ai_hub.nomic_managed_owner import NomicManagedOwner
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256, NomicManagedPreset
from local_ai_hub.nomic_shadow_producer import _CandidateServices, _shadow_identity_from_startup


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_managed_embed_projects_candidate_batch_without_native_runner(device):
    owner = object.__new__(NomicManagedOwner)
    owner._lock = threading.RLock()
    owner.lease = SimpleNamespace(lost=threading.Event())
    owner.cpu_selected = device == "cpu"
    owner._session_guard_active = True
    owner._session_deadline = time.monotonic() + 30
    owner._session_should_stop = None
    owner._receipt = {
        "model": NOMIC_V2_MOE_MODEL, "model_digest": NOMIC_Q5_SHA256,
        "device": "cpu" if owner.cpu_selected else "CUDA0",
        "runtime_fingerprint": "a" * 64, "native_process_identity": (123, 456),
        "candidate_shadow_session_id": "b" * 32,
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
    result = services.embed(["alpha", "beta"], language="en")
    assert result["success"] is True, result
    assert result["device"] == device
    assert result["embedding_space_id"] == identity["embedding_space_id"]
    assert result["candidate_only"] is True and result["production_authorized"] is False
    assert len(result["embeddings"]) == 2
    assert result["embeddings"] == [[1.0] + [0.0] * 255, [0.0, 1.0] + [0.0] * 254]
    assert [path for path, _ in calls] == ["/tokenize", "/tokenize", "/v1/embeddings"]
    assert calls[-1][1]["input"] == ["search_document: alpha", "search_document: beta"]
