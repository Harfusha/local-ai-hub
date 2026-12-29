from __future__ import annotations

import sys
import types

import pytest

from local_ai_hub.model_file_identity import snapshot_digest_info, snapshot_still_matches
from local_ai_hub.request_budget import BudgetExceededError


def test_local_snapshot_digest_tracks_files_and_changes(tmp_path):
    model = tmp_path / "model"
    model.mkdir()
    weights = model / "weights.bin"
    weights.write_bytes(b"first")
    observed = {}
    first = snapshot_digest_info(model, observed=observed)
    assert first and snapshot_still_matches(model, observed)
    weights.write_bytes(b"second")
    assert not snapshot_still_matches(model, observed)
    assert snapshot_digest_info(model)[0] != first[0]


def test_snapshot_identity_respects_cancellation(tmp_path):
    (tmp_path / "weights.bin").write_bytes(b"weights")

    def cancelled():
        raise BudgetExceededError("cancelled")

    with pytest.raises(BudgetExceededError):
        snapshot_digest_info(tmp_path, check=cancelled)


def test_local_embedding_without_hf_revision_gets_actual_identity(tmp_path, monkeypatch):
    from local_ai_hub import embeddings

    model = tmp_path / "model"
    model.mkdir()
    (model / "weights.bin").write_bytes(b"synthetic weights")
    module = types.ModuleType("sentence_transformers")
    module.SentenceTransformer = lambda *a, **kw: types.SimpleNamespace()
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    monkeypatch.setattr(embeddings, "_limit_embedding_cpu_threads", lambda *a: None)
    encoder = embeddings.EmbeddingModel({"models": {
        "embedding": str(model), "embedding_backend": "sentence-transformers",
        "embedding_device": "cpu",
    }})
    assert encoder._load_candidate(0), encoder._load_error
    identity = f"{encoder.active_backend}:{encoder.active_device}:{encoder._loaded_model_name}"
    assert encoder._model_provenance(identity)["digest"] == snapshot_digest_info(model)[0]
    # The synthetic import has no installed distribution metadata. Exercise the
    # actual admission boundary both with that unavailable receipt and with the
    # positive version observation corresponding to the fake runtime.
    from local_ai_hub import auxiliary_execution
    lookup = auxiliary_execution.importlib.metadata.version
    version_calls = []
    def version(package):
        if package != "sentence-transformers":
            return lookup(package)
        version_calls.append(package)
        if len(version_calls) == 1:
            raise auxiliary_execution.importlib.metadata.PackageNotFoundError(package)
        return "synthetic-runtime-1"
    monkeypatch.setattr(auxiliary_execution.importlib.metadata, "version", version)
    with pytest.raises(auxiliary_execution.AuxiliaryAdmissionError) as error:
        encoder._admit_embedding_batch(["hello"], query=False, input_tokens=1)
    assert error.value.result()["error_code"] == "auxiliary_identity_unavailable"
    assert error.value.result()["operation_not_started"] is True
    assert encoder._admit_embedding_batch(["hello"], query=False, input_tokens=1)["success"]
    assert version_calls == ["sentence-transformers", "sentence-transformers"]


def test_changed_local_files_during_load_do_not_claim_identity(tmp_path, monkeypatch):
    from local_ai_hub import embeddings

    model = tmp_path / "model"
    model.mkdir()
    weights = model / "weights.bin"
    weights.write_bytes(b"original")
    module = types.ModuleType("sentence_transformers")

    def load(*a, **kw):
        weights.write_bytes(b"changed while loading")
        return types.SimpleNamespace()

    module.SentenceTransformer = load
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    monkeypatch.setattr(embeddings, "_limit_embedding_cpu_threads", lambda *a: None)
    encoder = embeddings.EmbeddingModel({"models": {
        "embedding": str(model), "embedding_backend": "sentence-transformers",
        "embedding_device": "cpu",
    }})
    assert encoder._load_candidate(0), encoder._load_error
    identity = f"{encoder.active_backend}:{encoder.active_device}:{encoder._loaded_model_name}"
    assert encoder._model_provenance(identity)["digest"] is None


