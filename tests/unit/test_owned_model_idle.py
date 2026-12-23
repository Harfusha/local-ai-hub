import threading

import pytest

from local_ai_hub import owned_model


@pytest.fixture
def worker(monkeypatch):
    processes = []

    class Process:
        def __init__(self, *args, **kwargs):
            self.closed = False
            processes.append(self)

        def request(self, request, *, timeout):
            assert not self.closed
            if request["operation"] == "load":
                return {"model_name": "test", "revision": "fixed"}
            return {"value": [1]}

        def close(self):
            self.closed = True

    class Timer:
        def __init__(self, *args, **kwargs):
            self.daemon = False

        def start(self):
            pass

        def cancel(self):
            pass

    monkeypatch.setattr(owned_model, "_ModelProcess", Process)
    monkeypatch.setattr(owned_model.threading, "Timer", Timer)
    model = owned_model.OwnedNLPModel("embedding", "test", {"device": "cuda"}, max_length=32)
    yield model, processes
    model.close()


def test_idle_worker_reloads_on_demand(worker):
    model, processes = worker
    model._idle_deadline = 0
    owned_model.OwnedNLPModel._expire_worker(owned_model.weakref.ref(model), model._generation)
    assert processes[0].closed
    assert model.encode(["text"]) == [1]
    assert len(processes) == 2
    model.close()
    with pytest.raises(RuntimeError, match="closed"):
        model.encode(["text"])


def test_stale_expiry_cannot_close_replacement(worker):
    model, processes = worker
    model._idle_deadline = 0
    owned_model.OwnedNLPModel._expire_worker(owned_model.weakref.ref(model), model._generation - 1)
    assert not processes[0].closed


def test_expiry_waits_for_inference_lock(worker):
    model, processes = worker
    model._idle_deadline = 0
    started = threading.Event()

    def expire():
        started.set()
        owned_model.OwnedNLPModel._expire_worker(owned_model.weakref.ref(model), model._generation)

    with model._worker_lock:
        thread = threading.Thread(target=expire)
        thread.start()
        assert started.wait(1)
        assert not processes[0].closed
        model._schedule_idle()
    thread.join(1)
    assert not thread.is_alive()
    assert not processes[0].closed
