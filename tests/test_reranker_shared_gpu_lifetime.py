"""Actual budgeted shared work with a real synthetic GPU lease ledger."""
import threading
import time

import pytest

from local_ai_hub import gpu_sharing
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
from local_ai_hub.reranker import Reranker
from test_reranker_cache_identity import _RevisionedCrossEncoder


def wait_for(predicate):
    until = time.monotonic() + 3
    while time.monotonic() < until:
        if predicate():
            return
        time.sleep(.005)
    assert predicate()


@pytest.mark.parametrize("departing", ["origin", "waiter"])
def test_shared_rerank_owns_one_lease_until_physical_return(tmp_path, monkeypatch, synthetic_torch_distribution, departing):
    rr = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker":"same-model", "reranker_backend":"torch", "reranker_device":"cuda"},
        "features":{"reranker": True}, "cache":{"reranker":False},
    })
    model = _RevisionedCrossEncoder("a"*40, .75)
    rr._model = model
    rr.active_backend, rr.active_device = "torch", "cuda"
    rr._runtime_fingerprint_value = "e"*64
    store = ExternalGpuReservationStore(tmp_path/"gpu")
    rr._gpu_reservation_store = store
    claims, physical_contexts = [], []
    def claim():
        lease = store.acquire_capacity_lease(
            owner=f"auxiliary-share:reranker:{threading.get_ident()}",
            requested_bytes=100,total_bytes=1000,available_bytes=900,require_unreserved=True)
        assert lease
        claims.append(lease["lease_id"])
        return f"capacity:{lease['lease_id']}:{lease['owner']}", lease["generation"]
    monkeypatch.setattr(rr, "_claim_gpu_reservation", claim)
    # Exact synthetic configured route; actual capability guard still runs.
    monkeypatch.setattr(gpu_sharing, "ordinary_cuda_route_matches", lambda kind,b,d: kind=="reranker" and (b,d)==("torch","cuda"))
    entered, finish = threading.Event(),threading.Event()
    def predict(pairs,**kwargs):
        physical_contexts.append(gpu_sharing._ORDINARY_CUDA_KINDS.get())
        model.predict_calls += 1
        entered.set()
        assert finish.wait(3)
        return [.75]*len(pairs)
    model.predict = predict
    cancels = {"origin":threading.Event(),"waiter":threading.Event()}
    results, budgets = {}, {}
    def submit(name):
        budget = ExecutionBudget.from_request(rr.config, {"execution_budget":{"timeout_seconds":10}})
        with execution_budget_scope(budget):
            results[name] = rr._rerank_owned("query",["doc"],allow_cpu_fallback=False,cancel_event=cancels[name])
        budgets[name] = budget.snapshot()["usage"]
    def live():
        return [r["lease_id"] for r in (store.capacity_snapshot() or {}).get("leases",[])]
    origin = threading.Thread(target=submit,args=("origin",))
    waiter = threading.Thread(target=submit,args=("waiter",))
    origin.start()
    try:
        assert entered.wait(3)
        owner_ids = live()
        assert len(owner_ids)==1
        waiter.start()
        wait_for(lambda: rr.flight_group.coalesced_calls>=1)
        assert model.predict_calls==1
        # The next subscriber owns only logical budget, not physical GPU.
        initial_leases = live()
        cancels[departing].set()
        wait_for(lambda: departing in results)
        after_cancel = live()
        assert results[departing].get("cancelled") is True
    finally:
        finish.set()
        origin.join(5)
        if waiter.ident is not None: waiter.join(5)
    survivor = "waiter" if departing=="origin" else "origin"
    assert results[survivor]["success"] is True
    assert model.predict_calls==1 and results[survivor]["results"][0]["score"]==.75
    assert len(budgets)==2
    for usage in budgets.values():
        assert usage["auxiliary_calls"]==usage["shared_logical_calls"]==1
        assert usage["auxiliary_input_tokens"]==40 and usage["physical_calls"]==0
    physical_usage=results[survivor]["physical_execution_budget"]["usage"]
    assert physical_usage["physical_calls"]==physical_usage["auxiliary_calls"]==1
    assert physical_usage["auxiliary_input_tokens"]==40
    final_leases = live()
    print({"departing":departing,"claims":len(claims),"initial":len(initial_leases),"after_cancel":len(after_cancel),"final":len(final_leases),"physical_contexts":physical_contexts})
    assert initial_leases==owner_ids and after_cancel==owner_ids
    assert not final_leases
    assert len(claims)==1 and physical_contexts==[frozenset({"reranker"})]


