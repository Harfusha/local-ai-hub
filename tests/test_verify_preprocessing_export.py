import json

import pytest

from test_gguf_inspect import write_gguf
from tools.model_training.artifact_identity import sha256_file
from tools.model_training.gguf_inspect import verify_gguf_quantization
from tools.model_training.verify_preprocessing_export import verify_preprocessing_export


@pytest.fixture(params=[
    ("qwen35_4b_q4_dflash2", "qwen_preprocessing_q4_export.v1", "Q4_K_M", 12),
    ("gemma4_e2b_qat_q4", "gemma_qat_q4_export.v1", "Q4_0", 2),
])
def export(request, tmp_path):
    return make_export(tmp_path, request.param)


def make_export(tmp_path, parameters):
    target, schema, quant, tensor_type = parameters
    store = tmp_path / "models"
    directory = store / "candidate"
    sidecars = directory / "sidecars"
    sidecars.mkdir(parents=True)
    model = directory / f"model-{quant}.gguf"
    write_gguf(model, tensor_type)
    tokenizer = sidecars / "tokenizer.json"
    tokenizer.write_text("{}", encoding="utf-8")
    manifest = {"schema": schema, "status": "exported_unqualified", "data_class": "synthetic-fixture",
                "training_receipt_sha256": "a" * 64, "qualified": False, "activated": False,
                "converter_sha256": "b" * 64, "converter_source_sha256": "f" * 64, "quantizer_sha256": "c" * 64,
                "gguf_sha256": sha256_file(model), "gguf_bytes": model.stat().st_size,
                "tensor_inspection": verify_gguf_quantization(model, quant),
                "sidecars": {"tokenizer.json": sha256_file(tokenizer)}}
    if target.startswith("qwen"):
        manifest.update(base_model_revision="d" * 40, base_tree_sha256="e" * 64,
                        quantization=quant, draft_compatibility="unverified")
    else:
        manifest.update(base_revision="d" * 40, base_sha256="e" * 64, requested_quantization=quant)
    manifest_path = directory / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    args = {"directory": directory, "target": target, "manifest_sha256": sha256_file(manifest_path),
            "training_receipt_sha256": "a" * 64, "model_store": store}
    return args, manifest, model, tokenizer


def test_verifies_actual_export_and_rejects_tampering(export):
    args, manifest, model, tokenizer = export
    assert verify_preprocessing_export(**args) == manifest
    tokenizer.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="digest"):
        verify_preprocessing_export(**args)
    tokenizer.write_text("{}", encoding="utf-8")
    (tokenizer.parent / "unexpected.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="inventory"):
        verify_preprocessing_export(**args)


def test_rejects_missing_converter_source_identity(export):
    args, manifest, _, _ = export
    del manifest["converter_source_sha256"]
    path = args["directory"] / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="provenance identities"):
        verify_preprocessing_export(**{**args, "manifest_sha256": sha256_file(path)})


def test_rejects_wrong_receipt_and_model(export):
    args, _, model, _ = export
    with pytest.raises(ValueError, match="training contract"):
        verify_preprocessing_export(**{**args, "training_receipt_sha256": "f" * 64})
    model.write_bytes(b"GGUFchanged")
    with pytest.raises(ValueError, match="digest"):
        verify_preprocessing_export(**args)


def test_export_requires_path_free_reviewed_teacher_identity(export):
    args, manifest, _, _ = export
    path = args["directory"] / "manifest.json"
    manifest["data_class"] = "operator-reviewed-local"
    identity = {"schema": "teacher-evidence-identity-v1", "teacher_model": "fixture/teacher",
                "teacher_revision": "fixture-revision",
                **{key: "a" * 64 for key in ("gold_sha256", "policy_sha256", "evaluation_sha256", "review_sha256")}}

    def check(value):
        manifest["teacher_evidence_identity"] = value
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return verify_preprocessing_export(**{**args, "manifest_sha256": sha256_file(path)})

    with pytest.raises(ValueError, match="teacher evidence"):
        check(None)
    with pytest.raises(ValueError, match="teacher evidence"):
        check({**identity, "review_path": "private/path"})
    assert check(identity)["teacher_evidence_identity"] == identity
    manifest["data_class"] = "synthetic-fixture"
    with pytest.raises(ValueError, match="synthetic evidence"):
        check(identity)


def test_rejects_path_escape(export, tmp_path):
    args, _, _, _ = export
    with pytest.raises(ValueError, match="inside the model store"):
        verify_preprocessing_export(**{**args, "directory": tmp_path})


def test_qualification_requires_matching_verified_export(export):
    from test_preprocessing_candidate_gate import fixture
    from tools.model_training.qualify_preprocessing_candidate import _digest, qualify_verified_preprocessing_candidate

    args, manifest, _, _ = export
    request = fixture(args["target"])
    request["identities"]["candidate"]["artifact_sha256"] = manifest["gguf_sha256"]
    for report in request["reports"]:
        report["identities"]["candidate"]["artifact_sha256"] = manifest["gguf_sha256"]
    request["report_sha256"] = [_digest(report) for report in request["reports"]]
    if "draft_report" in request:
        from tools.model_training.reviewed_qwen_speculation import derive_dflash_receipt

        request["draft_report"]["identity"]["target_sha256"] = manifest["gguf_sha256"]
        request["draft_receipt"] = derive_dflash_receipt(request["draft_report"],
            candidate_identity=request["identities"]["candidate"],
            metadata={"pipeline_manifest_sha256": request["pipeline_sha256"], "holdout_identity_sha256": "f" * 64,
                      "speculation_dataset_sha256": "1" * 64, "output_schema_sha256": request["schema_sha256"]},
            case_ids=[row["case_id"] for row in request["draft_report"]["rows"]])
        request["draft_receipt_sha256"] = _digest(request["draft_receipt"])
    request.update(export_manifest=manifest, export_manifest_sha256=_digest(manifest))
    pins = {"export_directory": args["directory"], "export_file_sha256": args["manifest_sha256"],
            "training_receipt_sha256": args["training_receipt_sha256"], "model_store": args["model_store"]}
    result = qualify_verified_preprocessing_candidate(**pins, **request)
    assert result["export_files_verified"] is True and result["recommendation"] == "retain_baseline"
    request["export_manifest"] = {**manifest, "data_class": "operator-reviewed-local"}
    with pytest.raises(ValueError, match="differs from verified"):
        qualify_verified_preprocessing_candidate(**pins, **request)


def test_cli_requires_files_for_reviewed_evidence(tmp_path):
    import subprocess
    import sys

    from test_preprocessing_candidate_gate import fixture

    request = tmp_path / "request.json"
    request.write_text(json.dumps(fixture("gemma4_e2b_qat_q4", "operator-reviewed-local")), encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "tools.model_training.qualify_preprocessing_candidate", str(request)],
                            capture_output=True, text=True)
    assert result.returncode == 2 and "requires verified export files" in result.stderr
