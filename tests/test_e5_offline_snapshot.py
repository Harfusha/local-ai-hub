from __future__ import annotations

import hashlib
import sys
import types
from pathlib import Path

import pytest

from local_ai_hub import embedding_contracts as contracts
from local_ai_hub import embeddings as module
from local_ai_hub.embeddings import EmbeddingModel


def _cached_fixture(tmp_path, monkeypatch):
    root = tmp_path / "models--intfloat--multilingual-e5-small" / "snapshots" / contracts._E5_REVISION
    root.mkdir(parents=True)
    files = {name: ("fixture " + name).encode() for name in (
        "model.safetensors", "config.json", "modules.json", "1_Pooling/config.json", "sentence_bert_config.json",
        "tokenizer_config.json", "tokenizer.json", "sentencepiece.bpe.model", "special_tokens_map.json",
    )}
    for name,data in files.items():
        path=root/name; path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(data)
    hashes={name:(len(data),hashlib.sha256(data).hexdigest()) for name,data in files.items()}
    monkeypatch.setattr(contracts,"_E5_SOURCE_FILES",hashes,raising=False)
    calls=[]
    def snapshot_download(**kwargs):
        calls.append(kwargs)
        assert kwargs=={"repo_id":contracts._E5_MODEL,"revision":contracts._E5_REVISION,"local_files_only":True}
        return str(root)
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub,"snapshot_download",snapshot_download)
    return root,hashes,calls


def test_exact_offline_e5_loader_uses_verified_absolute_snapshot(tmp_path,monkeypatch):
    root,hashes,calls=_cached_fixture(tmp_path,monkeypatch)
    loads=[]
    class OV:
        config=types.SimpleNamespace(max_position_embeddings=512)
        def reshape(self,*args):pass
        def compile(self):pass
    class ST:
        max_seq_length=512
        def __init__(self,name,**kwargs):
            loads.append((name,kwargs)); self.auto_model=OV()
            if name != str(root):raise RuntimeError("HF offline tree request")
        def __getitem__(self,_):return types.SimpleNamespace(auto_model=self.auto_model)
    st=types.ModuleType("sentence_transformers");st.SentenceTransformer=ST
    monkeypatch.setitem(sys.modules,"sentence_transformers",st)
    monkeypatch.setattr(module,"openvino_device_candidates",lambda *_:["NPU"])
    monkeypatch.setattr(module,"_persist_openvino_export",lambda *_:True)
    model=EmbeddingModel({"server":{"state_dir":str(tmp_path/"state")},"models":{"embedding":contracts._E5_MODEL,"embedding_revision":contracts._E5_REVISION,"embedding_backend":"openvino","embedding_device":"NPU","allow_hf_downloads":False},"openvino":{"cpu_fallback":False},"features":{"rag":True},"cache":{"embeddings":False}})
    assert model._load_candidate(0) is True
    assert calls and len(loads)==1 and loads[0][0]==str(root)
    assert loads[0][1]["local_files_only"] is True and "revision" not in loads[0][1]
    assert model._loaded_model_name==contracts._E5_MODEL and model.active_device=="NPU"
    identity="openvino:NPU:"+contracts._E5_MODEL
    assert model._model_provenance(identity)=={"revision":contracts._E5_REVISION,"digest":hashes["model.safetensors"][1]}


def test_exact_required_artifacts_fail_closed_and_layout_cannot_select_unverified_ir(tmp_path,monkeypatch):
    root,hashes,_=_cached_fixture(tmp_path,monkeypatch)
    verified=contracts.verified_local_e5_snapshot()
    assert verified.weight_digest==hashes["model.safetensors"][1] and verified.still_matches()
    (root/"README.md").write_text("documentation",encoding="utf-8")
    assert verified.still_matches()
    (root/"openvino_model.xml").write_text("not verified",encoding="utf-8")
    assert not verified.still_matches()
    with pytest.raises(ValueError,match="unverified E5 source artifact"):
        contracts.verified_local_e5_snapshot()
    (root/"openvino_model.xml").unlink()
    path=root/"modules.json";old=path.read_bytes();path.write_bytes(b"x"*len(old))
    assert not verified.still_matches()
    with pytest.raises(ValueError,match="SHA-256 mismatch"):
        contracts.verified_local_e5_snapshot()
    path.unlink()
    with pytest.raises(FileNotFoundError):
        contracts.verified_local_e5_snapshot()


