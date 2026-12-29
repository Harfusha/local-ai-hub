from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.operation_contracts import operation_contract, validate_operation_arguments
from local_ai_hub.scheduler import AffinityScheduler


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def test_default_reservation_ttl_is_bounded_and_idle_state(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation", clock=lambda: 100.0)

    lease = store.reserve(_digest("owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="external-session")

    assert lease is not None
    assert lease["schema_version"] == 1
    assert lease["generation"]
    assert lease["owner"] == "external-session"
    assert lease["state"] == "idle"
    assert lease["expires_at"] == 160.0


@pytest.mark.parametrize(
    ("telemetry_updates", "reason"),
    [
        ({"telemetry_stale": True}, "vram_telemetry_stale"),
        ({"telemetry_stale": False, "sample_age_seconds": 5.1}, "vram_telemetry_stale"),
        ({"telemetry_stale": False, "sample_age_seconds": None}, "vram_telemetry_unavailable"),
        ({"telemetry_stale": "false", "sample_age_seconds": 0.1}, "vram_telemetry_unavailable"),
    ],
)
def test_scheduler_requires_fresh_gpu_telemetry_before_capacity_lease(tmp_path, telemetry_updates, reason):
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation")
    scheduler = object.__new__(AffinityScheduler)
    resource = {
        "available": True,
        "vram_total_mb": 8192,
        "vram_available_mb": 6144,
        "sample_age_seconds": 2.5,
        "telemetry_stale": True,
    }
    resource.update(telemetry_updates)
    scheduler.runtime = SimpleNamespace(resource_status=lambda: resource)
    scheduler._external_gpu_store = store
    scheduler._external_gpu_path = None
    scheduler._internal_gpu_digest = None

    result = scheduler.acquire_gpu_capacity_lease("laya-runtime:test", 1024)

    assert result == {"state": "rejected", "reason": reason}
    assert not store.capacity_leases_path.exists()


def test_internal_claim_removes_its_partial_digest_after_write_failure(tmp_path, monkeypatch):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, clock=lambda: 100.0)

    def fail_sync(_fd):
        raise OSError("simulated digest fsync failure")

    monkeypatch.setattr(os, "fsync", fail_sync)

    assert store.claim_internal(_digest("internal-owner")) is False
    assert not path.exists()


def test_internal_claim_keeps_preparing_owner_when_partial_digest_cannot_be_removed(tmp_path, monkeypatch):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, clock=lambda: 100.0)
    original_fsync = os.fsync
    original_unlink = Path.unlink
    fsync_calls = 0
    fail_digest_unlink = True

    def fail_digest_sync_on_second_call(fd):
        nonlocal fsync_calls
        fsync_calls += 1
        if fsync_calls == 2:
            raise OSError("simulated digest fsync failure")
        return original_fsync(fd)

    def fail_fence_unlink_once(candidate, *args, **kwargs):
        nonlocal fail_digest_unlink
        if candidate == path and fail_digest_unlink:
            fail_digest_unlink = False
            raise OSError("simulated Windows sharing violation")
        return original_unlink(candidate, *args, **kwargs)

    monkeypatch.setattr(os, "fsync", fail_digest_sync_on_second_call)
    monkeypatch.setattr(Path, "unlink", fail_fence_unlink_once)

    digest = _digest("internal-owner")
    assert store.claim_internal(digest) is False
    assert path.read_text(encoding="ascii") == digest
    record = json.loads(store.metadata_path.read_text(encoding="utf-8"))
    assert record["state"] == "preparing"
    assert record["owner"] == f"hub-scheduler:{os.getpid()}"

    monkeypatch.setattr("local_ai_hub.process_utils.process_is_alive", lambda _pid: False)
    reaped, record, _ = store.scheduler_snapshot()

    assert reaped is True
    assert record is None
    assert not path.exists()
    assert not store.metadata_path.exists()


def test_active_internal_fence_is_kept_after_hub_owner_exits(tmp_path, monkeypatch):
    now = [100.0]
    store = ExternalGpuReservationStore(
        tmp_path / "external-gpu-reservation", ttl_seconds=60, clock=lambda: now[0]
    )
    digest = _digest("internal-owner")
    assert store.claim_internal(digest)
    monkeypatch.setattr("local_ai_hub.process_utils.process_is_alive", lambda _pid: False)

    reaped, record, _ = store.scheduler_snapshot()

    assert reaped is False
    assert record is not None
    assert record["state"] == "active"
    assert store.path.exists()
    assert store.metadata_path.exists()
    assert store.reap_expired() is False
    assert store.claim_internal(_digest("replacement-owner")) is False
    assert store.reserve(
        _digest("external-owner"), owner_vram_budget_bytes=1024, owner="external-session"
    ) is None
    assert store.capacity_snapshot() is None
    assert store.path.exists()

    # Expiry cannot prove that the external provider ended a request after
    # the Hub process disappeared.
    now[0] = 1000.0
    reaped, record, _ = store.scheduler_snapshot()
    assert reaped is False
    assert record is not None
    assert store.path.exists()


def test_internal_snapshot_does_not_probe_owner_for_an_unreapable_fence(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / "reservation", clock=lambda: 100.0)
    assert store.claim_internal(_digest("internal-owner"))
    def unexpected_probe(_pid):
        raise AssertionError("internal provider completion cannot be inferred from PID")
    monkeypatch.setattr("local_ai_hub.process_utils.process_is_alive", unexpected_probe)
    reaped, record, _ = store.scheduler_snapshot()
    assert not reaped and record is not None

def test_scheduler_reaps_abandoned_preparing_fence_and_partial_digest(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation", clock=lambda: 100.0)
    digest = _digest("interrupted-claim")
    record = {
        "schema_version": 1,
        "generation": "a" * 32,
        "token_digest": digest,
        "owner": f"hub-scheduler:{os.getpid()}",
        "state": "preparing",
        "created_at": 100.0,
        "updated_at": 100.0,
        "expires_at": 160.0,
    }
    assert store._write_metadata(record)
    store.path.write_bytes(digest.encode("ascii")[:12])
    monkeypatch.setattr("local_ai_hub.process_utils.process_is_alive", lambda _pid: False)

    reaped, current, _ = store.scheduler_snapshot()

    assert reaped is True
    assert current is None
    assert not store.path.exists()
    assert not store.metadata_path.exists()


def test_expired_preparing_reservation_recovers_after_interrupted_commit(tmp_path, monkeypatch):
    now = [100.0]
    store = ExternalGpuReservationStore(
        tmp_path / "external-gpu-reservation", ttl_seconds=10, clock=lambda: now[0]
    )
    write_metadata = store._write_metadata

    def interrupt_final_commit(record):
        if record.get("state") == "idle":
            raise KeyboardInterrupt("simulated process interruption")
        return write_metadata(record)

    monkeypatch.setattr(store, "_write_metadata", interrupt_final_commit)
    with pytest.raises(KeyboardInterrupt):
        store.reserve(_digest("external-owner"), owner_vram_budget_bytes=1024, owner="external-session")

    preparing = store.read()
    assert preparing["state"] == "preparing"
    assert store.path.exists()

    now[0] = 111.0
    reaped, record, _ = store.scheduler_snapshot()

    assert reaped is True
    assert record is None
    assert not store.path.exists()
    assert not store.metadata_path.exists()


def test_status_reports_metadata_only_preparation_as_present(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation", clock=lambda: 100.0)
    assert store._write_metadata({
        "schema_version": 1,
        "generation": "b" * 32,
        "token_digest": _digest("interrupted-claim"),
        "owner": "external-session",
        "state": "preparing",
        "created_at": 100.0,
        "updated_at": 100.0,
        "expires_at": 160.0,
    })

    record, present, reason, _, _ = store.status_snapshot()

    assert record is None
    assert present is True
    assert reason == "reservation_metadata_without_fence"


def test_internal_claim_removes_partial_digest_when_write_raises(tmp_path, monkeypatch):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, clock=lambda: 100.0)
    original_open = Path.open

    class PartialWriter:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def write(self, data):
            self.stream.write(data[:12])
            raise OSError("simulated partial digest write")

    def fail_after_partial_write(candidate, *args, **kwargs):
        stream = original_open(candidate, *args, **kwargs)
        if candidate == path and args and args[0] == "xb":
            return PartialWriter(stream)
        return stream

    monkeypatch.setattr(Path, "open", fail_after_partial_write)

    assert store.claim_internal(_digest("internal-owner")) is False
    assert not path.exists()


def test_reserve_removes_digest_when_metadata_commit_fails(tmp_path, monkeypatch):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, clock=lambda: 100.0)
    monkeypatch.setattr(store, "_write_metadata", lambda record: False)

    assert store.reserve(_digest("external-owner"), owner="external", owner_vram_budget_bytes=16 * 1024**3) is None
    assert not path.exists()
    assert not store.metadata_path.exists()


@pytest.mark.parametrize("contents", ["not-a-digest", "g" * 64])
def test_malformed_legacy_fence_never_reaps_by_age(tmp_path, contents):
    now = [100.0]
    path = tmp_path / "external-gpu-reservation"
    path.write_text(contents, encoding="ascii")
    os.utime(path, (80.0, 80.0))
    store = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: now[0])

    assert store.reap_expired() is False
    assert path.exists()