def test_local_embedding_memory_reload_reuses_verified_digest_until_file_replaced(tmp_path, monkeypatch):
    from local_ai_hub import embeddings, model_file_identity

    model = tmp_path / "model"
    model.mkdir()
    weights = model / "weights.bin"
    weights.write_bytes(b"first synthetic weights")
    first_digest = snapshot_digest_info(model)[0]
    module = types.ModuleType("sentence_transformers")
    module.SentenceTransformer = lambda *a, **kw: types.SimpleNamespace()
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    monkeypatch.setattr(embeddings, "_limit_embedding_cpu_threads", lambda *a: None)
    monkeypatch.setattr(embeddings, "release_model", lambda *a, **kw: None)
    monkeypatch.setattr(model_file_identity, "MODEL_VERIFICATION_CACHE", model_file_identity.ProcessModelVerificationCache())
    calls = []
    raw_digest = model_file_identity.snapshot_digest_info

    def counted(path, **kw):
        calls.append(path)
        return raw_digest(path, **kw)

    monkeypatch.setattr(model_file_identity, "snapshot_digest_info", counted)
    encoder = embeddings.EmbeddingModel({"models": {
        "embedding": str(model), "embedding_backend": "sentence-transformers",
        "embedding_device": "cpu",
    }})

    def load_digest():
        assert encoder._load_candidate(0), encoder._load_error
        identity = f"{encoder.active_backend}:{encoder.active_device}:{encoder._loaded_model_name}"
        return encoder._model_provenance(identity)["digest"]

    assert load_digest() == first_digest
    assert encoder.release()
    assert load_digest() == first_digest
    assert len(calls) == 1
    assert encoder.release()
    replacement = model / "replacement.bin"
    replacement.write_bytes(b"other synthetic weights")
    replacement.replace(weights)
    new_digest = raw_digest(model)[0]
    assert new_digest != first_digest
    assert load_digest() == new_digest
    assert len(calls) == 2


def _mock_local_reranker(tmp_path, monkeypatch, *, capture=False):
    from local_ai_hub import model_file_identity, reranker

    model = tmp_path / "reranker"
    model.mkdir()
    weights = model / "weights.safetensors"
    weights.write_bytes(b"first synthetic weights")
    (model / "config.json").write_text("{}", encoding="utf-8")
    first_digest = snapshot_digest_info(model)[0]
    module = types.ModuleType("sentence_transformers")
    loads = []
    module.CrossEncoder = lambda path, **kwargs: loads.append(path) or types.SimpleNamespace()
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(get_num_threads=lambda: 1))
    monkeypatch.setattr(model_file_identity, "MODEL_VERIFICATION_CACHE", model_file_identity.ProcessModelVerificationCache())
    instance = reranker.Reranker({"server": {"state_dir": str(tmp_path / "state")},
        "features": {"reranker": True}, "_capture_reranker_digest": capture,
        "models": {"reranker": str(model), "reranker_backend": "torch", "reranker_device": "cpu"}})
    monkeypatch.setattr(instance, "_candidate_specs", lambda: [("torch", "cpu")])
    qualification = None if capture else {"model_digest": first_digest,
        "runtime_fingerprint": instance._runtime_fingerprint("torch", "cpu")}
    return instance, model, weights, first_digest, qualification, module, loads


@pytest.mark.parametrize("capture", [False, True])
def test_qualified_or_capture_reranker_memory_reload_reads_unchanged_weights_once(tmp_path, monkeypatch, capture):
    from pathlib import Path

    instance, model, weights, first_digest, qualification, _module, loads = _mock_local_reranker(tmp_path, monkeypatch, capture=capture)
    original_open = Path.open
    reads = []

    def counted(path, *args, **kwargs):
        if path == weights and (args[0] if args else kwargs.get("mode", "r")) == "rb":
            reads.append(path)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", counted)
    for _ in range(2):
        assert instance._load_candidate(0, qualification=qualification), instance._load_error
        assert instance._snapshot_digest_value == first_digest
        assert instance.release()
    assert len(loads) == 2 and reads == [weights]
    replacement = model / "replacement.bin"
    replacement.write_bytes(b"different synthetic weights")
    replacement.replace(weights)
    if capture:
        assert instance._load_candidate(0), instance._load_error
        assert instance._snapshot_digest_value != first_digest
        assert instance.release()
        assert len(loads) == 3
    else:
        assert not instance._load_candidate(0, qualification=qualification)
        assert len(loads) == 2
    assert len(reads) == 2


