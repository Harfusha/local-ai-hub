import hashlib
import json

import pytest

from test_gguf_inspect import write_gguf
from test_nomic_training_runner import _dataset
from tools.model_training.artifact_identity import sha256_file
from tools.model_training.gguf_inspect import verify_gguf_quantization
from tools.model_training.qualify_nomic_export import OwnedEncoder, measure_nomic_export


@pytest.fixture
def paired(tmp_path):
    baseline = tmp_path / "baseline.gguf"
    write_gguf(baseline, 13, nomic=True)
    export = tmp_path / "export"
    export.mkdir()
    model = export / "model-Q5_K_M.gguf"
    write_gguf(model, 13, nomic=True)
    with model.open("ab") as stream:
        stream.write(b"candidate")
    tree = "a" * 64
    training_manifest, training_dataset = _dataset(tmp_path)
    training_receipt = tmp_path / "training_receipt.json"
    training_receipt.write_text(json.dumps({
        "task_type": "embedding_nomic_contrastive", "run_manifest_sha256": sha256_file(training_manifest),
        "dataset_sha256": sha256_file(training_dataset),
        "model_tree_sha256": tree, "activated": False}), encoding="utf-8")
    manifest = {"schema": "nomic_q5_export.v1", "status": "exported_unqualified",
                "base_model": "nomic-ai/nomic-embed-text-v2-moe", "quantization": "Q5_K_M",
                "deploy_dimension": 256, "qualified": False, "activated": False,
                "data_class": "synthetic-fixture", "teacher_evidence_identity": None,
                "dimension_verified": False, "converter_source_sha256": "b" * 64,
                "checkpoint_tree_sha256": tree, "training_receipt_sha256": sha256_file(training_receipt),
                "gguf_sha256": sha256_file(model),
                "gguf_bytes": model.stat().st_size,
                "tensor_inspection": verify_gguf_quantization(model, "Q5_K_M")}
    manifest_path = export / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    documents, cases = [], []
    for language in ("cs", "en"):
        ids = [f"{language}-{i}" for i in range(20)]
        for i, identifier in enumerate(ids):
            documents.append({"document_id": identifier, "text": f"document {identifier}", "language": language})
            cases.append({"case_id": identifier, "text": f"query {identifier}", "language": language,
                          "relevant_document_ids": [identifier],
                          "judged_negative_document_ids": [f"{lang}-{j}" for lang in ("cs", "en")
                                                          for j in range(20) if f"{lang}-{j}" != identifier]})
    raw = json.dumps({"schema": "embedding_retrieval_dataset.v1", "held_out": True,
                      "operator_id": "synthetic-fixture", "dataset_role": "holdout",
                      "label_scope": "document", "documents": documents, "cases": cases}).encode()

    provenance = {
        "schema": "nomic_holdout_provenance.v1", "operator_id": "synthetic-fixture",
        "dataset_sha256": hashlib.sha256(raw).hexdigest(),
        "documents": {row["document_id"]: {"group_id": "eval-" + row["language"],
                      "source_sha256": hashlib.sha256(row["text"].encode()).hexdigest()} for row in documents},
        "queries": {row["case_id"]: {"group_id": "eval-" + row["language"],
                    "query_group_id": "eval-query-" + row["case_id"]} for row in cases}}

    def owner(digest):
        identity = {"artifact_sha256": digest, "runtime_sha256": "c" * 64,
                    "hardware_sha256": "d" * 64, "device": "cpu", "dimension": 256}

        def encode(path, texts, *, query):
            assert all(text.startswith("search_query: " if query else "search_document: ") for text in texts)
            vectors = []
            for text in texts:
                index = int.from_bytes(hashlib.sha256(text.rsplit(" ", 1)[-1].encode()).digest()[:2], "big")
                vector = [0.0] * 256
                vector[index % 256] = 1.0
                vectors.append(vector)
            return {"identity": identity, "vectors": vectors}

        return OwnedEncoder(digest, "c" * 64, "cpu", 256, encode, lambda: True, hardware_sha256="d" * 64)

    return dict(dataset_raw=raw, export_dir=export, manifest_sha256=sha256_file(manifest_path),
                checkpoint_tree_sha256=tree, baseline_path=baseline, baseline_sha256=sha256_file(baseline),
                training_manifest=training_manifest, training_dataset=training_dataset, training_receipt=training_receipt,
                holdout_provenance_raw=json.dumps(provenance).encode(),
                baseline=owner(sha256_file(baseline)), candidate=owner(sha256_file(model)), model_store=tmp_path)


def test_paired_measurement_is_candidate_only(paired):
    report = measure_nomic_export(**paired)
    assert report["candidate_only"] and not report["activation_allowed"]
    assert not report["qualification_receipt_issued"]
    assert report["baseline"]["metrics"] == report["candidate"]["metrics"]
    assert all(value == 0 for value in report["metric_deltas"].values())
    assert report["candidate"]["latency_by_role"]["query"]["batch_count"] == 3
    assert set(report["candidate"]["metrics_by_language"]) == {"cs", "en"}
    assert "document cs-" not in json.dumps(report)
    json.dumps(report, allow_nan=False)


def test_rejects_identity_and_admission_failures(paired):
    from dataclasses import replace

    with pytest.raises(ValueError, match="identity mismatch"):
        measure_nomic_export(**{**paired, "candidate": replace(paired["candidate"], runtime_sha256="d" * 64)})
    with pytest.raises(ValueError, match="identity mismatch"):
        measure_nomic_export(**{**paired, "candidate": replace(paired["candidate"], hardware_sha256="e" * 64)})
    with pytest.raises(ValueError, match="invalid owned encoder identity"):
        replace(paired["candidate"], hardware_sha256="").identity()
    with pytest.raises(PermissionError, match="admission"):
        measure_nomic_export(**{**paired, "candidate": replace(paired["candidate"], admitted=lambda: False)})


def test_rejects_malformed_vectors(paired):
    from dataclasses import replace

    def invalid(path, texts, *, query):
        return {"identity": paired["candidate"].identity(), "vectors": [[float("nan")] * 256 for _ in texts]}

    with pytest.raises(ValueError, match="invalid owned encoder vector"):
        measure_nomic_export(**{**paired, "candidate": replace(paired["candidate"], encode=invalid)})


def test_v2_paired_report_preserves_explicit_content_strata(paired):
    dataset = json.loads(paired["dataset_raw"])
    dataset["schema"] = "embedding_retrieval_dataset.v2"
    for index, row in enumerate(dataset["cases"]):
        row["content_type"] = "code" if index % 2 else "text"
    raw = json.dumps(dataset).encode()
    provenance = json.loads(paired["holdout_provenance_raw"])
    provenance["dataset_sha256"] = hashlib.sha256(raw).hexdigest()
    report = measure_nomic_export(**{**paired, "dataset_raw": raw,
                                     "holdout_provenance_raw": json.dumps(provenance).encode()})
    assert report["dataset_sha256"] == provenance["dataset_sha256"]
    assert report["baseline"]["metrics_by_content_type"] == report["candidate"]["metrics_by_content_type"]
    assert set(report["candidate"]["metrics_by_content_type"]) == {"code", "text"}
    assert report["candidate_only"] and not report["activation_allowed"]
    json.dumps(report, allow_nan=False)
