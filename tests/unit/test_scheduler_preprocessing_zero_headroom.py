"""Queue an owned preprocessing drain without admitting any GPU work."""
from __future__ import annotations

import copy
import threading
import time
import unittest
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub import scheduler as core

GIB = 1024**3
DEVICE = "a" * 64
MODEL = "fixture-foreground"


class Store:
    def __init__(self, row):
        self.rows = [copy.deepcopy(row)]
        self.reservation = None
        self.reads = 0
        self.acquires = 0

    def capacity_snapshot_with_reason(self, **_kwargs):
        self.reads += 1
        return {"reservation": self.reservation, "leases": copy.deepcopy(self.rows)}, None

    def capacity_snapshot(self, **kwargs):
        return self.capacity_snapshot_with_reason(**kwargs)[0]

    def acquire_capacity_lease(self, **_kwargs):
        self.acquires += 1
        raise AssertionError("Unexpected physical capacity acquisition")


def fixture(*, free=0, hook=True):
    now = time.time()
    row = {
        "lease_id": "fixture-lease", "generation": "fixture-generation",
        "owner": "preprocess-runtime:fixture", "reservation_generation": None,
        "requested_bytes": 4 * GIB, "created_at": now - 2,
        "capacity_gpu_identity": DEVICE, "resident_bytes": 3 * GIB,
        "resident_observed_at": now - 1,
    }
    scheduler = core.AffinityScheduler.__new__(core.AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler.runtime = SimpleNamespace()
    scheduler._external_gpu_store = Store(row)
    scheduler._shared_preprocessing_gpu_lease = {"state": "admitted", **copy.deepcopy(row)}
    scheduler._shared_preprocessing_yield_requested = False
    scheduler._foreground_preempt_hook = lambda: False if hook else None
    if not hook:
        scheduler._foreground_preempt_hook = None
    scheduler._foreground_preempting = False
    scheduler._background_gpu_lease = False
    scheduler._internal_gpu_uncertain = False
    scheduler._cpu_model_leases = {}
    scheduler._pending = []
    scheduler._job_id = 0
    scheduler._stats = defaultdict(int)
    scheduler._model_blocked_until = {}
    scheduler._last_foreground_activity = 0.0
    scheduler._foreground_generation = 0
    scheduler.background_idle_grace = 30
    scheduler.max_queue = 8
    scheduler.default_caller_wait_timeout = 0.5
    scheduler.max_caller_wait_timeout = 0.5
    sample = {
        "available": True, "vram_total_mb": 16 * 1024,
        "vram_available_mb": free, "sample_age_seconds": 0.1,
        "sample_timestamp": now, "pressure_level": "critical" if free == 0 else "moderate",
        "context_budget_factor": .25, "throttle_background": True, "vendor": "nvidia",
        "capacity_gpu_index": 0, "capacity_gpu_identity": DEVICE,
    }
    scheduler._resource_status = lambda: dict(sample)
    scheduler._wait_for_pending_gpu_sample = lambda resource, *_args, **_kwargs: resource
    scheduler._make_room_for_managed_load = lambda *_args: None
    scheduler._owned_internal_gpu_digest = lambda: None
    scheduler._external_gpu_reserved = lambda: False
    scheduler._external_gpu_blocks_scheduler = lambda: scheduler._external_gpu_store.reservation is not None
    scheduler._capacity_sharing_active = lambda: bool(scheduler._external_gpu_store.rows)
    scheduler._same_strategy_route = lambda *_args, **_kwargs: True
    scheduler._admission_estimates = lambda *_args, **_kwargs: (None, 8 * GIB, False)
    scheduler._native_cold_config_for_model = lambda *_args, **_kwargs: None
    scheduler._native_cold_shared_config = lambda _job: None
    scheduler._adaptive_moe_fit_enabled = lambda *_args, **_kwargs: False
    scheduler._is_gpu_resident_for_model = lambda *_args, **_kwargs: False
    scheduler._validated_execution_resource = lambda _model, resource: resource
    scheduler._cpu_route_memory_estimate = lambda *_args, **_kwargs: None
    return scheduler, sample


def unexpected_dispatch():
    raise AssertionError("Unexpected inference")


def queue(scheduler, *, background=False, queue_only=True):
    with scheduler._cond, patch.object(core, "observer", return_value=None), \
         patch.object(core, "track_opencode_demand"), \
         patch.object(core, "current_resident_relevance_deadline", return_value=None):
        return scheduler._queue_job_locked(
            MODEL, source="fixture", execute=unexpected_dispatch, priority=5,
            background=background,
            **({"queue_for_owned_preprocessing_drain": True} if queue_only else {}),
        )


class OwnedPreprocessingZeroQueueTests(unittest.TestCase):
    def test_submit_queues_only_owned_zero_headroom_then_existing_hook(self):
        scheduler, _sample = fixture()
        observed = []

        def hook():
            job, = scheduler._pending
            original = job.admission["vram_admission"]
            drain = scheduler.foreground_shared_capacity_needs_drain()
            # Even during its own drain, actual dispatch must deny zero VRAM.
            with scheduler._cond:
                admission = scheduler._claim_job_capacity(job)
            actual = scheduler._admission(background=False, model=MODEL, wait_for_sample=False)
            observed.append((original, drain, admission, actual["reason"],
                             job.gpu_capacity_lease, job.done.is_set()))
            return False  # Cleanup remains unconfirmed. Keep the reservation.

        scheduler._foreground_preempt_hook = hook

        class InlineHook:
            def __init__(self, *, target, args, **_kwargs):
                self.target, self.args = target, args

            def start(self):
                self.target(*self.args)
                # End the fixture's caller without performing any inference.
                job, = scheduler._pending
                job.error = "fixture ended before dispatch"
                job.done.set()

        with patch.object(core.threading, "Thread", InlineHook), \
             patch.object(core, "observer", return_value=None), \
             patch.object(core, "track_opencode_demand"), \
             patch.object(core, "current_resident_relevance_deadline", return_value=None), \
             patch("local_ai_hub.request_budget.remaining_request_seconds", return_value=None), \
             patch("local_ai_hub.service_cancellation.resolve_request_cancel_event", return_value=None), \
             patch("local_ai_hub.service_cancellation.create_linked_cancel_event",
                   side_effect=lambda event, **_kwargs: event):
            result = scheduler.submit(MODEL, source="fixture", execute=unexpected_dispatch, priority=5)
        self.assertEqual(observed, [("deferred", True, False, "vram_budget", None, False)])
        self.assertEqual(scheduler._external_gpu_store.acquires, 0)
        self.assertIs(result["success"], False)
        self.assertTrue(scheduler._background_gpu_lease)
        self.assertTrue(scheduler._shared_preprocessing_yield_requested)
        self.assertEqual(len(scheduler._external_gpu_store.rows), 1)
        self.assertEqual(scheduler._foreground_generation, 1)
        self.assertEqual(scheduler._external_gpu_store.reads, 3)

    def test_zero_owned_requires_real_current_residency_and_solo_device_lease(self):
        def change_local(key, value):
            return lambda s, _: s._shared_preprocessing_gpu_lease.__setitem__(key, value)

        controls = [
            ("no local lease", lambda s, _: setattr(s, "_shared_preprocessing_gpu_lease", None)),
            ("unconfirmed", change_local("state", "unknown")),
            ("foreign owner", change_local("owner", "external:fixture")),
            ("foreign lease", change_local("lease_id", "foreign")),
            ("new generation", change_local("generation", "new")),
            ("different reservation generation", change_local("reservation_generation", "foreign")),
            ("changed requested bytes", change_local("requested_bytes", 5 * GIB)),
            ("different device", change_local("capacity_gpu_identity", "b" * 64)),
            ("resident bytes mismatch", change_local("resident_bytes", 2 * GIB)),
            ("unknown resident", lambda s, _: s._external_gpu_store.rows[0].pop("resident_bytes")),
            ("unknown resident timestamp", lambda s, _: s._external_gpu_store.rows[0].pop("resident_observed_at")),
            ("foreign additional lease", lambda s, _: s._external_gpu_store.rows.append(
                {**s._external_gpu_store.rows[0], "lease_id": "foreign", "generation": "foreign"})),
            ("foreign reservation", lambda s, _: setattr(s._external_gpu_store, "reservation", {"generation": "foreign"})),
            ("no owned hook", lambda s, _: setattr(s, "_foreground_preempt_hook", None)),
            ("unbound fresh sample", lambda s, sample: sample.pop("capacity_gpu_identity")),
            ("stale timestamp", lambda s, sample: sample.update(sample_timestamp=time.time()-60)),
            ("sample before observation", lambda s, sample: sample.update(
                sample_timestamp=s._shared_preprocessing_gpu_lease["resident_observed_at"]-.01)),
            ("no ledger lease", lambda s, _: s._external_gpu_store.rows.clear()),
        ]
        for label, change in controls:
            with self.subTest(label=label):
                scheduler, sample = fixture()
                change(scheduler, sample)
                with self.assertRaises(core.QueueFullError):
                    queue(scheduler)
                self.assertFalse(scheduler._pending)

    def test_default_admission_foreign_and_background_zero_unchanged(self):
        for background, queue_only in ((False, False), (True, True)):
            with self.subTest(background=background, queue_only=queue_only):
                scheduler, _sample = fixture()
                with self.assertRaises(core.QueueFullError):
                    queue(scheduler, background=background, queue_only=queue_only)
                self.assertFalse(scheduler._pending)
        scheduler, _sample = fixture()
        actual = scheduler._admission(background=False, model=MODEL, wait_for_sample=False)
        self.assertEqual(actual["state"], "rejected")
        self.assertEqual(actual["reason"], "vram_budget")

    def test_native_cold_plan_is_deferred_only_in_the_foreground_queue(self):
        scheduler, sample = fixture()
        native = SimpleNamespace(kv="nvfp4", context=65536)
        scheduler._native_cold_config_for_model = lambda *_a, **_k: native
        scheduler._native_cold_shared_config = lambda _job: native
        scheduler._adaptive_moe_fit_enabled = lambda *_a, **_k: True
        job = queue(scheduler)
        self.assertEqual(job.admission["vram_admission"], "deferred")
        self.assertTrue(scheduler.foreground_shared_capacity_needs_drain())
        self.assertEqual(scheduler._admission(background=False, model=MODEL, wait_for_sample=False)["state"], "rejected")
        self.assertEqual(scheduler._external_gpu_store.acquires, 0)
        # Even with no shared lease, a zero sample cannot allow initial prepare.
        scheduler._shared_preprocessing_gpu_lease = None
        scheduler._external_gpu_store.rows.clear()
        self.assertFalse(scheduler._eligible_jobs(time.monotonic()))
        self.assertFalse(scheduler._claim_job_capacity(job))
        self.assertIsNotNone(job.owned_preprocessing_drain_sample)
        sample["vram_available_mb"] = 12000
        sample["sample_timestamp"] = time.time()
        job.capacity_retry_at = 0
        self.assertEqual(scheduler._eligible_jobs(time.monotonic()), [job])
        self.assertIsNotNone(job.owned_preprocessing_drain_sample)
        self.assertEqual(job.admission["vram_admission"], "adaptive")

    def test_ordinary_prepare_eligibility_waits_for_confirmed_drain_and_new_physical_sample(self):
        scheduler, sample = fixture()
        job = queue(scheduler)
        original = sample["sample_timestamp"]
        self.assertIsNotNone(job.owned_preprocessing_drain_sample)
        # A queued background task must not win when the new foreground is
        # waiting for cleanup or a fresh sample, even beyond idle grace.
        background = core.Job(id=77, model="fixture-background", source="fixture",
                              priority=1, execute=unexpected_dispatch, background=True)
        scheduler._pending.append(background)
        self.assertFalse(scheduler._eligible_jobs(time.monotonic()))
        self.assertFalse(scheduler._claim_job_capacity(job))
        scheduler._shared_preprocessing_gpu_lease = None
        scheduler._external_gpu_store.rows.clear()
        scheduler._background_gpu_lease = True
        sample.update(vram_available_mb=12000, sample_timestamp=time.time())
        self.assertFalse(scheduler._eligible_jobs(time.monotonic()))
        scheduler._background_gpu_lease = False
        for label, change in (
            ("unchanged zero", {"vram_available_mb": 0, "sample_timestamp": original}),
            ("old positive", {"vram_available_mb": 12000, "sample_timestamp": original}),
            ("foreign device", {"vram_available_mb": 12000, "sample_timestamp": time.time(), "capacity_gpu_identity": "b"*64}),
            ("missing id", {"vram_available_mb": 12000, "sample_timestamp": time.time(), "capacity_gpu_identity": None}),
            ("future time", {"vram_available_mb": 12000, "sample_timestamp": time.time()+60, "capacity_gpu_identity": DEVICE}),
            ("stale time", {"vram_available_mb": 12000, "sample_timestamp": time.time()-60, "capacity_gpu_identity": DEVICE}),
            ("insufficient positive", {"vram_available_mb": 1, "sample_timestamp": time.time(), "capacity_gpu_identity": DEVICE}),
        ):
            with self.subTest(label=label):
                sample.update(change)
                job.capacity_retry_at = 0
                self.assertFalse(scheduler._eligible_jobs(time.monotonic()))
                self.assertFalse(scheduler._claim_job_capacity(job))
                self.assertIsNotNone(job.owned_preprocessing_drain_sample)
        sample.update(vram_available_mb=12000, sample_timestamp=time.time(), capacity_gpu_identity=DEVICE)
        job.capacity_retry_at = 0
        self.assertEqual(scheduler._eligible_jobs(time.monotonic()), [job])
        self.assertIsNotNone(job.owned_preprocessing_drain_sample)
        self.assertTrue(scheduler._claim_job_capacity(job))
        self.assertIsNotNone(job.owned_preprocessing_drain_sample)
        self.assertEqual(job.admission["vram_admission"], "admitted")
        self.assertEqual(scheduler._external_gpu_store.acquires, 0)

    def test_warm_zero_increment_and_positive_shared_capacity_preserve_behavior(self):
        scheduler, _sample = fixture()
        scheduler._is_gpu_resident_for_model = lambda *_a, **_k: True
        job = queue(scheduler)
        self.assertEqual(job.admission["vram_incremental_required_bytes"], 0)
        self.assertEqual(job.admission["vram_admission"], "admitted")
        self.assertTrue(scheduler._foreground_can_keep_shared_preprocessing(job))
        scheduler, _sample = fixture(free=1)
        job = queue(scheduler)
        self.assertEqual(job.admission["vram_admission"], "deferred")
        self.assertTrue(scheduler.foreground_shared_capacity_needs_drain())

    def test_inventory_drift_before_nosharing_prepare_does_not_consume_gate(self):
        class Wait(BaseException):
            pass

        class Prepare(BaseException):
            pass

        for label in ("zero", "stale", "unavailable", "foreign", "unchanged"):
            with self.subTest(label=label):
                scheduler, sample = fixture()
                job = queue(scheduler)
                marker = job.owned_preprocessing_drain_sample
                scheduler._shared_preprocessing_gpu_lease = None
                scheduler._external_gpu_store.rows.clear()
                sample.update(vram_available_mb=12000, sample_timestamp=time.time())
                scheduler._running = True
                scheduler._run_idle_maintenance_callbacks = lambda: None
                scheduler._gpu_prepare_in_progress = False
                scheduler._internal_gpu_digest = None
                scheduler._inflight = 0
                scheduler._switching = False
                scheduler._active_model = None
                scheduler._active_execution_resource = None
                scheduler._claim_idle_unload = lambda _now: None
                scheduler._claim_internal_gpu = lambda: True
                scheduler._choose_initial_model = lambda *_a, **_k: job.model
                scheduler._effective_job_priority = lambda *_a: 1
                observed = []

                def inventory():
                    observed.append("inventory")
                    self.assertEqual(job.owned_preprocessing_drain_sample, marker)
                    if label == "zero":
                        sample.update(vram_available_mb=0, sample_timestamp=time.time())
                    elif label == "stale":
                        sample.update(sample_timestamp=time.time()-60, sample_age_seconds=60)
                    elif label == "unavailable":
                        sample["available"] = False
                    elif label == "foreign":
                        sample.update(capacity_gpu_identity="b"*64, sample_timestamp=time.time())
                    return set()

                def prepare(*_a, **_k):
                    observed.append("prepare")
                    self.assertEqual(job.owned_preprocessing_drain_sample, marker)
                    raise Prepare()

                scheduler._read_initial_model_inventory = inventory
                scheduler._perform_switch = prepare
                def wait(**_kwargs):
                    raise Wait()
                scheduler._cond.wait = wait
                with self.assertRaises(Prepare if label == "unchanged" else Wait):
                    scheduler._dispatch_loop()
                self.assertEqual(observed, ["inventory", "prepare"] if label == "unchanged" else ["inventory"])
                self.assertEqual(job.owned_preprocessing_drain_sample, marker)
                self.assertEqual(scheduler._external_gpu_store.acquires, 0)

    def test_replan_observation_drift_does_not_consume_gate(self):
        class Wait(BaseException):
            pass

        class Prepare(BaseException):
            pass

        for drift in (True, False):
            with self.subTest(drift=drift):
                scheduler, sample = fixture()
                job = queue(scheduler)
                marker = job.owned_preprocessing_drain_sample
                scheduler._shared_preprocessing_gpu_lease = None
                scheduler._external_gpu_store.rows.clear()
                sample.update(vram_available_mb=12000, sample_timestamp=time.time())
                scheduler._running = True
                scheduler._run_idle_maintenance_callbacks = lambda: None
                scheduler._gpu_prepare_in_progress = False
                scheduler._internal_gpu_digest = None
                scheduler._inflight = 0
                scheduler._switching = False
                scheduler._active_model = MODEL
                scheduler._active_execution_resource = None
                scheduler._claim_idle_unload = lambda _now: None
                scheduler._claim_internal_gpu = lambda: True
                scheduler._choose_job_for_active_model = lambda *_a: job
                scheduler._moe_replan_needed = lambda *_a: True
                observed = []

                def observation(_model):
                    observed.append("replan")
                    self.assertEqual(job.owned_preprocessing_drain_sample, marker)
                    if drift:
                        sample["available"] = False
                    return {}

                def prepare(*_a, **kwargs):
                    observed.append("prepare")
                    self.assertTrue(kwargs["replan_moe"])
                    self.assertEqual(job.owned_preprocessing_drain_sample, marker)
                    raise Prepare()

                scheduler._moe_replan_observation = observation
                scheduler._perform_switch = prepare
                def wait(**_kwargs):
                    raise Wait()
                scheduler._cond.wait = wait
                with self.assertRaises(Wait if drift else Prepare):
                    scheduler._dispatch_loop()
                self.assertEqual(observed, ["replan"] if drift else ["replan", "prepare"])
                self.assertEqual(job.owned_preprocessing_drain_sample, marker)
                self.assertEqual(scheduler._external_gpu_store.acquires, 0)

    def test_same_route_claim_revalidates_and_only_activation_consumes_gate(self):
        scheduler, sample = fixture()
        job = queue(scheduler)
        marker = job.owned_preprocessing_drain_sample
        scheduler._shared_preprocessing_gpu_lease = None
        scheduler._external_gpu_store.rows.clear()
        sample.update(vram_available_mb=12000, sample_timestamp=time.time())
        self.assertEqual(scheduler._eligible_jobs(time.monotonic()), [job])
        sample["available"] = False
        self.assertFalse(scheduler._claim_job_capacity(job))
        self.assertEqual(job.owned_preprocessing_drain_sample, marker)
        sample.update(available=True, sample_timestamp=time.time())
        job.capacity_retry_at = 0
        self.assertTrue(scheduler._claim_job_capacity(job))
        self.assertEqual(job.owned_preprocessing_drain_sample, marker)
        scheduler._inflight = 0
        scheduler._inflight_jobs = {}
        scheduler._active_dispatched = 0
        scheduler._activate_job_locked(job)
        self.assertIsNone(job.owned_preprocessing_drain_sample)
        self.assertEqual(scheduler._inflight_jobs, {job.id: job})

    def test_final_prepare_fence_preserves_exact_native_claim_and_reserve(self):
        scheduler, sample = fixture()
        native = SimpleNamespace(kv="nvfp4", context=65536)
        scheduler._native_cold_config_for_model = lambda *_a, **_k: native
        scheduler._native_cold_shared_config = lambda _job: native
        scheduler._adaptive_moe_fit_enabled = lambda *_a, **_k: True
        job = queue(scheduler)
        marker = job.owned_preprocessing_drain_sample
        scheduler._shared_preprocessing_gpu_lease = None
        scheduler._external_gpu_store.rows.clear()
        sample.update(vram_available_mb=16384, sample_timestamp=time.time())
        lease = {"lease_id": "job-lease", "generation": "job-generation",
                 "owner": f"scheduler-job:{job.id}", "reservation_generation": None,
                 "requested_bytes": 16 * GIB, "created_at": time.time(),
                 "capacity_gpu_identity": DEVICE}
        job.gpu_capacity_lease = copy.deepcopy(lease)
        scheduler._external_gpu_store.rows = [copy.deepcopy(lease)]
        receipt = {"native_shared_plan": True, "native_model_budget_bytes": 13 * GIB,
                   "native_reserved_free_bytes": 3 * GIB, "native_plan_kv": "nvfp4"}
        job.admission = copy.deepcopy(receipt)
        # Full-device owner claim leaves no unclaimed budget; measured free
        # still covers the already bound lease, including its reserve.
        scheduler._require_owned_preprocessing_prepare_ready_locked(job, MODEL)
        self.assertEqual(job.admission, receipt)
        self.assertEqual(job.owned_preprocessing_drain_sample, marker)
        for label in ("short_free", "foreign_lease", "changed_lease", "missing_lease", "reservation", "stale"):
            with self.subTest(label=label):
                sample.update(vram_available_mb=16384, sample_timestamp=time.time(), sample_age_seconds=.1)
                scheduler._external_gpu_store.rows = [copy.deepcopy(lease)]
                scheduler._external_gpu_store.reservation = None
                if label == "short_free":
                    sample["vram_available_mb"] = 16383
                elif label == "foreign_lease":
                    scheduler._external_gpu_store.rows.append({**lease, "lease_id": "foreign", "generation": "foreign"})
                elif label == "changed_lease":
                    scheduler._external_gpu_store.rows[0]["generation"] = "new"
                elif label == "missing_lease":
                    scheduler._external_gpu_store.rows.clear()
                elif label == "reservation":
                    scheduler._external_gpu_store.reservation = {"generation": "foreign"}
                else:
                    sample.update(sample_timestamp=time.time()-60, sample_age_seconds=60)
                with self.assertRaises(core.QueueFullError) as rejected:
                    scheduler._require_owned_preprocessing_prepare_ready_locked(job, MODEL)
                self.assertIs(rejected.exception.admission["operation_not_started"], True)
                self.assertIs(rejected.exception.admission["retryable"], False)
                self.assertEqual(job.admission, receipt)
                self.assertEqual(job.owned_preprocessing_drain_sample, marker)
        self.assertEqual(scheduler._external_gpu_store.acquires, 0)

    def test_final_prepare_fence_preserves_expected_internal_digest(self):
        digest = "d" * 64
        for label in ("stable", "unreserved", "lost_before_snapshot", "lost_at_snapshot"):
            with self.subTest(label=label):
                scheduler, sample = fixture()
                job = queue(scheduler)
                marker = job.owned_preprocessing_drain_sample
                scheduler._shared_preprocessing_gpu_lease = None
                scheduler._external_gpu_store.rows.clear()
                sample.update(vram_available_mb=12000, sample_timestamp=time.time())
                scheduler._internal_gpu_digest = None if label == "unreserved" else digest
                scheduler._external_gpu_blocks_scheduler = (
                    lambda: core.AffinityScheduler._external_gpu_blocks_scheduler(scheduler))
                answers = iter([None, None] if label == "unreserved" else
                               [digest, digest, None if label == "lost_before_snapshot" else digest])
                scheduler._owned_internal_gpu_digest = lambda: next(answers)
                snapshots = []

                def snapshot(*, expected_internal_digest=None):
                    snapshots.append(expected_internal_digest)
                    if label == "lost_at_snapshot":
                        return None
                    return {"reservation": None, "leases": []}

                scheduler._external_gpu_store.capacity_snapshot = snapshot
                if label in ("stable", "unreserved"):
                    scheduler._require_owned_preprocessing_prepare_ready_locked(job, MODEL)
                    self.assertEqual(snapshots, [digest] if label == "stable" else [None, None])
                else:
                    with self.assertRaises(core.QueueFullError) as rejected:
                        scheduler._require_owned_preprocessing_prepare_ready_locked(job, MODEL)
                    self.assertIs(rejected.exception.admission["operation_not_started"], True)
                    self.assertIs(rejected.exception.admission["retryable"], False)
                    self.assertEqual(snapshots, [] if label == "lost_before_snapshot" else [digest])
                self.assertEqual(job.owned_preprocessing_drain_sample, marker)
                self.assertEqual(scheduler._external_gpu_store.acquires, 0)

    def test_marked_nosharing_claim_preserves_expected_internal_digest(self):
        digest = "d" * 64
        for label in ("stable", "unreserved", "lost_before_snapshot", "lost_at_snapshot", "unmarked"):
            with self.subTest(label=label):
                scheduler, sample = fixture()
                job = queue(scheduler)
                marker = job.owned_preprocessing_drain_sample
                scheduler._shared_preprocessing_gpu_lease = None
                scheduler._external_gpu_store.rows.clear()
                sample.update(vram_available_mb=12000, sample_timestamp=time.time())
                scheduler._internal_gpu_digest = None if label == "unreserved" else digest
                scheduler._capacity_sharing_active = (
                    lambda: core.AffinityScheduler._capacity_sharing_active(scheduler))
                if label == "unmarked":
                    # Preserve the ordinary existing route: the special
                    # queue-only owner guard is not a blanket policy change.
                    job.owned_preprocessing_drain_sample = marker = None
                    answers = iter([None])
                elif label == "unreserved":
                    answers = iter([None, None, None])
                elif label == "lost_before_snapshot":
                    answers = iter([digest, None, None])
                else:
                    answers = iter([digest, digest, digest])
                scheduler._owned_internal_gpu_digest = lambda: next(answers)
                snapshots = []

                def snapshot(*, expected_internal_digest=None):
                    snapshots.append(expected_internal_digest)
                    if label == "lost_at_snapshot" and len(snapshots) == 2:
                        return None
                    return {"reservation": None, "leases": []}

                scheduler._external_gpu_store.capacity_snapshot = snapshot
                accepted = label in ("stable", "unreserved", "unmarked")
                self.assertIs(scheduler._claim_job_capacity(job), accepted)
                self.assertEqual(job.owned_preprocessing_drain_sample, marker)
                self.assertEqual(snapshots, {
                    "stable": [digest, digest], "unreserved": [None, None],
                    "lost_before_snapshot": [None], "lost_at_snapshot": [digest, digest],
                    "unmarked": [None],
                }[label])
                self.assertEqual(scheduler._external_gpu_store.acquires, 0)
                if not accepted:
                    self.assertGreater(job.capacity_retry_at, time.monotonic())

    def test_actual_prepare_fence_after_observation_and_exact_success_owner(self):
        for drift in (True, False):
            with self.subTest(drift=drift):
                scheduler, sample = fixture()
                job = queue(scheduler)
                marker = job.owned_preprocessing_drain_sample
                other = queue(scheduler)
                other_marker = other.owned_preprocessing_drain_sample
                scheduler._shared_preprocessing_gpu_lease = None
                scheduler._external_gpu_store.rows.clear()
                sample.update(vram_available_mb=12000, sample_timestamp=time.time())
                self.assertEqual(scheduler._eligible_jobs(time.monotonic()), [job, other])
                scheduler._preparing_gpu_job = job
                scheduler._cpu_execution_key = lambda _resource: None
                scheduler.unload_others = False
                scheduler._active_model = None
                scheduler._active_task_strategy = None
                scheduler._active_execution_resource = None
                scheduler._supports_post_unload_admission = lambda *_a, **_k: False
                scheduler._task_strategy_routing = lambda: False
                scheduler._native_capacity_grant = lambda _job: None
                scheduler._model_last_error = {}
                observed = []

                def observe(*_a, **_k):
                    observed.append("observe")
                    if drift:
                        sample["available"] = False
                    return None

                def prepare(*_a, **_k):
                    observed.append("prepare")
                    self.assertEqual(job.owned_preprocessing_drain_sample, marker)
                    return []

                scheduler._observe_model_vram_bytes = observe
                scheduler.runtime.prepare_model = prepare
                self.assertEqual(scheduler._perform_switch(MODEL), not drift)
                if drift:
                    self.assertEqual(observed, ["observe"])
                    self.assertEqual(job.owned_preprocessing_drain_sample, marker)
                    self.assertTrue(job.done.is_set())
                    self.assertIs(job.admission["operation_not_started"], True)
                else:
                    self.assertEqual(observed, ["observe", "prepare", "observe"])
                    self.assertIsNone(job.owned_preprocessing_drain_sample)
                self.assertEqual(other.owned_preprocessing_drain_sample, other_marker)
                self.assertEqual(scheduler._external_gpu_store.acquires, 0)


if __name__ == "__main__":
    unittest.main()
