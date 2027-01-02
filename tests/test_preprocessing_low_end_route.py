import threading
from types import SimpleNamespace

from local_ai_hub.background_gpu import IdleGPUWorker
from local_ai_hub.preprocessing_low_end_route import (
    IGPU_ROUTE, MODEL_ID, MODEL_SHA256, NPU_ROUTE, handoff_gemma_route,
    route_profile_admission, select_gemma_route,
)


class FakeOwner:
    def __init__(self, device, events, *, drain=True, stop=True, cleanup=True, observed=None, start=True):
        self.device = device
        self.route = NPU_ROUTE if device == NPU_ROUTE.device else IGPU_ROUTE if device == IGPU_ROUTE.device else None
        self.events = events
        self.drain_ok = drain
        self.stop_ok = stop
        self.cleanup_ok = cleanup
        self.observed = observed if observed is not None else device
        self.start_ok = start

    def drain(self, timeout_seconds):
        self.events.append(("drain", self.device, timeout_seconds))
        return self.drain_ok

    def stop(self):
        self.events.append(("stop", self.device))
        return self.stop_ok

    def cleanup_confirmed(self):
        self.events.append(("cleanup", self.device))
        return self.cleanup_ok

    def start(self):
        self.events.append(("start", self.device))
        return self.start_ok

    def observed_device(self):
        return self.observed


def test_background_selects_npu_and_explicit_preprocessing_selects_igpu():
    args = {"model": MODEL_ID, "model_sha256": MODEL_SHA256}
    assert select_gemma_route("background", **args) == NPU_ROUTE
    assert select_gemma_route("preprocessing", **args) == IGPU_ROUTE
    assert NPU_ROUTE.device == "OPENVINO2" and NPU_ROUTE.openvino_device == "NPU"
    assert IGPU_ROUTE.device == "SYCL0" and IGPU_ROUTE.openvino_device is None
    assert NPU_ROUTE.runtime_tag == "b13871"
    assert NPU_ROUTE.runtime_commit == "10bca5f4060f04e1841e6d40a8161a193834b123"
    assert NPU_ROUTE.runtime_archive_sha256 == "d1e5e07be3b53592f74d4bd3c5602c9608e573ae92aa95cd23b0cb933ca3cae6"
    assert NPU_ROUTE.runtime_archive_bytes == 110_904_320
    assert IGPU_ROUTE.runtime_tag == "b13584"
    assert IGPU_ROUTE.runtime_commit == "30b3543c9438d7a05f3e085a2e232e2b071ad974"
    assert IGPU_ROUTE.runtime_archive_sha256 == "8a5e9ba6ad4a54e07de13dfc000f5be6450e3fa6acf1bde15cc5c68eac809915"
    assert IGPU_ROUTE.runtime_archive_bytes == 179_510_799
    for route in (NPU_ROUTE, IGPU_ROUTE):
        assert route.explicit_low_end_acceptance and not route.production_qualified
        assert not route.cpu_fallback and not route.vulkan
        assert route.output_validation == "strict_schema_provenance_and_uncertainty"
        assert (route.context_length, route.parallel, route.threads, route.threads_batch,
                route.batch_size, route.ubatch_size) == (8192, 1, 12, 12, 256, 256)
        assert (route.cache_type_k, route.cache_type_v, route.prompt_cache_mib) == ("f16", "f16", 0)
        assert not route.context_shift and route.max_output_tokens is None and not route.truncate
    assert NPU_ROUTE.process_environment == {"GGML_OPENVINO_DEVICE": "NPU"}
    assert IGPU_ROUTE.process_environment == {}