def test_hf_blob_links_must_remain_inside_exact_repo(tmp_path,monkeypatch):
    root,hashes,_=_cached_fixture(tmp_path,monkeypatch)
    p=root/"model.safetensors";data=p.read_bytes();blob=root.parent.parent/"blobs"/"weight";blob.parent.mkdir();blob.write_bytes(data);p.unlink()
    try:
        p.symlink_to(blob)
    except OSError as exc:
        pytest.skip(f"synthetic symlink unsupported: {exc}")
    assert contracts.verified_local_e5_snapshot().weight_digest==hashes["model.safetensors"][1]
    other=tmp_path/"outside";other.write_bytes(data);p.unlink();p.symlink_to(other)
    with pytest.raises(ValueError,match="escapes"):
        contracts.verified_local_e5_snapshot()


def test_loader_refuses_missing_model_source_without_remote_fallback(tmp_path,monkeypatch):
    root,_,calls=_cached_fixture(tmp_path,monkeypatch)
    (root/"model.safetensors").unlink()
    st=types.ModuleType("sentence_transformers");st.SentenceTransformer=lambda *_a,**_k:pytest.fail("must not load unchecked model")
    monkeypatch.setitem(sys.modules,"sentence_transformers",st)
    monkeypatch.setattr(module,"openvino_device_candidates",lambda *_:["NPU"])
    model=EmbeddingModel({"server":{"state_dir":str(tmp_path/"state")},"models":{"embedding":contracts._E5_MODEL,"embedding_revision":contracts._E5_REVISION,"embedding_backend":"openvino","embedding_device":"NPU","allow_hf_downloads":False},"openvino":{"cpu_fallback":False},"features":{"rag":True},"cache":{"embeddings":False}})
    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError
    # A missing model must not fall through to a differently configured device.
    monkeypatch.setattr(model,"_candidate_specs",lambda **_kw:[("openvino","NPU"),("sentence-transformers","cpu")])
    with pytest.raises(AuxiliaryAdmissionError) as error:
        model._ensure_st_model()
    assert error.value.result()["error_code"]=="embedding_model_identity_invalid"
    assert len(calls)==1 and model._model is None


def test_verified_export_cache_namespace_is_distinct(tmp_path):
    cfg={"server":{"state_dir":str(tmp_path)}}
    kw=dict(revision=contracts._E5_REVISION,max_seq_length=512,device="NPU")
    generic=module._openvino_export_cache_path(cfg,contracts._E5_MODEL,**kw)
    exact=module._openvino_export_cache_path(cfg,contracts._E5_MODEL,**kw,verified_source_digest="a"*64)
    assert generic!=exact and exact==module._openvino_export_cache_path(cfg,contracts._E5_MODEL,**kw,verified_source_digest="a"*64)
    assert exact!=module._openvino_export_cache_path(cfg,contracts._E5_MODEL,**kw,verified_source_digest="b"*64)


def test_bound_file_resolution_accepts_repo_blob_and_rejects_external_target(tmp_path,monkeypatch):
    root,hashes,_=_cached_fixture(tmp_path,monkeypatch)
    source=root/"model.safetensors"; data=source.read_bytes();blob=root.parent.parent/"blobs"/"weight";blob.parent.mkdir();blob.write_bytes(data);outside=tmp_path/"outside";outside.write_bytes(data)
    original=Path.resolve
    target=[blob]
    def resolve(self, strict=False):
        if self==source:return original(target[0],strict=strict)
        return original(self,strict=strict)
    monkeypatch.setattr(Path,"resolve",resolve)
    assert contracts.verified_local_e5_snapshot().weight_digest==hashes["model.safetensors"][1]
    target[0]=outside
    with pytest.raises(ValueError,match="escapes"):
        contracts.verified_local_e5_snapshot()


