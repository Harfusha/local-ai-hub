import threading

from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub import external_gpu_reservation


def test_embedding_reclaims_once_after_owner_releases(monkeypatch):
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: False)
    monkeypatch.setattr(external_gpu_reservation, "conservative_gpu_capacity_budget_bytes", lambda: 1024)

    class Store:
        calls = 0

        def reserve(self, *args, **kwargs):
            self.calls += 1
            return None if self.calls == 1 else {"generation": "generation"}

        def status_snapshot(self):
            return None, False, None, [], None

        def renew(self, *args, **kwargs):
            return True

    model = EmbeddingModel.__new__(EmbeddingModel)
    model.backend = "sentence-transformers"
    model.model_name = "test"
    model._execution_local = threading.local()
    model._gpu_reservation_store = Store()
    assert model._claim_embedding_gpu()[1] == "generation"
    assert model._gpu_reservation_store.calls == 2


def test_embedding_never_reclaims_a_present_owner(monkeypatch):
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: False)
    monkeypatch.setattr(external_gpu_reservation, "conservative_gpu_capacity_budget_bytes", lambda: 1024)

    class Store:
        calls = 0

        def reserve(self, *args, **kwargs):
            self.calls += 1
            return None

        def status_snapshot(self):
            return {}, True, None, [], None

    model = EmbeddingModel.__new__(EmbeddingModel)
    model.backend = "sentence-transformers"
    model.model_name = "test"
    model._execution_local = threading.local()
    model._gpu_reservation_store = Store()
    assert model._claim_embedding_gpu() is False
    assert model._execution_local.gpu_admission_reason == "gpu_reservation_busy"
    assert model._gpu_reservation_store.calls == 1
