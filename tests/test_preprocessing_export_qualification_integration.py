"""Offline contract integration. All model bytes and measurements are fixtures."""
from pathlib import Path

from test_gguf_inspect import write_gguf
from test_pipeline_export import _example, _seal
from file_card_fixture import CONTRACT, file_card_prompt_text
from local_ai_hub.preprocess import FILE_CARD_GENERATION_SCHEMA
from tools.model_training.artifact_identity import artifact_sha256_map, sha256_file
from tools.model_training.export_nomic_q5 import converter_source_digest
from tools.model_training.epoch_checkpoint import base_snapshot_digest
from tools.model_training.export_qwen_preprocessing import export_qwen_preprocessing
from tools.model_training.preprocessing_holdout_adapter import run_reviewed_file_card_holdout
from tools.model_training.qualify_preprocessing_candidate import _digest, qualify_preprocessing_candidate


def test_synthetic_export_to_paired_qualification(tmp_path, monkeypatch):
    import json

    store = tmp_path / "models"
    base, adapter, sidecars = (store / name for name in ("base", "adapter", "sidecars"))
    for path in (base, adapter, sidecars):
        path.mkdir(parents=True)
    (base / "config.json").write_text("{}", encoding="utf-8")
    (adapter / "adapter_model.safetensors").write_bytes(b"synthetic adapter")
    (adapter / "adapter_config.json").write_text("{}", encoding="utf-8")
    (sidecars / "tokenizer.json").write_text("{}", encoding="utf-8")
    converter, quantizer = tmp_path / "llama" / "convert_hf_to_gguf.py", tmp_path / "quantizer"
    converter.parent.mkdir()
    (converter.parent / "conversion").mkdir()
    (converter.parent / "conversion" / "bert.py").write_text("fixture", encoding="utf-8")
    (converter.parent / "gguf-py" / "gguf").mkdir(parents=True)
    (converter.parent / "gguf-py" / "gguf" / "__init__.py").write_text("fixture", encoding="utf-8")
    converter.write_bytes(b"synthetic converter")
    quantizer.write_bytes(b"synthetic quantizer")
    run = {"task_type": "preprocessing_sft", "base_model": str(base),
           "training": {"data_class": "synthetic-fixture"},
           "preprocessing_target": {"model_family": "qwen3.5-4b", "deployment_quantization": "Q4_K_M",
               "base_model_revision": "a" * 40, "base_snapshot_sha256": base_snapshot_digest(base), "sidecars": [
                   {"name": "tokenizer.json", "sha256": sha256_file(sidecars / "tokenizer.json")}]}}
    run_dir = store / "run"
    run_dir.mkdir()
    run_path, receipt_path = run_dir / "run.json", run_dir / "receipt.json"
    run_path.write_text(json.dumps(run), encoding="utf-8")
    receipt = {"task_type": "preprocessing_sft", "base_model": str(base), "adapter_path": str(adapter),
               "base_revision": "a" * 40, "run_manifest_sha256": sha256_file(run_path),
               "adapter_sha256": artifact_sha256_map(adapter)}
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")

    def convert(command, *, check, env):
        assert check and env["CUDA_VISIBLE_DEVICES"] == ""
        if "--outfile" in command:
            Path(command[command.index("--outfile") + 1]).write_bytes(b"GGUFfixture")
        else:
            write_gguf(Path(command[2]), 12)

    monkeypatch.setattr("tools.model_training.export_qwen_preprocessing._merge_qwen", lambda *args: None)
    monkeypatch.setattr("tools.model_training.export_qwen_preprocessing.subprocess.run", convert)
    exported = export_qwen_preprocessing(base=base, adapter=adapter, receipt=receipt_path,
        receipt_sha256=sha256_file(receipt_path), run_manifest=run_path,
        base_tree_sha256=base_snapshot_digest(base), adapter_sha256=artifact_sha256_map(adapter),
        sidecars=sidecars, converter=converter, converter_sha256=sha256_file(converter),
        converter_source_sha256=converter_source_digest(converter),
        quantizer=quantizer, quantizer_sha256=sha256_file(quantizer), output=store / "export",
        model_store=store, execute=True)

    examples = [_example("train", "train", "Train source."), _example("dev", "dev", "Dev source."),
                _example("cs", "test", "Český zdroj."), _example("en", "test", "English source.")]
    for row in examples:
        row["sample"]["provenance"]["source"] = "synthetic-fixture"
    manifest = _seal({"task_type": "preprocessing", "examples": examples})
    annotations = {row["record_id"]: {"language": row["record_id"], "phase": "cold",
        "evidence": [{"field": "purpose", "start": 0, "end": len(row["sample"]["input"]["source"]),
                      "quote": row["sample"]["input"]["source"]}]} for row in examples[2:]}
    identities = {arm: {key: digit * 64 for key in
                  ("artifact_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256")}
                  for arm, digit in (("baseline", "a"), ("candidate", "b"))}
    identities["candidate"]["artifact_sha256"] = exported["gguf_sha256"]
    identities["candidate"]["hardware_sha256"] = identities["baseline"]["hardware_sha256"]

    def execute(prompt, arm):
        return {"identity": identities[arm], "input_sha256": _digest(prompt), "text": file_card_prompt_text(prompt),
                "complete": True, "elapsed_ms": 10, "output_tokens": 2, "ram_bytes": 100, "vram_bytes": 50}

    schema = FILE_CARD_GENERATION_SCHEMA
    reports = []
    for phase in ("cold", "warm"):
        for annotation in annotations.values():
            annotation["phase"] = phase
        reports.append(run_reviewed_file_card_holdout(manifest=manifest, annotations=annotations,
            contract=CONTRACT, identities=identities, admitted=lambda *_: True, execute=execute,
            evidence_class="synthetic-fixture"))
    from tools.model_training.reviewed_qwen_speculation import run_reviewed_qwen_speculation

    candidate = identities["candidate"]
    draft_identity = {"target_sha256": candidate["artifact_sha256"], "draft_sha256": "d" * 64,
                      **{key: candidate[key] for key in ("runtime_sha256", "hardware_sha256", "generation_sha256")}}

    def execute_draft(prompt, mode):
        assert "expected" not in prompt
        with_draft = mode == "with_draft"
        return {"identity": {**draft_identity, "draft_sha256": draft_identity["draft_sha256"] if with_draft else None},
                "input_sha256": _digest(prompt["messages"]), "elapsed_ms": 24 if with_draft else 30, "peak_vram_bytes": 50,
                "response": {"choices": [{"message": {"content": file_card_prompt_text(prompt)}, "finish_reason": "stop"}],
                             "timings": {"draft_n": 50 if with_draft else 0,
                                         "draft_n_accepted": 30 if with_draft else 0,
                                         "predicted_n": 12 if with_draft else 10,
                                         "predicted_ms": 1000, "prompt_ms": 5}}}

    measured = run_reviewed_qwen_speculation(manifest=manifest, annotations=annotations, output_schema=schema,
        candidate_identity=candidate, draft_identity=draft_identity, admitted=lambda *_: True,
        execute=execute_draft, evidence_class="synthetic-fixture")
    draft = measured["receipt"]
    limits = {"min_exact_rate": .8, "min_schema_rate": .9, "min_completion_rate": .9,
              "min_fact_recall": .8, "max_exact_regression": 0, "max_fact_regression": 0,
              "max_p95_ms": 20, "max_ram_bytes": 200, "max_vram_bytes": 100,
              "min_cases_per_language_phase": 1, "min_draft_acceptance": .5, "min_draft_speedup": 1.1,
              "min_grounding_rate": .9, "min_reference_claim_precision": .8,
              "min_reference_claim_recall": .8}
    result = qualify_preprocessing_candidate(reports=reports, report_sha256=[_digest(r) for r in reports],
        identities=identities, pipeline_sha256=manifest["sha256"], contract_version=CONTRACT,
        schema_sha256=_digest(schema), target="qwen35_4b_q4_dflash2", limits=limits,
        export_manifest=exported, export_manifest_sha256=_digest(exported),
        holdout={"manifest": manifest, "annotations": annotations, "output_schema": schema},
        draft_receipt=draft, draft_receipt_sha256=measured["receipt_sha256"], draft_report=measured["report"],
        draft_identity=measured["report"]["identity"])
    assert all(result["checks"].values())
    assert result["recommendation"] == "retain_baseline"
    assert result["activation_eligible"] is False
