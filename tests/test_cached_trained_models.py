import sys
from types import SimpleNamespace

import pytest

from local_ai_hub import trained_models


MODEL = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"


def test_unpinned_model_uses_only_existing_local_snapshot(tmp_path, monkeypatch):
    calls = []

    def snapshot_download(**kwargs):
        calls.append(kwargs)
        return str(tmp_path)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot_download))
    assert trained_models.resolve_runtime_trained_model(MODEL, "", "", allow_download=True) == tmp_path
    assert len(calls) == 1
    assert calls[0]["local_files_only"] is True
    assert calls[0]["revision"] is None


def test_supplied_hash_is_verified_even_without_revision(tmp_path, monkeypatch):
    import hashlib

    content = b"synthetic model"
    (tmp_path / "model.safetensors").write_bytes(content)
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=lambda **_: str(tmp_path)))
    digest = hashlib.sha256(content).hexdigest()
    assert trained_models.resolve_runtime_trained_model(MODEL, "", digest) == tmp_path
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        trained_models.resolve_runtime_trained_model(MODEL, "", "0" * 64)


def test_pinned_download_keeps_integrity_contract(tmp_path, monkeypatch):
    calls = []
    for name in ("config.json", "modules.json", "tokenizer.json", "tokenizer_config.json", "1_Pooling/config.json"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", encoding="utf-8")

    def download(repo, revision, digest, *, allow_download, required_files=()):
        calls.append((repo, revision, digest, allow_download, required_files))
        return tmp_path

    monkeypatch.setattr(trained_models, "download_trained_model", download)
    assert trained_models.resolve_runtime_trained_model(MODEL, "a" * 40, "b" * 64, allow_download=True) == tmp_path
    assert calls == [(MODEL, "a" * 40, "b" * 64, True,
                      ("config.json", "tokenizer.json", "tokenizer_config.json", "modules.json", "1_Pooling/config.json"))]

def test_embedding_load_resolves_cached_trained_model(tmp_path, monkeypatch):
    from local_ai_hub import embeddings

    class Resolved(BaseException):
        pass

    calls = []

    def resolve(*args, **kwargs):
        calls.append((args, kwargs))
        raise Resolved

    model = object.__new__(embeddings.EmbeddingModel)
    model.model_name = MODEL
    model.config = {"models": {}}
    model.trust_remote_code = False
    model._st_candidates = None
    model._st_candidate_index = -1
    import threading
    model._execution_local = threading.local()
    monkeypatch.setattr(model, "_candidate_specs", lambda **_: [("sentence-transformers", "cpu")])
    monkeypatch.setattr(embeddings, "_limit_embedding_cpu_threads", lambda *_: None)
    monkeypatch.setattr(trained_models, "resolve_runtime_trained_model", resolve)
    with pytest.raises(Resolved):
        model._load_candidate(0)
    assert calls == [((MODEL, "", ""), {"allow_download": False})]


def test_reranker_finds_cached_trained_model(tmp_path, monkeypatch):
    from local_ai_hub.reranker import Reranker

    model = object.__new__(Reranker)
    model.model_name = "BAAI/bge-reranker-v2-m3"
    model.config = {"models": {}}
    calls = []

    def resolve(*args, **kwargs):
        calls.append((args, kwargs))
        return tmp_path

    monkeypatch.setattr(trained_models, "resolve_runtime_trained_model", resolve)
    assert model._local_snapshot_for_model() == tmp_path
    assert calls == [((model.model_name, "", ""), {"allow_download": False})]

@pytest.fixture
def pinned_stock_bge(tmp_path, monkeypatch):
    import hashlib
    from local_ai_hub import reranker_contracts as contract

    payload = b"synthetic pinned stock BGE weights"
    digest = hashlib.sha256(payload).hexdigest()
    root = tmp_path / "models--BAAI--bge-reranker-v2-m3" / "snapshots" / contract.BGE_REVISION
    root.mkdir(parents=True)
    (root / "model.safetensors").write_bytes(payload)
    for name in ("config.json", "tokenizer.json", "tokenizer_config.json", "sentencepiece.bpe.model", "special_tokens_map.json"):
        (root / name).write_bytes(b"{}")
    calls = []

    def snapshot_download(**kwargs):
        calls.append(kwargs)
        return str(root)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot_download))
    monkeypatch.setattr(contract, "BGE_WEIGHT_SHA256", digest)
    monkeypatch.setattr(contract, "_BGE_WEIGHT_BYTES", len(payload))
    return root, payload, digest, calls