def test_managed_npu_config_uses_full_native_preprocessing_context(monkeypatch, tmp_path):
    import local_ai_hub.background_gpu as background_gpu
    from local_ai_hub import config as config_module

    monkeypatch.setattr(config_module, "require_public_preprocessing_profile_available", lambda _config: None)
    monkeypatch.setattr(background_gpu, "_local_preprocessing_artifacts",
                        lambda _config, _model: (tmp_path, {MODEL_ID: ("gemma.gguf", 1, MODEL_SHA256)}))
    config = {
        "_hardware": {"npus": [{"vendor": "intel", "kind": "npu", "name": "Intel NPU 3720"}]},
        "model_execution": {"background": {"context_tokens": 8192}},
        "llama_cpp": {"models": {}}, "server": {}, "background_gpu": {},
    }
    route = background_gpu._isolated_gemma_npu_config(config, MODEL_ID)
    assert route is not None
    assert route["llama_cpp"]["models"][MODEL_ID]["context_length"] == 8192
    assert route["llama_cpp"]["allow_cpu_fallback"] is False
    assert route["llama_cpp"]["startup_timeout_seconds"] == 300
    assert route["llama_cpp"]["model_load_timeout_seconds"] == 300
    assert "reasoning" not in route["llama_cpp"]["models"][MODEL_ID]
    assert "reasoning_budget" not in route["llama_cpp"]["models"][MODEL_ID]

    from local_ai_hub.model_policy import ModelExecutionPolicy
    context = route["llama_cpp"]["models"][MODEL_ID]["context_length"]
    profile = ModelExecutionPolicy({"model_execution": {"background": {
        "context_tokens": context, "large_context_tokens": context,
        "max_context_tokens": context, "background_context_tokens": context,
        "context_reserve_tokens": 2048,
    }}}).profile(MODEL_ID, role="file-card", task_strategy="background",
                input_tokens=1200, output_tokens=3072, background=True,
                resource_device="npu", fixed_resident_context_tokens=context)
    assert profile.prompt_budget_tokens == 3072


def test_route_selection_rejects_identity_and_hidden_fallbacks():
    args = {"model": MODEL_ID, "model_sha256": MODEL_SHA256}
    for changed in ({"model": "gemma4:other", "model_sha256": MODEL_SHA256},
                    {"model": MODEL_ID, "model_sha256": "0" * 64},
                    {**args, "cpu_fallback": True}, {**args, "vulkan": True}):
        try:
            select_gemma_route("background", **changed)
        except ValueError:
            pass
        else:
            raise AssertionError(f"unsafe route selection accepted: {changed}")
    try:
        select_gemma_route("idle", **args)
    except ValueError as exc:
        assert str(exc) == "gemma_low_end_mode_invalid"
    else:
        raise AssertionError("unknown mode was accepted")


def test_route_admission_binds_each_mode_to_its_runtime_and_device():
    npu = {"_preprocessing_npu": {
        "device": NPU_ROUTE.device,
        "runtime_version": NPU_ROUTE.runtime_tag,
        "runtime_archive_sha256": NPU_ROUTE.runtime_archive_sha256,
    }}
    igpu = {"_preprocessing_igpu": {
        "device": IGPU_ROUTE.device,
        "runtime_version": IGPU_ROUTE.runtime_tag,
        "runtime_archive_sha256": IGPU_ROUTE.runtime_archive_sha256,
    }}
    accepted, reason, route = route_profile_admission(
        "background", model=MODEL_ID, model_sha256=MODEL_SHA256,
        runtime_config=npu, runtime=object())
    assert accepted and reason == "gemma_npu_profile_ready_for_owner_check" and route == NPU_ROUTE
    accepted, reason, route = route_profile_admission(
        "preprocessing", model=MODEL_ID, model_sha256=MODEL_SHA256,
        runtime_config=igpu, runtime=object())
    assert accepted and reason == "gemma_igpu_profile_selected" and route == IGPU_ROUTE
    wrong_runtime = {"_preprocessing_igpu": {**igpu["_preprocessing_igpu"],
                                               "runtime_archive_sha256": "0" * 64}}
    accepted, reason, _route = route_profile_admission(
        "preprocessing", model=MODEL_ID, model_sha256=MODEL_SHA256,
        runtime_config=wrong_runtime, runtime=object())
    assert not accepted and reason == "gemma_igpu_profile_not_configured"


