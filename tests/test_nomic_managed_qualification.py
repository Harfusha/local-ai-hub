from contextlib import contextmanager
import hashlib
import time

import pytest

from tools.model_training.nomic_managed_qualification import managed_owned_encoder
from tools.model_training import qualify_nomic_export as qualifier
from tools.model_training import nomic_managed_benchmark_adapter as managed
from local_ai_hub.embedding_retrieval_eval import parse_heldout_retrieval_dataset
import test_nomic_managed_benchmark_adapter as native_fixture
from test_nomic_runtime_benchmark import fixture as retrieval_fixture


class Adapter:
    def __init__(self):
        self.events = []
        self.allowed = True
        self.cleanup = True

    def admitted(self, identity):
        return self.allowed

    def begin(self, identity, role):
        self.events.append(("begin", role))
        self.identity = identity
        return role

    def load(self, session, identity):
        self.events.append(("load", session))
        return session

    def encode(self, session, model, texts, *, query):
        self.events.append(("encode", session))
        assert model == session
        return {"identity": self.identity, "vectors": [[1.0] * 256 for _ in texts]}

    def close(self, session):
        self.events.append(("close", session))
        return self.cleanup


def identity_for(path):
    return dict(artifact_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                runtime_sha256="b" * 64, hardware_sha256="c" * 64, device="cpu", dimension=256)


def test_managed_qualification_switches_roles_and_closes(tmp_path):
    path = tmp_path / "fixture.gguf"
    path.write_bytes(b"synthetic model identity")
    adapter = Adapter()
    with managed_owned_encoder(adapter=adapter, identity=identity_for(path), model_path=path) as encoder:
        assert encoder.admitted()
        for query in (False, False, True):
            result = encoder.encode(path, ["fixture"], query=query)
            assert result["identity"] == encoder.identity()
    assert not encoder.admitted()
    assert adapter.events == [("begin", "document"), ("load", "document"),
                              ("encode", "document"), ("encode", "document"),
                              ("close", "document"), ("begin", "query"),
                              ("load", "query"), ("encode", "query"), ("close", "query")]


def test_managed_qualification_rejects_identity_and_cleanup_failure(tmp_path):
    path = tmp_path / "fixture.gguf"
    path.write_bytes(b"synthetic")
    adapter = Adapter()
    identity = identity_for(path)
    with pytest.raises(ValueError, match="digest"):
        with managed_owned_encoder(adapter=adapter, identity=identity | {"artifact_sha256": "a" * 64}, model_path=path):
            pass
    assert not adapter.events
    adapter.cleanup = False
    with pytest.raises(RuntimeError, match="cleanup unconfirmed"):
        with managed_owned_encoder(adapter=adapter, identity=identity, model_path=path) as encoder:
            encoder.encode(path, ["search_query: fixture"], query=True)


def test_managed_qualification_rechecks_admission_and_path(tmp_path):
    path = tmp_path / "fixture.gguf"
    path.write_bytes(b"synthetic")
    other = tmp_path / "other.gguf"
    other.write_bytes(b"other")
    adapter = Adapter()
    with managed_owned_encoder(adapter=adapter, identity=identity_for(path), model_path=path) as encoder:
        with pytest.raises(PermissionError):
            encoder.encode(other, ["fixture"], query=False)
        adapter.allowed = False
        with pytest.raises(PermissionError):
            encoder.encode(path, ["fixture"], query=False)
    assert not adapter.events


def test_synthetic_native_bridge_through_real_retrieval_measurement(monkeypatch, tmp_path):
    path = tmp_path / "fixture.gguf"
    path.write_bytes(b"synthetic model identity")
    identity = identity_for(path)
    stock = identity["artifact_sha256"]
    monkeypatch.setattr(native_fixture, "STOCK", stock)
    monkeypatch.setattr(managed, "_native_types", lambda: (native_fixture.Owner, native_fixture.Lease, stock))
    owners = []

    @contextmanager
    def factory(_identity):
        owner = native_fixture.Owner()
        owners.append(owner)
        yield owner

    adapter = managed.NomicManagedCpuBenchmarkAdapter(
        owner_context=factory, admission=lambda _: True, deadline=time.monotonic() + 60)
    raw, _ = retrieval_fixture()
    dataset, _ = parse_heldout_retrieval_dataset(raw)
    with managed_owned_encoder(adapter=adapter, identity=identity, model_path=path) as encoder:
        result = qualifier._measure_and_release(encoder, path, dataset)
    assert len(owners) == 2
    assert all(owner.cpu_runtime_receipt["cleanup_confirmed"] for owner in owners)
    assert all(owner.inputs for owner in owners)
    assert set(result["metrics_by_language"]) == {"cs", "en"}


def test_qualifier_releases_owner_even_when_measurement_fails(monkeypatch, tmp_path):
    adapter = Adapter()
    path = tmp_path / "fixture.gguf"
    path.write_bytes(b"synthetic")
    with managed_owned_encoder(adapter=adapter, identity=identity_for(path), model_path=path) as encoder:
        def fail(owner, model, dataset):
            owner.encode(model, ["search_query: fixture"], query=True)
            raise ValueError("measurement failed")

        monkeypatch.setattr(qualifier, "_measure", fail)
        with pytest.raises(ValueError, match="measurement failed"):
            qualifier._measure_and_release(encoder, path, {})
        assert adapter.events[-1] == ("close", "query")
