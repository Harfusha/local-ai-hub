"""Vision's configured CPU route with actual resource reservation checks."""
from __future__ import annotations

import base64
import copy
import io
import json

from PIL import Image
import pytest

from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.scheduler import AffinityScheduler
from local_ai_hub.vision_request import build_vision_request
from local_ai_hub.vision_service import VisionService


MODEL = "vision:small"


class ControlledVisionRuntime:
    def __init__(self, identity):
        self.identity = identity
        self.prepared = []
        self.generated = []
        self.before_show = None
        self.unknown_preparation = False
        self.active_model = MODEL

    def loaded_models(self):
        return [self.active_model] if self.prepared else []

    def loaded_model_details(self):
        return []

    def model_digest(self, model):
        return self.identity["model_digest"]

    def execution_identity(self, model, *, provider, payload):
        assert provider == "ollama"
        assert payload["options"]["num_gpu"] == 0 and payload["options"]["num_thread"] == 2
        return dict(self.identity)

    def resource_status(self):
        return {"available": False, "sample_age_seconds": None, "vram_available_mb": None}

    def cpu_route_device_for_model(self, _model):
        # Ollama owns this route; "none" selects managed llama.cpp CPU.
        return None

    def cpu_resource_status(self):
        return {"available": True, "sample_age_seconds": 0.1, "cpu_usage_percent": 5,
                "logical_cores": 8, "memory_total_bytes": 16 * 1024**3, "memory_available_bytes": 12 * 1024**3}

    def prepare_model(self, model, *, unload_others, execution_admission=None, **_kwargs):
        if execution_admission is not None:
            assert model == execution_admission["model"]
            self.active_model = model
            assert unload_others is False
            assert execution_admission["state"] == "accepted"
            assert execution_admission["lease_id"] and execution_admission["owner"]
        self.prepared.append(copy.deepcopy(execution_admission))
        if self.unknown_preparation:
            error = ModelPreparationAdmissionRejected({"state": "rejected", "reason": "qualified_cpu_residency_unverified"})
            error.operation_not_started = False
            raise error
        return []

    def request(self, endpoint, payload, **_kwargs):
        if endpoint == "/api/show":
            self.active_model = payload.get("name", MODEL)
            if self.before_show:
                self.before_show()
            return {"capabilities": ["vision", "completion"], "model_info": {
                "general.architecture": "fixture", "fixture.block_count": 24,
                "fixture.embedding_length": 2048, "fixture.attention.head_count": 16,
                "fixture.attention.head_count_kv": 2,
            }}
        if endpoint == "/api/tags":
            return {"models": [{"name": self.active_model, "size": 1024**3, "digest": "a" * 64}]}
        assert endpoint == "/api/generate"
        self.generated.append(copy.deepcopy(payload))
        return {"response": json.dumps({"summary": "The supplied image is bounded.", "findings": [],
                                        "unknowns": [], "recommended_checks": []}),
                "done": True, "prompt_eval_count": 200, "eval_count": 20, "_lah_provider": "ollama"}


def _fixture(tmp_path):
    config = {"_execution_manifest": {},
              "server": {"state_dir": str(tmp_path)}, "models": {"vision": MODEL}, "ollama": {"enabled": True},
              "model_execution": {"vision": {"context_tokens": 4096, "max_context_tokens": 4096,
                                               "device": "cpu", "cpu_threads": 2}},
              "resilience": {"vision_timeout_seconds": 3}}
    stream = io.BytesIO()
    Image.new("RGB", (2, 1), (10, 20, 30)).save(stream, format="PNG")
    encoded = base64.b64encode(stream.getvalue()).decode()
    schema = {"type": "object", "properties": {"summary": {"type": "string"}, "findings": {"type": "array"},
                                                "unknowns": {"type": "array"}, "recommended_checks": {"type": "array"}},
              "required": ["summary", "findings", "unknowns", "recommended_checks"]}
    args = {"image": "data:image/png;base64," + encoded, "prompt": "Describe this exact supplied image.",
            "json_schema": schema, "max_tokens": 128}
    policy = ModelExecutionPolicy(config)
    plan = build_vision_request(args=args, model=MODEL, images=[encoded], prompt=args["prompt"],
                                bundle_context="", model_context=None, model_policy=policy,
                                max_output_tokens=128, default_schema=VisionService.default_schema(), image_size=(2, 1))
    payload = copy.deepcopy(plan.payload)
    runtime = ControlledVisionRuntime({"model_digest": "a" * 64})
    scheduler = AffinityScheduler(runtime, config)
    service = VisionService(config=config, runtime=runtime, scheduler=scheduler, model_policy=policy,
                            artifacts=ArtifactStore(tmp_path / "artifacts"), repo_tools=RepositoryTools({}), max_output_tokens=128)
    return service, scheduler, runtime, args, payload


