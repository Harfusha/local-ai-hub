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


def test_failed_constructor_transfers_unconfirmed_worker(monkeypatch):
    class Transport:
        def __init__(self):
            self.closed_event = owned_model.threading.Event()
            self.fail_closes = True

        def request(self, request, *, timeout):
            raise TimeoutError("load timed out")

        def close(self):
            if self.fail_closes:
                raise RuntimeError("cleanup unconfirmed")
            self.closed_event.set()

    transport = Transport()
    monkeypatch.setattr(owned_model, "_ModelProcess", lambda *a, **kw: transport)
    with pytest.raises(owned_model.ModelLoadCleanupUnconfirmed) as error:
        owned_model.OwnedNLPModel("embedding", "fixture", {}, max_length=16)
    owner = error.value.owner
    assert owner._transport is transport
    assert not owner._worker_ready
    transport.fail_closes = False
    owner.close()
    assert transport.closed_event.is_set()

@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_interrupted_constructor_retains_cleanup_ownership(monkeypatch, cleanup_fails):
    class Transport:
        def __init__(self):
            self.closed_event = owned_model.threading.Event()
            self.fail_closes = cleanup_fails

        def request(self, request, *, timeout):
            return {"model_name": "fixture"}

        def close(self):
            if self.fail_closes:
                raise RuntimeError("cleanup unconfirmed")
            self.closed_event.set()

    transport = Transport()
    monkeypatch.setattr(owned_model, "_ModelProcess", lambda *a, **kw: transport)

    def interrupt(self):
        raise KeyboardInterrupt()

    monkeypatch.setattr(owned_model.OwnedNLPModel, "_schedule_idle", interrupt)
    if cleanup_fails:
        with pytest.raises(owned_model.ModelLoadCleanupUnconfirmed) as error:
            owned_model.OwnedNLPModel("embedding", "fixture", {}, max_length=16)
        owner = error.value.owner
        assert owner._transport is transport
        transport.fail_closes = False
        owner.close()
    else:
        with pytest.raises(KeyboardInterrupt):
            owned_model.OwnedNLPModel("embedding", "fixture", {}, max_length=16)
    assert transport.closed_event.is_set()


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_reader_start_failure_preserves_process_ownership(monkeypatch, cleanup_fails):
    import io

    class Process:
        pid = 12345

        def __init__(self):
            self.stdin, self.stdout, self.stderr = io.BytesIO(), io.BytesIO(), io.BytesIO()

        def wait(self, *, timeout):
            return 0

    process = Process()
    monkeypatch.setattr(owned_model, "popen_managed", lambda *a, **kw: process)

    def fail_start(self):
        raise RuntimeError("thread unavailable")

    monkeypatch.setattr(owned_model.threading.Thread, "start", fail_start)
    allow_cleanup = not cleanup_fails
    monkeypatch.setattr(owned_model, "terminate_tree", lambda *a, **kw: allow_cleanup)
    if cleanup_fails:
        with pytest.raises(owned_model.ModelLoadCleanupUnconfirmed) as error:
            owned_model.OwnedNLPModel("embedding", "fixture", {}, max_length=16)
        owner = error.value.owner
        assert owner._transport.process is process
        allow_cleanup = True
        owner.close()
    else:
        with pytest.raises(RuntimeError, match="thread unavailable"):
            owned_model.OwnedNLPModel("embedding", "fixture", {}, max_length=16)
    assert process.stdin.closed and process.stdout.closed and process.stderr.closed


def test_owned_worker_real_process_expires_reloads_and_reaps(monkeypatch):
    import sys

    from local_ai_hub import model_lifecycle

    # Synthetic protocol peer. It imports no model libraries and uses no GPU.
    worker = """
import json, sys
for line in sys.stdin:
    request = json.loads(line)
    response = {"success": True, "request_id": request["request_id"], "model_name": "fixture"}
    if request["operation"] == "encode":
        response["value"] = "encoded"
    print(json.dumps(response), flush=True)
"""
    spawn = owned_model.popen_managed
    processes = []

    def spawn_fixture(argv, **kwargs):
        process = spawn([sys.executable, "-u", "-c", worker], **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(owned_model, "popen_managed", spawn_fixture)
    monkeypatch.setattr(owned_model.OwnedNLPModel, "_schedule_idle", lambda self: None)

    class Owner:
        pass

    owner = Owner()
    model = model_lifecycle.load_model(
        owner, uses_cuda=True,
        factory=lambda: owned_model.OwnedNLPModel("embedding", "fixture", {}, max_length=16),
    )
    try:
        first_transport = model._transport
        assert first_transport is not None
        assert len(processes) == 1 and processes[0].pid != owned_model.os.getpid()
        assert processes[0].poll() is None
        assert model.expire_idle_worker()
        assert first_transport.closed_event.is_set()
        assert processes[0].poll() is not None
        assert all(stream.closed for stream in (processes[0].stdin, processes[0].stdout, processes[0].stderr))
        assert model.encode("fixture") == "encoded"
        second_transport = model._transport
        assert second_transport is not None and second_transport is not first_transport
        assert len(processes) == 2 and processes[1].poll() is None
        assert model_lifecycle.release_model(owner, used_cuda=True)
        assert second_transport.closed_event.is_set()
        assert processes[1].poll() is not None
        assert all(stream.closed for stream in (processes[1].stdin, processes[1].stdout, processes[1].stderr))
    finally:
        model.close()
        model_lifecycle.release_model(owner, used_cuda=True)