def test_stock_bge_shared_admission_estimates_without_rehash(pinned_stock_bge, monkeypatch, tmp_path):
    from local_ai_hub import gpu_sharing, reranker_contracts as contract, reranker as runtime

    root, payload, digest, calls = pinned_stock_bge
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "models": {
        "reranker": contract.BGE_RERANKER, "reranker_revision": contract.BGE_REVISION,
        "reranker_sha256": digest, "reranker_backend": "torch", "reranker_device": "cuda:0",
        "allow_hf_downloads": False}}
    rr = runtime.Reranker(cfg)
    verified = []
    real_verify = trained_models.verify_hash_manifest

    def observe_verify(*args, **kwargs):
        verified.append((args, kwargs))
        return real_verify(*args, **kwargs)

    monkeypatch.setattr(trained_models, "verify_hash_manifest", observe_verify)
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: True)
    admissions = []
    monkeypatch.setattr(gpu_sharing, "claim_shared_capacity",
                        lambda store, size, cfg, kind, **kw: admissions.append(size) or ("test", "generation"))
    monkeypatch.setattr(rr, "_candidate_specs", lambda: [("torch", "cuda:0")])
    monkeypatch.setattr(rr, "_resident_cuda_storage", lambda: (len(payload), 1.0))
    assert rr._claim_gpu_reservation() == ("test", "generation")
    assert rr._claim_gpu_reservation() == ("test", "generation")
    assert admissions == [gpu_sharing.estimate_weight_budget(len(payload))] * 2
    assert verified == [] and len(calls) == 2
    assert all(c == {"repo_id": contract.BGE_RERANKER, "revision": contract.BGE_REVISION,
                     "allow_patterns": ["model.safetensors"], "local_files_only": True} for c in calls)

    # Real load path must still perform full hash verification before handing
    # the exact local snapshot to the physical model factory.
    class WouldLoad(BaseException):
        pass
    load_attempts = []
    def no_native(*args, **kwargs):
        load_attempts.append(True)
        raise WouldLoad()
    monkeypatch.setattr(runtime, "load_model", no_native)
    with pytest.raises(WouldLoad):
        rr._load_candidate(0)
    assert len(verified) == 1 and len(load_attempts) == 1
    # Same-size mutation is NOT an integrity claim at capacity estimate.
    # It must be rejected when an owned physical load tries to verify it.
    (root / "model.safetensors").write_bytes(b"X" * len(payload))
    assert rr._claim_gpu_reservation() == ("test", "generation")
    assert len(verified) == 1
    assert rr._load_candidate(0) is False
    assert len(verified) == 2 and len(load_attempts) == 1
    assert "SHA-256 mismatch" in rr._load_error


def test_stock_bge_advisory_estimate_rejects_missing_changed_ambiguous_path(pinned_stock_bge, monkeypatch):
    from local_ai_hub import reranker_contracts as contract

    root, payload, _, _ = pinned_stock_bge
    weight = root / "model.safetensors"
    assert contract.local_bge_weight_bytes() == len(payload)
    weight.write_bytes(payload[:2])
    assert contract.local_bge_weight_bytes() is None
    weight.write_bytes(payload)
    extra = root / "alternate.safetensors"
    extra.write_bytes(b"unknown")
    assert contract.local_bge_weight_bytes() is None
    extra.unlink()
    weight.unlink()
    assert contract.local_bge_weight_bytes() is None
    weight.write_bytes(payload)
    wrong = root.parent / ("0" * 40)
    wrong.mkdir()
    (wrong / weight.name).write_bytes(payload)
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=lambda **_: str(wrong)))
    assert contract.local_bge_weight_bytes() is None


