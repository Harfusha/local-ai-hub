from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import threading

import pytest

from local_ai_hub import model_capability_matrix, nomic_candidate_execution, service_repository
from tests.test_nomic_holdout_adapter import _holdout_bytes
from tests.test_nomic_shadow_projection import _config


@pytest.fixture
def setup_service(monkeypatch):
    class RegisteredOwner:
        def __init__(self, config):
            self.config = config
            self.enabled = True
            self.model_name = config["models"]["embedding"]
            self.backend = config["models"]["embedding_backend"]
            self.device = config["models"]["embedding_device"]

    monkeypatch.setattr("local_ai_hub.embeddings.EmbeddingModel", RegisteredOwner)
    monkeypatch.setattr(service_repository, "current_execution_budget", lambda: object())
    monkeypatch.setattr(model_capability_matrix, "host_fingerprint", lambda _: "c" * 64)
    config = _config("cuda:0")
    service = object.__new__(service_repository.ServiceRepositoryMixin)
    service.config = config
    service.embeddings = RegisteredOwner(config)
    dispatches = []

    def route(owner, callback, *, wait_timeout, require_current_owner):
        assert owner is service.embeddings and require_current_owner is True
        dispatches.append(owner)
        return callback(threading.Event())

    service._run_embedding_route = route
    raw = _holdout_bytes()
    now = datetime.now(timezone.utc)
    expiry = (now + timedelta(minutes=10)).isoformat()
    attestation = {
        "schema": "nomic_operator_heldout_attestation.v1", "operator_id": "operator-1",
        "dataset_sha256": hashlib.sha256(raw).hexdigest(), "held_out_confirmed": True,
        "label_provenance": "Synthetic adapter fixture only",
        "attested_at": now.isoformat(), "valid_until": expiry,
    }

    def invoke(device):
        return service.evaluate_nomic_embedding_candidate_holdout(
            raw, expected_device=device, run_id="a" * 32,
            approved_runtime_manifest_sha256="b" * 64, runtime_manifest_raw=b"fixture",
            heldout_attestation=attestation, valid_until=expiry)

    return service, dispatches, invoke


def _select(service, device):
    service.config = service.embeddings.config = _config(device)
    models = service.config["models"]
    service.embeddings.model_name = models["embedding"]
    service.embeddings.backend = models["embedding_backend"]
    service.embeddings.device = models["embedding_device"]


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_holdout_uses_exact_shadow_target_and_registered_owner(setup_service, monkeypatch, device):
    service, dispatches, invoke = setup_service
    _select(service, device)
    before = deepcopy(service.config)
    calls = []

    def run(owner, **kwargs):
        calls.append((owner, kwargs))
        assert not kwargs["cancel_event"].is_set()
        return {"success": False, "terminal": True, "retryable": False,
                "operation_not_started": True, "error_code": "fixture_rejected"}

    def wrong(*args, **kwargs):
        pytest.fail("wrong device runner dispatched")

    monkeypatch.setattr(nomic_candidate_execution, "run_nomic_cpu_heldout_candidate", run if device == "cpu" else wrong)
    monkeypatch.setattr(nomic_candidate_execution, "run_nomic_heldout_candidate", run if device == "cuda:0" else wrong)
    result = invoke(device)
    assert result["error_code"] == "fixture_rejected"
    assert result["production_authorized"] is False
    assert dispatches == [service.embeddings] and len(calls) == 1
    owner, kwargs = calls[0]
    assert owner is service.embeddings
    assert kwargs["measurement_model_dir"] == before["nomic_shadow"]["model_dir"]
    assert kwargs["measurement_url"] == before["nomic_shadow"]["url"]
    assert service.config == before
    if device == "cuda:0":
        assert kwargs["device"] == device


@pytest.mark.parametrize("case", ["wrong_device", "missing", "disabled", "invalid"])
def test_holdout_rejects_unmatched_shadow_before_dispatch(setup_service, monkeypatch, case):
    service, dispatches, invoke = setup_service
    if case == "missing":
        service.config.pop("nomic_shadow")
    elif case == "disabled":
        service.config["nomic_shadow"]["enabled"] = False
    elif case == "invalid":
        service.config["nomic_shadow"]["url"] = "http://localhost:19001"
    monkeypatch.setattr(nomic_candidate_execution, "run_nomic_heldout_candidate",
                        lambda *a, **k: pytest.fail("unexpected CUDA dispatch"))
    monkeypatch.setattr(nomic_candidate_execution, "run_nomic_cpu_heldout_candidate",
                        lambda *a, **k: pytest.fail("unexpected CPU dispatch"))
    result = invoke("cpu" if case == "wrong_device" else "cuda:0")
    assert result["success"] is False
    assert result["error_code"] == "nomic_holdout_target_invalid"
    assert result["operation_not_started"] is True
    assert not dispatches


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_holdout_profile_change_cancels_linked_dispatch(setup_service, monkeypatch, device):
    service, dispatches, invoke = setup_service
    _select(service, device)
    calls = []

    def run(owner, **kwargs):
        calls.append(owner)
        linked = kwargs["cancel_event"]
        assert not linked.is_set()
        service.config["nomic_shadow"]["url"] = "http://127.0.0.1:19007"
        assert linked.is_set()
        return {"success": False, "terminal": True, "retryable": False,
                "cancelled": True, "error_code": "fixture_cancelled"}

    monkeypatch.setattr(nomic_candidate_execution, "run_nomic_cpu_heldout_candidate", run)
    monkeypatch.setattr(nomic_candidate_execution, "run_nomic_heldout_candidate", run)
    result = invoke(device)
    assert result["success"] is False and result["cancelled"] is True
    assert dispatches == calls == [service.embeddings]
