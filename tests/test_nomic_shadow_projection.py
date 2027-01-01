"""Staging has a dedicated target. The retained BGE store never receives its settings."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from local_ai_hub import embeddings, nomic_candidate_execution, nomic_shadow_producer
from local_ai_hub import opencode_priority, service_repository
from local_ai_hub.config import ConfigError, validate_config
from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL
from local_ai_hub.nomic_retrieval_config import declared_nomic_device, nomic_shadow_owner_config
from tests.test_nomic_shadow_api import RUN_ID, WORKSPACE, expiry
from tests.test_nomic_shadow_cuda_incumbent import _Incumbent


def _config(device):
    config = _Incumbent().config
    config["local_ai_hub"] = {"config_schema_version": 1}
    config["models"].update(embedding_dimension=384, embedding_digest="b" * 64,
                            embedding_input_protocol="legacy", embedding_revision="original")
    if device == "cpu":
        config["models"].update(embedding_backend="openvino", embedding_device="npu")
        config["nomic_shadow"].update(device="cpu", runtime_fingerprint="a" * 64,
                                      cpu_capabilities_sha256="c" * 64)
    return config


@pytest.mark.parametrize("device", ["cuda:0", "cpu"])
def test_private_profile_never_selects_live_retrieval(device):
    config = _config(device)
    before = deepcopy(config)
    validate_config(config)
    projected = nomic_shadow_owner_config(config)
    assert config == before
    assert declared_nomic_device(config) is None
    assert declared_nomic_device(projected) == device
    assert "nomic_shadow" not in projected
    assert projected["models"]["embedding"] == NOMIC_V2_MOE_MODEL
    assert projected["models"]["embedding_dimension"] == 256
    assert "embedding_revision" not in projected["models"]
    assert projected["models"]["allow_hf_downloads"] is False
    assert projected["cpu_retrieval"]["embedding_batch_size"] == (8 if device == "cpu" else 64)
    assert projected["llama_cpp"]["allow_cpu_fallback"] is False
    assert projected["server"]["state_dir"] == config["server"]["state_dir"]


@pytest.mark.parametrize("bad", [
    {"enabled": 1}, {"device": "auto"}, {"device": "cpu"}, {"device": "cuda"},
    {"allow_cpu_fallback": True}, {"cpu_capabilities_sha256": "c" * 64},
    {"runtime_fingerprint": "d" * 64}, {"model_dir": "relative"},
    {"url": "http://127.0.0.1:11435"}, {"url": "http://localhost:19001"},
    {"url": "http://127.0.0.1:19002"}, {"url": "http://127.0.0.1:19001/"},
])
def test_invalid_or_conflicting_target_denied(bad):
    config = _config("cuda:0")
    config["models"]["embedding_url"] = "http://localhost:19002"
    config["nomic_shadow"].update(bad)
    with pytest.raises(ConfigError):
        validate_config(config)


def test_absent_disabled_and_active_retrieval_cannot_grant_staging():
    config = _config("cpu")
    section = config.pop("nomic_shadow")
    assert nomic_shadow_owner_config(config) is None
    config["nomic_shadow"] = {"enabled": False}
    assert nomic_shadow_owner_config(config) is None
    config["nomic_shadow"] = section
    config["nomic_retrieval"] = {"enabled": True, "url": section["url"], "model_dir": section["model_dir"]}
    with pytest.raises(ConfigError):
        validate_config(config)
    del config["nomic_retrieval"]
    section["cpu_capabilities_sha256"] = ""
    with pytest.raises(ConfigError):
        validate_config(config)


def test_real_shadow_gpu_claim_requires_exact_store_and_profile(monkeypatch, tmp_path):
    owner = _Incumbent()
    owner._nomic_candidate_active = True
    projected = nomic_shadow_owner_config(owner.config)
    monkeypatch.setattr(embeddings, "configured_state_dir", lambda config, create: tmp_path)
    monkeypatch.setattr(opencode_priority, "opencode_has_priority", lambda: False)
    owner._gpu_reservation_path = tmp_path / "wrong"
    reserve = owner._reserve_exclusive_embedding_gpu = Mock(return_value=("token", "generation"))
    claim = embeddings.EmbeddingModel._claim_nomic_shadow_gpu
    assert claim(owner, projected) is False
    owner._gpu_reservation_path = tmp_path / "external-gpu-reservation"
    assert claim(owner, projected) == ("token", "generation")
    owner.config["nomic_shadow"]["url"] = "http://127.0.0.1:19007"
    assert claim(owner, projected) is False
    reserve.assert_called_once()


@pytest.mark.parametrize("device", ["cuda:0", "cpu"])
@pytest.mark.parametrize("drift", [None, "device", "runtime_fingerprint", "declaration"])
def test_service_passes_retained_config_and_store_to_producer(monkeypatch, device, drift):
    from tests.test_nomic_shadow_api import ShadowServiceTests

    fixture = ShadowServiceTests()
    service = fixture._service({"status": "verified", "count": 0, "receipts": []})
    owner = service.embeddings
    config = owner.config = service.config = _config(device)
    owner.device = config["models"]["embedding_device"]
    before = deepcopy(config)
    observed = []

    def run(registered, *, callback, **kwargs):
        assert registered is owner
        return callback(owner, deadline=123, should_stop=lambda: False)

    def produce(retained, *, workspace_entries, **kwargs):
        assert retained is not config and retained == before
        assert declared_nomic_device(retained) is None
        observed.append(workspace_entries[0]["source_store"])
        identity = {"device": device, "runtime_fingerprint": config["nomic_shadow"]["runtime_fingerprint"]}
        if drift == "declaration":
            config["nomic_shadow"]["enabled"] = False
        elif drift:
            identity[drift] = "unexpected"
        return {"identity": identity, "success": True, "candidate_only": True, "production_authorized": False,
                "activation_allowed": False, "full_coverage_verified": False,
                "owner_receipt_verified": True, "standalone_inventory_verified": True,
                "standalone_receipt_count": 0, "workspace_count": 1}

    monkeypatch.setattr(service_repository, "current_execution_budget", lambda: object())
    monkeypatch.setattr(embeddings, "EmbeddingModel", fixture._Owner)
    monkeypatch.setattr(nomic_candidate_execution, "run_nomic_shadow_index_candidate", run)
    monkeypatch.setattr(nomic_shadow_producer, "produce_nomic_shadow_final_index_set", produce)
    prepare = service.prepare_nomic_shadow_index_candidate
    wrong = "cpu" if device == "cuda:0" else "cuda:0"
    assert prepare(WORKSPACE, wrong, RUN_ID, expiry())["error_code"] == "nomic_shadow_owner_device_mismatch"
    result = prepare(WORKSPACE, device, RUN_ID, expiry())
    assert result["success"] is (drift is None), result
    assert result["activation_allowed"] is False and result["qualified"] is False
    assert observed == [service.rag]
    if drift == "declaration":
        assert result["error_code"] == "nomic_shadow_cancelled"
    else:
        assert config == before
        if drift:
            assert result["error_code"] == "nomic_shadow_target_identity_mismatch"
