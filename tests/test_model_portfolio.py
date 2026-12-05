from __future__ import annotations

from copy import deepcopy

import pytest

from capability_evidence_support import config, model, perf, receipt
from local_ai_hub.model_capability_matrix import ASSIST_OUTPUT_SCHEMAS, resolve_execution_manifest
from local_ai_hub.model_portfolio import plan_model_portfolio


def manifest(models=None, receipts=None, measurements=None):
    return resolve_execution_manifest(config(), installed=models or [model()],
                                      qualifications=receipts or [receipt()],
                                      host_results=measurements or [perf()])


def test_multiple_roles_share_one_weight_identity_without_extra_download():
    installed = [model(), {**model(), "model": "small-alias"}]
    extraction = {**receipt(), "model": "small-alias", "task_kind": "extract",
                  "purpose": "invoice_fields", "max_fields": 4,
                  "output_schema_id": ASSIST_OUTPUT_SCHEMAS["extract"]}
    extraction_perf = {**perf(), "model": "small-alias", "task_kind": "extract",
                       "purpose": "invoice_fields", "output_schema_id": extraction["output_schema_id"]}
    resolved = manifest(installed, [receipt(), extraction], [perf(), extraction_perf])
    result = plan_model_portfolio(resolved, installed, required_tasks=["classify", "extract"])
    assert len(result["selected"]) == 1
    assert result["selected"][0]["models"] == ["small-alias", "small:1.5b"]
    assert result["disk_bytes"] == model()["size_bytes"]
    assert result["missing_required_tasks"] == []
    assert result["download_plan"] == []


def test_memory_and_disk_limits_prevent_recommendation_without_deleting_model():
    for limits in ({"disk_budget_bytes": 10}, {"memory_budget_bytes": 10}):
        result = plan_model_portfolio(manifest(), [model()], required_tasks=["classify"], **limits)
        assert result["selected"] == []
        assert result["missing_required_tasks"] == ["classify"]
        assert result["alternatives"][0]["preserve_existing"] is True


def test_unknown_name_or_quantization_does_not_inherit_qualification():
    unknown = {**model(), "model": "new:14b-fp4", "model_digest": "f" * 64, "quantization": "FP4"}
    result = plan_model_portfolio(manifest(), [model(), unknown])
    assert result["selected"][0]["models"] == ["small:1.5b"]
    assert result["alternatives"][0]["model"] == "new:14b-fp4"
    assert result["alternatives"][0]["reason"] == "installed_unqualified_or_outside_budget"


def test_qualified_complete_coverage_prefers_one_model_over_role_downloads():
    second_model = {**model(), "model": "second", "model_digest": "e" * 64}
    second_perf = {**perf(), "model": "second", "model_digest": "e" * 64, "p95_total_ms": 2000}
    second_receipt = {**receipt(), "model": "second", "model_digest": "e" * 64}
    extraction = {**second_receipt, "task_kind": "extract", "purpose": "invoice_fields", "max_fields": 4,
                  "output_schema_id": ASSIST_OUTPUT_SCHEMAS["extract"]}
    extraction_perf = {**second_perf, "task_kind": "extract", "purpose": "invoice_fields",
                       "output_schema_id": extraction["output_schema_id"]}
    resolved = manifest([model(), second_model], [receipt(), second_receipt, extraction],
                        [perf(), second_perf, extraction_perf])
    result = plan_model_portfolio(resolved, [model(), second_model], required_tasks=["classify", "extract"])
    assert len(result["selected"]) == 1
    assert result["selected"][0]["models"] == ["second"]
    assert result["alternatives"][0]["preserve_existing"] is True


def test_optional_catalog_candidates_require_consent_and_do_not_gain_coverage():
    result = plan_model_portfolio(manifest(), [model()], authorized_candidates=[
        {"model": "unapproved", "evaluation_authorized": False},
        {"model": "optional", "evaluation_authorized": True},
    ])
    assert result["download_plan"] == []
    assert [entry["model"] for entry in result["alternatives"]] == ["optional"]
    assert result["alternatives"][0]["qualified"] is False
    assert result["requires_download_consent"] is True


def test_portfolio_does_not_mutate_manifest():
    original = manifest()
    snapshot = deepcopy(original)
    plan_model_portfolio(original, [model()])
    assert original == snapshot


@pytest.mark.parametrize("limits", [{"max_models": 0}, {"max_models": True},
                                    {"disk_budget_bytes": -1}, {"memory_budget_bytes": "unlimited"}])
def test_bad_resource_limits_are_not_silently_ignored(limits):
    with pytest.raises(ValueError):
        plan_model_portfolio(manifest(), [model()], **limits)
