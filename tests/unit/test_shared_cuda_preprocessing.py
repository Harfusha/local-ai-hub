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
    instance._stats = {'sessions': 0, 'idle_rejections': 0, 'failed': 0, 'preemptions': 0, 'profile_rejections': 0}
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


def test_preprocess_dispatcher_keeps_verified_npu_route_during_foreground():
    instance = PreprocessSchedulerMixin.__new__(PreprocessSchedulerMixin)
    instance._stop = threading.Event()
    instance._paused = threading.Event()
    instance._background_work_allowed = lambda: True
    instance.scheduler = SimpleNamespace(foreground_busy=lambda: True)
    instance.cpu_runs_during_foreground = False
    instance.background_gpu = SimpleNamespace(
        shared_gpu_ready=lambda: False, npu_background_ready=lambda: True, ready=lambda: False,
    )
    assert instance._gpu_yield() is False
    instance.background_gpu.npu_background_ready = lambda: False
    assert instance._gpu_yield() is True


def test_gemma_npu_readiness_ignores_foreground_only_with_admission(tmp_path, monkeypatch):
    from local_ai_hub.operational_mode import OperationalMode
    monkeypatch.setattr(
        "local_ai_hub.operational_mode.load_operational_mode",
        lambda _state: SimpleNamespace(mode="active", degraded=False),
    )
    monkeypatch.setattr("local_ai_hub.operational_mode.preprocessing_mode_ready", lambda *_: False)

    instance = IdleGPUWorker.__new__(IdleGPUWorker)
    instance.config = {"server": {"state_dir": str(tmp_path)}}
    instance._bg_config = {"_preprocessing_npu": {"device": "OPENVINO2"}}
    instance.model = "gemma4:e2b-it-qat-q4_0"
    instance.enabled = True
    instance._primary_structured_model_unsupported = False
    instance._cpu_route_unavailable = False
    instance.cpu_fallback_enabled = False
    instance._stop_unconfirmed = False
    instance._cancel = threading.Event()
    instance._lock = threading.RLock()
    instance._lease = False
    instance._refresh_registered_cpu_route = lambda: None
    instance._gpu_startup_candidate_ready = lambda: True
    instance.shared_gpu_ready = lambda: False
    instance._idle_grace = lambda: 60.0
    state = {"gpu_admission_state": "available"}
    instance.scheduler = SimpleNamespace(
        foreground_busy=lambda: True,
        foreground_idle_seconds=lambda: 0.0,
        status=lambda: dict(state),
    )
    instance.runtime = SimpleNamespace(is_online=lambda: True)

    assert instance.npu_background_ready() is True
    state["gpu_admission_state"] = "foreground_priority"
    assert instance.npu_background_ready() is False
    state["gpu_admission_state"] = "background_lease"
    instance._lease = True
    assert instance.npu_background_ready() is True
    instance._cancel.set()
    assert instance.npu_background_ready() is False


def test_gemma_npu_generation_is_not_cancelled_by_foreground_activity(tmp_path):
    instance = worker(tmp_path)
    instance._bg_config = {"_preprocessing_npu": {"device": "OPENVINO2"}}
    instance.model = "gemma4:e2b-it-qat-q4_0"
    instance.scheduler.foreground_busy = lambda: True
    assert instance._foreground_requested() is False
    instance._cancel.set()
    assert instance._foreground_requested() is True
    instance._cancel.clear()
    instance.model = "other-model"
    assert instance._foreground_requested() is True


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
    instance._foreground_generation, instance._active_model, instance._active_since = 0, "main", 1.0
    instance._internal_gpu_digest = instance._external_gpu_generation = None
    instance._internal_gpu_uncertain = False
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


