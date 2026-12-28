import pytest

from local_ai_hub import owned_model


def test_failed_start_retains_transport_until_cleanup_succeeds(monkeypatch):
    class Transport:
        def __init__(self, fail_start=False):
            self.fail_start = fail_start
            self.close_calls = 0
            self.closed_event = owned_model.threading.Event()

        def request(self, request, *, timeout):
            if self.fail_start:
                raise TimeoutError("load timed out")
            if request.get("operation") == "encode":
                return {"value": "ok"}
            return {"model_name": "fixture"}

        def close(self):
            self.close_calls += 1
            if self.fail_start and self.close_calls == 1:
                raise RuntimeError("cleanup unconfirmed")
            self.closed_event.set()

    first, failed, replacement = Transport(), Transport(True), Transport()
    transports = iter([first, failed, replacement])
    monkeypatch.setattr(owned_model, "_ModelProcess", lambda *a, **kw: next(transports))
    monkeypatch.setattr(owned_model.OwnedNLPModel, "_schedule_idle", lambda self: None)
    model = owned_model.OwnedNLPModel("embedding", "fixture", {}, max_length=16)
    model._stop_worker()
    with pytest.raises(RuntimeError, match="cleanup unconfirmed"):
        model._start_worker()
    assert model._transport is failed
    assert model._finalizer is not None and model._finalizer.alive
    assert not model._worker_ready
    assert model._request({"operation": "encode"}, timeout=1) == {"value": "ok"}
    assert failed.closed_event.is_set()
    assert model._transport is replacement
    model.close()
