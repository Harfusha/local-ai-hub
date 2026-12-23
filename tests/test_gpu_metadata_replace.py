import os
from types import SimpleNamespace

from local_ai_hub import file_locks
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore


def test_gpu_metadata_survives_transient_windows_sharing_error(tmp_path, monkeypatch):
    calls = []

    def replace(source, target):
        calls.append(target)
        if len(calls) == 1:
            raise PermissionError("temporary sharing failure")
        os.replace(source, target)

    monkeypatch.setattr(file_locks, "os", SimpleNamespace(name="nt", replace=replace))
    monkeypatch.setattr(file_locks, "time", SimpleNamespace(sleep=lambda _: None))
    store = ExternalGpuReservationStore(tmp_path / "reservation")
    digest = "a" * 64
    record = store.reserve(digest, owner="test", owner_vram_budget_bytes=1024)
    assert record is not None
    assert store.renew(digest, record["generation"], state="active")
    assert len(calls) == 4
    assert store.renew(digest, record["generation"], state="idle")
    assert store.release(digest, record["generation"])
