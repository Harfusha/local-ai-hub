import base64
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from local_ai_hub import http_admin, http_server
from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL
from test_recipe_nomic_cpu_benchmark import _inputs


def test_review_publication_requires_local_desktop_confirmation_and_journal(tmp_path):
    handler = SimpleNamespace(_authorization_actor="local", _loopback_client=lambda: True,
                              _journal_request_id="a" * 32, _journal_finished=False,
                              headers={"X-LocalAI-Client": "desktop", "X-LocalAI-Cancel-On-Disconnect": "1",
                                       "X-LocalAI-Request-ID": "a" * 32})
    payload = {"action": "publish_nomic_recipe", "observation_sha256s": [str(i) * 64 for i in range(3)],
               "minimum_quality": 0.9, "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1,
               "confirm": True, "approved_review_sha256": "b" * 64}
    invoke = lambda body: http_admin.HTTPAdminMixin._handle_nomic_recipe_review(handler, body)
    with (patch.object(http_server, "APP", SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}})),
          patch("local_ai_hub.recipe_nomic_publication.publish_owned_nomic_recipe",
                return_value={"candidate_version": {"version": "c" * 64}, "activation_authorized": False}) as publish):
        handler._authorization_actor = "remote"
        assert invoke(payload)["status_code"] == 403
        handler._authorization_actor = "local"
        handler.headers["Origin"] = "http://localhost"
        assert invoke(payload)["status_code"] == 403
        del handler.headers["Origin"]
        assert invoke({**payload, "confirm": False})["success"] is False
        handler._journal_finished = True
        assert invoke(payload)["success"] is False
        publish.assert_not_called()
        handler._journal_finished = False
        assert invoke(payload)["activation_authorized"] is False
        publish.assert_called_once()