def test_idle_expiration_reaps_before_new_owner_reserves(tmp_path):
    now = [100.0]
    path = tmp_path / "external-gpu-reservation"
    first = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: now[0])
    old = first.reserve(_digest("first-token"), owner_vram_budget_bytes=16 * 1024**3, owner="first")
    assert old is not None

    now[0] = 111.0
    second = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: now[0])
    replacement = second.reserve(_digest("second-token"), owner_vram_budget_bytes=16 * 1024**3, owner="second")

    assert replacement is not None
    assert replacement["generation"] != old["generation"]
    assert replacement["owner"] == "second"


def test_live_external_operation_survives_delayed_heartbeat_and_releases_on_confirmation(tmp_path):
    now = [100.0]
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, ttl_seconds=60, clock=lambda: now[0])
    peer = ExternalGpuReservationStore(path, ttl_seconds=60, clock=lambda: now[0])
    token = _digest("external-request")
    assert not path.exists()
    lease = store.reserve(token, owner="request", owner_vram_budget_bytes=1024)
    generation = lease["generation"]
    with store.keepalive(token, generation) as lost:
        assert not lost.is_set()
        # Simulate several missed heartbeat intervals without sleeping.
        now[0] += 180
        assert not peer.reap_expired()
        assert not peer.release_current_with_consent(consent=True, audit_reason="Synthetic active owner")
        assert peer.operator_release_marker() is None
        assert peer.scheduler_snapshot()[1]["generation"] == generation
        assert not peer.claim_internal(_digest("competitor"))
        assert peer.reserve(_digest("other"), owner="other", owner_vram_budget_bytes=1024) is None
        assert store.renew(token, generation, state="active")
    assert store.renew(token, generation, state="idle")
    assert store.release(token, generation)
    assert peer.read() is None
    assert peer.claim_internal(_digest("next"))
    assert peer.release_internal(_digest("next"))