@pytest.mark.parametrize("capture", [False, True])
def test_qualified_or_capture_reranker_without_change_time_preserves_full_postload_hash(tmp_path, monkeypatch, capture):
    from pathlib import Path
    from local_ai_hub import model_file_identity

    instance, _model, weights, first_digest, qualification, _module, loads = _mock_local_reranker(tmp_path, monkeypatch, capture=capture)
    original_open = Path.open
    reads = []
    def counted(path, *args, **kwargs):
        if path == weights and (args[0] if args else kwargs.get("mode", "r")) == "rb": reads.append(path)
        return original_open(path, *args, **kwargs)
    def unsupported(*a, **kw):
        raise model_file_identity.ModelFileChangeTimeUnavailable("unsupported filesystem")
    monkeypatch.setattr(Path, "open", counted)
    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", unsupported)
    for _ in range(2):
        assert instance._load_candidate(0, qualification=qualification), instance._load_error
        assert instance._snapshot_digest_value == first_digest and instance.release()
    assert len(loads) == 2 and reads == [weights] * 4


@pytest.mark.parametrize("capture", [False, True])
@pytest.mark.parametrize("strong_identity", [False, True])
def test_qualified_or_capture_reranker_rejects_same_size_mutation_during_load(tmp_path, monkeypatch, capture, strong_identity):
    import os
    from local_ai_hub import model_file_identity

    instance, _model, weights, _digest, qualification, module, _loads = _mock_local_reranker(tmp_path, monkeypatch, capture=capture)
    before = weights.stat()
    if not strong_identity:
        def unavailable(*a, **kw):
            raise model_file_identity.ModelFileChangeTimeUnavailable("unsupported filesystem")
        monkeypatch.setattr(model_file_identity, "model_file_stat_identity", unavailable)
    def mutate(*a, **kw):
        weights.write_bytes(b"x" * before.st_size)
        os.utime(weights, ns=(before.st_atime_ns, before.st_mtime_ns))
        return types.SimpleNamespace()
    module.CrossEncoder = mutate
    assert not instance._load_candidate(0, qualification=qualification)
    assert instance._model is None and instance._snapshot_digest_value is None
    assert "snapshot changed" in instance._load_error


