"""Real short-TTL exclusive lease witness without actual GPU/model."""
import hashlib
import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub import embeddings as module
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore


@pytest.mark.parametrize("cleanup_kind",["exact","absent","replacement"])
def test_uncertain_embedding_exclusive_fence_survives_ttl_until_exact_cleanup(tmp_path,monkeypatch,cleanup_kind):
    model=module.EmbeddingModel({
        "server":{"state_dir":str(tmp_path)},
        "models":{"embedding":"fixture/embedding","embedding_backend":"sentence-transformers","embedding_device":"cuda"},
        "cache":{"embeddings":False},
    })
    cleanup=threading.Event()
    fake=SimpleNamespace(owned_process=True)
    if cleanup_kind != "absent":fake.cleanup_event=cleanup
    replacement = SimpleNamespace(owned_process=True, cleanup_event=threading.Event())
    replacement.cleanup_event.set()
    model._model=fake
    model.active_backend,model.active_device="sentence-transformers","cuda"
    model._loaded_model_name=model.model_name
    store=ExternalGpuReservationStore(tmp_path/"gpu",ttl_seconds=.2)
    model._gpu_reservation_store=store
    owner_token=hashlib.sha256(b"synthetic-owner").hexdigest()
    rival_token=hashlib.sha256(b"synthetic-rival").hexdigest()
    claims=[]
    def claim():
        record=store.reserve(owner_token,owner="embedding:1234:5678",owner_vram_budget_bytes=1000)
        assert record and store.renew(owner_token,record["generation"],state="active")
        claims.append(record["generation"])
        return owner_token,record["generation"]
    monkeypatch.setattr(model,"_claim_embedding_gpu",claim)
    monkeypatch.setattr(model,"_candidate_specs",lambda **_kw:[("sentence-transformers","cuda")])
    monkeypatch.setattr(model,"_encode_request_key",lambda *_args:"same")
    calls=[]
    def fail(*_args,**_kwargs):
        calls.append(True)
        if cleanup_kind=="replacement":
            model._model=replacement
        raise module.AuxiliaryAdmissionError({"success":False,"outcome_unknown":True,"cleanup_unconfirmed":True})
    monkeypatch.setattr(model,"_encode_uncached",fail)
    result=model._encode_owned_impl(["synthetic text"])
    assert result["outcome_unknown"] and result["cleanup_unconfirmed"] and calls==[True]
    initial=store.read()
    assert initial and initial["generation"]==claims[0] and initial["state"]=="active"
    # More than two complete synthetic TTLs, while failed worker is still unresolved.
    time.sleep(.5)
    record=store.read()
    rival=store.reserve(rival_token,owner="synthetic-rival",owner_vram_budget_bytes=1000)
    print({"cleanup_kind":cleanup_kind,"renewed":bool(record and record["updated_at"]>initial["updated_at"]),"rival_admitted":rival is not None})
    try:
        assert rival is None
        assert record["generation"]==claims[0] and record["expires_at"]>time.time()
        assert record["updated_at"]>initial["updated_at"]
        if cleanup_kind=="exact":
            cleanup.set()
            until=time.monotonic()+3
            while store.read() is not None and time.monotonic()<until:
                time.sleep(.01)
            assert store.read() is None
        else:
            assert store.read()["generation"]==claims[0]
    finally:
        cleanup.set()
        # Test-only teardown of this isolated synthetic ledger, never a real owner.
        if rival is not None:
            store.release(rival_token,rival["generation"])
        else:
            until=time.monotonic()+1
            while store.read() is not None and time.monotonic()<until:
                current=store.read()
                if current is None:break
                if current["generation"]==claims[0]:
                    store.renew(owner_token,claims[0],state="idle")
                    store.release(owner_token,claims[0])
                time.sleep(.01)


def test_exact_old_cleanup_never_releases_new_exclusive_generation(tmp_path):
    model=module.EmbeddingModel({"server":{"state_dir":str(tmp_path)}})
    store=ExternalGpuReservationStore(tmp_path/"gpu", ttl_seconds=.2)
    model._gpu_reservation_store=store
    owner=hashlib.sha256(b"old-owner").hexdigest()
    new=hashlib.sha256(b"new-owner").hexdigest()
    old=store.reserve(owner,owner="embedding:1234:5678",owner_vram_budget_bytes=1000)
    assert old and store.renew(owner,old["generation"],state="active")
    cleanup=threading.Event()
    model._retain_embedding_gpu_until_drained((owner,old["generation"]),cleanup)
    # This is isolated test ledger teardown simulating explicit external repair,
    # never an actual user's lease. Remove exactly old then introduce new owner.
    until=time.monotonic()+1
    while store.read() is not None and time.monotonic()<until:
        store.renew(owner,old["generation"],state="idle")
        if store.release(owner,old["generation"]):break
        time.sleep(.005)
    assert store.read() is None
    rival=store.reserve(new,owner="synthetic-new",owner_vram_budget_bytes=1000)
    assert rival
    try:
        assert store.renew(new,rival["generation"],state="active")
        cleanup.set()
        time.sleep(.15)
        current=store.read()
        assert current and current["token_digest"]==new and current["generation"]==rival["generation"]
    finally:
        store.renew(new,rival["generation"],state="idle")
        store.release(new,rival["generation"])


@pytest.mark.parametrize("has_event",[True,False])
def test_shared_durable_drain_does_not_read_or_renew_capacity_periodically(tmp_path,monkeypatch,has_event):
    model=module.EmbeddingModel({"server":{"state_dir":str(tmp_path)}})
    store=ExternalGpuReservationStore(tmp_path/"gpu",ttl_seconds=.2)
    model._gpu_reservation_store=store
    lease=store.acquire_capacity_lease(owner="auxiliary-share:embedding:synthetic",
        requested_bytes=100,total_bytes=1000,available_bytes=900,require_unreserved=True)
    assert lease
    reservation=(f"capacity:{lease['lease_id']}:{lease['owner']}",lease["generation"])
    cleanup=threading.Event()
    observed=[]
    original=store.capacity_snapshot
    monkeypatch.setattr(store,"capacity_snapshot",lambda:observed.append(True) or original())
    model._retain_embedding_gpu_until_drained(reservation,cleanup if has_event else None)
    time.sleep(.5)
    assert not observed
    assert [r["lease_id"] for r in original()["leases"]]==[lease["lease_id"]]
    if has_event:
        cleanup.set()
        until=time.monotonic()+3
        while original()["leases"] and time.monotonic()<until:
            time.sleep(.01)
        assert not original()["leases"]
    else:
        assert store.release_capacity_lease(lease["lease_id"],lease["owner"],lease["generation"])
