"""Portable actual lease store + SingleFlight; no model or hardware."""
import threading
import pytest
from local_ai_hub.cache import SingleFlightGroup
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore

def fixture(tmp_path, monkeypatch):
    model=EmbeddingModel.__new__(EmbeddingModel)
    model.config={"models":{"embedding":"test"}}
    model.model_name="test"
    model.backend="sentence-transformers"
    model.device="cuda"
    model.active_backend=None
    model.active_device=None
    model._model=None
    model._st_candidates=None
    model._st_candidate_index=-1
    model.cache_enabled=False
    model._execution_local=threading.local()
    model.flight_group=SingleFlightGroup(shards=1, default_timeout_seconds=2)
    model._candidate_specs=lambda: [("sentence-transformers","cuda")]
    model._encode_request_key=lambda *_: "same"
    store=ExternalGpuReservationStore(tmp_path/"gpu")
    model._gpu_reservation_store=store
    def claim():
        lease=store.acquire_capacity_lease(owner=f"auxiliary-share:embedding:{threading.get_ident()}",
          requested_bytes=100,total_bytes=1000,available_bytes=900,require_unreserved=True)
        assert lease
        return f"capacity:{lease['lease_id']}:{lease['owner']}", lease["generation"]
    model._claim_embedding_gpu=claim
    return model,store

def test_waiter_timeout_releases_only_its_unstarted_lease(tmp_path,monkeypatch):
    model,store=fixture(tmp_path,monkeypatch)
    entered, finish=threading.Event(),threading.Event()
    calls=[]
    def compute(*a,**kw):
        calls.append(True)
        entered.set()
        assert finish.wait(3)
        return {"success":True,"embeddings":[[1.,2.]]}
    model._encode_uncached=compute
    result=[]
    owner=threading.Thread(target=lambda:result.append(model._encode_owned_impl(["hello"])))
    owner.start()
    try:
        assert entered.wait(1)
        owner_ids=[row["lease_id"] for row in store.capacity_snapshot()["leases"]]
        assert len(owner_ids)==1
        with pytest.raises(TimeoutError):
            model._encode_owned_impl(["hello"],wait_timeout_seconds=.03)
        assert [row["lease_id"] for row in store.capacity_snapshot()["leases"]]==owner_ids
        assert calls==[True]
    finally:
        finish.set();owner.join(3)
    assert result[0]["success"]
    assert store.capacity_snapshot() is None or store.capacity_snapshot()["leases"]==[]

def test_owned_uncertain_response_keeps_lease_without_owned_drain(tmp_path,monkeypatch):
    model,store=fixture(tmp_path,monkeypatch)
    model._encode_uncached=lambda *a,**kw: {"success":False,"outcome_unknown":True}
    result=model._encode_owned_impl(["hello"])
    assert result["outcome_unknown"]
    assert len(store.capacity_snapshot()["leases"])==1

def test_owned_terminal_response_releases_lease(tmp_path,monkeypatch):
    model,store=fixture(tmp_path,monkeypatch)
    model._encode_uncached=lambda *a,**kw: {"success":True,"embeddings":[[1.,2.]]}
    assert model._encode_owned_impl(["hello"])["success"]
    assert store.capacity_snapshot() is None or store.capacity_snapshot()["leases"]==[]

def test_coalesced_uncertain_result_keeps_only_physical_owner(tmp_path,monkeypatch):
    model,store=fixture(tmp_path,monkeypatch)
    entered, finish=threading.Event(),threading.Event()
    calls=[]
    def compute(*a,**kw):
        calls.append(True)
        entered.set()
        assert finish.wait(3)
        return {"success":False,"outcome_unknown":True}
    model._encode_uncached=compute
    result=[]
    owner=threading.Thread(target=lambda:result.append(model._encode_owned_impl(["hello"])))
    waiter=threading.Thread(target=lambda:result.append(model._encode_owned_impl(["hello"])))
    owner.start()
    try:
        assert entered.wait(1)
        owner_ids=[row["lease_id"] for row in store.capacity_snapshot()["leases"]]
        waiter.start()
        import time
        until=time.monotonic()+1
        while model.flight_group.coalesced_calls != 1 and time.monotonic()<until:
            time.sleep(.005)
        assert model.flight_group.coalesced_calls == 1
        assert len(store.capacity_snapshot()["leases"])==2
    finally:
        finish.set(); owner.join(3); waiter.join(3)
    assert len(result)==2 and all(r["outcome_unknown"] for r in result)
    assert calls==[True]
    assert [row["lease_id"] for row in store.capacity_snapshot()["leases"]]==owner_ids
