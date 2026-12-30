"""Request-local embedding cache read space, exact key and ownership regression."""
import threading

import pytest

from local_ai_hub import embeddings as module
from local_ai_hub.cache import stable_hash
from local_ai_hub.embedding_contracts import _E5_MODEL, _E5_REVISION, _E5_CUDA_PRECISION, _E5_SOURCE_FILES
from local_ai_hub.npu_static_shapes import BUCKET_PROTOCOL, sequence_buckets_enabled
from test_embedding_instance_identity import FakeModel, model_for


def _legacy_key(model, identity, query, text, *, dimension=None):
    """Previous source key schema, independent of the new space split."""
    provider,_,remainder=identity.partition(":")
    model_name=remainder.partition(":")[2] if provider in {"sentence-transformers","openvino"} else remainder
    provenance,epoch=model._embedding_cache_provenance(identity)
    space={"identity":identity,"provider":identity.split(":",1)[0],"model":model_name,
           "digest":provenance.get("digest"),"revision":provenance.get("revision"),
           "dimension":dimension if dimension is not None else model._dimension_for_identity(identity),
           "normalized":model._embedding_normalized(identity)}
    protocol=model._embedding_input_protocol(identity)
    if protocol is not None: space["input_protocol"]=protocol
    if precision:=model._embedding_precision_protocol(identity):
        space["precision_contract"]=precision
    if sequence_buckets_enabled(model.config,provider,remainder.partition(":")[0],role="embedding"):
        space["npu_static_sequence_protocol"]=BUCKET_PROTOCOL
    if epoch is not None: space["instance_epoch"]=epoch
    return stable_hash({"space":stable_hash(space),"query":query,"text":text,
                        "qualification":getattr(model._execution_local,"qualification_id","") if text else ""})


@pytest.mark.parametrize("kind",["pinned-local","private-local","ollama","npu-bucket","e5-cuda"])
def test_split_space_keys_keep_exact_legacy_digest_protocol_and_qualification(tmp_path,kind):
    model=model_for(tmp_path,1.0, None if kind=="private-local" else "a"*40)
    identity="sentence-transformers:cpu:unit-model"
    if kind=="ollama":
        model._ollama_model_name="unit-ollama"
        identity="ollama:unit-ollama"
        model._record_ollama_embedding_digest("b"*64)
    elif kind=="npu-bucket":
        identity="openvino:NPU.0:unit-model"
        model.config["openvino"]={"cache_dir":str(tmp_path/"ov"),"npu_embedding_sequence_buckets":True}
        model._record_model_provenance(identity,model=model._model)
    elif kind=="e5-cuda":
        model.model_name=model._loaded_model_name=_E5_MODEL
        model.device="cuda:0"
        identity=f"sentence-transformers:cuda:0:{_E5_MODEL}"
        model.config["models"].update({"embedding":_E5_MODEL,"embedding_backend":"sentence-transformers",
            "embedding_device":"cuda:0","embedding_revision":_E5_REVISION,
            "embedding_digest":_E5_SOURCE_FILES["model.safetensors"][1],
            "embedding_precision_contract":_E5_CUDA_PRECISION,"embedding_dimension":384,
            "embedding_normalized":True,"allow_hf_downloads":False})
        model.config["cpu_retrieval"]={"embedding_max_seq_length":512,"embedding_trust_remote_code":False}
        model._record_model_provenance(identity,model=model._model,revision=_E5_REVISION,
                                      digest=_E5_SOURCE_FILES["model.safetensors"][1])
    dimension=384 if kind=="e5-cuda" else 2
    model._remember_dimension(identity,dimension,persist=False)
    for qualification in ("","scope-A","scope-B"):
        model._execution_local.qualification_id=qualification
        for query in (False,True):
            for text in ("","čtyři 🚀\r\n\x00\\\"","ordinary"):
                expected=_legacy_key(model,identity,query,text)
                assert model._embedding_cache_key(identity,query,text)==expected
                space,observed_dimension=model._embedding_cache_space(identity)
                assert observed_dimension==dimension
                assert model._embedding_key_for_space(space,query,text)==expected
                assert model._embedding_cache_key(identity,query,text,dimension=dimension)==_legacy_key(
                    model,identity,query,text,dimension=dimension)


