"""Vision's real CPU resource boundary with synthetic qualification evidence."""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json

from PIL import Image
import pytest

from capability_evidence_support import config as evidence_config, evidence, sync_host_result_task_identity
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.model_capability_matrix import execution_settings_identity, load_execution_manifest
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

    def loaded_models(self):
        return [MODEL] if self.prepared else []

    def loaded_model_details(self):
        return []

    def model_digest(self, model):
        assert model == MODEL
        return self.identity["model_digest"]

    def execution_identity(self, model, *, provider, payload):
        assert model == MODEL and provider == "ollama"
        assert payload["options"]["num_gpu"] == 0 and payload["options"]["num_thread"] == 2
        return dict(self.identity)

    def resource_status(self):
        pytest.fail("explicit CPU vision queried GPU capacity")

    def cpu_resource_status(self):
        return {"available": True, "sample_age_seconds": 0.1, "cpu_usage_percent": 5,
                "logical_cores": 8, "memory_total_bytes": 16 * 1024**3, "memory_available_bytes": 12 * 1024**3}

    def prepare_model(self, model, *, execution_admission, unload_others, **_kwargs):
        assert model == MODEL and unload_others is False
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
            if self.before_show:
                self.before_show()
            return {"capabilities": ["vision", "completion"]}
        assert endpoint == "/api/generate"
        self.generated.append(copy.deepcopy(payload))
        return {"response": json.dumps({"summary": "The supplied image is bounded.", "findings": [],
                                        "unknowns": [], "recommended_checks": []}),
                "done": True, "prompt_eval_count": 200, "eval_count": 20, "_lah_provider": "ollama"}


def _fixture(tmp_path, *, controls=True):
    config = {**evidence_config(), "_execution_manifest": {},
              "server": {"state_dir": str(tmp_path)}, "models": {"vision": MODEL}, "ollama": {"enabled": True},
              "model_execution": {"vision": {"context_tokens": 4096, "max_context_tokens": 4096}},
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
    if controls:
        payload["options"].update(num_gpu=0, num_thread=2)
    source = evidence()
    for group in ("installed", "qualifications", "host_results"):
        source[group][0].update(model=MODEL, prompt_contract=hashlib.sha256(b"").hexdigest(),
                                execution_settings_hash=execution_settings_identity(payload))
    source["qualifications"][0].update(task_kind="vision", purpose="local_ai_task.vision", modality="vision", max_images=1,
                                       role="vision", execution_parameters=copy.deepcopy(payload))
    sync_host_result_task_identity(source)
    source["host_results"][0]["p95_total_ms"] = 5
    path = tmp_path / "model-capability-evidence.json"
    path.write_text(json.dumps(source))
    route = load_execution_manifest(config)["tasks"]["vision"]["routes"][0]
    runtime = ControlledVisionRuntime({**source["installed"][0], "device_kind": "cpu"})
    scheduler = AffinityScheduler(runtime, config)
    service = VisionService(config=config, runtime=runtime, scheduler=scheduler, model_policy=policy,
                            artifacts=ArtifactStore(tmp_path / "artifacts"), repo_tools=RepositoryTools({}), max_output_tokens=128)
    return service, scheduler, runtime, args, payload, source, path, route


def test_qualified_cpu_vision_preserves_full_payload_and_owns_real_ram_without_gpu(tmp_path):
    service, scheduler, runtime, args, expected, _source, _path, route = _fixture(tmp_path)
    scheduler._claim_internal_gpu = lambda: pytest.fail("CPU vision claimed GPU ownership")
    scheduler._external_gpu_blocks_scheduler = lambda: True
    try:
        result = service.run(args)
        assert result["success"], result
        assert runtime.generated == [expected]
        assert runtime.prepared[0]["payload"] == expected
        assert runtime.prepared[0]["cpu_threads"] == 2
        assert runtime.prepared[0]["required_memory_bytes"] == route["performance"]["peak_memory_bytes"]
        assert runtime.prepared[0]["qualification_id"] == route["qualification_id"]
        assert len(scheduler._background_cpu_leases) == 1 and scheduler._internal_gpu_digest is None
    finally:
        scheduler.close()


@pytest.mark.parametrize("reason", ["missing_controls", "changed_schema", "revoked", "too_many_images", "full_input_too_large", "explicit_model"])
def test_vision_cpu_denies_unqualified_or_out_of_scope_payload_before_loading(tmp_path, reason):
    service, scheduler, runtime, args, _expected, source, path, _route = _fixture(tmp_path, controls=reason != "missing_controls")
    if reason == "changed_schema":
        args["json_schema"]["description"] = "A different output contract"
    elif reason == "revoked":
        source["qualifications"][0]["revoked"] = True
        path.write_text(json.dumps(source))
    elif reason == "too_many_images":
        args["comparison_image"] = args["image"]
    elif reason == "full_input_too_large":
        args["prompt"] = "preserve all supplied evidence " * 800
    elif reason == "explicit_model":
        args["model"] = "explicit-unqualified-vision"
    try:
        result = service.run(args)
        assert result["success"] is False, result
        assert runtime.prepared == [] and runtime.generated == []
        assert not scheduler._background_cpu_leases
    finally:
        scheduler.close()


def test_cpu_vision_rechecks_revocation_between_planning_and_scheduler_prepare(tmp_path):
    service, scheduler, runtime, args, _expected, _source, path, _route = _fixture(tmp_path)
    runtime.before_show = lambda: path.write_text("{}")
    try:
        result = service.run(args)
        assert not result["success"] and result["error_code"] == "cpu_execution_unqualified"
        assert result["operation_not_started"] and runtime.prepared == runtime.generated == []
    finally:
        scheduler.close()


def test_cpu_vision_preserves_uncertain_preparation_and_does_not_duplicate(tmp_path):
    service, scheduler, runtime, args, _expected, _source, _path, _route = _fixture(tmp_path)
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