def test_stock_bge_estimate_rejects_foreign_symlink_but_accepts_exact_hf_blob(pinned_stock_bge):
    from local_ai_hub import reranker_contracts as contract

    root, payload, digest, _ = pinned_stock_bge
    weight = root / "model.safetensors"
    foreign = root / "elsewhere"
    foreign.write_bytes(payload)
    weight.unlink()
    try:
        weight.symlink_to(foreign)
    except OSError:
        pytest.skip("symlink privilege unavailable")
    assert contract.local_bge_weight_bytes() is None
    weight.unlink()
    blobs = root.parent.parent / "blobs"
    blobs.mkdir()
    blob = blobs / digest
    blob.write_bytes(payload)
    weight.symlink_to(blob)
    assert contract.local_bge_weight_bytes() == len(payload)
    blob.unlink()
    blob.symlink_to(foreign)
    assert contract.local_bge_weight_bytes() is None

def test_stock_bge_estimate_fails_closed_for_reparse_metadata(pinned_stock_bge, monkeypatch):
    import os
    from local_ai_hub import reranker_contracts as contract

    root, payload, _, _ = pinned_stock_bge
    real_lstat = os.lstat
    unsafe = root / "model.safetensors"

    def reparse_lstat(path, *args, **kwargs):
        info = real_lstat(path, *args, **kwargs)
        if str(path) == str(unsafe):
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400,
                                   st_size=info.st_size, st_dev=info.st_dev,
                                   st_ino=info.st_ino, st_mtime_ns=info.st_mtime_ns)
        return info
    monkeypatch.setattr(os, "lstat", reparse_lstat)
    assert contract.local_bge_weight_bytes() is None

@pytest.fixture
def pinned_trained_bge(tmp_path, monkeypatch):
    import hashlib

    payload = b"synthetic trained code embedding weights"
    digest = hashlib.sha256(payload).hexdigest()
    root = tmp_path / "models--Harfusha--local-ai-hub-bge-small-en-v1-5-code" / "snapshots" / trained_models.TRAINED_BGE_REVISION
    root.mkdir(parents=True)
    (root / "model.safetensors").write_bytes(payload)
    for name in ("config.json", "tokenizer.json", "tokenizer_config.json", "modules.json", "1_Pooling/config.json"):
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b"{}")
    calls = []

    def snapshot_download(**kwargs):
        calls.append(kwargs)
        return str(root)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot_download))
    monkeypatch.setattr(trained_models, "TRAINED_BGE_WEIGHT_SHA256", digest)
    monkeypatch.setattr(trained_models, "_TRAINED_BGE_WEIGHT_BYTES", len(payload))
    return root, payload, digest, calls