@pytest.mark.parametrize("revision",["a"*40,None])
@pytest.mark.parametrize("query",[False,True])
def test_actual_warm_multi_item_batch_reduces_metadata_hashes_preserving_vectors(tmp_path,monkeypatch,revision,query):
    model=model_for(tmp_path,1.0,revision)
    texts=[f"synthetic document {i}" for i in range(64)]
    cold=model.encode(texts,query=query)
    assert cold["success"] and cold["computed"]==64
    calls=model._model.calls
    counts={"provenance":0,"dimension":0,"hash":0}
    original_provenance=model._embedding_cache_provenance
    original_dimension=model._dimension_for_identity
    original_hash=module.stable_hash
    def provenance(*a,**kw):
        counts["provenance"]+=1
        return original_provenance(*a,**kw)
    def dimension(*a,**kw):
        counts["dimension"]+=1
        return original_dimension(*a,**kw)
    def counted_hash(*a,**kw):
        counts["hash"]+=1
        return original_hash(*a,**kw)
    monkeypatch.setattr(model,"_embedding_cache_provenance",provenance)
    monkeypatch.setattr(model,"_dimension_for_identity",dimension)
    monkeypatch.setattr(module,"stable_hash",counted_hash)
    warm=model.encode(texts,query=query)
    assert warm["success"] and warm["cache_hits"]==64 and warm["computed"]==0
    assert warm["embeddings"]==cold["embeddings"] and warm["embedding_space_id"]==cold["embedding_space_id"]
    assert model._model.calls==calls
    assert counts["provenance"]<40 and counts["dimension"]<20 and counts["hash"]<96


def _cached_npu(tmp_path):
    model=model_for(tmp_path,1.0,"a"*40)
    model.backend=model.active_backend="openvino"
    model.device=model.active_device="NPU.0"
    identity="openvino:NPU.0:unit-model"
    model._active_cache_identity=identity
    model.config["openvino"]={"cache_dir":str(tmp_path/"ov"),"npu_embedding_sequence_buckets":False}
    model._record_model_provenance(identity,model=model._model)
    model._remember_dimension(identity,2,persist=False)
    model._selected_st_candidate_index=lambda *a,**kw:None
    texts=["one","two"]
    keys=[model._embedding_cache_key(identity,False,text) for text in texts]
    model.cache.set_many({key:{"identity":identity,"dimension":2,"vector":[1.0,1.0]} for key in keys})
    return model,identity,texts,keys


def _must_reject(result):
    assert isinstance(result,dict) and result["success"] is False
    assert result["error_code"]=="embedding_model_changed" and result["retryable"] is True
    assert "embeddings" not in result


def test_same_generation_bucket_space_change_during_cache_lookup_fails_closed(tmp_path,monkeypatch):
    model,identity,texts,_=_cached_npu(tmp_path)
    generation=model._embedding_load_generation(identity)
    original=model.cache.get_many
    def drift(keys):
        result=original(keys)
        model.config["openvino"]["npu_embedding_sequence_buckets"]=True
        return result
    monkeypatch.setattr(model.cache,"get_many",drift)
    _must_reject(model._encode_uncached(texts,cache_only=True))
    assert model._embedding_load_generation(identity)==generation
    assert model._model.calls==0


def test_same_generation_bucket_space_change_after_vector_read_fails_before_return(tmp_path,monkeypatch):
    model,identity,texts,_=_cached_npu(tmp_path)
    generation=model._embedding_load_generation(identity)
    original=model._valid_cached_vector
    def drift(*a,**kw):
        result=original(*a,**kw)
        model.config["openvino"]["npu_embedding_sequence_buckets"]=True
        return result
    monkeypatch.setattr(model,"_valid_cached_vector",drift)
    _must_reject(model._encode_uncached(texts,cache_only=True))
    assert model._embedding_load_generation(identity)==generation
    assert model._model.calls==0


def test_same_generation_change_while_resolving_result_identity_fails_closed(tmp_path,monkeypatch):
    model,identity,texts,_=_cached_npu(tmp_path)
    original=model.embedding_space_id
    def drift(*a,**kw):
        result=original(*a,**kw)
        model.config["openvino"]["npu_embedding_sequence_buckets"]=True
        return result
    monkeypatch.setattr(model,"embedding_space_id",drift)
    _must_reject(model._encode_uncached(texts,cache_only=True))
    assert model._model.calls==0