def test_active_lease_heartbeat_prevents_expiry_until_owner_finishes(tmp_path, monkeypatch):
    path = tmp_path / "external-gpu-reservation"
    now = [100.0]

    def clock():
        now[0] += 0.01
        return now[0]

    store = ExternalGpuReservationStore(path, ttl_seconds=0.12, clock=clock)
    lease = store.reserve(_digest("long-running-owner"), owner_vram_budget_bytes=16 * 1024**3, owner="embedding:123:456")
    assert lease is not None
    assert store.renew(_digest("long-running-owner"), lease["generation"], state="active")
    initial_expiry = store.read()["expires_at"]

    original_renew = store.renew
    renewals = 0
    heartbeat_seen = threading.Event()

    def observe_renewal(token_digest, generation, *, state="idle"):
        nonlocal renewals
        renewed = original_renew(token_digest, generation, state=state)
        if renewed:
            renewals += 1
            if renewals >= 2:
                heartbeat_seen.set()
        return renewed

    monkeypatch.setattr(store, "renew", observe_renewal)

    with store.keepalive(_digest("long-running-owner"), lease["generation"], state="active"):
        assert heartbeat_seen.wait(timeout=5)
        renewed = store.read()
        assert renewed is not None
        assert renewed["generation"] == lease["generation"]
        assert renewed["expires_at"] > initial_expiry

    now[0] = renewed["expires_at"] + 1
    assert store.reap_expired() is True
    assert store.read() is None


def test_keepalive_retries_transient_renewal_failure_while_exact_lease_is_still_valid(
    tmp_path, monkeypatch,
):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, ttl_seconds=10)
    token = _digest("transient-renew-owner")
    lease = store.reserve(
        token, owner_vram_budget_bytes=16 * 1024**3, owner="embedding:123:456",
    )
    assert lease is not None
    original_renew = store.renew
    attempts = 0

    def transient_failure(token_digest, generation, *, state="idle"):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return False
        return original_renew(token_digest, generation, state=state)

    monkeypatch.setattr(store, "renew", transient_failure)
    with store.keepalive(token, lease["generation"], state="active") as lost:
        assert lost.is_set() is False
        current = store.read()
        assert current is not None
        assert current["generation"] == lease["generation"]
        assert current["state"] == "active"
        assert attempts >= 2