def _fixture(tmp_path, monkeypatch, *, loaded=True):
    rr=Reranker({
        "server":{"state_dir":str(tmp_path)},
        "models":{"reranker":"same-model","reranker_backend":"torch","reranker_device":"cuda"},
        "features":{"reranker": True},"cache":{"reranker":False},
    })
    m=_RevisionedCrossEncoder("a"*40,.75)
    if loaded:
        rr._model=m
        rr.active_backend,rr.active_device="torch","cuda"
        rr._runtime_fingerprint_value="e"*64
    store=ExternalGpuReservationStore(tmp_path/"gpu")
    rr._gpu_reservation_store=store
    claims=[]
    def live():
        return [r["lease_id"] for r in (store.capacity_snapshot() or {}).get("leases",[])]
    def claim():
        before=live()
        lease=store.acquire_capacity_lease(
            owner=f"auxiliary-share:reranker:{threading.get_ident()}",
            requested_bytes=100,total_bytes=1000,available_bytes=900,require_unreserved=True)
        assert lease
        claims.append((before,lease["lease_id"]))
        return f"capacity:{lease['lease_id']}:{lease['owner']}",lease["generation"]
    monkeypatch.setattr(rr,"_claim_gpu_reservation",claim)
    monkeypatch.setattr(gpu_sharing,"ordinary_cuda_route_matches",lambda kind,b,d: kind=="reranker" and (b,d)==("torch","cuda"))
    return rr,m,store,live,claims


def _budgeted(rr, *, cancel=None):
    with execution_budget_scope(ExecutionBudget.from_request(rr.config,{"execution_budget":{"timeout_seconds":10}})):
        return rr._rerank_owned("query",["doc"],allow_cpu_fallback=False,cancel_event=cancel)


def test_cold_setup_lease_is_bounded_and_distinct_from_physical_owner(tmp_path,monkeypatch,synthetic_torch_distribution):
    rr,model,store,live,claims=_fixture(tmp_path,monkeypatch,loaded=False)
    loads,physical=[],[]
    def ensure(**_kwargs):
        if rr._model is None:
            loads.append((live(),gpu_sharing._ORDINARY_CUDA_KINDS.get()))
            rr._model=model
            rr.active_backend,rr.active_device="torch","cuda"
            rr._runtime_fingerprint_value="e"*64
        return True
    def predict(pairs,**_kwargs):
        physical.append((live(),gpu_sharing._ORDINARY_CUDA_KINDS.get()))
        return [.75]*len(pairs)
    monkeypatch.setattr(rr,"_ensure_model",ensure)
    model.predict=predict
    result=_budgeted(rr)
    assert result["success"] and result["results"][0]["score"]==.75
    assert len(claims)==2 and all(not before for before,_ in claims)
    assert loads==[([claims[0][1]],frozenset({"reranker"}))]
    assert physical==[([claims[1][1]],frozenset({"reranker"}))]
    assert not live()


def test_shared_unknown_cleanup_bound_to_exact_failed_worker(tmp_path,monkeypatch,synthetic_torch_distribution):
    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError
    rr,model,store,live,claims=_fixture(tmp_path,monkeypatch)
    model.owned_process=True
    model.cleanup_event=threading.Event()
    replacement=_RevisionedCrossEncoder("b"*40,.1)
    replacement.cleanup_event=threading.Event()
    replacement.cleanup_event.set()
    def predict(*_a,**_kwargs):
        model.predict_calls += 1
        raise TimeoutError("synthetic transport cleanup unconfirmed")
    model.predict=predict
    original=rr._rerank_without_admission
    def change_after_physical(*a,**kw):
        try:
            return original(*a,**kw)
        except AuxiliaryAdmissionError:
            rr._model=replacement
            raise
    monkeypatch.setattr(rr,"_rerank_without_admission",change_after_physical)
    try:
        result=_budgeted(rr)
        assert result["outcome_unknown"] and result["cleanup_unconfirmed"]
        assert model.predict_calls==1 and replacement.predict_calls==0
        assert rr._model is replacement and len(claims)==1
        assert live()==[claims[0][1]]
        # Already drained replacement must not release the older worker's lease.
        time.sleep(.05)
        assert live()==[claims[0][1]]
    finally:
        model.cleanup_event.set()
    wait_for(lambda:not live())


