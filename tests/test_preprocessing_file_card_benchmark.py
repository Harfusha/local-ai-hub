import json

import pytest

from local_ai_hub.preprocess import PREPROCESS_ANALYZER_VERSION
from local_ai_hub.preprocessing_file_card_benchmark import run_paired_file_card_preprocessing
from local_ai_hub.preprocessing_paired_benchmark import _digest
from file_card_fixture import file_card_prompt_text
from test_pipeline_export import _example, _seal
from tools.model_training.preprocessing_holdout_adapter import run_reviewed_file_card_holdout

CONTRACT = "file-card:" + PREPROCESS_ANALYZER_VERSION


def card(source):
    return {"purpose": "Returns a greeting.", "business_rules": [], "symbols": [],
            "dependencies": [], "side_effects": [], "risks": [], "tests": [], "keywords": [],
            "evidence": [{"field": "purpose", "value": "Returns a greeting.", "quote": source}]}


def inputs():
    cases = []
    for language in ("cs", "en"):
        source = f"def greet_{language}(): return 'hello'"
        cases.append({"id": language, "source": source, "language": language, "phase": "warm",
                      "messages": [{"role": "user", "content": source}], "expected": card(source),
                      "evidence": [{"field": "purpose", "start": 0, "end": len(source), "quote": source}]})
    identities = {arm: {"artifact_sha256": digit * 64, "runtime_sha256": "c" * 64,
                        "hardware_sha256": "d" * 64, "generation_sha256": "e" * 64}
                  for arm, digit in (("baseline", "a"), ("candidate", "b"))}
    return cases, identities


def test_paired_file_card_scores_grounding_and_unmatched_claims():
    cases, identities = inputs()

    def execute(prompt, arm):
        assert "expected" not in prompt and "evidence" not in prompt
        source = prompt["messages"][0]["content"]
        output = card(source)
        if arm == "candidate":
            if prompt["id"] == "cs":
                output["symbols"] = ["greet_cs"]
                output["evidence"].append({"field": "symbols", "value": "greet_cs", "quote": source})
            else:
                output["evidence"][0]["quote"] = "invented quotation"
        return {"identity": identities[arm], "input_sha256": _digest(prompt), "text": json.dumps(output),
                "complete": True, "elapsed_ms": 10, "output_tokens": 30, "ram_bytes": 100,
                "vram_bytes": 0}

    report = run_paired_file_card_preprocessing(cases=cases, contract=CONTRACT, identities=identities,
        admitted=lambda *_: True, execute=execute, evidence_class="synthetic-fixture")
    assert report["metrics"]["baseline"]["grounding_rate"] == 1
    assert report["metrics"]["candidate"]["grounding_rate"] == .5
    assert report["metrics"]["candidate"]["reference_claim_precision"] == pytest.approx(1 / 3)
    assert report["metrics"]["candidate"]["reference_claim_recall"] == .5
    assert report["activation_allowed"] is False


def test_rejects_untrusted_reference_and_unknown_contract_before_execution():
    cases, identities = inputs()
    cases[0]["expected"]["evidence"][0]["quote"] = "not in source"
    for contract in (CONTRACT, "card-v1"):
        with pytest.raises(ValueError):
            run_paired_file_card_preprocessing(cases=cases, contract=contract, identities=identities,
                admitted=lambda *_: True, execute=lambda *_: pytest.fail("must not execute"))


def test_reviewed_file_card_holdout_binds_manifest_and_grounding():
    examples = [_example("a", "train", "class Alpha: pass"),
                _example("b", "dev", "def beta(): return 2"),
                _example("c", "test", "def gamma(): return 3")]
    for row in examples:
        row["sample"]["provenance"]["source"] = "synthetic-fixture"
    manifest = _seal({"task_type": "preprocessing", "examples": examples})
    source = examples[-1]["sample"]["input"]["source"]
    annotations = {"c": {"language": "en", "phase": "warm", "evidence": [
        {"field": "purpose", "start": 0, "end": len(source), "quote": source}]}}
    _, identities = inputs()

    def execute(prompt, arm):
        return {"identity": identities[arm], "input_sha256": _digest(prompt),
                "text": file_card_prompt_text(prompt), "complete": True, "elapsed_ms": 10,
                "output_tokens": 30, "ram_bytes": 100, "vram_bytes": 0}

    report = run_reviewed_file_card_holdout(manifest=manifest, annotations=annotations, contract=CONTRACT,
        identities=identities, admitted=lambda *_: True, execute=execute, evidence_class="synthetic-fixture")
    assert report["pipeline_manifest_sha256"] == manifest["sha256"]
    assert report["file_card_grounding"]["metrics"]["candidate"]["grounding_rate"] == 1
    assert report["file_card_grounding"]["paired_report_sha256"]
    assert report["activation_eligible"] is False

