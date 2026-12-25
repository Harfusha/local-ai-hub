from __future__ import annotations

import threading
from types import SimpleNamespace
from unittest.mock import Mock

from local_ai_hub.background_gpu import IdleGPUWorker
from local_ai_hub.preprocess_scheduler import PreprocessSchedulerMixin
from local_ai_hub.scheduler import AffinityScheduler
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore


GIB = 1024**3
MODEL = 'qwen3.5:4b-q4_K_M'
LEASE = {'state': 'admitted', 'lease_id': 'lease', 'owner': 'preprocess-runtime:test',
         'generation': 'generation', 'requested_bytes': 3 * GIB}


def worker(tmp_path, *, admitted=True):
    instance = IdleGPUWorker.__new__(IdleGPUWorker)
    instance.config = {'server': {'state_dir': str(tmp_path)}, 'preprocessing': {}}
    instance._bg_config = {'_preprocessing_cuda': {'name': 'NVIDIA', 'model_dir': str(tmp_path)}}
    instance._closed = False
    instance.enabled = True
    instance.model = MODEL
    instance._startup_circuit_open = instance._stop_unconfirmed = False
    instance._lock, instance._setup_lock = threading.RLock(), threading.RLock()
    instance._lease = False
    instance._shared_capacity_lease = None
    instance._shared_yield_requested = False
    instance._active, instance._retry_after = 0, 0.0
    instance._cancel = threading.Event()
    instance._idle_release_timer = None
    instance._idle_release_seconds = 30
    instance.idle_seconds = 60
    instance._resident_model = None
    instance._stats = {'sessions': 0, 'idle_rejections': 0, 'failed': 0, 'preemptions': 0}
    instance._model_details = []
    instance._first_card_session = None
    instance._consecutive_start_failures = 0
    instance._last_error = None
    instance._shared_capacity_owner = LEASE['owner']
    instance.profile_retry_cooldown = 120
    instance.cpu_fallback_enabled = False
    instance._cuda_preprocessing_required_bytes = lambda _model: 3 * GIB
    instance._cuda_preprocessing_fit = lambda _model: True
    instance._verified_background_model_details = lambda _model: [{'name': MODEL}]
    instance.scheduler = SimpleNamespace(
        acquire_background_gpu=Mock(return_value=False), release_background_gpu=Mock(return_value=True),
        acquire_preprocessing_gpu_capacity=Mock(return_value=LEASE if admitted else {
            'state': 'rejected', 'reason': 'insufficient_capacity'}),
        release_preprocessing_gpu_capacity=Mock(return_value=True),
        foreground_shared_capacity_needs_drain=Mock(return_value=False),
        foreground_busy=lambda: True, foreground_idle_seconds=lambda: 0,
    )
    state = {'online': False}
    def start():
        state['online'] = True
        return True
    def stop():
        state['online'] = False
        return True
    instance.runtime = SimpleNamespace(is_online=lambda: state['online'],
        ensure_running=Mock(side_effect=start), managed_profile_status=lambda: {'managed': True},
        prepare_model=Mock(), stop_managed_server=Mock(side_effect=stop))
    return instance


def test_shared_cuda_loads_once_during_live_foreground_and_preserves_its_model(tmp_path):
    instance = worker(tmp_path)
    assert instance._acquire_session()
    assert instance._acquire_session()
    assert instance._foreground_requested() is False
    assert instance._cpu_foreground_requested() is True
    assert instance.preempt_foreground() is True
    instance.scheduler.acquire_background_gpu.assert_not_called()
    instance.scheduler.acquire_preprocessing_gpu_capacity.assert_called_once_with(LEASE['owner'], 3 * GIB)
    instance.runtime.prepare_model.assert_called_once_with(MODEL, unload_others=True)
    instance.runtime.stop_managed_server.assert_not_called()
    assert instance._stop_and_release_gpu()
    instance.scheduler.release_preprocessing_gpu_capacity.assert_called_once_with(LEASE)
    instance.scheduler.release_background_gpu.assert_not_called()