def test_exact_snapshot_accepts_actual_cache_hardlinks(tmp_path,monkeypatch):
    import os
    root,hashes,_=_cached_fixture(tmp_path,monkeypatch)
    p=root/"model.safetensors";blob=root.parent.parent/"blobs"/"weight";blob.parent.mkdir();p.rename(blob);os.link(blob,p)
    assert p.stat().st_ino==blob.stat().st_ino and p.stat().st_nlink>=2
    assert contracts.verified_local_e5_snapshot().weight_digest==hashes["model.safetensors"][1]


def test_source_changed_during_loader_is_never_persisted(tmp_path,monkeypatch):
    root,_,_=_cached_fixture(tmp_path,monkeypatch)
    class OV:
        config=types.SimpleNamespace(max_position_embeddings=512)
        def reshape(self,*args):pass
        def compile(self):pass
    class ST:
        max_seq_length=512
        def __init__(self,name,**kwargs):
            assert name==str(root); self.auto_model=OV()
            (root/"modules.json").write_bytes(b"changed")
        def __getitem__(self,_):return types.SimpleNamespace(auto_model=self.auto_model)
    st=types.ModuleType("sentence_transformers");st.SentenceTransformer=ST
    monkeypatch.setitem(sys.modules,"sentence_transformers",st)
    monkeypatch.setattr(module,"openvino_device_candidates",lambda *_:["NPU"])
    monkeypatch.setattr(module,"_persist_openvino_export",lambda *_:pytest.fail("changed source must never create a reusable IR"))
    model=EmbeddingModel({"server":{"state_dir":str(tmp_path/"state")},"models":{"embedding":contracts._E5_MODEL,"embedding_revision":contracts._E5_REVISION,"embedding_backend":"openvino","embedding_device":"NPU","allow_hf_downloads":False},"openvino":{"cpu_fallback":False},"features":{"rag":True},"cache":{"embeddings":False}})
    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError
    with pytest.raises(AuxiliaryAdmissionError) as error:
        model._load_candidate(0)
    assert error.value.result()["error_code"]=="embedding_model_identity_invalid" and model._model is None



def _cuda_cfg(tmp_path,hashes):
    return {"server":{"state_dir":str(tmp_path/"state")},"models":{"embedding":contracts._E5_MODEL,
        "embedding_revision":contracts._E5_REVISION,"embedding_digest":hashes["model.safetensors"][1],
        "embedding_backend":"sentence-transformers","embedding_device":"cuda:0","embedding_dimension":384,
        "embedding_normalized":True,"allow_hf_downloads":False,"embedding_precision_contract":contracts._E5_CUDA_PRECISION},
        "cpu_retrieval":{"embedding_max_seq_length":512,"embedding_trust_remote_code":False},"cache":{"embeddings":False}}


def test_exact_cuda_loader_uses_verified_absolute_source_and_logical_prefix_space(tmp_path,monkeypatch):
    root,hashes,calls=_cached_fixture(tmp_path,monkeypatch)
    from local_ai_hub import owned_model
    loaded=[]
    class Worker:
        model_name=str(root)
        max_seq_length=512
        config=types.SimpleNamespace(_commit_hash=None)
        prompts={"query":"incorrect default"};default_prompt_name="query"
        cuda_precision_contract=contracts._E5_CUDA_PRECISION;cuda_device="cuda:0"
        def __init__(self,kind,name,kwargs,**options):
            loaded.append((kind,name,kwargs,options));assert options["source_current"]() is True
        def close(self):pass
    monkeypatch.setattr(owned_model,"OwnedNLPModel",Worker)
    monkeypatch.setattr(module,"load_model",lambda *_a,**kw:kw["factory"]())
    model=EmbeddingModel(_cuda_cfg(tmp_path,hashes))
    assert contracts.local_e5_weight_bytes()==hashes["model.safetensors"][0]
    assert model._load_candidate(0) is True
    assert len(loaded)==1 and loaded[0][1]==str(root)
    assert loaded[0][2]=={"device":"cuda:0","trust_remote_code":False}
    assert loaded[0][3]["cuda_precision_contract"]==contracts._E5_CUDA_PRECISION and loaded[0][3]["allow_downloads"] is False
    assert model._loaded_model_name==contracts._E5_MODEL and model._embedding_prompt(query=True)=="query: " and model._embedding_prompt(query=False)=="passage: "
    identity="sentence-transformers:cuda:0:"+contracts._E5_MODEL
    assert model._model_provenance(identity)=={"revision":contracts._E5_REVISION,"digest":hashes["model.safetensors"][1]}
    exact=model.embedding_space_id(identity,dimension=384)
    original=_cuda_cfg(tmp_path,hashes);original["models"].pop("embedding_precision_contract")
    old=EmbeddingModel(original);old._record_model_provenance(identity,revision=contracts._E5_REVISION,digest=hashes["model.safetensors"][1])
    assert old.embedding_space_id(identity,dimension=384)!=exact
    assert model._embedding_cache_key(identity,True,"probe",dimension=384)!=old._embedding_cache_key(identity,True,"probe",dimension=384)
    # The owned worker's idle restart uses the original verified source observation.
    (root/"modules.json").write_bytes(b"new source")
    assert loaded[0][3]["source_current"]() is False
    assert len(calls)==2


