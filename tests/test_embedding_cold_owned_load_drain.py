"""Actual cold embedding load and real capacity store, no physical runtime."""
from contextlib import nullcontext
import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub import embeddings as module, gpu_sharing, owned_model
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore


class FailedWorker:
    owned_process=True

    def __init__(self):
        self.cleanup_event=threading.Event()
        self.can_close=threading.Event()
        self.close_calls=0

    def close(self):
        self.close_calls+=1
        if not self.can_close.is_set():
            raise RuntimeError("model process cleanup unconfirmed")
        self.cleanup_event.set()


def wait_for(predicate):
    until=time.monotonic()+3
    while time.monotonic()<until:
        if predicate(): return
        time.sleep(.01)
    assert predicate()


def fixture(tmp_path,monkeypatch):
    m=module.EmbeddingModel({
        "server":{"state_dir":str(tmp_path)},
        "models":{"embedding":"fixture/embedding","embedding_backend":"sentence-transformers","embedding_device":"cuda",
                  "allow_hf_downloads":False},
    })
    m._embedding_gpu_gate=SimpleNamespace(slot=lambda *_a,**_k:nullcontext())
    monkeypatch.setattr(m,"_candidate_specs",lambda **_kw:[("sentence-transformers","cuda")])
    monkeypatch.setattr(module,"_limit_embedding_cpu_threads",lambda *_a:None)
    monkeypatch.setattr(gpu_sharing,"ordinary_cuda_route_matches",lambda kind,backend,device: (kind,backend,device)==("embedding","sentence-transformers","cuda"))
    store=ExternalGpuReservationStore(tmp_path/"gpu")
    m._gpu_reservation_store=store
    claims=[]
    def claim():
        lease=store.acquire_capacity_lease(
            owner=f"auxiliary-share:embedding:{threading.get_ident()}", requested_bytes=100,
            total_bytes=1000,available_bytes=900,require_unreserved=True)
        assert lease
        claims.append(lease["lease_id"])
        return f"capacity:{lease['lease_id']}:{lease['owner']}",lease["generation"]
    monkeypatch.setattr(m,"_claim_embedding_gpu",claim)
    def live():
        return [r["lease_id"] for r in (store.capacity_snapshot() or {}).get("leases",[])]
    return m,store,claims,live


def test_cold_failed_owned_constructor_retains_lease_and_shared_key_until_cleanup(tmp_path,monkeypatch):
    m,store,claims,live=fixture(tmp_path,monkeypatch)
    worker=FailedWorker()
    calls=[]
    def load(*_a,**_kw):
        calls.append(True)
        raise owned_model.ModelLoadCleanupUnconfirmed(worker)
    monkeypatch.setattr(module,"load_model",load)
    try:
        result=m._load_model_for_request(2)
        print({"result":result,"claims":len(claims),"live":len(live()),"failed":getattr(m,"_failed_owned_load",False)})
        assert result["success"] is False
        assert m._model is worker and m._failed_owned_load
        assert len(claims)==1 and live()==claims and calls==[True]
        assert result["outcome_unknown"] and result["cleanup_unconfirmed"] and not result["retryable"]
        repeat=m._load_model_for_request(2)
        assert repeat["outcome_unknown"] and repeat["cleanup_unconfirmed"]
        assert calls==[True] and live()==claims
    finally:
        worker.can_close.set()
    wait_for(lambda:not live())
    assert worker.cleanup_event.is_set() and m._model is None


def test_completed_failed_cold_constructor_releases_capacity(tmp_path,monkeypatch):
    m,store,claims,live=fixture(tmp_path,monkeypatch)
    calls=[]
    def load(*_a,**_kw):
        calls.append(True)
        raise RuntimeError("synthetic confirmed constructor failure")
    monkeypatch.setattr(module,"load_model",load)
    result=m._load_model_for_request(2)
    assert result["success"] is False and calls==[True] and len(claims)==1
    assert not result.get("outcome_unknown") and not live() and m._model is None


@pytest.mark.parametrize("detached",["replacement","absent"])
def test_failed_owner_cleanup_does_not_close_replacement_or_trust_absence(tmp_path,monkeypatch,detached):
    m,store,claims,live=fixture(tmp_path,monkeypatch)
    failed=FailedWorker()
    replacement=FailedWorker()
    replacement.can_close.set()
    replacement.cleanup_event.set()
    def load(*_a,**_k):
        raise owned_model.ModelLoadCleanupUnconfirmed(failed)
    monkeypatch.setattr(module,"load_model",load)
    try:
        result=m._load_model_for_request(2)
        assert result["outcome_unknown"] and live()==claims and len(claims)==1
        with m._encoder_lock:
            m._model=replacement if detached=="replacement" else None
            m._failed_owned_load=False
        time.sleep(.05)
        assert live()==claims and replacement.close_calls==0
    finally:
        failed.can_close.set()
    wait_for(lambda:not live())
    assert failed.cleanup_event.is_set()
    assert replacement.close_calls==0
    assert m._model is (replacement if detached=="replacement" else None)


def test_successful_cold_constructor_releases_admission_not_model(tmp_path,monkeypatch):
    m,store,claims,live=fixture(tmp_path,monkeypatch)
    worker=SimpleNamespace(config=SimpleNamespace(_commit_hash="a"*40),owned_process=False)
    calls=[]
    def load(*_a,**_kw):
        calls.append(True)
        return worker
    monkeypatch.setattr(module,"load_model",load)
    result=m._load_model_for_request(2)
    assert result["success"] is True and calls==[True]
    assert m._model is worker and m.active_device=="cuda"
    assert len(claims)==1 and not live()