def _expired_preprocessing_sample(instance, monkeypatch, *, free_mib=8192, fresh=True):
    import time
    from local_ai_hub import vram_balancer as vram_module

    started, release = threading.Event(), threading.Event()
    calls = []

    def probe(**kwargs):
        calls.append(kwargs)
        started.set()
        assert release.wait(5)
        return {'available': True, 'vendor': 'nvidia', 'backend': 'cuda',
                'vram_total_mb': 16384, 'vram_used_mb': 16384 - free_mib,
                'vram_available_mb': free_mib, 'timestamp': time.time() - (0 if fresh else 9)}

    monkeypatch.setattr(vram_module, 'get_gpu_telemetry', probe)
    monkeypatch.setattr(vram_module, 'get_host_resource_telemetry', lambda: {})
    balancer = vram_module.VRAMBalancer()
    balancer._last_status = {'available': True, 'pressure_level': 'nominal',
        'vram_total_mb': 16384, 'vram_available_mb': 8192,
        'sample_timestamp': time.time() - 3, 'sample_age_seconds': 3,
        'telemetry_stale': False}
    balancer._last_check_time = time.monotonic() - 3
    instance.runtime = SimpleNamespace(vram_balancer=balancer)
    instance._resource_status = balancer.status
    return balancer, started, release, calls


def _preprocessing_probe_case(instance, monkeypatch, *, during_probe=None, free_mib=8192, fresh=True):
    balancer, started, release, calls = _expired_preprocessing_sample(
        instance, monkeypatch, free_mib=free_mib, fresh=fresh)
    results = []
    worker = threading.Thread(target=lambda: results.append(
        instance.acquire_preprocessing_gpu_capacity('preprocess-runtime:test', 3 * GIB)))
    worker.start()
    try:
        assert started.wait(1)
        # The real probe is deliberately blocked. Foreground can still enqueue.
        assert instance._cond.acquire(timeout=0.5)
        try:
            if during_probe is not None:
                during_probe(instance)
        finally:
            instance._cond.release()
    finally:
        release.set()
        worker.join(timeout=3)
        with balancer._condition:
            assert balancer._condition.wait_for(lambda: not balancer._sampling_workers, timeout=2)
    assert not worker.is_alive()
    assert len(calls) == 1
    assert len(results) == 1
    return results[0]


def test_shared_preprocessing_joins_one_expired_telemetry_probe_outside_queue_lock(tmp_path, monkeypatch):
    instance = scheduler(tmp_path, monkeypatch)
    result = _preprocessing_probe_case(instance, monkeypatch)
    assert result['state'] == 'admitted'
    assert instance.release_preprocessing_gpu_capacity(result)


def test_shared_preprocessing_probe_completed_before_join_is_not_repeated(tmp_path, monkeypatch):
    instance = scheduler(tmp_path, monkeypatch)
    balancer, started, release, calls = _expired_preprocessing_sample(instance, monkeypatch)
    real_wait = instance._wait_for_pending_gpu_sample

    def join_after_completion(resource, max_wait, **kwargs):
        assert resource['telemetry_error'] == 'sample_pending'
        assert started.wait(1)
        release.set()
        with balancer._condition:
            assert balancer._condition.wait_for(lambda: not balancer._sampling_workers, timeout=2)
        return real_wait(resource, max_wait, **kwargs)

    monkeypatch.setattr(instance, '_wait_for_pending_gpu_sample', join_after_completion)
    try:
        result = instance.acquire_preprocessing_gpu_capacity('preprocess-runtime:test', 3 * GIB)
        assert result['state'] == 'admitted'
        assert len(calls) == 1
        assert instance.release_preprocessing_gpu_capacity(result)
    finally:
        release.set()


def test_shared_preprocessing_stalled_probe_defers_without_replacement(tmp_path, monkeypatch):
    import local_ai_hub.scheduler as scheduler_module
    instance = scheduler(tmp_path, monkeypatch)
    monkeypatch.setattr(scheduler_module, '_SHARED_GPU_SAMPLE_WAIT_SECONDS', 0.03, raising=False)
    balancer, started, release, calls = _expired_preprocessing_sample(instance, monkeypatch)
    try:
        result = instance.acquire_preprocessing_gpu_capacity('preprocess-runtime:test', 3 * GIB)
        assert started.is_set()
        assert result == {'state': 'rejected', 'reason': 'vram_telemetry_stale'}
        assert balancer._sampling and len(calls) == 1
        assert instance._external_gpu_store.capacity_snapshot()['leases'] == []
    finally:
        release.set()
        with balancer._condition:
            assert balancer._condition.wait_for(lambda: not balancer._sampling_workers, timeout=2)


