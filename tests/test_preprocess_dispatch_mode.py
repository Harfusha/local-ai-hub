from types import SimpleNamespace

import pytest

from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.operational_mode import publish_preprocessing_ready, set_operational_mode
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.async_jobs import AsyncJobManager


@pytest.mark.parametrize("selected", ["primary-prep", "small-prep"])
def test_preprocessing_dispatch_preserves_selected_worker_model(tmp_path, selected):
    calls = []
    prep = object.__new__(ProjectPreprocessor)
    prep.config = {"server": {"state_dir": str(tmp_path)}}
    prep.cfg = {}
    prep.state_dir = tmp_path
    prep._gpu_yield = lambda: False
    prep.background_gpu = SimpleNamespace(
        model="primary-prep", enabled=True, ready=lambda: True,
        supports_preprocessing_model=lambda model: model in {"primary-prep", "small-prep"},
        generate=lambda **kwargs: calls.append(kwargs) or {"success": True},
    )
    set_operational_mode(tmp_path, "active")
    result = prep._run_background_generate(selected, "prompt", "system", {}, 32, "preprocess:file-card")
    assert result["success"] is True
    assert len(calls) == 1
    assert calls[0].get("model", prep.background_gpu.model) == selected
    assert calls[0]["preprocessing"] is True


@pytest.mark.parametrize("change_mode", [False, True])
def test_ready_preprocessing_rechecked_at_queued_dispatch(tmp_path, change_mode):
    calls = []
    config = {"server": {"state_dir": str(tmp_path)}}
    prep = object.__new__(ProjectPreprocessor)
    prep.config = config
    prep.cfg = {}
    prep.state_dir = tmp_path
    prep.background_gpu = None
    prep.services = SimpleNamespace(model_policy=ModelExecutionPolicy(config),
                                    _battery_context_budget_factor=lambda: 1.0)
    prep._gpu_yield = lambda: False
    prep.is_paused = lambda: False
    prep._record_model_failure_trace = lambda *args: None
    prep.runtime = SimpleNamespace(request_interruptible=lambda *args, **kwargs:
                                   calls.append(args) or {"response": "{}", "done": True})

    def submit(*args, execute, **kwargs):
        if change_mode:
            set_operational_mode(tmp_path, "gaming")
        return execute()

    prep.scheduler = SimpleNamespace(submit=submit, foreground_busy=lambda: False)
    snapshot = set_operational_mode(tmp_path, "preprocessing")
    publish_preprocessing_ready(tmp_path, snapshot)
    result = prep._run_background_generate("test-model", "prompt", "system", {}, 32, "preprocess:file-card")
    assert result["success"] is (not change_mode), result
    assert len(calls) == int(not change_mode)
    if change_mode:
        assert result["error_code"] == "operational_mode_paused"


def test_internal_preprocessing_admission_tracks_ready_revision(tmp_path):
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path)}, "async_jobs": {"enabled": True}},
        scheduler=object(), artifacts=object(), executor=lambda *_: {},
    )
    try:
        snapshot = set_operational_mode(tmp_path, "preprocessing")
        with manager.inference_admission("preprocess_generation") as rejection:
            assert rejection is not None
        publish_preprocessing_ready(tmp_path, snapshot)
        with manager.inference_admission("preprocess_generation") as rejection:
            assert rejection is None
            assert not manager.wait_for_inference_actions({"preprocess_generation"}, 0.01)
        with manager.inference_admission("delegate") as rejection:
            assert rejection is not None
        set_operational_mode(tmp_path, "preprocessing")
        with manager.inference_admission("preprocess_generation") as rejection:
            assert rejection is not None
        set_operational_mode(tmp_path, "gaming")
        with manager.inference_admission("preprocess_generation") as rejection:
            assert rejection is not None
    finally:
        manager.close()


def test_service_generation_uses_preprocessing_admission(tmp_path):
    from tests.test_generation_execution_policy import _service, MODEL

    service, runtime, _ = _service(tmp_path)
    manager = AsyncJobManager(
        service.config, scheduler=object(), artifacts=object(), executor=lambda *_: {},
    )
    service.inference_admission = manager.inference_admission
    try:
        snapshot = set_operational_mode(tmp_path, "preprocessing")
        def generate():
            return service._generate(
                MODEL, "fixture", "Return JSON", 32, 0.2, source="preprocess:file-card",
                priority=0, internal=True, use_cache=False, allow_model_fallback=False,
                route={"task_kind": "preprocess", "purpose": "file_card"},
            )
        assert generate()["success"] is False
        assert not runtime.calls
        publish_preprocessing_ready(tmp_path, snapshot)
        assert generate()["success"] is True
        assert len(runtime.calls) == 1
        set_operational_mode(tmp_path, "gaming")
        assert generate()["success"] is False
        assert len(runtime.calls) == 1
    finally:
        manager.close()


def test_cpu_preprocessing_admission_uses_same_revision(tmp_path):
    from local_ai_hub.scheduler import AffinityScheduler

    scheduler = object.__new__(AffinityScheduler)
    scheduler.config = {"server": {"state_dir": str(tmp_path)}}
    scheduler._cpu_execution_key = lambda _resource: "fixture"
    scheduler._cpu_resource_status = lambda: {}
    scheduler._background_cpu_admission_locked = lambda *_args, **_kw: {"state": "accepted"}
    resource = {"provider": "fixture", "required_memory_bytes": 1, "cpu_threads": 1}
    snapshot = set_operational_mode(tmp_path, "preprocessing")
    assert scheduler._cpu_execution_admission(resource, preprocessing=True)["state"] == "rejected"
    publish_preprocessing_ready(tmp_path, snapshot)
    assert scheduler._cpu_execution_admission(resource, preprocessing=True)["state"] == "accepted"
    assert scheduler._cpu_execution_admission(resource)["state"] == "rejected"
    set_operational_mode(tmp_path, "gaming")
    assert scheduler._cpu_execution_admission(resource, preprocessing=True)["state"] == "rejected"


def test_invalid_grounding_stops_after_bounded_attempts():
    import sqlite3
    from local_ai_hub.preprocess_card_store import PreprocessCardStoreMixin, FILE_CARD_ENRICHMENT_BLOCKED

    con = sqlite3.connect(":memory:")
    try:
        con.execute("""CREATE TABLE file_card_enrichment(
            content_hash TEXT, model TEXT, pipeline_version TEXT, claim_id TEXT,
            status TEXT, attempts INTEGER, retry_after REAL, lease_until REAL,
            last_error TEXT, updated_at REAL)""")
        claim = ("hash", "model", "version", "owner")
        con.execute("INSERT INTO file_card_enrichment VALUES (?,?,?,?,'running',0,0,0,NULL,0)", claim)
        for attempt in range(1, 4):
            con.execute("UPDATE file_card_enrichment SET status='running', claim_id='owner', attempts=?", (attempt,))
            assert PreprocessCardStoreMixin._finish_file_card_claim(
                con, claim, success=False, error="missing source evidence", terminal_after_attempts=3,
            )
            status, retry_after = con.execute(
                "SELECT status,retry_after FROM file_card_enrichment"
            ).fetchone()
            assert status == ("terminal_failure" if attempt == 3 else "failed")
            if attempt == 3:
                assert retry_after == 0
                assert con.execute(
                    f"SELECT {FILE_CARD_ENRICHMENT_BLOCKED} FROM file_card_enrichment e", (0, 0)
                ).fetchone()[0] == 1
    finally:
        con.close()
