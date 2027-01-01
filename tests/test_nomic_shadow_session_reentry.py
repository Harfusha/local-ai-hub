import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from local_ai_hub.nomic_managed_owner import NomicManagedOwner, NomicOwnerError
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256


def _owner():
    owner = SimpleNamespace(
        cpu_selected=True, cleanup_event=threading.Event(), _job_closed=True,
        _marker_cleaned=True, _capacity_lease=None, _managed_process=None,
        _owned_job=None, _process=None, _receipt=None,
    )
    state = {"fail": False}

    @contextmanager
    def admitted(_deadline, _stop):
        if state["fail"]:
            raise NomicOwnerError("synthetic startup failed")
        owner._receipt = {
            "device": "cpu", "model_digest": NOMIC_Q5_SHA256,
            "runtime_fingerprint": "a" * 64, "native_process_identity": [123, 456],
        }
        try:
            yield owner
        finally:
            if state.get("mutate_on_close"):
                owner._receipt["native_process_identity"][1] += 1
            owner._receipt = None
            owner.cleanup_event.set()

    owner.admitted_session = admitted
    return owner, state


def _terminal(owner):
    return NomicManagedOwner.candidate_shadow_terminal_receipt(owner)


def test_failed_reentry_does_not_expose_previous_terminal_receipt():
    owner, state = _owner()
    with NomicManagedOwner.candidate_shadow_session(owner, 10):
        pass
    first = _terminal(owner)
    assert first is not None
    state["fail"] = True
    with pytest.raises(NomicOwnerError):
        with NomicManagedOwner.candidate_shadow_session(owner, 10):
            pytest.fail("failed admission must not enter")
    assert _terminal(owner) is None


@pytest.mark.parametrize("change", ["process", "runtime", "replace", "close", "malformed", "device"])
def test_terminal_receipt_cannot_bind_mutated_startup_identity(change):
    owner, state = _owner()
    with pytest.raises(NomicOwnerError, match="startup identity"):
        with NomicManagedOwner.candidate_shadow_session(owner, 10):
            if change == "process":
                owner._receipt["native_process_identity"][0] = 999
            elif change == "runtime":
                owner._receipt["runtime_fingerprint"] = "b" * 64
            elif change == "replace":
                owner._receipt = {**owner._receipt, "device": "CUDA0"}
            elif change == "close":
                state["mutate_on_close"] = True
            elif change == "malformed":
                owner._receipt["runtime_fingerprint"] = object()
            else:
                owner.cpu_selected = False
    assert owner.cleanup_event.is_set()
    assert _terminal(owner) is None
