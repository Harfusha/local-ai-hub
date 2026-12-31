from contextlib import contextmanager
import time

import pytest

from tools.model_training import nomic_managed_benchmark_adapter as bridge


STOCK = "a" * 64
RUNTIME = "b" * 64
HOST = "c" * 64
IDENTITY = dict(artifact_sha256=STOCK, runtime_sha256=RUNTIME,
                hardware_sha256=HOST, device="cpu", dimension=256)


class Lease:
    def current(self):
        return True


class Owner:
    def __init__(self):
        self.cpu_selected = True
        self.lease = Lease()
        self.runtime_observation = {"runtime_manifest_sha256": RUNTIME, "host_fingerprint": HOST}
        self.cpu_runtime_receipt = None
        self.inputs = []

    @contextmanager
    def admitted_session(self, deadline, should_stop):
        assert not should_stop()
        try:
            yield self
        finally:
            self.cpu_runtime_receipt = dict(cleanup_confirmed=True, cleanup_receipt_id="receipt",
                                            model_digest=STOCK, runtime_manifest_sha256=RUNTIME,
                                            host_fingerprint=HOST, device="cpu", dimension=256)

    def embed(self, texts, *, query, deadline, should_stop):
        assert not should_stop()
        self.inputs.append((texts, query))
        return dict(success=True, model_digest=STOCK, embedding_backend="llama_cpp",
                    embedding_device="cpu", embedding_dimension=256, embeddings=[[1.0] * 256 for _ in texts])

    def cpu_heldout_memory_snapshot(self, **kwargs):
        return {"preclose_peak_rss_bytes": 1234}


@pytest.fixture
def setup_bridge(monkeypatch):
    monkeypatch.setattr(bridge, "_native_types", lambda: (Owner, Lease, STOCK))
    native = Owner()
    events = []

    @contextmanager
    def factory(identity):
        events.append("open")
        try:
            yield native
        finally:
            events.append("release")

    adapter = bridge.NomicManagedCpuBenchmarkAdapter(
        owner_context=factory, admission=lambda _: True, deadline=time.monotonic() + 60)
    return adapter, native, events


def test_managed_cpu_session_binds_identity_and_cleans_up(setup_bridge):
    adapter, native, events = setup_bridge
    session = adapter.begin(IDENTITY, "query")
    model = adapter.load(session, IDENTITY)
    result = adapter.encode(session, model, ["search_query: hello"], query=True)
    assert result["identity"] == IDENTITY and len(result["vectors"][0]) == 256
    assert native.inputs == [(["hello"], True)]
    assert adapter.resources(session) == dict(hardware_sha256=HOST, peak_rss_bytes=1234, peak_vram_bytes=0)
    assert adapter.close(session) is True
    assert events == ["open", "release"]
    assert adapter.close(session) is False


def test_rejects_other_weights_devices_and_expired_admission(setup_bridge):
    adapter, _, events = setup_bridge
    for changed in ({"artifact_sha256": "d" * 64}, {"device": "cuda:0"}, {"dimension": 768}):
        with pytest.raises(PermissionError):
            adapter.begin(IDENTITY | changed, "document")
    adapter._deadline = time.monotonic() - 1
    assert not adapter.admitted(IDENTITY)
    assert events == []


def test_mismatched_runtime_never_starts_native_session(setup_bridge):
    adapter, native, events = setup_bridge
    native.runtime_observation["runtime_manifest_sha256"] = "d" * 64
    session = adapter.begin(IDENTITY, "document")
    with pytest.raises(PermissionError):
        adapter.load(session, IDENTITY)
    assert adapter.close(session) is False
    assert events == ["open", "release"]


def test_prefix_and_cleanup_fail_closed(setup_bridge):
    adapter, native, _ = setup_bridge
    session = adapter.begin(IDENTITY, "document")
    model = adapter.load(session, IDENTITY)
    with pytest.raises(ValueError):
        adapter.encode(session, model, ["search_document: search_query: x"], query=False)
    with pytest.raises(PermissionError):
        adapter.encode(session, model, ["search_query: x"], query=True)
    assert adapter.close(session)


def test_unconfirmed_cleanup_is_not_accepted(setup_bridge):
    adapter, native, _ = setup_bridge

    @contextmanager
    def unconfirmed(deadline, should_stop):
        yield native
        native.cpu_runtime_receipt = {"cleanup_confirmed": False}

    native.admitted_session = unconfirmed
    session = adapter.begin(IDENTITY, "query")
    adapter.load(session, IDENTITY)
    assert adapter.close(session) is False
