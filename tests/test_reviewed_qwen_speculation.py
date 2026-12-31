from copy import deepcopy

import pytest

from test_preprocessing_candidate_gate import fixture
from tools.model_training.qualify_preprocessing_candidate import _digest, qualify_preprocessing_candidate


def test_native_report_and_receipt_cannot_be_substituted():
    args = fixture()
    args["draft_receipt"]["accepted_tokens"] += 1
    args["draft_receipt_sha256"] = _digest(args["draft_receipt"])
    with pytest.raises(ValueError, match="differs from native"):
        qualify_preprocessing_candidate(**args)

    args = fixture()
    args["draft_report"]["dataset_sha256"] = "9" * 64
    with pytest.raises(ValueError, match="identity mismatch"):
        qualify_preprocessing_candidate(**args)


@pytest.mark.parametrize("change", ["missing_vram", "invalid_counts", "wrong_runtime", "missing_case"])
def test_native_measurements_fail_closed(change):
    args = fixture()
    report = deepcopy(args["draft_report"])
    if change == "missing_vram":
        report["rows"][0]["with_draft"]["peak_vram_bytes"] = None
    elif change == "invalid_counts":
        report["rows"][0]["with_draft"]["accepted_n"] = 100
    elif change == "wrong_runtime":
        report["identity"]["runtime_sha256"] = "9" * 64
    else:
        report["rows"].pop()
    args["draft_report"] = report
    with pytest.raises(ValueError):
        qualify_preprocessing_candidate(**args)


def test_draft_quality_regression_blocks_shadow():
    from tools.model_training.reviewed_qwen_speculation import derive_dflash_receipt

    args = fixture(evidence_class="operator-reviewed-local")
    args["draft_report"]["rows"][0]["with_draft"]["score"]["exact_match"] = False
    args["draft_receipt"] = derive_dflash_receipt(args["draft_report"],
        candidate_identity=args["identities"]["candidate"],
        metadata={"pipeline_manifest_sha256": args["pipeline_sha256"], "holdout_identity_sha256": "f" * 64,
                  "speculation_dataset_sha256": "1" * 64, "output_schema_sha256": args["schema_sha256"]},
        case_ids=["cs", "en"])
    args["draft_receipt_sha256"] = _digest(args["draft_receipt"])
    result = qualify_preprocessing_candidate(**args)
    assert not result["checks"]["draft/cs/quality"]
    assert result["recommendation"] == "retain_baseline"