def test_last_subscriber_cancel_keeps_worker_lease_until_return(tmp_path,monkeypatch,synthetic_torch_distribution):
    rr,model,store,live,claims=_fixture(tmp_path,monkeypatch)
    entered,finish,cancel=threading.Event(),threading.Event(),threading.Event()
    def predict(pairs,**_kwargs):
        model.predict_calls+=1
        entered.set()
        assert finish.wait(3)
        return [.75]*len(pairs)
    model.predict=predict
    result=[]
    thread=threading.Thread(target=lambda:result.append(_budgeted(rr,cancel=cancel)))
    thread.start()
    try:
        assert entered.wait(3)
        identity=live()
        assert len(identity)==1
        cancel.set()
        wait_for(lambda:bool(result))
        assert result[0]["cancelled"]
        assert live()==identity and model.predict_calls==1
    finally:
        finish.set();thread.join(5)
    wait_for(lambda:not live())
    assert len(claims)==1


def test_concurrent_cold_subscribers_share_setup_and_physical_lease(tmp_path,monkeypatch,synthetic_torch_distribution):
    rr,model,store,live,claims=_fixture(tmp_path,monkeypatch,loaded=False)
    loading,allow_load,predicting,finish=(threading.Event() for _ in range(4))
    loads=[]
    def ensure(**_kwargs):
        if rr._model is None:
            loads.append(True)
            loading.set()
            assert allow_load.wait(3)
            rr._model=model
            rr.active_backend,rr.active_device="torch","cuda"
            rr._runtime_fingerprint_value="e"*64
        return True
    def predict(pairs,**_kwargs):
        model.predict_calls+=1
        predicting.set()
        assert finish.wait(3)
        return [.75]*len(pairs)
    monkeypatch.setattr(rr,"_ensure_model",ensure)
    model.predict=predict
    results=[]
    second_started=threading.Event()
    a=threading.Thread(target=lambda:results.append(_budgeted(rr)))
    def second():
        second_started.set()
        results.append(_budgeted(rr))
    b=threading.Thread(target=second)
    a.start()
    try:
        assert loading.wait(3)
        b.start()
        assert second_started.wait(3)
        # Second subscriber cannot claim another cold-setup capacity lease.
        time.sleep(.05)
        assert len(claims)==1 and len(live())==1
        allow_load.set()
        assert predicting.wait(3)
        wait_for(lambda:rr.flight_group.coalesced_calls>=1)
        assert len(claims)==2 and all(not before for before,_ in claims) and len(live())==1
    finally:
        allow_load.set();finish.set();a.join(5)
        if b.ident is not None:b.join(5)
    assert loads==[True] and model.predict_calls==1
    assert len(results)==2 and all(r["success"] for r in results)
    assert not live()


def test_shared_owner_drift_during_claim_never_dispatches(tmp_path,monkeypatch,synthetic_torch_distribution):
    rr,model,store,live,claims=_fixture(tmp_path,monkeypatch)
    replacement=_RevisionedCrossEncoder("b"*40,.1)
    original=rr._claim_gpu_reservation
    def claim_and_replace():
        reservation=original()
        rr._model=replacement
        return reservation
    monkeypatch.setattr(rr,"_claim_gpu_reservation",claim_and_replace)
    result=_budgeted(rr)
    assert result["error_code"]=="reranker_route_changed"
    assert result["operation_not_started"] and result["request_not_sent"]
    assert model.predict_calls==replacement.predict_calls==0
    assert len(claims)==1 and not live()