@pytest.mark.parametrize("capture", [False, True])
def test_qualified_or_capture_reranker_cancelled_verification_does_not_poison_next_load(tmp_path, monkeypatch, capture):
    from pathlib import Path
    from local_ai_hub import reranker

    instance, _model, weights, first_digest, qualification, module, loads = _mock_local_reranker(tmp_path, monkeypatch, capture=capture)
    original_open = Path.open
    reads = []
    def counted(path, *args, **kwargs):
        if path == weights and (args[0] if args else kwargs.get("mode", "r")) == "rb": reads.append(path)
        return original_open(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", counted)
    assert instance._load_candidate(0, qualification=qualification) and instance.release()
    prior_candidates, prior_index = instance._candidates, instance._candidate_index
    cancelled = False
    def check(_stage):
        if cancelled:
            raise BudgetExceededError("cancelled")
    def load_then_cancel(*a, **kw):
        nonlocal cancelled
        cancelled = True
        return types.SimpleNamespace()
    monkeypatch.setattr(reranker, "check_auxiliary_budget", check)
    module.CrossEncoder = load_then_cancel
    with pytest.raises(BudgetExceededError):
        instance._load_candidate(0, qualification=qualification)
    assert instance._model is None and instance._snapshot_digest_value is None and instance._load_error is None
    assert (instance._candidates, instance._candidate_index) == (prior_candidates, prior_index)
    cancelled = False
    module.CrossEncoder = lambda path, **kwargs: loads.append(path) or types.SimpleNamespace()
    assert instance._load_candidate(0, qualification=qualification) and instance._snapshot_digest_value == first_digest
    assert instance.release() and reads == [weights]


def test_qualified_reranker_snapshot_bound_cannot_be_bypassed_by_existing_cached_identity(tmp_path, monkeypatch):
    from local_ai_hub import reranker

    instance, model, _weights, _digest, qualification, _module, loads = _mock_local_reranker(tmp_path, monkeypatch)
    assert instance._load_candidate(0, qualification=qualification) and instance.release()
    model_size = snapshot_digest_info(model)[1]
    monkeypatch.setattr(reranker, "_SNAPSHOT_MAX_BYTES", model_size - 1)
    assert not instance._load_candidate(0, qualification=qualification)
    assert len(loads) == 1 and instance._snapshot_digest_value is None


def test_offline_stock_benchmark_captures_full_pinned_tree_with_only_offline_bound(tmp_path, monkeypatch):
    from local_ai_hub import reranker, reranker_evaluation, trained_models
    from local_ai_hub.reranker_contracts import BGE_RERANKER, BGE_REVISION, BGE_WEIGHT_SHA256

    snapshot = tmp_path / "models--BAAI--bge-reranker-v2-m3" / "snapshots" / BGE_REVISION
    snapshot.mkdir(parents=True)
    (snapshot / "weights.safetensors").write_bytes(b"mock-only weights")
    (snapshot / "config.json").write_text("{}", encoding="utf-8")
    expected, total = snapshot_digest_info(snapshot)
    source_calls, loads = [], []
    def resolve(repo_id, revision, sha256, *, allow_download):
        source_calls.append((repo_id, revision, sha256, allow_download))
        return snapshot
    monkeypatch.setattr(trained_models, "resolve_runtime_trained_model", resolve)
    fake_model_module = types.SimpleNamespace(CrossEncoder=lambda path, **kwargs: loads.append(path) or types.SimpleNamespace())
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_model_module)
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(get_num_threads=lambda: 1))
    monkeypatch.setattr(reranker, "_SNAPSHOT_MAX_BYTES", total - 1)
    monkeypatch.setattr(reranker_evaluation, "_OFFLINE_STOCK_SNAPSHOT_MAX_BYTES", total, raising=False)
    config = {"server":{"state_dir":str(tmp_path / "state")},"features":{"reranker":True},"models":{
        "reranker":BGE_RERANKER,"reranker_revision":BGE_REVISION,"reranker_sha256":BGE_WEIGHT_SHA256,
        "reranker_backend":"torch","reranker_device":"cpu","allow_hf_downloads":True}}
    offline = reranker_evaluation.OfflineEvaluationReranker(config, capture_stock_identity=True)
    monkeypatch.setattr(offline, "_candidate_specs", lambda: [("torch", "cpu")])
    assert offline.prewarm() and offline.active_model_digest() == expected
    assert offline._snapshot_path == snapshot.resolve() and loads == [str(snapshot)]
    assert source_calls == [(BGE_RERANKER,BGE_REVISION,BGE_WEIGHT_SHA256,False)]
    assert offline.release()
    runtime = reranker.Reranker({**config, "_capture_reranker_digest": True})
    monkeypatch.setattr(runtime, "_candidate_specs", lambda: [("torch", "cpu")])
    assert not runtime._load_candidate(0) and runtime.active_model_digest() is None
    assert len(loads) == 1
    ordinary = reranker_evaluation.OfflineEvaluationReranker(config)
    monkeypatch.setattr(ordinary, "_candidate_specs", lambda: [("torch", "cpu")])
    assert ordinary.prewarm() and ordinary.active_model_digest() is None and ordinary.release()
    assert ordinary.config["models"]["allow_hf_downloads"] is False

    def new_offline():
        candidate = reranker_evaluation.OfflineEvaluationReranker(config, capture_stock_identity=True)
        monkeypatch.setattr(candidate, "_candidate_specs", lambda: [("torch", "cpu")])
        return candidate

    monkeypatch.setattr(reranker_evaluation, "_OFFLINE_STOCK_SNAPSHOT_MAX_BYTES", total - 1)
    overbudget = new_offline()
    assert not overbudget.prewarm() and overbudget.active_model_digest() is None
    assert len(loads) == 2  # no new loader call after the ordinary first load
    monkeypatch.setattr(reranker_evaluation, "_OFFLINE_STOCK_SNAPSHOT_MAX_BYTES", total)
    wrong = snapshot.parent / ("0" * 40)
    wrong.mkdir()
    monkeypatch.setattr(trained_models, "resolve_runtime_trained_model", lambda *a, **kw: wrong)
    wrong_revision = new_offline()
    assert not wrong_revision.prewarm() and wrong_revision.active_model_digest() is None and len(loads) == 2
    def missing(*a, **kw):
        raise FileNotFoundError("local pinned snapshot missing")
    monkeypatch.setattr(trained_models, "resolve_runtime_trained_model", missing)
    absent = new_offline()
    assert not absent.prewarm() and absent.active_model_digest() is None and len(loads) == 2
    monkeypatch.setattr(trained_models, "resolve_runtime_trained_model", resolve)
    def mutate(path, **kwargs):
        loads.append(path)
        weights = snapshot / "weights.safetensors"
        weights.write_bytes(b"x" * weights.stat().st_size)
        return types.SimpleNamespace()
    fake_model_module.CrossEncoder = mutate
    changed = new_offline()
    assert not changed.prewarm() and changed.active_model_digest() is None and len(loads) == 3