def test_shared_preprocessing_rechecks_foreground_generation_after_probe(tmp_path, monkeypatch):
    instance = scheduler(tmp_path, monkeypatch)
    instance._foreground_generation = 2

    def foreground_completed_during_probe(owner):
        owner._foreground_generation += 1

    result = _preprocessing_probe_case(instance, monkeypatch, during_probe=foreground_completed_during_probe)
    assert result == {'state': 'rejected', 'reason': 'foreground_model_preparing'}
    assert instance._external_gpu_store.capacity_snapshot()['leases'] == []


def test_shared_preprocessing_rechecks_switch_and_external_generation_during_probe(tmp_path, monkeypatch):
    instance = scheduler(tmp_path, monkeypatch)
    result = _preprocessing_probe_case(instance, monkeypatch,
        during_probe=lambda owner: setattr(owner, '_switching', True))
    assert result == {'state': 'rejected', 'reason': 'foreground_model_preparing'}
    instance._switching = False
    result = _preprocessing_probe_case(instance, monkeypatch,
        during_probe=lambda owner: setattr(owner, '_external_gpu_generation', 'changed-generation'))
    assert result == {'state': 'rejected', 'reason': 'foreground_model_preparing'}
    assert instance._external_gpu_store.capacity_snapshot()['leases'] == []


def test_shared_preprocessing_fresh_probe_preserves_reservation_generation_cas(tmp_path, monkeypatch):
    import hashlib
    instance = scheduler(tmp_path, monkeypatch)
    store = instance._external_gpu_store
    first_digest = hashlib.sha256(b'first-owner').hexdigest()
    second_digest = hashlib.sha256(b'second-owner').hexdigest()
    first = store.reserve(first_digest, owner='external-first', owner_vram_budget_bytes=16 * GIB)
    assert first is not None
    real_acquire = store.acquire_capacity_lease
    replaced = []

    def replace_before_commit(**kwargs):
        assert kwargs['expected_reservation_generation'] == first['generation']
        assert store.release(first_digest, first['generation'])
        new = store.reserve(second_digest, owner='external-second', owner_vram_budget_bytes=16 * GIB)
        assert new is not None
        replaced.append(new['generation'])
        return real_acquire(**kwargs)

    monkeypatch.setattr(store, 'acquire_capacity_lease', replace_before_commit)
    result = _preprocessing_probe_case(instance, monkeypatch)
    assert result == {'state': 'rejected', 'reason': 'insufficient_capacity'}
    assert len(replaced) == 1 and replaced[0] != first['generation']
    assert store.capacity_snapshot()['leases'] == []
    assert store.release(second_digest, replaced[0])


def test_shared_preprocessing_fresh_cache_does_not_force_another_probe(tmp_path, monkeypatch):
    import time
    instance = scheduler(tmp_path, monkeypatch)
    balancer, started, release, calls = _expired_preprocessing_sample(instance, monkeypatch)
    with balancer._condition:
        balancer._last_check_time = time.monotonic()
        balancer._last_status['sample_timestamp'] = time.time()
    try:
        result = instance.acquire_preprocessing_gpu_capacity('preprocess-runtime:test', 3 * GIB)
        assert result['state'] == 'admitted'
        assert not started.is_set() and calls == []
        assert instance.release_preprocessing_gpu_capacity(result)
    finally:
        release.set()