def test_expired_ownerless_digest_fence_stays_fail_closed(tmp_path):
    now = [100.0]
    path = tmp_path / "external-gpu-reservation"
    path.write_text(_digest("legacy-owner"), encoding="ascii")
    os.utime(path, (95.0, 95.0))
    store = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: now[0])

    assert store.reap_expired() is False
    assert path.exists()

    now[0] = 111.0
    assert store.reap_expired() is False
    assert store.claim_internal(_digest("new-owner")) is False
    assert store.reserve(
        _digest("new-external-owner"), owner="new-owner", owner_vram_budget_bytes=1024
    ) is None
    reaped, record, _ = store.scheduler_snapshot()
    assert reaped is False
    assert record is None
    assert path.read_text(encoding="ascii") == _digest("legacy-owner")
    assert not store.audit_path.exists()


def test_consented_release_current_removes_active_reservation_without_owner_probe(tmp_path, monkeypatch):
    from local_ai_hub import process_utils

    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, ttl_seconds=900, clock=lambda: 100.0)
    lease = store.reserve(_digest("active-owner"), owner_vram_budget_bytes=16 * 1024**3, owner="embedding:424242:17")
    assert lease is not None

    def unexpected_owner_probe(_pid):
        raise AssertionError("consented release must not probe owner liveness")

    monkeypatch.setattr(process_utils, "process_is_alive", unexpected_owner_probe)
    assert store.release_current_with_consent(
        consent=True,
        audit_reason="operator authorized release without owner inspection",
    )
    assert store.read() is None
    event = json.loads(store.audit_path.read_text(encoding="utf-8").splitlines()[-1])
    assert event["action"] == "consented_release_current_reservation"
    assert event["generation"] == lease["generation"]
    assert event["owner"] == "embedding:424242:17"


def test_consented_release_current_clears_only_its_capacity_leases(tmp_path):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, clock=lambda: 100.0)
    reservation = store.reserve(
        _digest("active-owner"),
        owner_vram_budget_bytes=16 * 1024**3,
        owner="embedding:424242:17",
    )
    assert reservation is not None
    capacity_lease = store.acquire_capacity_lease(
        owner="scheduler-job:1",
        requested_bytes=1024,
        total_bytes=4096,
        available_bytes=4096,
        expected_reservation_generation=reservation["generation"],
    )
    assert capacity_lease is not None
    unrelated_lease = {
        **capacity_lease,
        "lease_id": "other-lease",
        "generation": "other-generation",
        "reservation_generation": "0" * 32,
    }
    assert store._write_capacity_leases({
        "schema_version": 1,
        "leases": [capacity_lease, unrelated_lease],
    })

    assert store.release_current_with_consent(
        consent=True,
        audit_reason="operator approved stale GPU lease cleanup",
    )

    remaining = store._read_capacity_leases_unlocked()["leases"]
    assert remaining == [unrelated_lease]
    event = json.loads(store.audit_path.read_text(encoding="utf-8").splitlines()[-1])
    assert event["released_capacity_leases"] == 1


def test_capacity_snapshot_does_not_release_laya_leases_without_consent(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation")
    dead_laya = {
        "lease_id": "dead-laya-lease",
        "generation": "dead-laya-generation",
        "owner": "laya-runtime:424242:revision",
        "requested_bytes": 1024,
        "reservation_generation": None,
        "created_at": 1.0,
    }
    live_laya = {
        **dead_laya,
        "lease_id": "live-laya-lease",
        "generation": "live-laya-generation",
        "owner": "laya-runtime:424243:revision",
    }
    unknown_laya = {
        **dead_laya,
        "lease_id": "unknown-laya-lease",
        "generation": "unknown-laya-generation",
        "owner": "laya-runtime:424244:revision",
    }
    unrelated = {
        **dead_laya,
        "lease_id": "scheduler-lease",
        "generation": "scheduler-generation",
        "owner": "scheduler-job:1",
    }
    assert store._write_capacity_leases({
        "schema_version": 1,
        "leases": [dead_laya, live_laya, unknown_laya, unrelated],
    })
    snapshot = store.capacity_snapshot()

    assert snapshot is not None
    assert snapshot["leases"] == [dead_laya, live_laya, unknown_laya, unrelated]
    assert store._read_capacity_leases_unlocked() == {
        "schema_version": 1,
        "leases": [dead_laya, live_laya, unknown_laya, unrelated],
    }
    assert not store.audit_path.exists()


def test_consented_release_current_clears_unknown_legacy_fence_and_audits(tmp_path):
    path = tmp_path / "external-gpu-reservation"
    path.write_text(_digest("legacy-owner"), encoding="ascii")
    store = ExternalGpuReservationStore(path, ttl_seconds=900)

    assert store.read() is None
    assert store.release_current_with_consent(
        consent=True,
        audit_reason="operator authorized cleanup of stale legacy reservation",
    )
    assert not path.exists()
    events = [
        json.loads(line)
        for line in store.audit_path.read_text(encoding="utf-8").splitlines()
    ]
    assert events[-1]["action"] == "consented_release_current_legacy_fence"
    assert events[-1]["owner"] == "unknown"
    assert events[-1]["reason"] == "operator authorized cleanup of stale legacy reservation"


def test_consented_release_current_rejects_malformed_metadata(tmp_path):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, ttl_seconds=900)
    active = store.reserve(_digest("active-owner"), owner_vram_budget_bytes=16 * 1024**3, owner="embedding:123:456")

    assert active is not None
    assert store.read() == active

    metadata_path = path.with_name(path.name + ".lease.json")
    metadata_path.write_text("malformed", encoding="utf-8")
    assert not store.release_current_with_consent(
        consent=True, audit_reason="operator authorized reservation cleanup",
    )
    assert path.exists()
    assert metadata_path.exists()