def test_trained_bge_shared_admission_estimates_without_rehash(pinned_trained_bge, monkeypatch, tmp_path):
    from local_ai_hub import gpu_sharing, embeddings as runtime

    root, payload, digest, calls = pinned_trained_bge
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "models": {
        "embedding": trained_models.TRAINED_BGE_EMBEDDER, "embedding_revision": trained_models.TRAINED_BGE_REVISION,
        "embedding_sha256": digest, "embedding_backend": "sentence-transformers", "embedding_device": "cuda:0",
        "allow_hf_downloads": False}}
    encoder = runtime.EmbeddingModel(cfg)
    verified = []
    real_verify = trained_models.verify_hash_manifest

    def observe_verify(*args, **kwargs):
        verified.append((args, kwargs))
        return real_verify(*args, **kwargs)

    monkeypatch.setattr(trained_models, "verify_hash_manifest", observe_verify)
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: True)
    admissions=[]
    monkeypatch.setattr(gpu_sharing,"claim_shared_capacity",
                        lambda store,size,cfg,kind: admissions.append(size) or ("test","generation"))
    monkeypatch.setattr(encoder,"_candidate_specs",lambda **kw:[("sentence-transformers","cuda:0")])
    assert encoder._claim_embedding_gpu()==("test","generation")
    assert encoder._claim_embedding_gpu()==("test","generation")
    assert admissions==[gpu_sharing.estimate_weight_budget(len(payload))]*2
    assert verified==[] and len(calls)==2
    assert all(c=={"repo_id":trained_models.TRAINED_BGE_EMBEDDER,"revision":trained_models.TRAINED_BGE_REVISION,
                   "allow_patterns":["model.safetensors"], "local_files_only":True} for c in calls)

    class WouldLoad(BaseException):
        pass
    load_attempts=[]
    def no_native(*args,**kwargs):
        load_attempts.append(True)
        raise WouldLoad()
    monkeypatch.setattr(runtime,"load_model",no_native)
    with pytest.raises(WouldLoad):
        encoder._load_candidate(0)
    assert len(verified)==1 and len(load_attempts)==1
    # Advisory size can remain known after same-size mutation; full load
    # verification must detect the changed bytes before starting native code.
    (root/"model.safetensors").write_bytes(b"X"*len(payload))
    assert encoder._claim_embedding_gpu()==("test","generation") and len(verified)==1
    assert encoder._load_candidate(0) is False
    assert len(verified)==2 and len(load_attempts)==1
    assert "SHA-256 mismatch" in encoder._load_error


def test_trained_bge_capacity_variant_size_missing_and_ambiguity_fail_closed(pinned_trained_bge,monkeypatch):
    from local_ai_hub import gpu_sharing, embeddings as runtime
    root,payload,digest,_=pinned_trained_bge
    model=runtime.EmbeddingModel.__new__(runtime.EmbeddingModel)
    model.backend="auto";model.model_name=trained_models.TRAINED_BGE_EMBEDDER
    model.config={"models":{"embedding_revision":trained_models.TRAINED_BGE_REVISION,"embedding_sha256":digest}}
    claims=[]
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority",lambda:True)
    monkeypatch.setattr(gpu_sharing,"claim_shared_capacity",lambda *a,**kw: claims.append(a[1]) or ("test","generation"))
    weight=root/"model.safetensors"
    assert trained_models.local_trained_bge_weight_bytes()==len(payload)
    weight.write_bytes(payload[:2]);assert model._claim_embedding_gpu() is False
    weight.unlink();assert model._claim_embedding_gpu() is False
    weight.write_bytes(payload);extra=root/"pytorch_model.bin";extra.write_bytes(b"other")
    assert model._claim_embedding_gpu() is False
    extra.unlink()
    wrong=root.parent/("0"*40);wrong.mkdir();(wrong/weight.name).write_bytes(payload)
    monkeypatch.setitem(sys.modules,"huggingface_hub",SimpleNamespace(snapshot_download=lambda **kw:str(wrong)))
    assert model._claim_embedding_gpu() is False
    assert claims==[]