def test_handoff_drains_and_cleans_old_owner_before_start_and_preserves_queue():
    events = []
    old = FakeOwner("OPENVINO2", events)
    queued = ["job-a", "job-b"]
    new = FakeOwner("SYCL0", events)
    result = handoff_gemma_route(old, IGPU_ROUTE, owner_factory=lambda _route: new,
                                 drain_timeout_seconds=17)
    assert result.started and result.active_owner is new and result.queued_items_preserved
    assert queued == ["job-a", "job-b"]
    assert events == [
        ("drain", "OPENVINO2", 17.0), ("stop", "OPENVINO2"), ("cleanup", "OPENVINO2"),
        ("start", "SYCL0"),
    ]


def test_failed_drain_or_cleanup_never_starts_second_owner():
    for old in (FakeOwner("OPENVINO2", [], drain=False),
                FakeOwner("OPENVINO2", [], cleanup=False)):
        events = old.events
        new = FakeOwner("OPENVINO1", events)
        result = handoff_gemma_route(old, IGPU_ROUTE, owner_factory=lambda _route: new)
        assert not result.started and result.active_owner is old
        assert not any(event[0] == "start" for event in events)


def test_wrong_target_placement_is_closed_and_not_exposed_as_active():
    events = []
    old = FakeOwner("OPENVINO2", events)
    wrong = FakeOwner("SYCL0", events, observed="NPU.0")
    result = handoff_gemma_route(old, IGPU_ROUTE, owner_factory=lambda _route: wrong)
    assert not result.started and result.active_owner is None
    assert result.reason == "target_placement_mismatch"
    assert events[-2:] == [("stop", "SYCL0"), ("cleanup", "SYCL0")]


def test_same_exact_route_is_reused_without_drain_or_reload():
    events = []
    current = FakeOwner("OPENVINO2", events)
    result = handoff_gemma_route(current, NPU_ROUTE, owner_factory=lambda _route: None)
    assert result.started and result.active_owner is current
    assert result.reason == "already_on_requested_route" and not events


def test_start_failure_preserves_work_and_does_not_claim_route():
    events = []
    new = FakeOwner("OPENVINO2", events, start=False)
    result = handoff_gemma_route(None, NPU_ROUTE, owner_factory=lambda _route: new)
    assert not result.started and result.active_owner is None
    assert result.queued_items_preserved and result.reason == "target_owner_start_failed"
    assert events == [("start", "OPENVINO2"), ("stop", "OPENVINO2"), ("cleanup", "OPENVINO2")]


def test_partial_start_with_uncertain_cleanup_retains_candidate_owner():
    events = []
    new = FakeOwner("OPENVINO2", events, start=False, cleanup=False)
    result = handoff_gemma_route(None, NPU_ROUTE, owner_factory=lambda _route: new)
    assert not result.started and result.active_owner is new
    assert result.reason == "target_owner_cleanup_unconfirmed"
    assert events[-2:] == [("stop", "OPENVINO2"), ("cleanup", "OPENVINO2")]


def test_partial_start_with_confirmed_cleanup_releases_candidate_owner():
    events = []
    new = FakeOwner("OPENVINO2", events, start=False, cleanup=True)
    result = handoff_gemma_route(None, NPU_ROUTE, owner_factory=lambda _route: new)
    assert not result.started and result.active_owner is None
    assert result.reason == "target_owner_start_failed"
    assert events == [("start", "OPENVINO2"), ("stop", "OPENVINO2"), ("cleanup", "OPENVINO2")]