def test_configured_cpu_vision_preserves_payload_and_reserves_real_ram_without_gpu(tmp_path):
    service, scheduler, runtime, args, expected = _fixture(tmp_path)
    scheduler._claim_internal_gpu = lambda: pytest.fail("CPU vision claimed GPU ownership")
    scheduler._external_gpu_blocks_scheduler = lambda: True
    try:
        result = service.run(args)
        assert result["success"], result
        assert runtime.generated == [expected]
        assert runtime.prepared[0]["payload"] == expected
        assert runtime.prepared[0]["cpu_threads"] == 2
        assert runtime.prepared[0]["required_memory_bytes"] > runtime.prepared[0]["model_size_bytes"]
        assert runtime.prepared[0]["route_kind"] == "runtime_cpu"
        assert runtime.prepared[0]["required_memory_bytes"] > 1024**3
        assert len(scheduler._background_cpu_leases) == 1 and scheduler._internal_gpu_digest is None
    finally:
        scheduler.close()


@pytest.mark.parametrize("reason", ["missing_controls", "changed_schema", "two_bounded_images", "full_input_too_large", "explicit_model"])
def test_vision_cpu_runs_without_quality_receipt_and_keeps_real_input_limits(tmp_path, reason):
    service, scheduler, runtime, args, _expected = _fixture(tmp_path)
    if reason == "missing_controls":
        service.config["model_execution"]["vision"].pop("device", None)
        service.config["model_execution"]["vision"].pop("cpu_threads", None)
    elif reason == "changed_schema":
        args["json_schema"]["description"] = "A different output contract"
    elif reason == "two_bounded_images":
        args["comparison_image"] = args["image"]
    elif reason == "full_input_too_large":
        args["prompt"] = "preserve all supplied evidence " * 800
    elif reason == "explicit_model":
        args["model"] = "explicit-unqualified-vision"
    try:
        result = service.run(args)
        if reason == "missing_controls":
            assert result["success"] is False, result
            assert result["admission"]["reason"] == "vram_telemetry_unavailable"
            assert runtime.prepared == [] and runtime.generated == []
        elif reason == "full_input_too_large":
            assert result["success"] is False, result
            assert runtime.prepared == [] and runtime.generated == []
        else:
            assert result["success"] is True, result
            assert len(runtime.generated) == 1
        if reason in {"changed_schema", "explicit_model"}:
            assert len(scheduler._background_cpu_leases) == 1
    finally:
        scheduler.close()


def test_configured_cpu_route_does_not_depend_on_qualification_manifest(tmp_path):
    service, scheduler, runtime, args, _expected = _fixture(tmp_path)
    service.config["_capability_evidence_path"] = str(tmp_path / "missing-evidence.json")
    try:
        result = service.run(args)
        assert result["success"] is True, result
        assert len(runtime.prepared) == len(runtime.generated) == 1
    finally:
        scheduler.close()


def test_installed_vision_requires_shared_resource_scheduler(tmp_path):
    service, scheduler, runtime, args, _expected = _fixture(tmp_path)
    service.scheduler = None
    try:
        result = service.run(args)
        assert result["error_code"] == "vision_resource_admission_unavailable"
        assert result["operation_not_started"] is True
        assert runtime.prepared == runtime.generated == []
    finally:
        scheduler.close()


def test_cpu_vision_preserves_uncertain_preparation_and_does_not_duplicate(tmp_path):
    service, scheduler, runtime, args, _expected = _fixture(tmp_path)
    runtime.unknown_preparation = True
    try:
        result = service.run(args)
        assert not result["success"] and result["outcome_unknown"] and result["retryable"] is False, result
        assert type(result["job_id"]) is int
        assert len(scheduler._background_cpu_leases) == 1 and not scheduler._internal_gpu_uncertain
        again = service.run(args)
        assert not again["success"] and again["outcome_unknown"] and again["retryable"] is False
        assert len(runtime.prepared) == 1 and runtime.generated == []
    finally:
        scheduler.close()