def test_verified_model_cache_keeps_role_identities_and_fresh_process_rehashes(tmp_path, monkeypatch):
    import hashlib
    from local_ai_hub import model_file_identity as identity

    payload=b"synthetic installed checkpoint"
    weight=tmp_path/"model.safetensors";weight.write_bytes(payload)
    expected={weight.name:hashlib.sha256(payload).hexdigest()}
    monkeypatch.setattr(identity,"MODEL_VERIFICATION_CACHE",identity.ProcessModelVerificationCache())
    actual=trained_models.verify_hash_manifest
    calls=[]
    def observed(*args,**kw):
        calls.append(True)
        return actual(*args,**kw)
    monkeypatch.setattr(trained_models,"verify_hash_manifest",observed)
    a=("model:A","revision:A");b=("model:B","revision:B")
    for role in (a,b,a,b,a):
        assert trained_models.verify_hash_manifest_once(tmp_path,expected,identity=role)==expected
    assert len(calls)==2  # eviction or switching assigned roles does not rehash
    # Explicit checks still read bytes; a fresh Hub process has no persisted cache.
    assert trained_models.verify_hash_manifest(tmp_path,expected)==expected
    assert len(calls)==3
    monkeypatch.setattr(identity,"MODEL_VERIFICATION_CACHE",identity.ProcessModelVerificationCache())
    assert trained_models.verify_hash_manifest_once(tmp_path,expected,identity=a)==expected
    assert len(calls)==4


def test_verified_model_cache_coalesces_concurrent_exact_loads(tmp_path,monkeypatch):
    import hashlib
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from local_ai_hub import model_file_identity as identity

    weight=tmp_path/"model.safetensors";weight.write_bytes(b"synthetic")
    expected={weight.name:hashlib.sha256(weight.read_bytes()).hexdigest()}
    monkeypatch.setattr(identity,"MODEL_VERIFICATION_CACHE",identity.ProcessModelVerificationCache())
    actual=trained_models.verify_hash_manifest
    barrier=threading.Barrier(6)
    calls=[]
    def observed(*args,**kw):
        calls.append(True)
        time.sleep(.05)
        return actual(*args,**kw)
    monkeypatch.setattr(trained_models,"verify_hash_manifest",observed)
    def load():
        barrier.wait()
        return trained_models.verify_hash_manifest_once(tmp_path,expected,identity=("exact","revision"))
    with ThreadPoolExecutor(max_workers=6) as pool:
        results=list(pool.map(lambda _:load(),range(6)))
    assert results==[expected]*6 and len(calls)==1


def test_verified_model_cache_changed_missing_failure_is_not_cached(tmp_path,monkeypatch):
    import hashlib
    import os
    from local_ai_hub import model_file_identity as identity

    weight=tmp_path/"model.safetensors";payload=b"syntheticA";weight.write_bytes(payload)
    expected={weight.name:hashlib.sha256(payload).hexdigest()}
    monkeypatch.setattr(identity,"MODEL_VERIFICATION_CACHE",identity.ProcessModelVerificationCache())
    actual=trained_models.verify_hash_manifest
    calls=[]
    def observed(*args,**kw):
        calls.append(True)
        return actual(*args,**kw)
    monkeypatch.setattr(trained_models,"verify_hash_manifest",observed)
    def verify():
        return trained_models.verify_hash_manifest_once(tmp_path,expected,identity=("model","revision"))
    assert verify()==expected and len(calls)==1
    old=weight.stat().st_mtime_ns
    weight.write_bytes(b"syntheticB");os.utime(weight,ns=(old,old+1_000_000_000))
    for _ in range(2):
        with pytest.raises(ValueError,match="SHA-256 mismatch"):
            verify()
    assert len(calls)==3
    weight.unlink()
    with pytest.raises(FileNotFoundError):
        verify()
    assert len(calls)==3
    weight.write_bytes(payload)
    assert verify()==expected and len(calls)==4
    assert verify()==expected and len(calls)==4