def test_mode_switch_npu_to_igpu_and_back_keeps_one_owner_at_a_time():
    events = []
    queued = ["background-a", "preprocess-b", "background-c"]
    npu = FakeOwner("OPENVINO2", events)
    result = handoff_gemma_route(None, select_gemma_route(
        "background", model=MODEL_ID, model_sha256=MODEL_SHA256),
        owner_factory=lambda _route: npu)
    assert result.started and result.active_owner is npu

    igpu = FakeOwner("SYCL0", events)
    result = handoff_gemma_route(result.active_owner, select_gemma_route(
        "preprocessing", model=MODEL_ID, model_sha256=MODEL_SHA256),
        owner_factory=lambda _route: igpu)
    assert result.started and result.active_owner is igpu

    npu_again = FakeOwner("OPENVINO2", events)
    result = handoff_gemma_route(result.active_owner, select_gemma_route(
        "background", model=MODEL_ID, model_sha256=MODEL_SHA256),
        owner_factory=lambda _route: npu_again)
    assert result.started and result.active_owner is npu_again
    assert queued == ["background-a", "preprocess-b", "background-c"]
    assert events == [
        ("start", "OPENVINO2"),
        ("drain", "OPENVINO2", 30.0), ("stop", "OPENVINO2"), ("cleanup", "OPENVINO2"),
        ("start", "SYCL0"),
        ("drain", "SYCL0", 30.0), ("stop", "SYCL0"), ("cleanup", "SYCL0"),
        ("start", "OPENVINO2"),
    ]


def test_candidate_route_identity_mismatch_never_starts():
    events = []
    candidate = FakeOwner("OPENVINO1", events)
    result = handoff_gemma_route(None, NPU_ROUTE, owner_factory=lambda _route: candidate)
    assert not result.started and result.active_owner is candidate
    assert result.reason == "target_owner_identity_mismatch"
    assert events == []


def test_start_exception_uses_same_owned_cleanup_path():
    events = []

    class RaisingOwner(FakeOwner):
        def start(self):
            self.events.append(("start", self.device))
            raise RuntimeError("synthetic start failure")

    new = RaisingOwner("OPENVINO2", events, cleanup=False)
    result = handoff_gemma_route(None, NPU_ROUTE, owner_factory=lambda _route: new)
    assert not result.started and result.active_owner is new
    assert result.reason == "target_owner_cleanup_unconfirmed"


def test_worker_profile_admission_binds_route_to_operational_mode_and_fails_closed():
    class Runtime:
        pass

    base = {"_preprocessing_igpu": {
        "name": "Arc", "model_dir": "C:/models", "device": IGPU_ROUTE.device,
        "runtime_version": IGPU_ROUTE.runtime_tag,
        "runtime_archive_sha256": IGPU_ROUTE.runtime_archive_sha256,
    }}
    ok, reason, route = route_profile_admission(
        "preprocessing", model=MODEL_ID, model_sha256=MODEL_SHA256,
        runtime_config=base, runtime=Runtime())
    assert ok and reason == "gemma_igpu_profile_selected" and route is IGPU_ROUTE

    ok, reason, route = route_profile_admission(
        "background", model=MODEL_ID, model_sha256=MODEL_SHA256,
        runtime_config=base, runtime=Runtime())
    assert not ok and reason == "gemma_npu_profile_not_configured" and route is NPU_ROUTE

    npu = {"_preprocessing_npu": {
        "device": "OPENVINO2", "model_dir": "C:/models",
        "runtime_version": NPU_ROUTE.runtime_tag,
        "runtime_archive_sha256": NPU_ROUTE.runtime_archive_sha256,
    }}
    # The NPU managed provider is created lazily after this pre-start check.
    ok, reason, route = route_profile_admission(
        "background", model=MODEL_ID, model_sha256=MODEL_SHA256,
        runtime_config=npu, runtime=Runtime())
    assert ok and reason == "gemma_npu_profile_ready_for_owner_check" and route is NPU_ROUTE

    class Managed:
        def npu_placement_receipt(self):
            return {"schema": "llama-cpp-owned-openvino-npu-route/1"}

    class NpuRuntime:
        llama_cpp_managed = Managed()

    ok, reason, route = route_profile_admission(
        "background", model=MODEL_ID, model_sha256=MODEL_SHA256,
        runtime_config=npu, runtime=NpuRuntime())
    assert ok and reason == "gemma_npu_profile_ready_for_owner_check" and route is NPU_ROUTE

    class NpuRuntime:
        def npu_placement_receipt(self):
            return None

    ok, reason, route = route_profile_admission(
        "background", model=MODEL_ID, model_sha256=MODEL_SHA256,
        runtime_config={**npu, "_preprocessing_igpu": {}}, runtime=NpuRuntime())
    assert not ok and reason == "gemma_npu_profile_not_configured" and route is NPU_ROUTE


