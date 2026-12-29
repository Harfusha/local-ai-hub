"""Actual embedding dispatch and real GPU lease storage; only fake model I/O."""
import threading
import time
from contextlib import nullcontext
from types import SimpleNamespace
import pytest
from local_ai_hub.cache import SingleFlightGroup
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore

class Broken:
    prompts={}
    owned_process=True
    def __init__(self):
        self.cleanup_event=threading.Event()
    def encode(self,*a,**kw):
        raise RuntimeError("model process cleanup unconfirmed")

class Cpu:
    prompts={}
    def encode(self,*a,**kw):
        return [[.6,.8]]

def fixture(tmp_path,monkeypatch,old):
    m=EmbeddingModel.__new__(EmbeddingModel)
    m.config={"models":{"embedding":"test"}}
    m.model_name=m._loaded_model_name="test"
    m.backend=m.active_backend="sentence-transformers"
    m.device=m.active_device="cuda"
    m.cache_enabled=False
    m.batch_size=32
    m._model=old
    m._st_candidates=[("sentence-transformers","cuda"),("sentence-transformers","cpu")]
    m._st_candidate_index=0
    m._candidate_specs=lambda **kw:m._st_candidates
    m.flight_group=SingleFlightGroup(shards=1,default_timeout_seconds=2)
    m._execution_local=threading.local()
    m._cpu_gate=SimpleNamespace(slot=lambda *a,**kw:nullcontext())
    m._model_provenance=lambda *a,**kw:{}
    m._embedding_load_generation=lambda *a:"test-epoch"
    m._embedding_prompt=lambda *a:""
    m._embedding_input_tokens=lambda *a,**kw:1
    m._admit_embedding_batch=lambda *a,**kw:None
    m._encode_request_key=lambda *a:"same"
    monkeypatch.setattr("local_ai_hub.embeddings.release_model",lambda *a,**kw:None)
    store=ExternalGpuReservationStore(tmp_path/"gpu")
    m._gpu_reservation_store=store
    def claim():
        lease=store.acquire_capacity_lease(owner="auxiliary-share:embedding:test",
          requested_bytes=100,total_bytes=1000,available_bytes=900,require_unreserved=True)
        assert lease
        return f"capacity:{lease['lease_id']}:{lease['owner']}", lease["generation"]
    m._claim_embedding_gpu=claim
    fallback=[]
    def load(*a,**kw):
        fallback.append(True)
        m._model=Cpu()
        m.active_backend="sentence-transformers"
        m.active_device="cpu"
        return True
    m._ensure_st_model=load
    def uncached(texts,query,priority):
        vectors,backend=m._encode_st_batch_locked(texts,query=query,priority=priority)
        return {"success":vectors is not None,"embeddings":vectors}
    m._encode_uncached=uncached
    return m,store,fallback

def wait_release(store):
    until=time.monotonic()+2
    while time.monotonic()<until:
        if not (store.capacity_snapshot() or {}).get("leases"):
            return
        time.sleep(.01)
    assert False,"GPU lease was not released after exact owned drain"

def test_unconfirmed_cleanup_blocks_fallback_and_releases_only_after_drain(tmp_path,monkeypatch):
    old=Broken()
    m,store,fallback=fixture(tmp_path,monkeypatch,old)
    result=m._encode_owned_impl(["hello"])
    assert result["success"] is False
    assert result["cleanup_unconfirmed"] and result["outcome_unknown"]
    assert fallback==[] and m._model is old
    assert len(store.capacity_snapshot()["leases"])==1
    old.cleanup_event.set()
    wait_release(store)

def test_confirmed_ordinary_backend_failure_retains_cpu_fallback(tmp_path,monkeypatch):
    class Ordinary:
        prompts={}
        def encode(self,*a,**kw): raise RuntimeError("CUDA inference failed")
    m,store,fallback=fixture(tmp_path,monkeypatch,Ordinary())
    result=m._encode_owned_impl(["hello"])
    assert result["success"] is True
    assert fallback==[True]
    assert not (store.capacity_snapshot() or {}).get("leases")

def test_unconfirmed_cleanup_does_not_bind_to_replacement_worker(tmp_path,monkeypatch):
    old=Broken()
    m,store,fallback=fixture(tmp_path,monkeypatch,old)
    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError
    original=m.flight_group.do
    replacement=Cpu()
    replacement.cleanup_event=threading.Event()
    replacement.cleanup_event.set()
    def change_after_callback(*a,**kw):
        try:
            return original(*a,**kw)
        except AuxiliaryAdmissionError:
            m._model=replacement
            raise
    m.flight_group.do=change_after_callback
    result=m._encode_owned_impl(["hello"])
    assert result["outcome_unknown"] is True
    assert fallback==[] and m._model is replacement
    time.sleep(.05)
    assert len(store.capacity_snapshot()["leases"])==1
    old.cleanup_event.set()
    wait_release(store)