def test_exact_cuda_source_or_physical_receipt_failure_never_falls_back(tmp_path,monkeypatch):
    root,hashes,calls=_cached_fixture(tmp_path,monkeypatch)
    from local_ai_hub import owned_model
    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError
    monkeypatch.setattr(module,"load_model",lambda *_a,**kw:kw["factory"]())
    calls_worker=[]
    class WrongWorker:
        model_name=str(root);cuda_precision_contract=contracts._E5_CUDA_PRECISION;cuda_device="cuda:1"
        config=types.SimpleNamespace(_commit_hash=None)
        def __init__(self,*_a,**_kw):calls_worker.append("start")
        def close(self):calls_worker.append("close")
    monkeypatch.setattr(owned_model,"OwnedNLPModel",WrongWorker)
    model=EmbeddingModel(_cuda_cfg(tmp_path,hashes))
    with pytest.raises(AuxiliaryAdmissionError) as err:model._ensure_st_model()
    assert err.value.result()["error_code"]=="embedding_model_identity_invalid" and model._model is None
    assert calls_worker==["start","close"]
    (root/"model.safetensors").unlink()
    another=EmbeddingModel(_cuda_cfg(tmp_path,hashes))
    with pytest.raises(AuxiliaryAdmissionError):another._ensure_st_model()
    assert calls_worker==["start","close"] and another._model is None

def test_e5_verified_snapshot_is_reused_per_hub_process(tmp_path,monkeypatch):
    from local_ai_hub import model_file_identity as identity

    root,hashes,_=_cached_fixture(tmp_path,monkeypatch)
    monkeypatch.setattr(identity,"MODEL_VERIFICATION_CACHE",identity.ProcessModelVerificationCache())
    actual=contracts._verify_local_e5_snapshot
    calls=[]
    def observed(*args,**kw):
        calls.append(True)
        return actual(*args,**kw)
    monkeypatch.setattr(contracts,"_verify_local_e5_snapshot",observed)
    first=contracts.verified_local_e5_snapshot()
    second=contracts.verified_local_e5_snapshot()
    assert second is first and len(calls)==1 and first.still_matches()
    monkeypatch.setattr(identity,"MODEL_VERIFICATION_CACHE",identity.ProcessModelVerificationCache())
    assert contracts.verified_local_e5_snapshot().weight_digest==hashes["model.safetensors"][1]
    assert len(calls)==2
    weight=root/"model.safetensors";weight.write_bytes(b"X"*weight.stat().st_size)
    with pytest.raises(ValueError,match="SHA-256 mismatch"):
        contracts.verified_local_e5_snapshot()
    assert len(calls)==3

def test_e5_source_same_size_restored_mtime_invalidates_cached_proof(tmp_path,monkeypatch):
    import os
    from local_ai_hub import model_file_identity as identity

    root,_,_=_cached_fixture(tmp_path,monkeypatch)
    monkeypatch.setattr(identity,"MODEL_VERIFICATION_CACHE",identity.ProcessModelVerificationCache())
    prior=contracts.verified_local_e5_snapshot()
    weight=root/"model.safetensors";old=weight.stat()
    weight.write_bytes(b"X"*old.st_size)
    os.utime(weight,ns=(old.st_atime_ns,old.st_mtime_ns))
    assert not prior.still_matches()
    with pytest.raises(ValueError,match="SHA-256 mismatch"):
        contracts.verified_local_e5_snapshot()