def test_offline_stock_capture_rejects_nonpinned_or_non_cpu_routes(tmp_path):
    from local_ai_hub.reranker_evaluation import OfflineEvaluationReranker
    from local_ai_hub.reranker_contracts import BGE_RERANKER, BGE_REVISION, BGE_WEIGHT_SHA256
    config = {"server":{"state_dir":str(tmp_path)},"models":{
        "reranker":BGE_RERANKER,"reranker_revision":BGE_REVISION,"reranker_sha256":BGE_WEIGHT_SHA256,
        "reranker_backend":"torch","reranker_device":"cpu"}}
    for key, value in [("reranker","other"),("reranker_revision","main"),("reranker_sha256","bad"),
                       ("reranker_backend","openvino"),("reranker_device","cuda")]:
        with pytest.raises(ValueError, match="pinned stock CPU"):
            OfflineEvaluationReranker({**config,"models":{**config["models"],key:value}}, capture_stock_identity=True)
    with pytest.raises(ValueError, match="boolean"):
        OfflineEvaluationReranker(config, capture_stock_identity="true")


def test_local_embedding_cached_digest_does_not_certify_mutation_during_reload(tmp_path, monkeypatch):
    import os

    from local_ai_hub import model_file_identity

    weights = tmp_path / "weights.bin"
    weights.write_bytes(b"first!")
    initial_stat = weights.stat()
    initial = model_file_identity.snapshot_digest_for_load(tmp_path)
    assert initial is not None and initial[1]()
    # No extra content read when the same files are about to load again.
    raw_digest = model_file_identity.snapshot_digest_info
    calls = []
    monkeypatch.setattr(model_file_identity, "snapshot_digest_info", lambda *a, **kw: calls.append(1) or raw_digest(*a, **kw))
    hit = model_file_identity.snapshot_digest_for_load(tmp_path)
    assert hit is not None and hit[0] == initial[0] and calls == []
    # Same size and restored mtime do not restore the OS change identity.
    weights.write_bytes(b"second")
    os.utime(weights, ns=(initial_stat.st_atime_ns, initial_stat.st_mtime_ns))
    assert not hit[1]()
    changed = model_file_identity.snapshot_digest_for_load(tmp_path)
    assert changed is not None and changed[0] != initial[0] and calls == [1]