def test_reload_from_concurrent_owner_during_batch_cache_read_fails_closed(tmp_path,monkeypatch):
    model=model_for(tmp_path,1.0,"a"*40)
    identity="sentence-transformers:cpu:unit-model"
    assert model.encode(["one","two"])["success"]
    old=model._model
    old_calls=old.calls
    original=model.cache.get_many
    read=threading.Event()
    updated=threading.Event()
    def owner():
        assert read.wait(2)
        model._model=FakeModel(2.0,"b"*40)
        model._record_model_provenance(identity,model=model._model)
        updated.set()
    thread=threading.Thread(target=owner);thread.start()
    def interleave(keys):
        value=original(keys)
        read.set()
        assert updated.wait(2)
        return value
    monkeypatch.setattr(model.cache,"get_many",interleave)
    try:_must_reject(model._encode_uncached(["one","two"],cache_only=True))
    finally:thread.join(2)
    assert not thread.is_alive() and old.calls==old_calls and model._model.calls==0


def test_generation_change_while_building_keys_refuses_before_cache_read(tmp_path,monkeypatch):
    model=model_for(tmp_path,1.0,"a"*40)
    identity="sentence-transformers:cpu:unit-model"
    assert model.encode(["one","two"])["success"]
    original=model._embedding_key_for_space
    fired=[]
    def drift(*a,**kw):
        key=original(*a,**kw)
        if not fired:
            fired.append(True)
            model._model=FakeModel(2.0,"b"*40)
            model._record_model_provenance(identity,model=model._model)
        return key
    monkeypatch.setattr(model,"_embedding_key_for_space",drift)
    monkeypatch.setattr(model.cache,"get_many",lambda *_:pytest.fail("stale key batch reached cache"))
    _must_reject(model._encode_uncached(["one","two"],cache_only=True))
    assert model._model.calls==0


def test_mixed_hit_and_new_vector_preserve_existing_write_key_and_model_calls(tmp_path):
    model=model_for(tmp_path,1.0,"a"*40)
    identity="sentence-transformers:cpu:unit-model"
    old=model.encode(["one","two"])
    assert old["success"] and old["computed"]==2
    calls=model._model.calls
    response=model.encode(["one","new","two","new"])
    assert response["success"] and response["cache_hits"]==2 and response["computed"]==1
    assert response["batch_deduplicated"]==1 and response["embedding_space_id"]==old["embedding_space_id"]
    assert model._model.calls==calls+1
    assert model.cache.get(_legacy_key(model,identity,False,"new"))["vector"]==[1.0,1.0]
    assert response["embeddings"]==[[1.0,1.0]]*4


def test_unknown_dimension_keeps_individual_read_key_path(tmp_path,monkeypatch):
    model=model_for(tmp_path,1.0,"a"*40)
    identity="sentence-transformers:cpu:unit-model"
    model._active_cache_identity=identity
    monkeypatch.setattr(model,"_dimension_for_identity",lambda *_:None)
    original=model._embedding_cache_key
    calls=[]
    def individual(*a,**kw):
        calls.append(a)
        return original(*a,**kw)
    monkeypatch.setattr(model,"_embedding_cache_key",individual)
    assert model._encode_uncached(["one","two"],cache_only=True) is None
    assert len(calls)==2 and model._model.calls==0


def test_nonempty_qualification_keeps_existing_individual_read_namespace(tmp_path,monkeypatch):
    model=model_for(tmp_path,1.0,"a"*40)
    model._execution_local.qualification_id="explicit-review"
    texts=["one","two"]
    cold=model.encode(texts)
    assert cold["success"] and cold["computed"]==2
    original=model._embedding_cache_key
    calls=[]
    def individual(*a,**kw):
        calls.append(a)
        return original(*a,**kw)
    monkeypatch.setattr(model,"_embedding_cache_key",individual)
    warm=model._encode_uncached(texts,cache_only=True)
    assert warm["success"] and warm["cache_hits"]==2 and warm["embeddings"]==cold["embeddings"]
    # Two vector keys plus the output-space key, same old namespace.
    assert sum(1 for a in calls if a[2] in texts)==2