def test_expired_active_reservation_reaps_before_new_owner_reserves(tmp_path):
    now = [100.0]
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: now[0])
    lease = store.reserve(_digest("active-token"), owner_vram_budget_bytes=16 * 1024**3, owner="active-owner")
    assert lease is not None
    assert store.renew(_digest("active-token"), lease["generation"], state="active")

    now[0] = 111.0
    other = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: now[0])
    assert other.reap_expired()
    assert other.read() is None
    replacement = other.reserve(_digest("other-token"), owner_vram_budget_bytes=16 * 1024**3, owner="other")
    assert replacement is not None
    assert replacement["generation"] != lease["generation"]
    assert replacement["owner"] == "other"


def test_expired_active_reservation_allows_internal_gpu_claim(tmp_path):
    now = [100.0]
    path = tmp_path / "external-gpu-reservation"
    external = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: now[0])
    lease = external.reserve(_digest("active-token"), owner_vram_budget_bytes=16 * 1024**3, owner="active-owner")
    assert lease is not None
    assert external.renew(_digest("active-token"), lease["generation"], state="active")

    now[0] = 111.0
    internal = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: now[0])
    internal_digest = _digest("internal-token")
    assert internal.claim_internal(internal_digest)
    assert internal.read()["owner"].startswith("hub-scheduler:")
    assert internal.read()["state"] == "active"
    assert internal.path.read_text(encoding="ascii") == internal_digest
    assert internal.release_internal(internal_digest)