def test_capacity_denial_never_unloads_foreground_or_starts_runner(tmp_path):
    instance = worker(tmp_path, admitted=False)
    assert not instance._acquire_session()
    instance.scheduler.acquire_preprocessing_gpu_capacity.assert_called_once()
    instance.scheduler.acquire_background_gpu.assert_not_called()
    instance.runtime.ensure_running.assert_not_called()
    assert not instance._lease


def test_explicit_exclusive_preprocessing_keeps_old_idle_admission(tmp_path):
    from local_ai_hub.operational_mode import set_operational_mode
    instance = worker(tmp_path)
    set_operational_mode(tmp_path, 'preprocessing')
    assert not instance.shared_gpu_ready()
    instance.scheduler.foreground_busy = lambda: False
    instance.scheduler.acquire_background_gpu.return_value = True
    assert instance._acquire_session()
    instance.scheduler.acquire_background_gpu.assert_called_once()
    instance.scheduler.acquire_preprocessing_gpu_capacity.assert_not_called()
    assert instance._stop_and_release_gpu()
    instance.scheduler.release_background_gpu.assert_called_once()


def test_foreground_capacity_shortage_drains_active_call_and_releases_only_owned_lease(tmp_path):
    instance = worker(tmp_path)
    assert instance._acquire_session()
    instance._active = 1
    instance.scheduler.foreground_shared_capacity_needs_drain.return_value = True
    assert instance.preempt_foreground() is True
    assert instance._foreground_requested() is False  # don't cancel accepted inference
    assert not instance._acquire_session()  # no new work
    instance.runtime.stop_managed_server.assert_not_called()
    instance._active = 0
    instance._schedule_idle_release()
    instance.runtime.stop_managed_server.assert_called_once()
    instance.scheduler.release_preprocessing_gpu_capacity.assert_called_once_with(LEASE)
    instance.scheduler.release_background_gpu.assert_not_called()


def test_shared_release_unconfirmed_retains_receipt_and_blocks_new_work(tmp_path):
    instance = worker(tmp_path)
    assert instance._acquire_session()
    instance.scheduler.release_preprocessing_gpu_capacity.return_value = False
    assert not instance._stop_and_release_gpu()
    assert instance._shared_capacity_lease == LEASE
    assert instance._stop_unconfirmed
    assert not instance._acquire_session()
    instance.scheduler.release_background_gpu.assert_not_called()


def test_preprocess_dispatcher_keeps_shared_ready_route_during_foreground():
    instance = PreprocessSchedulerMixin.__new__(PreprocessSchedulerMixin)
    instance._stop = threading.Event()
    instance._paused = threading.Event()
    instance._background_work_allowed = lambda: True
    instance.scheduler = SimpleNamespace(foreground_busy=lambda: True)
    instance.cpu_runs_during_foreground = False
    instance.background_gpu = SimpleNamespace(shared_gpu_ready=lambda: True, ready=lambda: True)
    assert instance._gpu_yield() is False
    instance.background_gpu.shared_gpu_ready = lambda: False
    assert instance._gpu_yield() is True


def scheduler(tmp_path, monkeypatch):
    import local_ai_hub.scheduler as scheduler_module
    instance = AffinityScheduler.__new__(AffinityScheduler)
    instance.config = {}
    instance._cond = threading.Condition()
    instance._external_gpu_store = ExternalGpuReservationStore(tmp_path / 'gpu')
    instance._owned_internal_gpu_digest = lambda: None
    instance._resource_status = lambda: {'available': True, 'sample_age_seconds': .1,
                'vram_total_mb': 16384, 'vram_available_mb': 8192}
    instance._switching = instance._gpu_prepare_in_progress = instance._foreground_preempting = False
    instance._background_gpu_lease = False
    instance._pending = []
    instance._shared_preprocessing_gpu_lease = None
    monkeypatch.setattr(scheduler_module, 'opencode_has_priority', lambda: False)
    return instance