def test_process_model_cache_never_publishes_false_or_changed_verification():
    from local_ai_hub.model_file_identity import ProcessModelVerificationCache

    cache=ProcessModelVerificationCache()
    key=("synthetic","exact")
    state=[1]
    calls=[]
    def failed():
        calls.append(True)
        return False
    for _ in range(2):
        with pytest.raises(ValueError,match="did not succeed"):
            cache.verify(key,observe=lambda:state[0],verify=failed)
    assert len(calls)==2
    def changes():
        calls.append(True);state[0]+=1
        return "observed digest"
    with pytest.raises(ValueError,match="changed during verification"):
        cache.verify(key,observe=lambda:state[0],verify=changes)
    def succeeds():
        calls.append(True);return "observed digest"
    assert cache.verify(key,observe=lambda:state[0],verify=succeeds)=="observed digest"
    assert cache.verify(key,observe=lambda:state[0],verify=succeeds)=="observed digest"
    assert len(calls)==4

def test_model_cache_unavailable_native_change_time_never_caches():
    from local_ai_hub.model_file_identity import ProcessModelVerificationCache, ModelFileChangeTimeUnavailable
    cache=ProcessModelVerificationCache()
    calls=[]
    def observe():
        raise ModelFileChangeTimeUnavailable("synthetic filesystem without change time")
    def verify():
        calls.append(True)
        return "actual digest"
    for _ in range(2):
        assert cache.verify(("exact",),observe=observe,verify=verify)=="actual digest"
    assert len(calls)==2

def test_verified_manifest_receipt_is_bound_to_same_successful_observation(tmp_path,monkeypatch):
    import hashlib
    from local_ai_hub import model_file_identity as identity

    weight=tmp_path/"model.safetensors";weight.write_bytes(b"synthetic receipt")
    expected={weight.name:hashlib.sha256(weight.read_bytes()).hexdigest()}
    monkeypatch.setattr(identity,"MODEL_VERIFICATION_CACHE",identity.ProcessModelVerificationCache())
    actual=trained_models.verify_hash_manifest
    calls=[]
    def observed(*args,**kw):
        calls.append(True)
        return actual(*args,**kw)
    monkeypatch.setattr(trained_models,"verify_hash_manifest",observed)
    key=("exact","revision")
    verified,metadata=trained_models.verified_hash_manifest_receipt(tmp_path,expected,identity=key)
    assert verified==expected and metadata==trained_models.observe_hash_manifest(tmp_path,expected)
    assert trained_models.verify_hash_manifest_once(tmp_path,expected,identity=key)==expected
    assert len(calls)==1
    assert trained_models.verified_hash_manifest_receipt(tmp_path,expected,identity=key)==(expected,metadata)
    assert len(calls)==1
    def unavailable(*a,**kw):
        raise identity.ModelFileChangeTimeUnavailable("native metadata unavailable")
    monkeypatch.setattr(identity,"model_file_stat_identity",unavailable)
    for _ in range(2):
        assert trained_models.verified_hash_manifest_receipt(tmp_path,expected,identity=key)==(expected,None)
    assert len(calls)==3


@pytest.mark.parametrize("fixture,helper", [
    ("pinned_trained_bge", "local_trained_bge_weight_bytes"),
    ("pinned_stock_bge", "local_bge_weight_bytes"),
])
def test_pinned_weight_advisory_requires_only_exact_local_weight_not_complete_repository(request, monkeypatch, fixture, helper):
    from local_ai_hub import reranker_contracts
    root, payload, _, _ = request.getfixturevalue(fixture)
    observed = []

    def partial_snapshot(**kwargs):
        observed.append(kwargs)
        if kwargs.get("allow_patterns") != ["model.safetensors"]:
            # New HF cache implementations distinguish partially cached pinned
            # snapshots from a complete repository. No missing weight here.
            raise FileNotFoundError("repository not completely cached")
        assert kwargs["local_files_only"] is True
        assert kwargs["revision"] == root.name
        return str(root)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=partial_snapshot))
    measure = getattr(trained_models if fixture == "pinned_trained_bge" else reranker_contracts, helper)
    assert measure() == len(payload)
    assert len(observed) == 1
    (root / "model.safetensors").unlink()
    assert measure() is None
    assert trained_models.pinned_local_weight_bytes("unknown/repo", root.name, "a" * 64, len(payload)) is None
