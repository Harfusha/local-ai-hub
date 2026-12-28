"""Actual local snapshot identity and embedding load with synthetic files/models."""
import os
import sys
import types
from pathlib import Path

import pytest

from local_ai_hub import model_file_identity as identity
from local_ai_hub import embeddings as embeddings_module
from local_ai_hub.embeddings import EmbeddingModel

@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(identity,"MODEL_VERIFICATION_CACHE",identity.ProcessModelVerificationCache())

def files(tmp_path):
    root=tmp_path/"local-model";root.mkdir()
    p=root/"weights.bin";p.write_bytes(b"old-byte")
    (root/"config.json").write_text("{}")
    return root,p

def changed_same_stat(path):
    before=path.stat()
    path.write_bytes(b"new-byte")
    os.utime(path,ns=(before.st_atime_ns,before.st_mtime_ns))
    after=path.stat()
    assert (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns)==(
        before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)

def unavailable(*args,**kwargs):
    raise identity.ModelFileChangeTimeUnavailable("native change observation unavailable")


def require_test_filesystem_change_time(path):
    try:
        identity.model_file_stat_identity(path)
    except identity.ModelFileChangeTimeUnavailable:
        pytest.skip("native reliable change observation unavailable on this test filesystem")

def hash_counter(monkeypatch):
    calls=[]
    original=identity.snapshot_digest_info
    def counted(*a,**kw):
        calls.append(a[0]);return original(*a,**kw)
    monkeypatch.setattr(identity,"snapshot_digest_info",counted)
    return calls

def test_local_embedding_does_not_claim_weak_same_stat_receipt(monkeypatch,tmp_path):
    root,p=files(tmp_path)
    monkeypatch.setattr(identity,"model_file_stat_identity",unavailable)
    initial=identity.snapshot_digest_for_load(root)
    changed_same_stat(p)
    # Baseline publishes old digest and accepts the modified file by weak
    # mtime/inode/size alone. A defensible alternative is no durable digest.
    assert initial is None or not initial[1]()

def test_no_reliable_change_identity_skips_useless_full_snapshot_hash(monkeypatch,tmp_path):
    root,_=files(tmp_path)
    monkeypatch.setattr(identity,"model_file_stat_identity",unavailable)
    hashes=hash_counter(monkeypatch)
    assert identity.snapshot_digest_for_load(root) is None
    assert hashes==[]

def test_strong_normal_path_hashes_once_and_rejects_restored_mtime(monkeypatch,tmp_path):
    root,p=files(tmp_path)
    require_test_filesystem_change_time(p)
    hashes=hash_counter(monkeypatch)
    first=identity.snapshot_digest_for_load(root);assert first is not None and first[1]()
    again=identity.snapshot_digest_for_load(root);assert again is not None and again[0]==first[0] and again[1]()
    assert hashes==[root]
    changed_same_stat(p)
    assert not first[1]() and not again[1]()
    current=identity.snapshot_digest_for_load(root)
    assert current is not None and current[0]!=first[0] and current[1]()
    assert hashes==[root,root]

def test_loss_of_reliable_change_time_does_not_reuse_warm_digest(monkeypatch,tmp_path):
    root,p=files(tmp_path)
    require_test_filesystem_change_time(p)
    hashes=hash_counter(monkeypatch)
    original=identity.model_file_stat_identity
    first=identity.snapshot_digest_for_load(root);assert first is not None and hashes==[root]
    monkeypatch.setattr(identity,"model_file_stat_identity",unavailable)
    assert not first[1]()
    assert identity.snapshot_digest_for_load(root) is None and hashes==[root]
    monkeypatch.setattr(identity,"model_file_stat_identity",original)
    current=identity.snapshot_digest_for_load(root);assert current is not None and current[0]==first[0]
    assert hashes==[root,root]

def test_existing_explicit_full_postcheck_fallback_for_reranker_is_unchanged(monkeypatch,tmp_path):
    root,p=files(tmp_path)
    monkeypatch.setattr(identity,"model_file_stat_identity",unavailable)
    hashes=hash_counter(monkeypatch)
    verified=identity.snapshot_digest_info_for_load(root,full_postcheck_if_unavailable=True)
    assert verified is not None and hashes==[root]
    assert verified[1]() and hashes==[root,root]
    changed_same_stat(p)
    assert not verified[1]() and hashes==[root,root,root]

@pytest.mark.parametrize("strong,change",[(False,False),(False,True),(True,False),(True,True)])
def test_actual_local_embedding_loaded_provenance_and_cache_scope(monkeypatch,tmp_path,strong,change):
    root,p=files(tmp_path)
    if strong: require_test_filesystem_change_time(p)
    else: monkeypatch.setattr(identity,"model_file_stat_identity",unavailable)
    hashes=hash_counter(monkeypatch);loads=[]
    fake=types.ModuleType("sentence_transformers")
    def constructor(name,**kwargs):
        assert Path(name)==root and kwargs["local_files_only"] is True
        loads.append(name)
        if change:changed_same_stat(p)
        return types.SimpleNamespace(max_seq_length=512)
    fake.SentenceTransformer=constructor
    monkeypatch.setitem(sys.modules,"sentence_transformers",fake)
    monkeypatch.setattr(embeddings_module,"_limit_embedding_cpu_threads",lambda *a,**kw:None)
    model=EmbeddingModel({"models":{"embedding":str(root),"embedding_backend":"sentence-transformers",
                                    "embedding_device":"cpu","allow_hf_downloads":False},
                        "server":{"state_dir":str(tmp_path/"state")},"cache":{"embeddings":True}})
    monkeypatch.setattr(model,"_candidate_specs",lambda **kw:[("sentence-transformers","cpu")])
    assert model._load_candidate(0),model._load_error
    assert len(loads)==1
    key=f"sentence-transformers:cpu:{root}"
    provenance,epoch=model._embedding_cache_provenance(key)
    if strong and not change:
        assert isinstance(provenance["digest"],str) and len(provenance["digest"])==64 and epoch is None
        assert hashes==[root]
    else:
        assert provenance["digest"] is None and provenance["revision"] is None
        assert isinstance(epoch,str) and epoch
        assert hashes==([root] if strong else [])
