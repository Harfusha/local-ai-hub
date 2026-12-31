import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

from local_ai_hub.nomic_candidate_measurements import NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA
from local_ai_hub.nomic_contract import nomic_input_protocol_id
from local_ai_hub.nomic_retrieval_config import NOMIC_CPU_PROFILE, nomic_cpu_runtime_fingerprint
from local_ai_hub.recipe_candidate_store import canonical_experiment_identity
from local_ai_hub.recipe_nomic_cpu_benchmark import (
    NOMIC_CPU_RECIPE_METHOD, run_nomic_cpu_recipe, run_recorded_nomic_cpu_recipe,
)
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates, stock


def _inputs():
    docs = [{"document_id": f"d-{lang}-{i}", "text": f"document {lang} {i}", "language": lang}
            for lang in ("cs", "en") for i in range(20)]
    cases = [{"case_id": f"q-{lang}-{i}", "text": f"question {lang} {i}", "language": lang,
              "relevant_document_ids": [f"d-{lang}-{i}"],
              "judged_negative_document_ids": [d["document_id"] for d in docs
                                               if d["document_id"] != f"d-{lang}-{i}"]}
             for lang in ("cs", "en") for i in range(20)]
    raw = json.dumps({"schema": "embedding_retrieval_dataset.v1", "held_out": True,
                      "operator_id": "operator", "dataset_role": "holdout", "label_scope": "document",
                      "documents": docs, "cases": cases}).encode()
    candidate = selected_stock_recipe_candidates("embedding")[1]
    spec = {"role": "embedding", "workload": {"suite_id": "embedding_retrieval_dataset.v1",
            "data_sha256": hashlib.sha256(raw).hexdigest()}, "seed": 0,
            "methodology": dict(NOMIC_CPU_RECIPE_METHOD), "config": candidate["recipe"]}
    identity = canonical_experiment_identity(candidate, spec)
    runtime = stock._profile(candidate["id"])["runtime"]
    manifest = json.dumps({"schema": 1, "backend": "llama_cpp", "device": "cpu",
                           "engine": "llama-server.exe", "build": runtime["revision"][:8],
                           "engine_sha256": runtime["executable_sha256"],
                           "modules": [{"filename": "llama-server.exe",
                                        "sha256": runtime["executable_sha256"]}]}).encode()
    now = datetime.now(timezone.utc)
    expiry = (now + timedelta(minutes=10)).isoformat()
    attestation = {"schema": "nomic_operator_heldout_attestation.v1", "operator_id": "operator",
                   "dataset_sha256": spec["workload"]["data_sha256"], "held_out_confirmed": True,
                   "label_provenance": "synthetic test fixture", "attested_at": now.isoformat(),
                   "valid_until": expiry}
    kwargs = dict(authorized_experiment_id=identity, dataset_raw=raw, runtime_manifest_raw=manifest,
                  approved_runtime_manifest_sha256=hashlib.sha256(manifest).hexdigest(),
                  heldout_attestation=attestation, run_id="1" * 32, valid_until=expiry, wait_timeout=30)
    return candidate, spec, identity, kwargs