def test_owner_renewal_extends_lease_without_changing_generation(tmp_path):
    now = [100.0]
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation", ttl_seconds=10, clock=lambda: now[0])
    lease = store.reserve(_digest("owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="session")
    assert lease is not None
    now[0] = 105.0

    assert store.renew(_digest("owner-token"), lease["generation"], state="idle")
    renewed = store.read()

    assert renewed["generation"] == lease["generation"]
    assert renewed["expires_at"] == 115.0


def test_consent_release_requires_expired_idle_generation_and_audit_reason(tmp_path):
    now = [100.0]
    path = tmp_path / "external-gpu-reservation"
    owner = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: now[0])
    lease = owner.reserve(_digest("owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="session")
    assert lease is not None
    other = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: now[0])

    assert not other.release_with_consent(lease["generation"], consent=False, audit_reason="")
    assert not other.release_with_consent(lease["generation"], consent=True, audit_reason=" ")
    assert not other.release_with_consent("wrong-generation", consent=True, audit_reason="operator approved")
    assert not other.release_with_consent(lease["generation"], consent=True, audit_reason="operator approved")

    now[0] = 111.0
    assert other.release_with_consent(lease["generation"], consent=True, audit_reason="operator approved")
    assert other.read() is None


def test_consent_release_allows_confirmed_dead_embedding_owner(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(
        tmp_path / "external-gpu-reservation", ttl_seconds=60, clock=lambda: 100.0
    )
    lease = store.reserve(_digest("embedding-token"), owner_vram_budget_bytes=16 * 1024**3, owner="embedding:12345:67890")
    assert lease is not None
    monkeypatch.setattr("local_ai_hub.process_utils.process_is_alive", lambda pid: False)

    assert store.release_with_consent(
        lease["generation"], consent=True, audit_reason="confirmed owner process exited"
    )
    assert store.read() is None
    events = [
        json.loads(line)
        for line in store.audit_path.read_text(encoding="utf-8").splitlines()
    ]
    assert events[-1]["action"] == "consented_release_dead_owner"
    assert events[-1]["owner"] == "embedding:12345:67890"


def test_consent_release_recovers_metadata_orphan_after_partial_cleanup(tmp_path, monkeypatch):
    now = [100.0]
    store = ExternalGpuReservationStore(
        tmp_path / "external-gpu-reservation", ttl_seconds=10, clock=lambda: now[0]
    )
    lease = store.reserve(_digest("owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="session")
    assert lease is not None
    now[0] = 111.0

    original_unlink = Path.unlink
    failed = [False]

    def fail_metadata_unlink_once(path, *args, **kwargs):
        if path == store.metadata_path and not failed[0]:
            failed[0] = True
            raise OSError("simulated crash window after digest removal")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_metadata_unlink_once)
    assert not store.release_with_consent(
        lease["generation"], consent=True, audit_reason="operator approved"
    )
    assert not store.path.exists()
    assert store.metadata_path.exists()

    monkeypatch.setattr(Path, "unlink", original_unlink)
    assert store.release_with_consent(
        lease["generation"], consent=True, audit_reason="recover interrupted release"
    )
    assert not store.metadata_path.exists()


def test_reserve_does_not_replace_metadata_orphan_after_cleanup_failure(tmp_path, monkeypatch):
    now = [100.0]
    store = ExternalGpuReservationStore(
        tmp_path / "external-gpu-reservation", ttl_seconds=10, clock=lambda: now[0]
    )
    old_lease = store.reserve(_digest("old-owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="old-session")
    assert old_lease is not None
    now[0] = 111.0

    original_unlink = Path.unlink
    failed = [False]

    def fail_metadata_unlink_once(path, *args, **kwargs):
        if path == store.metadata_path and not failed[0]:
            failed[0] = True
            raise OSError("simulated metadata cleanup failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_metadata_unlink_once)
    assert store.reserve(_digest("new-owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="new-session") is None
    assert not store.path.exists()
    assert store.metadata_path.exists()
    assert store.read() is None
    assert not store.claim_internal(_digest("internal-owner-token"))

    monkeypatch.setattr(Path, "unlink", original_unlink)
    assert store.release_with_consent(
        old_lease["generation"], consent=True, audit_reason="recover interrupted reserve cleanup"
    )
    assert not store.path.exists()
    assert not store.metadata_path.exists()
    assert store.reserve(_digest("new-owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="new-session") is not None


def test_reserve_keeps_expired_generation_when_digest_cleanup_fails(tmp_path, monkeypatch):
    now = [100.0]
    store = ExternalGpuReservationStore(
        tmp_path / "external-gpu-reservation", ttl_seconds=10, clock=lambda: now[0]
    )
    old_lease = store.reserve(_digest("old-owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="old-session")
    assert old_lease is not None
    now[0] = 111.0

    original_unlink = Path.unlink

    def fail_digest_unlink(path, *args, **kwargs):
        if path == store.path:
            raise OSError("simulated digest cleanup failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_digest_unlink)
    assert store.reserve(_digest("new-owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="new-session") is None
    assert store.path.exists()
    assert store.metadata_path.exists()
    assert store.read()["generation"] == old_lease["generation"]
    assert not store.claim_internal(_digest("internal-owner-token"))

    monkeypatch.setattr(Path, "unlink", original_unlink)
    assert store.release_with_consent(
        old_lease["generation"], consent=True, audit_reason="recover failed digest cleanup"
    )
    assert not store.path.exists()
    assert not store.metadata_path.exists()
    assert store.reserve(_digest("new-owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="new-session") is not None


def test_expired_release_retries_transient_metadata_sharing_violation(tmp_path, monkeypatch):
    now = [100.0]
    store = ExternalGpuReservationStore(
        tmp_path / "external-gpu-reservation", ttl_seconds=10, clock=lambda: now[0]
    )
    lease = store.reserve(_digest("owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="session")
    assert lease is not None
    now[0] = 111.0

    original_unlink = Path.unlink
    attempts = 0

    def fail_once_on_metadata(path, *args, **kwargs):
        nonlocal attempts
        if path == store.metadata_path and attempts == 0:
            attempts += 1
            error = OSError("simulated metadata sharing violation")
            error.winerror = 32
            raise error
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_once_on_metadata)
    assert store.reap_expired() is True
    assert attempts == 1
    assert not store.path.exists()
    assert not store.metadata_path.exists()
    assert store.reserve(_digest("new-owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="new-session") is not None


def test_consent_release_recovers_metadata_orphan_after_unlink_failure(tmp_path, monkeypatch):
    now = [100.0]
    store = ExternalGpuReservationStore(
        tmp_path / "external-gpu-reservation", ttl_seconds=10, clock=lambda: now[0]
    )
    lease = store.reserve(_digest("owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="session")
    assert lease is not None
    now[0] = 111.0

    original_unlink = Path.unlink
    failed = False

    def fail_first_metadata_unlink(path, *args, **kwargs):
        nonlocal failed
        if path == store.metadata_path and not failed:
            failed = True
            raise OSError("simulated metadata cleanup failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_first_metadata_unlink)
    assert not store.reap_expired()
    assert not store.path.exists()
    assert store.metadata_path.exists()
    assert store.read() is None

    assert store.release_with_consent(
        lease["generation"], consent=True, audit_reason="recover metadata cleanup"
    )
    assert not store.path.exists()
    assert not store.metadata_path.exists()
    audit = [json.loads(line) for line in store.audit_path.read_text(encoding="utf-8").splitlines()]
    assert audit[-1]["action"] == "consented_release_recovery"
    assert audit[-1]["generation"] == lease["generation"]


def test_consent_release_keeps_malformed_metadata_orphan_fail_closed(tmp_path):
    now = [100.0]
    store = ExternalGpuReservationStore(
        tmp_path / "external-gpu-reservation", ttl_seconds=10, clock=lambda: now[0]
    )
    lease = store.reserve(_digest("owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="session")
    assert lease is not None
    store.path.unlink()
    store.metadata_path.write_text("{malformed", encoding="utf-8")
    now[0] = 111.0

    assert not store.release_with_consent(
        lease["generation"], consent=True, audit_reason="operator approved"
    )
    assert store.metadata_path.exists()


def test_consent_release_of_active_lease_waits_for_expiry(tmp_path):
    now = [100.0]
    path = tmp_path / "external-gpu-reservation"
    owner = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: now[0])
    lease = owner.reserve(_digest("owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="session")
    assert lease is not None
    assert owner.renew(_digest("owner-token"), lease["generation"], state="active")
    other = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: now[0])

    assert not other.release_with_consent(lease["generation"], consent=True, audit_reason="operator approved")
    assert other.read()["state"] == "active"
    now[0] = 111.0
    assert other.release_with_consent(lease["generation"], consent=True, audit_reason="operator confirmed owner ended")
    assert other.read() is None


def test_consent_release_removes_active_reservation_when_owner_process_is_gone(tmp_path, monkeypatch):
    now = [100.0]
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, ttl_seconds=900, clock=lambda: now[0])
    lease = store.reserve(_digest("owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="reranker:424242:17")
    assert lease is not None
    assert store.renew(_digest("owner-token"), lease["generation"], state="active")
    monkeypatch.setattr("local_ai_hub.process_utils.process_is_alive", lambda pid: False)

    assert store.release_with_consent(
        lease["generation"], consent=True, audit_reason="operator approved after owner process exited"
    )
    assert store.read() is None


def test_consented_internal_release_requires_confirmed_dead_owner(tmp_path, monkeypatch):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, ttl_seconds=900, clock=lambda: 100.0)
    assert store.claim_internal(_digest("internal-work"))
    generation = store.read()["generation"]
    monkeypatch.setattr("local_ai_hub.process_utils.process_is_alive", lambda pid: None)
    assert not store.release_with_consent(generation, consent=True, audit_reason="operator review")
    monkeypatch.setattr("local_ai_hub.process_utils.process_is_alive", lambda pid: False)
    assert not store.release_with_consent(generation, consent=False, audit_reason="operator review")
    assert not store.release_with_consent("different-generation", consent=True, audit_reason="operator review")
    assert store.release_with_consent(generation, consent=True, audit_reason="operator confirmed provider stopped")
    assert store.read() is None

def test_consent_release_removes_active_embedding_reservation_when_owner_process_is_gone(tmp_path, monkeypatch):
    now = [100.0]
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, ttl_seconds=900, clock=lambda: now[0])
    lease = store.reserve(_digest("embedding-owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="embedding:424242:17")
    assert lease is not None
    assert store.renew(_digest("embedding-owner-token"), lease["generation"], state="active")
    monkeypatch.setattr("local_ai_hub.process_utils.process_is_alive", lambda pid: False)

    assert store.release_with_consent(
        lease["generation"], consent=True, audit_reason="operator approved after embedding owner exited"
    )
    assert store.read() is None


def test_consent_release_keeps_unknown_owner_type_fail_closed(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation", ttl_seconds=900, clock=lambda: 100.0)
    lease = store.reserve(_digest("unknown-owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="unknown-worker:424242:17")
    assert lease is not None
    assert store.renew(_digest("unknown-owner-token"), lease["generation"], state="active")
    monkeypatch.setattr("local_ai_hub.process_utils.process_is_alive", lambda pid: False)

    assert not store.release_with_consent(
        lease["generation"], consent=True, audit_reason="unknown owner type remains fail-closed"
    )
    assert store.read() is not None


def test_consent_release_keeps_active_reservation_when_process_liveness_is_unknown(tmp_path, monkeypatch):
    now = [100.0]
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, ttl_seconds=900, clock=lambda: now[0])
    lease = store.reserve(_digest("owner-token"), owner_vram_budget_bytes=16 * 1024**3, owner="reranker:424242:17")
    assert lease is not None
    assert store.renew(_digest("owner-token"), lease["generation"], state="active")
    monkeypatch.setattr("local_ai_hub.process_utils.process_is_alive", lambda pid: None)

    assert not store.release_with_consent(
        lease["generation"], consent=True, audit_reason="owner status is unknown"
    )
    assert store.read() is not None


def test_legacy_digest_record_stays_fail_closed(tmp_path):
    path = tmp_path / "external-gpu-reservation"
    path.write_text(_digest("old-token"), encoding="ascii")
    store = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: 10000.0)

    assert store.read() is None
    assert store.reserve(_digest("new-token"), owner_vram_budget_bytes=16 * 1024**3, owner="new") is None
    assert path.read_text(encoding="ascii") == _digest("old-token")


def test_corrupt_metadata_is_not_reaped_or_replaced(tmp_path):
    path = tmp_path / "external-gpu-reservation"
    path.write_text("not-a-reservation", encoding="ascii")
    store = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: 10000.0)

    assert store.read() is None
    assert store.reserve(_digest("new-token"), owner_vram_budget_bytes=16 * 1024**3, owner="new") is None
    assert path.read_text(encoding="ascii") == "not-a-reservation"


def test_internal_and_external_claims_share_one_atomic_fence(tmp_path):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: 100.0)
    assert store.claim_internal(_digest("internal"))
    assert store.reserve(_digest("external"), owner_vram_budget_bytes=16 * 1024**3, owner="external") is None
    assert store.release_internal(_digest("internal"))
    assert store.reserve(_digest("external"), owner_vram_budget_bytes=16 * 1024**3, owner="external") is not None


def test_internal_release_retries_windows_sharing_violation(tmp_path, monkeypatch):
    path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(path, ttl_seconds=10, clock=lambda: 100.0)
    digest = _digest("internal")
    assert store.claim_internal(digest)
    original_unlink = Path.unlink
    attempts = 0

    def unlink_with_transient_sharing_violation(candidate, *args, **kwargs):
        nonlocal attempts
        if candidate == path and attempts == 0:
            attempts += 1
            error = OSError("simulated Windows sharing violation")
            error.winerror = 32
            raise error
        if candidate == path:
            attempts += 1
        return original_unlink(candidate, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink_with_transient_sharing_violation)

    assert store.release_internal(digest) is True
    assert attempts == 2
    assert not path.exists()


def test_competing_external_reservations_have_one_winner(tmp_path):
    path = tmp_path / "external-gpu-reservation"
    stores = [ExternalGpuReservationStore(path) for _ in range(12)]
    with ThreadPoolExecutor(max_workers=len(stores)) as pool:
        results = list(pool.map(lambda pair: pair[1].reserve(_digest(f"token-{pair[0]}"), owner_vram_budget_bytes=16 * 1024**3, owner=f"owner-{pair[0]}"), enumerate(stores)))
    assert sum(result is not None for result in results) == 1


@pytest.mark.parametrize("ttl", [float("nan"), float("inf"), float("-inf"), 0, -1, True])
def test_lease_ttl_must_be_positive_finite_number(tmp_path, ttl):
    with pytest.raises(ValueError):
        ExternalGpuReservationStore(tmp_path / "reservation", ttl_seconds=ttl)


def test_coordination_mcp_contract_exposes_status_and_consented_release():
    contract = operation_contract("local_ai_coord")
    assert "gpu_reservation_status" in contract["action_order"]
    assert "gpu_reservation_release" in contract["action_order"]
    assert "gpu_reservation_release_authorized" in contract["action_order"]
    assert not validate_operation_arguments("local_ai_coord", "gpu_reservation_status", {
        "action": "gpu_reservation_status",
    })
    assert validate_operation_arguments("local_ai_coord", "gpu_reservation_release", {
        "action": "gpu_reservation_release",
    })
    assert not validate_operation_arguments("local_ai_coord", "gpu_reservation_release", {
        "action": "gpu_reservation_release",
        "generation": "generation-1",
        "consent": True,
        "audit_reason": "operator confirmed stale owner is gone",
    })
    assert not validate_operation_arguments("local_ai_coord", "gpu_reservation_release_authorized", {
        "action": "gpu_reservation_release_authorized",
        "consent": True,
        "audit_reason": "operator authorized release without owner inspection",
    })
    assert validate_operation_arguments("local_ai_coord", "gpu_reservation_release_authorized", {
        "action": "gpu_reservation_release_authorized",
    })


pytestmark = pytest.mark.slow