def test_npu_placement_requires_owned_route_receipt_and_matching_device_details():
    worker = object.__new__(IdleGPUWorker)
    entry = {"url": "http://127.0.0.1:12442", "served_model": "gemma-low-end"}
    identity = (1234, 5678)
    receipt = {
        "schema": "llama-cpp-owned-openvino-npu-route/1",
        "process_identity": identity,
        "device": "OPENVINO2",
        "device_probe_unique": True,
        "runtime_version": "b13871",
        "runtime_archive_sha256": "d1e5e07be3b53592f74d4bd3c5602c9608e573ae92aa95cd23b0cb933ca3cae6",
    }

    class Managed:
        def npu_placement_receipt(self):
            return receipt

        def process_identity(self):
            return identity

    worker._bg_config = {
        "_preprocessing_npu": {"device": "OPENVINO2"},
        "llama_cpp": {"models": {MODEL_ID: entry}},
    }
    worker.runtime = SimpleNamespace(llama_cpp_managed=Managed())
    worker._verified_background_model_details = lambda model: [{
        "name": model, "backend": "llama.cpp-sycl",
        "endpoint_url": entry["url"], "served_model": entry["served_model"],
    }]
    rows = [{"name": MODEL_ID}]
    assert worker._npu_placement_verified(rows, MODEL_ID) is True

    receipt["device"] = "OPENVINO1"
    assert worker._npu_placement_verified(rows, MODEL_ID) is False


def test_worker_mode_change_releases_old_igpu_owner_before_holding_background_npu(monkeypatch):
    import local_ai_hub.operational_mode as operational_mode

    monkeypatch.setattr(operational_mode, "load_operational_mode",
                        lambda _state: SimpleNamespace(mode="active", degraded=False))
    worker = object.__new__(IdleGPUWorker)
    worker.model = MODEL_ID
    worker.config = {"server": {"state_dir": "unused"}}
    worker._bg_config = {"_preprocessing_igpu": {"name": "Arc", "model_dir": "C:/models"}}
    worker.runtime = object()
    worker._lock = threading.RLock()
    worker._active = 0
    worker._lease = True
    worker._last_error = None
    worker._exclusive_parallel = 1
    worker._normal_parallel = 1
    worker.parallel = 1
    stopped = []

    def stop():
        stopped.append(True)
        worker._lease = False
        return True

    worker._stop_and_release_gpu = stop
    assert worker._configure_parallel_for_mode() is False
    assert stopped == [True]
    assert not worker._lease
    assert worker._last_error == "gemma_mode_route_profile_unavailable"


