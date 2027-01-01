"""Fresh, Nomic-only candidate registration; no native inference or activation."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import nomic_cpu_candidate_registration as registration
from local_ai_hub import nomic_candidate_execution as execution
from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256
from local_ai_hub.nomic_retrieval_config import (
    NOMIC_CPU_HELDOUT_ONLY, declared_nomic_device, nomic_shadow_owner_config,
)
from tests.test_nomic_cpu_holdout_incumbent import heldout


def _pending_config():
    return {
        "server": {"state_dir": r"C:\AI\state", "port": 11435},
        "features": {"rag": True, "local_models": True},
        "models": {"embedding": NOMIC_V2_MOE_MODEL, "embedding_backend": "llama_cpp",
                   "embedding_device": "cpu", "embedding_digest": NOMIC_Q5_SHA256,
                   "embedding_dimension": 256, "embedding_normalized": True,
                   "embedding_input_protocol": nomic_input_protocol_id(256),
                   "allow_hf_downloads": False},
        "nomic_shadow": {"enabled": True, "purpose": NOMIC_CPU_HELDOUT_ONLY,
                         "runtime_manifest_sha256": "a" * 64, "device": "cpu",
                         "runtime_fingerprint": "b" * 64, "cpu_capabilities_sha256": "c" * 64,
                         "model_dir": r"C:\AI\models\embedding", "url": "http://127.0.0.1:19005"},
    }


def _pending_owner(heldout, monkeypatch):
    cfg = heldout.config
    cfg["models"].update(_pending_config()["models"])
    cfg["nomic_shadow"].update(purpose=NOMIC_CPU_HELDOUT_ONLY,
                               runtime_manifest_sha256=hashlib.sha256(heldout.raw).hexdigest())
    heldout.embedder.model_name = NOMIC_V2_MOE_MODEL
    heldout.embedder.backend = "llama_cpp"
    heldout.embedder.device = "cpu"
    owner = SimpleNamespace(install_root=Path(r"C:\AI\fixture-install"))
    monkeypatch.setattr(registration, "current_candidate_install_identity", lambda *a, **k: owner)
    def verified(snapshot, **kwargs):
        assert kwargs["approved_runtime_manifest_sha256"] == snapshot["nomic_shadow"]["runtime_manifest_sha256"]
        return {"status": "candidate_preflight_passed", "candidate_only": True, "activation_allowed": False,
                "desired_sections": {"nomic_shadow": dict(snapshot["nomic_shadow"])}}
    monkeypatch.setattr(registration, "preview_nomic_cpu_heldout_registration", verified)
    return cfg, owner


def test_pending_projection_requires_explicit_heldout_only_and_does_not_change_base():
    config = _pending_config()
    before = deepcopy(config)
    with pytest.raises(ValueError):
        nomic_shadow_owner_config(config)
    projected = nomic_shadow_owner_config(config, allow_heldout_only=True)
    assert projected is not None and declared_nomic_device(projected) == "cpu"
    assert projected["models"]["embedding_dimension"] == 256
    assert projected["llama_cpp"]["models"][NOMIC_V2_MOE_MODEL]["threads"] == 4
    assert projected["cpu_retrieval"]["embedding_batch_size"] == 8
    assert config == before and declared_nomic_device(config) is None
    assert "nomic_shadow" not in projected


@pytest.mark.parametrize("kind", ["768", "wrong_digest", "downloads", "disabled_rag", "raw_missing",
                                  "wrong_device", "active_declaration"])
def test_pending_projection_rejects_nonmatching_intent(kind):
    config = _pending_config()
    if kind == "768":
        config["models"]["embedding_dimension"] = 768
    elif kind == "wrong_digest":
        config["models"]["embedding_digest"] = "0" * 64
    elif kind == "downloads":
        config["models"]["allow_hf_downloads"] = True
    elif kind == "disabled_rag":
        config["features"]["rag"] = False
    elif kind == "raw_missing":
        del config["nomic_shadow"]["runtime_manifest_sha256"]
    elif kind == "wrong_device":
        config["nomic_shadow"]["device"] = "cuda:0"
    else:
        config["nomic_cpu_retrieval"] = {"enabled": True}
    with pytest.raises(ValueError):
        nomic_shadow_owner_config(config, allow_heldout_only=True)


def test_legacy_bge_shadow_unchanged():
    config = _pending_config()
    config["models"].update(embedding="Harfusha/local-ai-hub-bge-small-en-v1-5-code",
                            embedding_backend="sentence-transformers", embedding_device="cpu")
    config["nomic_shadow"].pop("purpose")
    config["nomic_shadow"].pop("runtime_manifest_sha256")
    projected = nomic_shadow_owner_config(config)
    assert projected == nomic_shadow_owner_config(config, allow_heldout_only=True)
    assert declared_nomic_device(config) is None


def test_pending_owner_heldout_only_uses_existing_cpu_lease(heldout, monkeypatch):
    config, _ = _pending_owner(heldout, monkeypatch)
    before = deepcopy(config)
    result = heldout.run()
    assert result["success"] is True and result["candidate_only"] is True
    assert result["production_authorized"] is False
    assert len(heldout.calls) == 80 and len(heldout.acquisitions) == 1
    assert result["cleanup_confirmed"] is True
    assert config == before and declared_nomic_device(config) is None


def test_raw_manifest_or_install_owner_mismatch_denies_before_capacity(heldout, monkeypatch):
    config, _ = _pending_owner(heldout, monkeypatch)
    raw_sha = config["nomic_shadow"]["runtime_manifest_sha256"]
    config["nomic_shadow"]["runtime_manifest_sha256"] = "0" * 64
    result = heldout.run()
    assert result["success"] is False and result["operation_not_started"] is True
    assert not heldout.acquisitions and not heldout.calls
    config["nomic_shadow"]["runtime_manifest_sha256"] = raw_sha

    def missing(*_args, **_kwargs):
        raise ValueError("state owner mismatch")

    monkeypatch.setattr(registration, "current_candidate_install_identity", missing)
    result = heldout.run()
    assert result["success"] is False and result["operation_not_started"] is True
    assert not heldout.acquisitions and not heldout.calls


def test_heldout_only_profile_never_enters_shadow_index_runner(heldout, monkeypatch):
    _pending_owner(heldout, monkeypatch)
    result = execution.run_nomic_shadow_index_candidate(
        heldout.embedder, priority=3, wait_timeout_seconds=10, cancel_event=None,
        callback=lambda *_args: pytest.fail("must not create an index"))
    assert result["success"] is False and result["operation_not_started"] is True
    assert not heldout.acquisitions and not heldout.calls


def _manifest_fixture():
    engine = "e" * 64
    dll = "d" * 64
    profile = {"runtime": {"revision": "30b3543c" + "0" * 32, "executable_sha256": engine},
               "runtime_files": [("ggml.dll", 9, dll), ("llama-server.exe", 10, engine)],
               "artifacts": [{"filename": NOMIC_Q5_FILENAME, "sha256": NOMIC_Q5_SHA256}]}
    manifest = {"schema": 1, "backend": "llama_cpp", "device": "cpu", "build": "30b3543c",
                "engine": "llama-server.exe", "engine_sha256": engine,
                "modules": [{"filename": "ggml.dll", "sha256": dll},
                            {"filename": "llama-server.exe", "sha256": engine}]}
    raw = json.dumps(manifest, separators=(",", ":")).encode()
    return profile, manifest, raw


def test_manifest_raw_identity_separate_from_roster_and_catalog():
    profile, manifest, raw = _manifest_fixture()
    digest = hashlib.sha256(raw).hexdigest()
    assert registration._verified_manifest(raw, digest, profile) == manifest
    with pytest.raises(ValueError):
        registration._verified_manifest(raw, registration.NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA, profile)
    bad = {**manifest, "modules": [{"filename": "foreign.dll", "sha256": "a" * 64}, *manifest["modules"]]}
    raw_bad = json.dumps(bad).encode()
    with pytest.raises(ValueError):
        registration._verified_manifest(raw_bad, hashlib.sha256(raw_bad).hexdigest(), profile)


@pytest.mark.parametrize("kind", ["missing", "extra", "duplicate", "path", "engine_hash", "engine_name"])
def test_manifest_requires_exact_complete_catalog_closure(kind):
    profile, manifest, _ = _manifest_fixture()
    if kind == "missing":
        manifest["modules"] = manifest["modules"][1:]
    elif kind == "extra":
        manifest["modules"] = [*manifest["modules"], {"filename": "other.dll", "sha256": "a" * 64}]
    elif kind == "duplicate":
        manifest["modules"] = [manifest["modules"][1], manifest["modules"][1]]
    elif kind == "path":
        manifest["modules"][0]["filename"] = "../ggml.dll"
    elif kind == "engine_hash":
        manifest["modules"][1]["sha256"] = "a" * 64
    else:
        manifest["engine"] = "ggml.dll"
    raw = json.dumps(manifest, separators=(",", ":")).encode()
    with pytest.raises(ValueError):
        registration._verified_manifest(raw, hashlib.sha256(raw).hexdigest(), profile)


def test_preview_only_verifies_installed_local_pack_and_raw_manifest(monkeypatch, tmp_path):
    profile, manifest, raw = _manifest_fixture()
    digest = hashlib.sha256(raw).hexdigest()
    config = _pending_config()
    del config["nomic_shadow"]
    before = deepcopy(config)
    model_dir, url = r"C:\AI\models\embedding", "http://127.0.0.1:19005"
    install_owner = object()
    host, cap = "f" * 64, "c" * 64
    calls = []
    monkeypatch.setattr(registration, "current_candidate_install_identity", lambda *a, **k: install_owner)
    monkeypatch.setattr(registration, "configured_state_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(registration, "_ordinary", lambda *a, **k: None)
    monkeypatch.setattr(registration, "_read_manifest", lambda _: raw)
    monkeypatch.setattr(registration, "host_fingerprint", lambda _: host)
    monkeypatch.setattr(registration.stock, "_profile", lambda _: profile)
    monkeypatch.setattr(registration.stock, "compose_local_stock_pack", lambda *a, **k: (b"fixture", "1" * 64))

    def local_inspect(*args, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(execution_ready=False, promotion_allowed=False,
                               profile_id="nomic-notebook-cpu-batch8-t4", manifest_sha256="1" * 64,
                               member_count=1, runtime_file_count=2)

    monkeypatch.setattr(registration.stock, "inspect_local_stock_pack", local_inspect)
    monkeypatch.setattr(registration, "observe_nomic_cpu_capabilities", lambda **k: ({}, cap))

    def native_observe(projected):
        section = projected["nomic_cpu_retrieval"]
        return {"host_fingerprint": host, "runtime_fingerprint": section["runtime_fingerprint"],
                "runtime_manifest_sha256": digest, "runtime_roster_sha256": registration.NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                "cpu_capabilities_sha256": cap}

    monkeypatch.setattr(registration, "observe_nomic_cpu_runtime", native_observe)
    result = registration.preview_nomic_cpu_heldout_registration(
        config, install_root=tmp_path, model_dir=model_dir, url=url, approved_runtime_manifest_sha256=digest)
    assert config == before and declared_nomic_device(config) is None
    assert result["candidate_only"] is True and result["activation_allowed"] is False
    assert result["settings_written"] is False and result["qualified"] is False
    assert result["desired_sections"]["nomic_shadow"]["runtime_manifest_sha256"] == digest
    assert len(calls) == 1 and calls[0]["locations"] == {NOMIC_Q5_SHA256: str(Path(model_dir) / NOMIC_Q5_FILENAME)}
    assert list(tmp_path.iterdir()) == []


def test_owned_state_identity_required(monkeypatch, tmp_path):
    monkeypatch.setattr(registration, "runtime_install_root", lambda _: tmp_path)
    monkeypatch.setattr(registration, "configured_state_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(registration, "read_install_identity", lambda _: "install-A")
    monkeypatch.setattr(registration, "read_state_owner_identity", lambda _: "install-B")
    with pytest.raises(ValueError):
        registration.current_candidate_install_identity(_pending_config(), tmp_path)