def test_local_snapshot_cache_hit_still_checks_cancellation_without_rehash(tmp_path, monkeypatch):
    from local_ai_hub import model_file_identity

    (tmp_path / "weights.bin").write_bytes(b"synthetic")
    initial = model_file_identity.snapshot_digest_for_load(tmp_path)
    assert initial is not None

    def no_hash(*a, **kw):
        pytest.fail("unchanged model must not be rehashed")

    monkeypatch.setattr(model_file_identity, "snapshot_digest_info", no_hash)

    def cancelled():
        raise BudgetExceededError("cancelled")

    with pytest.raises(BudgetExceededError):
        model_file_identity.snapshot_digest_for_load(tmp_path, check=cancelled)
    after = model_file_identity.snapshot_digest_for_load(tmp_path)
    assert after is not None and after[0] == initial[0] and after[1]()


def test_local_snapshot_without_change_time_preserves_existing_verification(tmp_path, monkeypatch):
    from local_ai_hub import model_file_identity

    weights = tmp_path / "weights.bin"
    weights.write_bytes(b"synthetic")
    raw = model_file_identity.snapshot_digest_info
    expected = raw(tmp_path)
    calls = []
    cache = model_file_identity.ProcessModelVerificationCache()
    monkeypatch.setattr(model_file_identity, "MODEL_VERIFICATION_CACHE", cache)

    def unavailable(*a, **kw):
        raise model_file_identity.ModelFileChangeTimeUnavailable("unsupported filesystem")

    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", unavailable)
    monkeypatch.setattr(model_file_identity, "snapshot_digest_info", lambda *a, **kw: calls.append(1) or raw(*a, **kw))
    # Optional persistent vector-space identity requires reliable change time.
    # Without it, hashing cannot create an allowed receipt or cache entry.
    assert model_file_identity.snapshot_digest_for_load(tmp_path) is None
    assert calls == [] and not cache._verified
    # Explicit qualified physical loads retain both complete verification
    # passes when the cheap observation is unavailable.
    for _ in range(2):
        result = model_file_identity.snapshot_digest_info_for_load(
            tmp_path, full_postcheck_if_unavailable=True)
        assert result is not None and result[0] == expected and result[1]()
    assert calls == [1, 1, 1, 1] and not cache._verified
    import os
    stamp = weights.stat()
    weights.write_bytes(b"synthetiX")
    os.utime(weights, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert result is not None and not result[1]() and calls == [1, 1, 1, 1, 1]


def test_model_verification_waiter_cancellation_does_not_cancel_owner():
    import threading

    from local_ai_hub.model_file_identity import ProcessModelVerificationCache

    cache = ProcessModelVerificationCache()
    started, release_owner, cancel_waiter, waiter_checked = (threading.Event() for _ in range(4))
    owner_results, waiter_results = [], []

    def verify():
        started.set()
        assert release_owner.wait(2)
        return "digest"

    def check():
        waiter_checked.set()
        if cancel_waiter.is_set():
            raise BudgetExceededError("cancelled")

    def run_owner():
        owner_results.append(cache.verify_with_observation(("same",), observe=lambda: 1, verify=verify))

    def run_waiter():
        try:
            cache.verify_with_observation(("same",), observe=lambda: 1, verify=lambda: pytest.fail("duplicate hash"), wait_check=check)
        except BudgetExceededError:
            waiter_results.append("cancelled")

    owner = threading.Thread(target=run_owner)
    waiter = threading.Thread(target=run_waiter)
    owner.start()
    try:
        assert started.wait(1)
        waiter.start()
        assert waiter_checked.wait(1)
        cancel_waiter.set()
        waiter.join(1)
        assert not waiter.is_alive() and waiter_results == ["cancelled"] and owner.is_alive()
    finally:
        release_owner.set()
        owner.join(2)
        if waiter.ident is not None:
            waiter.join(2)
    assert owner_results == [("digest", 1)]
    assert cache.verify(("same",), observe=lambda: 1, verify=lambda: pytest.fail("invalidated by waiter")) == "digest"