def test_pinned_or_qualified_snapshot_keeps_individual_read_key_path(tmp_path,monkeypatch):
    model=model_for(tmp_path,1.0,"a"*40)
    texts=["one","two"]
    cold=model.encode(texts)
    assert cold["success"]
    model._execution_local.qualified_pin_digest="b"*64
    original=model._embedding_cache_key
    calls=[]
    def individual(*a,**kw):
        calls.append(a)
        return original(*a,**kw)
    monkeypatch.setattr(model,"_embedding_cache_key",individual)
    warm=model._encode_uncached(texts,cache_only=True)
    assert warm["success"] and warm["cache_hits"]==2
    assert sum(1 for a in calls if a[2] in texts)==2


def test_qualification_change_during_ordinary_batch_lookup_fails_closed(tmp_path,monkeypatch):
    model=model_for(tmp_path,1.0,"a"*40)
    texts=["one","two"]
    assert model.encode(texts)["success"]
    original=model.cache.get_many
    def drift(keys):
        result=original(keys)
        model._execution_local.qualification_id="changed"
        return result
    monkeypatch.setattr(model.cache,"get_many",drift)
    _must_reject(model._encode_uncached(texts,cache_only=True))


def test_same_generation_drift_in_final_result_metadata_fails_closed(tmp_path,monkeypatch):
    import sys
    model,identity,texts,_=_cached_npu(tmp_path)
    original=model._embedding_precision_protocol
    fired=[]
    def drift(observed_identity):
        value=original(observed_identity)
        if sys._getframe(1).f_code.co_name=="_encode_uncached":
            fired.append(True)
            model.config["openvino"]["npu_embedding_sequence_buckets"]=True
        return value
    monkeypatch.setattr(model,"_embedding_precision_protocol",drift)
    _must_reject(model._encode_uncached(texts,cache_only=True))
    assert fired==[True] and model._model.calls==0


def _count_input_normalization(model, texts, **kwargs):
    import sys

    # Count actual str.replace calls from the cache reducer, excluding native
    # encoding/identity helpers. Only exact input objects are counted.
    target = model._encode_uncached.__code__
    input_ids = {id(text) for text in texts}
    normalizations = 0

    def profile(frame, event, arg):
        nonlocal normalizations
        if (event == "c_call" and frame.f_code is target
                and getattr(arg, "__name__", "") == "replace"
                and id(getattr(arg, "__self__", None)) in input_ids):
            normalizations += 1

    previous = sys.getprofile()
    sys.setprofile(profile)
    try:
        result = model._encode_uncached(texts, **kwargs)
    finally:
        sys.setprofile(previous)
    return result, normalizations


@pytest.mark.parametrize("query", [False, True])
def test_cached_crlf_input_is_normalized_once_per_position(tmp_path, query):
    model = model_for(tmp_path, 1.0, "a" * 40)
    texts = [f"žluťoučký {i}\r\n" + "synthetic text\r\n" * 96 for i in range(64)]
    cold = model.encode(texts, query=query)
    assert cold["success"] and cold["computed"] == len(texts)
    calls = model._model.calls
    warm, count = _count_input_normalization(model, texts, query=query, cache_only=True)
    assert warm["success"] and warm["cache_hits"] == len(texts)
    assert warm["computed"] == 0 and model._model.calls == calls
    assert warm["embeddings"] == cold["embeddings"]
    assert warm["embedding_space_id"] == cold["embedding_space_id"]
    assert count == len(texts)

    new = "nový\r\nvector"
    mixed_texts = [texts[0], new, texts[1], new]
    mixed, count = _count_input_normalization(model, mixed_texts, query=query)
    assert mixed["success"] and mixed["cache_hits"] == 2 and mixed["computed"] == 1
    assert mixed["batch_deduplicated"] == 1
    assert mixed["embeddings"] == [[1.0, 1.0]] * 4
    assert mixed["embedding_space_id"] == cold["embedding_space_id"]
    assert count == len(mixed_texts) + 1  # One real cache write for the new text.


def test_uncached_input_keeps_existing_deduplication(tmp_path):
    model = model_for(tmp_path, 1.0, "a" * 40)
    model.cache_enabled = False
    texts = ["alpha\r\nβ", "gamma", "alpha\r\nβ"]
    result, count = _count_input_normalization(model, texts)
    assert result["success"] and result["cache_hits"] == 0
    assert result["computed"] == 2 and result["batch_deduplicated"] == 1
    assert result["embeddings"] == [[1.0, 1.0]] * 3
    assert count == len(texts)
