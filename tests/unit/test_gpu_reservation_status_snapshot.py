import threading
import time
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor

from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.scheduler import AffinityScheduler


def _scheduler(store):
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._external_gpu_store = store
    scheduler._cond = threading.Condition()
    scheduler._internal_gpu_digest = None
    scheduler._internal_gpu_uncertain = False
    return scheduler


def test_status_does_not_mix_absent_record_with_a_new_owner(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / 'gpu')
    old_read = store.read

    def interleaved_read():
        record = old_read()
        assert record is None
        store.reserve('a' * 64, owner_vram_budget_bytes=16 * 1024**3, owner='new-owner')
        return record

    monkeypatch.setattr(store, 'read', interleaved_read)
    result = _scheduler(store).gpu_reservation_operation(action='status')
    assert result['state'] in {'free', 'active', 'idle'}
    assert result.get('manual_intervention_required') is not True


def test_external_status_does_not_wait_for_busy_scheduler_condition(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    reservation = store.reserve("a" * 64, owner_vram_budget_bytes=16 * 1024**3, owner="resident-host")
    assert reservation is not None
    scheduler = _scheduler(store)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with scheduler._cond:
            status = pool.submit(scheduler.gpu_reservation_operation, action="status").result(timeout=2)
        assert status["generation"] == reservation["generation"]
        assert status["owner"] == "resident-host"
        assert status["blocking_capacity_leases_count"] == 0
        assert status["reaped"] is False


def test_status_keeps_malformed_reservation_fail_closed(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / 'gpu')
    store.path.write_text('invalid', encoding='utf-8')
    result = _scheduler(store).gpu_reservation_operation(action='status')
    assert result['state'] == 'unknown'
    assert result['reservation_present'] is True
    assert result['manual_intervention_required'] is True
    assert result['reason_code'] == 'reservation_fence_unreadable'
    assert store.path.read_text(encoding='utf-8') == 'invalid'


def test_status_explains_ownerless_fence_without_releasing_it(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / 'gpu')
    digest = 'd' * 64
    store.path.write_text(digest, encoding='ascii')

    result = _scheduler(store).gpu_reservation_operation(action='status')

    assert result['state'] == 'unknown'
    assert result['reason_code'] == 'reservation_fence_without_owner_metadata'
    assert store.path.read_text(encoding='ascii') == digest


def test_scheduler_keeps_expired_idle_fence_without_owner_metadata(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / 'gpu', ttl_seconds=1)
    digest = 'f' * 64
    store.path.write_text(digest, encoding='ascii')
    scheduler = _scheduler(store)
    scheduler._external_gpu_path = store.path
    scheduler._internal_gpu_digest = digest
    scheduler._internal_gpu_uncertain = True
    scheduler._internal_gpu_uncertain_since = time.monotonic() - 2
    scheduler._inflight = 0
    scheduler._switching = False
    scheduler._gpu_prepare_in_progress = False
    scheduler._background_gpu_lease = None

    assert scheduler._external_gpu_reserved() is True
    assert store.path.read_text(encoding="ascii") == digest


def test_scheduler_keeps_expired_internal_fence_while_gpu_work_is_active(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / 'gpu', ttl_seconds=1)
    digest = 'g' * 64
    store.path.write_text(digest, encoding='ascii')
    scheduler = _scheduler(store)
    scheduler._external_gpu_path = store.path
    scheduler._internal_gpu_digest = digest
    scheduler._internal_gpu_uncertain = True
    scheduler._internal_gpu_uncertain_since = time.monotonic() - 2
    scheduler._inflight = 1
    scheduler._switching = False
    scheduler._gpu_prepare_in_progress = False
    scheduler._background_gpu_lease = None

    assert scheduler._external_gpu_reserved() is True
    assert store.path.read_text(encoding='ascii') == digest
    assert scheduler._internal_gpu_uncertain is True


def test_scheduler_keeps_expired_fence_when_digest_is_not_its_own(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / 'gpu', ttl_seconds=1)
    store.path.write_text('h' * 64, encoding='ascii')
    scheduler = _scheduler(store)
    scheduler._external_gpu_path = store.path
    scheduler._internal_gpu_digest = 'i' * 64
    scheduler._internal_gpu_uncertain = True
    scheduler._internal_gpu_uncertain_since = time.monotonic() - 2
    scheduler._inflight = 0
    scheduler._switching = False
    scheduler._gpu_prepare_in_progress = False
    scheduler._background_gpu_lease = None

    assert scheduler._external_gpu_reserved() is True
    assert store.path.read_text(encoding='ascii') == 'h' * 64
    assert scheduler._internal_gpu_uncertain is True


def test_expired_internal_status_reports_pid_without_releasing_fence(tmp_path, monkeypatch):
    from local_ai_hub import process_utils

    now = [1000.0]
    store = ExternalGpuReservationStore(tmp_path / "gpu", ttl_seconds=1, clock=lambda: now[0])
    assert store.claim_internal("a" * 64)
    now[0] += 2
    scheduler = _scheduler(store)
    for alive, expected in ((True, "alive"), (False, "absent"), (None, "unknown")):
        monkeypatch.setattr(process_utils, "process_is_alive", lambda _pid, value=alive: value)
        # Scheduler uses wall time for its status expiry check.
        monkeypatch.setattr("local_ai_hub.scheduler.time.time", lambda: now[0])
        result = scheduler.gpu_reservation_operation(action="status")
        assert result["owner_process_state"] == expected
        assert result["manual_intervention_required"] is True
        assert result["reason_code"] == "expired_internal_fence_requires_operator_resolution"
        assert store.path.exists()
        assert result["reaped"] is False


def test_status_observes_expired_reservation_without_reaping(tmp_path):
    now = [1000.0]
    store = ExternalGpuReservationStore(
        tmp_path / 'gpu', ttl_seconds=1, clock=lambda: now[0]
    )
    store.reserve('e' * 64, owner_vram_budget_bytes=16 * 1024**3, owner='expired-owner')
    now[0] += 2

    result = _scheduler(store).gpu_reservation_operation(action='status')

    assert result['state'] == 'idle'
    assert result['expired'] is True
    assert result['reaped'] is False
    assert store.path.exists()


def test_desktop_snapshot_reports_expired_reservation_without_reaping(tmp_path):
    now = [1000.0]
    store = ExternalGpuReservationStore(
        tmp_path / 'gpu', ttl_seconds=1, clock=lambda: now[0]
    )
    store.reserve('e' * 64, owner_vram_budget_bytes=16 * 1024**3, owner='expired-owner')
    now[0] += 2

    result = _scheduler(store).gpu_reservation_snapshot()

    assert result == {
        'success': True,
        'reservation_present': True,
        'state': 'idle',
        'expired': True,
        'manual_intervention_required': False,
    }
    assert store.path.exists()
    assert store.read()['owner'] == 'expired-owner'


def test_status_exposes_bounded_identities_of_blocking_capacity_leases(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / 'gpu')
    reservation = store.reserve(
        'e' * 64, owner_vram_budget_bytes=16 * 1024**3, owner='embedding:123:456'
    )
    leases = [store.acquire_capacity_lease(
        owner=f'laya:task-{index}', requested_bytes=1024**3,
        total_bytes=16 * 1024**3, available_bytes=16 * 1024**3,
        expected_reservation_generation=reservation['generation'],
    ) for index in range(9)]

    result = _scheduler(store).gpu_reservation_operation(action='status')

    assert result['blocking_capacity_leases_count'] == 9
    assert result['blocking_capacity_leases_truncated'] is True
    assert len(result['blocking_capacity_leases']) == 8
    assert all(set(item) == {'lease_id', 'owner', 'generation', 'requested_bytes', 'created_at'}
               for item in result['blocking_capacity_leases'])
    assert result['blocking_capacity_leases'][0]['lease_id'] == leases[0]['lease_id']
    assert all('token_digest' not in item for item in result['blocking_capacity_leases'])


def test_status_snapshot_and_competing_reservation_are_serialized(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / 'gpu')
    scheduler = _scheduler(store)
    reading, attempted, allow_read = threading.Event(), threading.Event(), threading.Event()
    old_read = store._read_unlocked

    def held_read():
        reading.set()
        assert allow_read.wait(5)
        return old_read()

    monkeypatch.setattr(store, 'reap_expired', lambda: False)
    monkeypatch.setattr(store, '_read_unlocked', held_read)
    with ThreadPoolExecutor(max_workers=2) as pool:
        status_future = pool.submit(scheduler.gpu_reservation_operation, action='status')
        assert reading.wait(5)

        def reserve():
            attempted.set()
            return store.reserve('b' * 64, owner_vram_budget_bytes=16 * 1024**3, owner='new-owner')

        reserve_future = pool.submit(reserve)
        assert attempted.wait(5)
        allow_read.set()
        status = status_future.result(timeout=5)
        reservation = reserve_future.result(timeout=5)

    assert status['state'] == 'free' and status['reservation_present'] is False
    assert reservation['owner'] == 'new-owner'


def test_scheduler_gpu_check_reads_store_under_one_cross_process_lock(tmp_path, monkeypatch):
    store = ExternalGpuReservationStore(tmp_path / 'gpu')
    store.reserve('c' * 64, owner_vram_budget_bytes=16 * 1024**3, owner='another-scheduler')
    scheduler = _scheduler(store)
    scheduler._external_gpu_path = store.path

    lock_count = 0
    original_locked = store._locked

    @contextmanager
    def counted_locked():
        nonlocal lock_count
        lock_count += 1
        with original_locked():
            yield

    monkeypatch.setattr(store, '_locked', counted_locked)

    assert scheduler._external_gpu_reserved() is True
    assert lock_count == 1


def test_snapshot_reports_capacity_without_external_reservation(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    lease = store.acquire_capacity_lease(
        owner="fixture", requested_bytes=10, total_bytes=100, available_bytes=100,
    )
    assert lease is not None
    status = _scheduler(store).gpu_reservation_snapshot()
    assert status["state"] == "capacity_leased"
    assert status["reservation_present"] is False
    assert status["manual_intervention_required"] is False
    assert store.has_capacity_lease()


def test_snapshot_reports_unreadable_capacity_as_unknown(tmp_path):
    store = ExternalGpuReservationStore(tmp_path / "gpu")
    store.capacity_leases_path.write_text("invalid", encoding="utf-8")
    status = _scheduler(store).gpu_reservation_snapshot()
    assert status["state"] == "unknown"
    assert status["reason_code"] == "gpu_capacity_store_unavailable"
    assert store.capacity_leases_path.read_text(encoding="utf-8") == "invalid"
