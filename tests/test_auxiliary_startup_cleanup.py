from local_ai_hub import process_utils
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore


def test_startup_reaps_only_verified_dead_auxiliary(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    for owner in ("auxiliary-share:rerank", "other"):
        assert store.acquire_capacity_lease(
            owner=owner, requested_bytes=10, total_bytes=100, available_bytes=90,
        )

    def owners():
        with store._locked():
            return [item["owner"] for item in store._read_capacity_leases_unlocked()["leases"]]

    store.reap_dead_auxiliary_capacity_leases()
    assert len(owners()) == 2
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: None)
    monkeypatch.setattr(process_utils, "process_is_alive", lambda pid: None)
    store.reap_dead_auxiliary_capacity_leases()
    assert len(owners()) == 2
    monkeypatch.setattr(process_utils, "process_is_alive", lambda pid: False)
    store.reap_dead_auxiliary_capacity_leases()
    assert owners() == ["other"]