def test_shared_preprocessing_rechecks_measured_budget_and_stale_sample(tmp_path, monkeypatch):
    instance = scheduler(tmp_path, monkeypatch)
    result = _preprocessing_probe_case(instance, monkeypatch, free_mib=2048)
    assert result['reason'] == 'insufficient_capacity'
    assert result['fit_budget_bytes'] == 2 * GIB
    assert instance._external_gpu_store.capacity_snapshot()['leases'] == []
    result = _preprocessing_probe_case(instance, monkeypatch, fresh=False)
    assert result == {'state': 'rejected', 'reason': 'vram_telemetry_stale'}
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
    assert denied['fit_budget_bytes'] == int((8192 * 1024**2) - max(2 * GIB, (16 * GIB + 4) // 5))
    assert denied['device_available_bytes'] == 8 * GIB
    assert instance._external_gpu_store.capacity_snapshot()['leases'] == []


def test_scheduler_fit_budget_is_measured_after_existing_capacity_and_never_grants_full_denial(tmp_path, monkeypatch):
    instance = scheduler(tmp_path, monkeypatch)
    instance._resource_status = lambda: {'available': True, 'sample_age_seconds': .1,
        'vram_total_mb': 16384, 'vram_available_mb': 2663}
    denied = instance.acquire_preprocessing_gpu_capacity('preprocess-runtime:test', 4 * GIB)
    assert denied['reason'] == 'insufficient_capacity'
    assert denied['fit_budget_bytes'] == denied['device_available_bytes'] == 2663 * 1024**2
    assert instance._shared_preprocessing_gpu_lease is None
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


def _partial_worker(tmp_path, monkeypatch, *, actual_context=65536):
    from local_ai_hub.preprocessing_cuda_fit import CUDAFitPlacement
    instance = worker(tmp_path)
    plan = CUDAFitPlacement(65536, 12, 2 * GIB, 3 * GIB)
    instance._bg_config['llama_cpp'] = {'models': {MODEL: {'context_length': 65536}}}
    instance.runtime.llama_cpp_managed = SimpleNamespace(llama_config=instance._bg_config['llama_cpp'])
    instance.scheduler.acquire_preprocessing_gpu_capacity.side_effect = [
        {'state': 'rejected', 'reason': 'insufficient_capacity', 'fit_budget_bytes': 3 * GIB,
         'device_available_bytes': 3 * GIB}, {**LEASE, 'requested_bytes': plan.gpu_required_bytes}]
    monkeypatch.setattr('local_ai_hub.preprocessing_cuda_fit.plan_shared_cuda_placement', lambda *_args, **_kw: plan)
    monkeypatch.setattr('local_ai_hub.background_gpu._host_memory_admission', lambda *_: None)
    instance._verified_background_model_details = lambda _: [{
        'name': MODEL, 'runner_memory_effective_state': 'observed', 'placement_observed': True,
        'context_length': actual_context, 'runner_memory_effective': {'context_length': actual_context, 'devices': [
            {'kind': 'device', 'name': 'CUDA0', 'model_bytes': 500*1024**2,
             'context_bytes': 256*1024**2, 'compute_bytes': 128*1024**2},
            {'kind': 'host', 'name': 'Host', 'model_bytes': GIB, 'context_bytes': 100*1024**2, 'compute_bytes': 100*1024**2},
        ]},
    }]
    return instance, plan


def test_native_partial_fit_uses_measured_lease_and_restores_preset_after_owned_stop(tmp_path, monkeypatch):
    instance, plan = _partial_worker(tmp_path, monkeypatch)
    assert instance._acquire_session()
    assert instance._bg_config['llama_cpp']['models'][MODEL] == {
        'context_length': 65536, 'gpu_layers': 12, 'fit': 'off', 'spec_type': 'none'}
    assert instance.scheduler.acquire_preprocessing_gpu_capacity.call_args_list[-1].args == (LEASE['owner'], plan.gpu_required_bytes)
    assert instance._shared_fit_plan == plan
    instance.scheduler.acquire_background_gpu.assert_not_called()
    assert instance._stop_and_release_gpu()
    assert instance._bg_config['llama_cpp']['models'][MODEL] == {'context_length': 65536}
    assert instance._shared_fit_plan is None


def test_native_partial_fit_never_accepts_smaller_unverified_actual_context(tmp_path, monkeypatch):
    instance, _ = _partial_worker(tmp_path, monkeypatch, actual_context=32768)
    instance._cool_down_after_start_failure = Mock()
    assert not instance._acquire_session()
    instance.runtime.stop_managed_server.assert_called_once()
    instance.scheduler.release_preprocessing_gpu_capacity.assert_called_once()
    instance.scheduler.release_background_gpu.assert_not_called()
    assert instance._bg_config['llama_cpp']['models'][MODEL] == {'context_length': 65536}


def test_native_partial_fit_reuses_exact_capacity_plan_without_repeated_probe(tmp_path, monkeypatch):
    instance, plan = _partial_worker(tmp_path, monkeypatch)
    probe = Mock(return_value=plan)
    monkeypatch.setattr('local_ai_hub.preprocessing_cuda_fit.plan_shared_cuda_placement', probe)
    denial = {'fit_budget_bytes': 3 * GIB, 'device_available_bytes': 3 * GIB}
    assert instance._plan_partial_shared_cuda(MODEL, denial) == plan
    assert instance._plan_partial_shared_cuda(MODEL, denial) == plan
    probe.assert_called_once()
    monkeypatch.setattr('local_ai_hub.background_gpu._host_memory_admission', lambda *_: 'physical_ram')
    assert instance._plan_partial_shared_cuda(MODEL, denial) is None
    probe.assert_called_once()
    monkeypatch.setattr('local_ai_hub.background_gpu._host_memory_admission', lambda *_: None)
    assert instance._plan_partial_shared_cuda(MODEL, {**denial, 'fit_budget_bytes': 2 * GIB}) == plan
    assert probe.call_count == 2


def test_native_partial_fit_unavailable_probe_retries_only_after_capacity_change(tmp_path, monkeypatch):
    instance, _ = _partial_worker(tmp_path, monkeypatch)
    probe = Mock(return_value=None)
    monkeypatch.setattr('local_ai_hub.preprocessing_cuda_fit.plan_shared_cuda_placement', probe)
    denial = {'fit_budget_bytes': 3 * GIB, 'device_available_bytes': 3 * GIB}
    assert instance._plan_partial_shared_cuda(MODEL, denial) is None
    assert instance._plan_partial_shared_cuda(MODEL, denial) is None
    probe.assert_called_once()
    assert instance._plan_partial_shared_cuda(MODEL, {**denial, 'fit_budget_bytes': 2 * GIB}) is None
    assert probe.call_count == 2


def test_native_partial_fit_requires_observed_host_placement(tmp_path, monkeypatch):
    instance, _ = _partial_worker(tmp_path, monkeypatch)
    observed = instance._verified_background_model_details(MODEL)
    observed[0]['runner_memory_effective']['devices'].pop()
    instance._verified_background_model_details = lambda _: observed
    instance._cool_down_after_start_failure = Mock()
    assert not instance._acquire_session()
    instance.runtime.stop_managed_server.assert_called_once()
    assert instance._shared_fit_plan is None


def test_exact_loaded_cuda_reconciles_then_eviction_and_context_change_cannot_reload(tmp_path, monkeypatch):
    from local_ai_hub.llama_cpp import LlamaCppRouter, _runner_memory_fields
    from local_ai_hub.background_gpu import _native_preprocessing_alias
    import time
    instance = worker(tmp_path)
    instance.scheduler = scheduler(tmp_path, monkeypatch)
    instance.scheduler._resource_status = lambda: {"available": True, "sample_age_seconds": .1,
                    "vram_total_mb": 15996, "vram_available_mb": 14500}
    instance._cuda_preprocessing_required_bytes = lambda _: 13453790896
    alias = _native_preprocessing_alias(MODEL)
    instance._bg_config["llama_cpp"] = {"mode": "on", "parallel": 1,
        "models": {MODEL: {"served_model": alias, "url": "http://127.0.0.1:12441", "context_length": 65536}}}
    identity = [(123, 456)]
    qualified = [True]
    managed = SimpleNamespace(process_identity=lambda: identity[0], preprocessing_explicit_load=lambda: qualified[0])
    router = LlamaCppRouter(instance._bg_config, managed_runtime=managed)
    instance.runtime.llama_cpp = router
    raw = {"id": alias, "status": {"value": "loaded"}, "memory": {"status": "measured", "effective": {
        "n_ctx": 65536, "devices": [
          {"kind": "device", "name": "CUDA0", "total": 17066360832, "free": 11659116544,
           "model": 3021123584, "context": 658898944, "compute": 393232640},
          {"kind": "host", "name": "Host", "model": 357580800, "context": 0, "compute": 93347904}]}}}
    instance._verified_background_model_details = lambda _: [{"name": MODEL, **_runner_memory_fields(raw)}]
    assert instance._acquire_session()
    lease = instance._shared_capacity_lease
    assert lease["requested_bytes"] == 4073255168 + GIB
    assert instance.scheduler._external_gpu_store.capacity_snapshot()["leases"][0]["resident_bytes"] == 4073255168
    assert lease["resident_observed_at"] <= time.time()
    monkeypatch.setattr(router, "_healthy", lambda *a, **k: True)
    monkeypatch.setattr(router, "_model_info", lambda *a, **k: {alias: raw})
    # No load request may be dispatched by a generation with a credited lease.
    load = Mock(side_effect=AssertionError("unexpected native implicit load"))
    monkeypatch.setattr("local_ai_hub.llama_cpp._open_managed_route_response", load)
    assert router.ensure_model(MODEL, resident_only=True)
    raw["memory"]["effective"]["n_ctx"] = 32768
    assert not router.ensure_model(MODEL, resident_only=True)
    raw["memory"]["effective"]["n_ctx"] = 65536
    router.settings["parallel"] = 2
    assert not router.ensure_model(MODEL, resident_only=True)
    router.settings["parallel"] = 1
    identity[0] = (123, 999)
    assert not router.ensure_model(MODEL, resident_only=True)
    identity[0] = (123, 456)
    raw["status"]["value"] = "unloaded"
    got = router.request_stream("/api/generate", {"model": MODEL, "prompt": "synthetic", "options": {"num_ctx": 65536}}, None)
    assert got["error_code"] == "resident_preprocessing_unavailable" and got["request_not_sent"] is True
    load.assert_not_called()
    instance._defer_lost_cuda_residency()
    instance._schedule_idle_release()
    assert instance.scheduler._external_gpu_store.capacity_snapshot()["leases"] == []
    assert router._preprocessing_resident_bound is None
    # Unsupported old native runtime keeps the conservative cold reservation.
    qualified[0] = False
    raw["status"]["value"] = "loaded"
    assert instance._acquire_session()
    assert instance._shared_capacity_lease["requested_bytes"] == 13453790896
    assert "resident_bytes" not in instance._shared_capacity_lease
    assert router._preprocessing_resident_bound is None
    assert not router._fixed_cuda_preprocessing()
    assert instance._stop_and_release_gpu()


def test_qwen_dflash_keeps_joint_cold_bound_until_pair_allocation_is_observed(tmp_path, monkeypatch):
    instance = worker(tmp_path)
    joint_bound = 9260479224
    instance._shared_capacity_lease = {**LEASE, "requested_bytes": joint_bound}
    instance.runtime = SimpleNamespace(llama_cpp=Mock())
    instance.scheduler.reconcile_preprocessing_gpu_capacity = Mock()
    instance._bg_config["llama_cpp"] = {"parallel": 1, "models": {
        MODEL: {"spec_type": "draft-dflash2",
                "spec_draft_model_filename": "qwen3.5-4b-dflash2-Q4_K_M.gguf",
                "spec_draft_model_sha256": "1f9d639423cf61dc38ced018e6ba37c9549859ef4832240304c506e2a4653636",
                "context_length": 65536}}}
    measured = Mock(return_value=4073255168)
    monkeypatch.setattr("local_ai_hub.llama_cpp.measured_cuda_resident_bytes", measured)

    instance._reconcile_cuda_residency(MODEL, {"name": MODEL})

    measured.assert_not_called()
    instance.runtime.llama_cpp.pin_preprocessing_residency.assert_not_called()
    instance.scheduler.reconcile_preprocessing_gpu_capacity.assert_not_called()
    assert instance._shared_capacity_lease["requested_bytes"] == joint_bound


def test_only_owned_isolated_cuda_router_with_capability_disables_autoload(tmp_path):
    from pathlib import Path
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
    managed = object.__new__(LlamaCppManagedRuntime)
    managed.runtime_dir = tmp_path
    managed._preprocessing_cuda = {"model_dir": str(tmp_path)}
    managed._runner_memory_reporting_needed = lambda: True
    caps = frozenset({"--models-autoload", "--no-models-autoload", "--models-memory-margin"})
    args = managed._router_start_args(Path("llama-server.exe"), 12441, "CUDA0", caps)
    assert args.count("--no-models-autoload") == 1
    assert "--no-models-autoload" not in managed._router_start_args(Path("llama-server.exe"), 12441, "CUDA0", frozenset())
    assert "--no-models-autoload" not in managed._router_start_args(Path("llama-server.exe"), 12441, "SYCL0", caps)
    managed._managed_process = SimpleNamespace(args=args)
    managed.current_device = lambda: "CUDA0"
    assert managed.preprocessing_explicit_load()
    managed.current_device = lambda: None
    assert not managed.preprocessing_explicit_load()
    managed._preprocessing_cuda = None
    assert "--no-models-autoload" not in managed._router_start_args(Path("llama-server.exe"), 12438, "CUDA0", caps)