def test_baseline_delegates_to_owner_and_checks_runtime_identity():
    candidate, spec, identity, kwargs = _inputs()
    runtime = stock._profile(candidate["id"])["runtime"]
    engine, build = runtime["executable_sha256"], runtime["revision"][:8]
    closure = hashlib.sha256(json.dumps([{"filename": "llama-server.exe", "sha256": engine}],
                                       sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    manifest = kwargs["approved_runtime_manifest_sha256"]
    fingerprint = nomic_cpu_runtime_fingerprint(engine, build, closure, manifest)
    receipt = {"schema": "hub-nomic-cpu-runtime-receipt/1", "receipt_id": "receipt",
               "model_digest": candidate["model_identity"]["sha256"], "engine_sha256": engine, "build": build,
               "loaded_modules": [{"filename": "llama-server.exe", "sha256": engine}],
               "runtime_closure_sha256": closure, "runtime_manifest_sha256": manifest,
               "runtime_roster_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA, "runtime_fingerprint": fingerprint,
               "host_fingerprint": "c" * 64, "cpu_capabilities_sha256": "d" * 64, "owner_pid": 1,
               "process_generation": "e" * 32, "launch_receipt_id": "launch",
               "capacity_lease_receipt_id": "lease", "cleanup_receipt_id": "cleanup",
               "backend": "llama_cpp", "device": "cpu", "profile": NOMIC_CPU_PROFILE,
               "dimension": 256, "normalized": True, "input_protocol": nomic_input_protocol_id(256),
               "owner_started": True, "cleanup_confirmed": True}

    class Service:
        calls = 0

        def evaluate_nomic_embedding_candidate_holdout(self, raw, **options):
            self.calls += 1
            assert options["expected_device"] == "cpu"
            return {"success": True, "schema": "nomic_embedding_retrieval_candidate.v1",
                    "dataset_sha256": hashlib.sha256(raw).hexdigest(), "device": "cpu", "backend": "llama_cpp",
                    "model_digest": candidate["model_identity"]["sha256"], "cleanup_confirmed": True,
                    "activation_allowed": False, "production_authorized": False,
                    "runtime_fingerprint": receipt["runtime_fingerprint"], "candidate_measurement": {
                        "cpu_runtime_receipt": receipt, "runtime_roster_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                        "terminal_sha256": "f" * 64},
                    "retrieval_metrics": {"ndcg_at_10": 0.9}, "total_elapsed_ms": 123}

    service = Service()
    result = run_nomic_cpu_recipe(service, candidate, spec, identity, **kwargs)
    assert service.calls == 1
    assert result["quality_score"] == 0.9
    assert result["trusted_measurements"] == []
    assert result["activation_authorized"] is False
    receipt["loaded_modules"][0]["filename"] = "unexpected.dll"
    receipt["runtime_closure_sha256"] = hashlib.sha256(json.dumps(
        receipt["loaded_modules"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    receipt["runtime_fingerprint"] = nomic_cpu_runtime_fingerprint(
        engine, build, receipt["runtime_closure_sha256"], manifest)
    # A self-consistent receipt still cannot introduce an unpinned module.
    with pytest.raises(ValueError, match="runtime_mismatch"):
        run_nomic_cpu_recipe(service, candidate, spec, identity, **kwargs)


def test_recorded_attempt_is_not_repeated_even_when_owner_failed(tmp_path):
    candidate, spec, identity, kwargs = _inputs()

    class Service:
        calls = 0

        def evaluate_nomic_embedding_candidate_holdout(self, *args, **options):
            self.calls += 1
            return {"success": False, "outcome_unknown": True, "terminal": False}

    service = Service()
    first = run_recorded_nomic_cpu_recipe(tmp_path, service, candidate, spec, identity, **kwargs)
    second = run_recorded_nomic_cpu_recipe(tmp_path, service, candidate, spec, identity, **kwargs)
    assert first["status"] == "not_completed"
    assert second["status"] == "already_claimed_or_attempted"
    assert service.calls == 1
    assert (tmp_path / "recipe-candidates" / "execution-claims" / (identity + ".claim")).is_file()


def test_rejects_mismatched_inputs_before_owner_call():
    candidate, spec, identity, kwargs = _inputs()
    with pytest.raises(ValueError, match="not_authorized"):
        run_nomic_cpu_recipe(None, candidate, spec, identity, **{**kwargs, "authorized_experiment_id": "wrong"})
    with pytest.raises(ValueError, match="dataset_mismatch"):
        run_nomic_cpu_recipe(None, candidate, spec, identity, **{**kwargs, "dataset_raw": kwargs["dataset_raw"].replace(
            b"document cs", b"document xx")})
    with pytest.raises(ValueError, match="manifest_mismatch"):
        run_nomic_cpu_recipe(None, candidate, spec, identity, **{**kwargs, "runtime_manifest_raw": b"other"})
