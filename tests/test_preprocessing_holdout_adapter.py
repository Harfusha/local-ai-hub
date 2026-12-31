import pytest

from test_pipeline_export import _example, _seal
from file_card_fixture import file_card_prompt_text
from tools.model_training.preprocessing_holdout_adapter import run_reviewed_preprocessing_holdout
from local_ai_hub.preprocessing_paired_benchmark import _digest


def fixture():
    examples = [
        _example("a", "train", "class Alpha: arithmetic addition and multiplication."),
        _example("b", "dev", "SELECT customer_id FROM invoices WHERE paid = true"),
        _example("c", "test", "struct Pixel { unsigned char red, green, blue; };"),
    ]
    for row in examples:
        row["sample"]["provenance"]["source"] = "synthetic-fixture"
    manifest = _seal({"task_type": "preprocessing", "examples": examples})
    source = examples[-1]["sample"]["input"]["source"]
    annotations = {"c": {"language": "en", "phase": "warm", "evidence": [
        {"field": "purpose", "start": 0, "end": len(source), "quote": source}]}}
    identities = {arm: {key: digit * 64 for key in
                  ("artifact_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256")}
                  for arm, digit in (("baseline", "a"), ("candidate", "b"))}
    identities["candidate"]["hardware_sha256"] = identities["baseline"]["hardware_sha256"]
    return manifest, annotations, identities


def test_reviewed_holdout_only_sends_prompts_to_admitted_runtime():
    manifest, annotations, identities = fixture()
    calls = []

    def execute(prompt, arm):
        assert "expected" not in prompt and "evidence" not in prompt
        calls.append((prompt["id"], arm))
        return {"identity": identities[arm], "input_sha256": _digest(prompt), "text": file_card_prompt_text(prompt),
                "complete": True, "elapsed_ms": 10, "output_tokens": 2, "ram_bytes": 100, "vram_bytes": 0}

    result = run_reviewed_preprocessing_holdout(manifest=manifest, annotations=annotations,
        output_schema={"type": "object", "required": ["purpose"]}, identities=identities,
        admitted=lambda *_: True, execute=execute, evidence_class="synthetic-fixture")
    assert calls == [("c", "baseline"), ("c", "candidate")]
    assert result["metrics"]["candidate"]["required_fact_recall"] == 1
    assert result["pipeline_manifest_sha256"] == manifest["sha256"]
    assert result["activation_eligible"] is False
    annotations["c"]["phase"] = "cold"
    cold = run_reviewed_preprocessing_holdout(manifest=manifest, annotations=annotations,
        output_schema={"type": "object", "required": ["purpose"]}, identities=identities,
        admitted=lambda *_: True, execute=execute, evidence_class="synthetic-fixture")
    assert cold["holdout_identity_sha256"] == result["holdout_identity_sha256"]
    annotations["c"]["language"] = "cs"
    changed = run_reviewed_preprocessing_holdout(manifest=manifest, annotations=annotations,
        output_schema={"type": "object", "required": ["purpose"]}, identities=identities,
        admitted=lambda *_: True, execute=execute, evidence_class="synthetic-fixture")
    assert changed["holdout_identity_sha256"] != result["holdout_identity_sha256"]


def test_holdout_verification_rejects_substituted_prompt_and_case_ids():
    from tools.model_training.preprocessing_holdout_adapter import verify_preprocessing_holdout_reports

    manifest, annotations, identities = fixture()
    schema = {"type": "object", "required": ["purpose"]}

    def execute(prompt, arm):
        return {"identity": identities[arm], "input_sha256": _digest(prompt), "text": file_card_prompt_text(prompt),
                "complete": True, "elapsed_ms": 10, "output_tokens": 2, "ram_bytes": 100, "vram_bytes": 0}

    report = run_reviewed_preprocessing_holdout(manifest=manifest, annotations=annotations,
        output_schema=schema, identities=identities, admitted=lambda *_: True,
        execute=execute, evidence_class="synthetic-fixture")
    kwargs = {"manifest": manifest, "annotations": annotations, "output_schema": schema,
              "reports": [report], "evidence_class": "synthetic-fixture"}
    verify_preprocessing_holdout_reports(**kwargs)
    report["cases"]["candidate"][0]["input_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="case input mismatch"):
        verify_preprocessing_holdout_reports(**kwargs)
    report["cases"]["candidate"][0]["id"] = "substituted"
    with pytest.raises(ValueError, match="case identity mismatch"):
        verify_preprocessing_holdout_reports(**kwargs)


def test_holdout_rejects_unbound_annotations_and_synthetic_promotion():
    manifest, annotations, identities = fixture()
    kwargs = {"manifest": manifest, "annotations": annotations, "identities": identities,
              "output_schema": {"type": "object"}, "admitted": lambda *_: False,
              "execute": lambda *_: pytest.fail("runtime must not run")}
    with pytest.raises(ValueError, match="synthetic holdout"):
        run_reviewed_preprocessing_holdout(**kwargs, evidence_class="operator-reviewed-local")
    annotations["c"]["evidence"][0]["quote"] = "fabricated"
    with pytest.raises(ValueError, match="source evidence"):
        run_reviewed_preprocessing_holdout(**kwargs)