def test_scheduler_shared_preprocessing_uses_generation_bound_capacity_and_never_legacy_lease(tmp_path, monkeypatch):
    instance = scheduler(tmp_path, monkeypatch)
    lease = instance.acquire_preprocessing_gpu_capacity('preprocess-runtime:test', 3 * GIB)
    assert lease['state'] == 'admitted'
    assert instance._external_gpu_store.capacity_snapshot()['leases'][0]['lease_id'] == lease['lease_id']
    assert instance._background_gpu_lease is False
    assert instance.release_preprocessing_gpu_capacity(lease)
    assert instance._external_gpu_store.capacity_snapshot()['leases'] == []


def test_scheduler_preprocessing_respects_live_model_load_and_opencode_headroom(tmp_path, monkeypatch):
    import local_ai_hub.scheduler as scheduler_module
    instance = scheduler(tmp_path, monkeypatch)
    instance._switching = True
    assert instance.acquire_preprocessing_gpu_capacity('preprocess-runtime:test', 3 * GIB)['state'] == 'rejected'
    instance._switching = False
    monkeypatch.setattr(scheduler_module, 'opencode_has_priority', lambda: True)
    denied = instance.acquire_preprocessing_gpu_capacity('preprocess-runtime:test', 6 * GIB)
    assert denied['reason'] == 'opencode_gpu_headroom'
    assert instance._external_gpu_store.capacity_snapshot()['leases'] == []


def test_scheduler_verified_resident_request_bypasses_preprocessor_cold_load_but_new_fit_is_checked(tmp_path, monkeypatch):
    instance = scheduler(tmp_path, monkeypatch)
    lease = instance.acquire_preprocessing_gpu_capacity('preprocess-runtime:test', 3 * GIB)
    resident = {'vram_admission': 'admitted', 'vram_estimate_source': 'resident',
                'vram_incremental_required_bytes': 0}
    job = SimpleNamespace(background=False, execution_resource=None, model='main',
                          task_strategy=None, admission=resident)
    instance._pending = [job]
    assert instance._foreground_can_keep_shared_preprocessing(job)
    instance._admission = Mock(return_value=resident)
    assert not instance.foreground_shared_capacity_needs_drain()
    job.admission = {'vram_admission': 'deferred'}
    assert not instance._foreground_can_keep_shared_preprocessing(job)
    instance._admission.return_value = {'vram_admission': 'deferred',
        'vram_incremental_required_bytes': 5 * GIB, 'vram_admission_budget_bytes': 2 * GIB}
    assert instance.foreground_shared_capacity_needs_drain()
    instance._admission.return_value = {'vram_admission': 'adaptive', 'vram_estimate_source': 'runner_adaptive_moe_fit'}
    assert instance.foreground_shared_capacity_needs_drain()
    assert instance.release_preprocessing_gpu_capacity(lease)
    assert instance.acquire_preprocessing_gpu_capacity('preprocess-runtime:test', GIB)['reason'] == 'foreground_model_preparing'


def test_scheduler_shared_reservation_binds_exact_internal_owner_generation(tmp_path, monkeypatch):
    import hashlib
    instance = scheduler(tmp_path, monkeypatch)
    digest = hashlib.sha256(b'synthetic-internal-owner').hexdigest()
    assert instance._external_gpu_store.claim_internal(digest)
    instance._owned_internal_gpu_digest = lambda: digest
    lease = instance.acquire_preprocessing_gpu_capacity('preprocess-runtime:test', 3 * GIB)
    assert lease['reservation_generation'] == f'internal:{digest}'
    assert not instance.release_preprocessing_gpu_capacity({**lease, 'generation': 'wrong'})
    assert not instance._external_gpu_store.release_internal(digest)
    assert instance.release_preprocessing_gpu_capacity(lease)
    assert instance._external_gpu_store.release_internal(digest)