@pytest.mark.parametrize("outcome", [
    "claimed", "completed", "denied", "failed", "unknown", "missing", "raised", "contradictory", "malformed",
])
def test_recipe_request_uses_existing_operator_fence_and_never_repeats(tmp_path, outcome):
    candidate, spec, identity, inputs = _inputs()
    dataset = tmp_path / "holdout.json"
    dataset.write_bytes(inputs["dataset_raw"])
    run_id = "1" * 32
    handler = SimpleNamespace(
        _authorization_actor="local", _loopback_client=lambda: True, connection=object(),
        _journal_request_id=run_id, _journal_finished=False,
        headers={"X-LocalAI-Client": "desktop", "X-LocalAI-Cancel-On-Disconnect": "1",
                 "X-LocalAI-Request-ID": run_id},
    )
    payload = {
        "action": "evaluate_nomic_holdout_candidate", "model": NOMIC_V2_MOE_MODEL,
        "confirm": True, "device": "cpu", "dataset_path": str(dataset),
        "dataset_sha256": hashlib.sha256(inputs["dataset_raw"]).hexdigest(),
        "approved_manifest_sha256": inputs["approved_runtime_manifest_sha256"],
        "runtime_manifest_b64": base64.b64encode(inputs["runtime_manifest_raw"]).decode(),
        "heldout_attestation": inputs["heldout_attestation"], "run_id": run_id,
        "valid_until": inputs["valid_until"],
        "recipe_experiment": {"candidate_id": candidate["id"], "spec": spec, "experiment_id": identity},
    }
    jobs = Mock()
    jobs.try_begin_exclusive_resource_release.return_value = "b" * 32
    jobs.register_resource_release_worker.return_value = True
    jobs.inference_actions_active.return_value = False
    jobs.stats.return_value = {"counts": {}, "counts_truncated": False}
    app = Mock(async_jobs=jobs)
    app.scheduler.status.return_value = {
        "inflight": 0, "queued": 0, "pending_jobs_total": 0, "switching": False,
        "background_gpu_lease": False, "gpu_admission_state": "available",
        "background_cpu": {"active_leases": 0},
    }
    native_path = Path

    def path(value):
        return tmp_path if value == r"C:\AI\benchmarks" else native_path(value)

    def invoke(registry, callback, body, *, connection):
        import threading
        return callback(body, cancel_event=threading.Event())

    def record(*args, **kwargs):
        if outcome == "claimed":
            return {"status": "already_claimed_or_attempted"}
        if outcome == "raised":
            raise RuntimeError("owner outcome unavailable")
        if outcome != "completed":
            from local_ai_hub.recipe_nomic_cpu_benchmark import run_nomic_cpu_recipe

            failures = {
                "denied": {"success": False, "terminal": True, "operation_not_started": True},
                "failed": {"success": False, "terminal": True, "operation_not_started": False},
                "unknown": {"success": False, "terminal": False, "outcome_unknown": True,
                            "operation_not_started": True},
                "missing": None,
                "contradictory": {"success": False, "terminal": True, "outcome_unknown": True},
                "malformed": {"success": False, "terminal": True, "outcome_unknown": "false"},
            }
            service = Mock()
            service.evaluate_nomic_embedding_candidate_holdout.return_value = failures[outcome]
            return run_nomic_cpu_recipe(service, candidate, spec, identity, **inputs, _include_owner_result=True)
        from local_ai_hub.auxiliary_execution import auxiliary_call
        from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256

        for _ in range(80):
            with auxiliary_call(model=NOMIC_V2_MOE_MODEL, kind="embedding", input_tokens=512):
                pass
        from local_ai_hub.embedding_retrieval_eval import evaluate_retrieval_vectors, parse_heldout_retrieval_dataset
        from local_ai_hub.nomic_candidate_measurements import canonical_digest, holdout_request_identities

        parsed, _ = parse_heldout_retrieval_dataset(inputs["dataset_raw"])
        rows = [{"request_id": key, "input_sha256": sha, "latency_ms": 1.0, "language": language,
                 "role": role, "owner_identity_sha256": "b" * 64, "runtime_fingerprint": "c" * 64,
                 "cleanup_confirmed": True, "cleanup_receipt_id": "d" * 64}
                for key, (role, language, sha) in holdout_request_identities(parsed, run_id).items()]
        return {"status": "observed_unreviewed", "activation_authorized": False, "owner_result": {
            "success": True, "candidate_only": True, "production_authorized": False,
            "cleanup_confirmed": True, "held_out_claimed_by_operator": True,
            "schema": "nomic_embedding_retrieval_candidate.v1", "operator_id": parsed["operator_id"],
            **evaluate_retrieval_vectors(
                parsed["documents"], [[1.0] for _ in parsed["documents"]], parsed["cases"],
                {case["case_id"]: [1.0] for case in parsed["cases"]}),
            "dataset_sha256": payload["dataset_sha256"], "host_fingerprint": "e" * 64,
            "runtime_fingerprint": "c" * 64, "total_elapsed_ms": 100.0, "request_count": 80,
            "requests": rows, "candidate_measurement": {
                "peak_memory_bytes": 100, "peak_memory_basis": "retained_windows_job_peak_memory_used_bytes",
                "cold_load_ms": 1.0, "terminal_sha256": "f" * 64,
                "operator_attestation_sha256": canonical_digest(payload["heldout_attestation"]),
                "producer": dict.fromkeys(("source_sha256", "service_sha256", "evaluator_sha256"), "d" * 64),
                "provenance_status": "unverified_operator_assertion"},
            "qualification_receipt_issued": False, "activation_allowed": False,
            "model_digest": NOMIC_Q5_SHA256, "backend": "llama_cpp", "device": "cpu",
        }}

    with (patch.object(http_server, "APP", app),
          patch.object(http_server, "_ACTIVE_DELEGATES", SimpleNamespace(active_count=lambda: 0)),
          patch.object(http_server, "_invoke_cancellable_request", invoke),
          patch.object(os, "name", "nt"),
          patch("pathlib.Path", side_effect=path),
          patch("local_ai_hub.state_paths.configured_state_dir", return_value=tmp_path),
          patch("local_ai_hub.http_admin._valid_nomic_cpu_candidate_receipts", return_value=True),
          patch("local_ai_hub.recipe_nomic_cpu_benchmark.run_recorded_nomic_cpu_recipe",
                side_effect=record) as recorded):
        response = http_admin.HTTPAdminMixin._handle_nomic_measurement_action(handler, payload)
    status, body = http_server._api_result_http_response(response)
    if outcome == "completed":
        assert status == 200 and body["success"] is True
        assert response["recipe_experiment"]["status"] == "observed_unreviewed"
        assert response["measurement_budget_usage"]["physical_calls"] == 80
    elif outcome == "claimed":
        assert status == 409 and body["operation_not_started"] is True
        assert body["error_code"] == "recipe_nomic_cpu_already_claimed_or_attempted"
    else:
        uncertain = outcome not in ("denied", "failed")
        assert status == (503 if uncertain else 409), body
        assert body["success"] is body["retryable"] is body["production_authorized"] is False
        assert body["terminal"] is (not uncertain)
        assert body.get("outcome_unknown", False) is uncertain
        assert body.get("operation_not_started", False) is (outcome == "denied")
        assert "owner_result" not in body and "recipe_experiment" not in body
    recorded.assert_called_once()
    app.services.evaluate_nomic_embedding_candidate_holdout.assert_not_called()
    jobs.end_resource_release.assert_called_once_with("b" * 32)