def test_worker_mode_transition_releases_igpu_then_builds_npu_and_keeps_queue(monkeypatch):
    import local_ai_hub.background_gpu as background_gpu

    events = []
    worker = object.__new__(IdleGPUWorker)
    worker.model = MODEL_ID
    worker._bg_config = {
        "_preprocessing_igpu": {"model_dir": "C:/models"},
        "scheduler": {"max_parallel": 4},
        "ollama": {"enabled": True},
    }
    worker._gemma_route_configs = {
        "background": {
            "_preprocessing_npu": {"device": "OPENVINO2", "model_dir": "C:/models-npu"},
            "llama_cpp": {"models": {MODEL_ID: {"url": "http://127.0.0.1:12442"}}},
        },
        "preprocessing": {"_preprocessing_igpu": {"model_dir": "C:/models"}},
    }
    worker._lock = threading.RLock()
    worker._active = 0
    worker._stop_unconfirmed = False
    worker._lease = True
    worker._last_error = None
    worker._startup_route_key = "old-route"
    worker._startup_route_states = {"old-route": "ready"}
    worker._normal_parallel = 4
    worker._exclusive_parallel = 1
    worker.parallel = 4
    worker.cfg = {"max_queue": 9}
    worker.runtime = SimpleNamespace(is_online=lambda: False)
    queued = ["background-1", "preprocessing-2"]

    def stop():
        events.append("stop-old-owner")
        worker._lease = False
        return True

    class Runtime:
        def __init__(self, config, managed_name):
            events.append(("build-runtime", managed_name, config))
            self.config = config

    class Policy:
        def __init__(self, config):
            events.append(("build-policy", config))

    worker._stop_and_release_gpu = stop
    monkeypatch.setattr(background_gpu, "OllamaRuntime", Runtime)
    monkeypatch.setattr(background_gpu, "ModelExecutionPolicy", Policy)

    assert worker._select_gemma_profile_for_mode("active") is True
    assert events[0] == "stop-old-owner"
    assert worker._bg_config["_preprocessing_npu"]["device"] == "OPENVINO2"
    assert "_preprocessing_igpu" not in worker._bg_config
    assert worker._bg_config["ollama"]["enabled"] is False
    assert worker.parallel == 1 and worker._startup_route_key is None
    assert worker._startup_route_states == {}
    assert queued == ["background-1", "preprocessing-2"]


def test_preprocessing_response_guard_rejects_incomplete_parseable_json():
    from local_ai_hub.background_gpu import _preprocessing_completion_failure

    assert _preprocessing_completion_failure({"response": "{}", "done": True}, MODEL_ID) is None

    incomplete = _preprocessing_completion_failure(
        {"response": "{}", "done": True, "complete": False}, MODEL_ID)
    assert incomplete is not None
    assert incomplete["error_code"] == "backend_output_incomplete"
    assert incomplete["terminal"] is True and incomplete["retryable"] is False
    assert incomplete["_cacheable"] is False

    unknown = _preprocessing_completion_failure({"response": "{}", "done": False}, MODEL_ID)
    assert unknown is not None
    assert unknown["error_code"] == "background_outcome_unknown"
    assert unknown["terminal"] is False and unknown["outcome_unknown"] is True

    deferred = _preprocessing_completion_failure({
        "response": "", "operation_not_started": True, "request_not_sent": True,
    }, MODEL_ID)
    assert deferred is not None and deferred["operation_not_started"] is True
    assert deferred["request_not_sent"] is True and deferred["_cacheable"] is False


def test_worker_keeps_old_owner_if_mode_transition_cleanup_is_unconfirmed(monkeypatch):
    import local_ai_hub.operational_mode as operational_mode

    monkeypatch.setattr(operational_mode, "load_operational_mode",
                        lambda _state: SimpleNamespace(mode="active", degraded=False))
    worker = object.__new__(IdleGPUWorker)
    worker.model = MODEL_ID
    worker.config = {"server": {"state_dir": "unused"}}
    worker._bg_config = {"_preprocessing_igpu": {"name": "Arc", "model_dir": "C:/models"}}
    worker.runtime = object()
    worker._lock = threading.RLock()
    worker._active = 0
    worker._lease = True
    worker._last_error = None
    worker._exclusive_parallel = 1
    worker._normal_parallel = 1
    worker.parallel = 1
    worker._stop_and_release_gpu = lambda: False
    assert worker._configure_parallel_for_mode() is False
    assert worker._lease is True
    assert worker._last_error is None
