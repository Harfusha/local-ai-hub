import json

import pytest

from tools.model_training.nomic_runtime_benchmark import benchmark_owned_nomic_runtime


def fixture():
    documents, cases = [], []
    for language in ("cs", "en"):
        for index in range(20):
            key = f"{language}-{index}"
            documents.append({"document_id": key, "text": f"synthetic document {key}", "language": language})
    for document in documents:
        key = document["document_id"]
        cases.append({"case_id": key, "text": f"synthetic query {key}", "language": document["language"],
                      "relevant_document_ids": [key],
                      "judged_negative_document_ids": [d["document_id"] for d in documents if d != document]})
    raw = json.dumps({"schema": "embedding_retrieval_dataset.v1", "held_out": True,
                      "operator_id": "synthetic-fixture", "dataset_role": "holdout",
                      "label_scope": "document", "documents": documents, "cases": cases}).encode()
    identities = {arm: {"artifact_sha256": digit * 64, "runtime_sha256": "c" * 64,
                        "hardware_sha256": "d" * 64, "device": "cpu", "dimension": 256}
                  for arm, digit in (("baseline", "a"), ("candidate", "b"))}
    return raw, identities


class Owner:
    def __init__(self):
        self.opened, self.closed, self.calls = [], [], []
        self.allow = True
        self.fail_encode = False
        self.cleanup = True

    def admitted(self, identity):
        return self.allow

    def begin(self, identity, role):
        session = (identity, role)
        self.opened.append(session)
        return session

    def load(self, session, identity):
        assert session[0] == identity
        return identity

    def encode(self, session, model, texts, *, query):
        assert all(text.startswith("search_query: " if query else "search_document: ") for text in texts)
        self.calls.append((session[1], len(texts)))
        if self.fail_encode:
            raise RuntimeError("fixture failure")
        return {"identity": model, "vectors": [[1.0] * 256 for _ in texts]}

    def resources(self, session):
        return {"hardware_sha256": session[0]["hardware_sha256"], "peak_rss_bytes": 1000, "peak_vram_bytes": 0}

    def close(self, session):
        self.closed.append(session)
        return self.cleanup


def test_paired_cold_warm_runtime_and_cleanup():
    raw, identities = fixture()
    owner = Owner()
    report = benchmark_owned_nomic_runtime(dataset_raw=raw, identities=identities, owner=owner,
        batch_size=16, warm_repeats=2, evidence_class="synthetic-fixture")
    assert owner.opened == owner.closed
    assert len(owner.opened) == 4
    for arm in identities:
        for role in ("document", "query"):
            result = report["results"][arm][role]
            assert result["cold_first_batch"]["count"] == 16
            assert [batch["count"] for batch in result["warm_batches"]] == [16, 16, 8] * 2
            assert result["resources"]["peak_rss_bytes"] == 1000
    assert report["activation_eligible"] is False
    assert "synthetic document" not in json.dumps(report)


def test_admission_failure_and_cleanup_are_fail_closed():
    raw, identities = fixture()
    owner = Owner()
    owner.allow = False
    with pytest.raises(PermissionError, match="admission"):
        benchmark_owned_nomic_runtime(dataset_raw=raw, identities=identities, owner=owner)
    assert not owner.opened
    owner.allow, owner.fail_encode = True, True
    with pytest.raises(RuntimeError, match="fixture failure"):
        benchmark_owned_nomic_runtime(dataset_raw=raw, identities=identities, owner=owner)
    assert owner.opened == owner.closed
    owner.fail_encode, owner.cleanup = False, False
    with pytest.raises(RuntimeError, match="cleanup not confirmed"):
        benchmark_owned_nomic_runtime(dataset_raw=raw, identities=identities, owner=owner)


def test_runtime_report_binds_quality_identity_and_batch_coverage(tmp_path, capsys):
    from tools.model_training.nomic_runtime_benchmark import bind_nomic_runtime_benchmark, main

    raw, identities = fixture()
    runtime = benchmark_owned_nomic_runtime(dataset_raw=raw, identities=identities, owner=Owner(),
                                            evidence_class="synthetic-fixture")
    quality = {"schema": "nomic_export_paired_measurement.v2", "dataset_sha256": runtime["dataset_sha256"],
               "deployment_dimension": 256, "candidate_only": True, "activation_allowed": False,
               **{arm: {"identity": dict(identity)} for arm, identity in identities.items()}}
    bound = bind_nomic_runtime_benchmark(dataset_raw=raw, quality_report=quality, runtime_report=runtime)
    assert bound["activation_eligible"] is False
    dataset_path, quality_path, runtime_path = (tmp_path / name for name in ("dataset.json", "quality.json", "runtime.json"))
    dataset_path.write_bytes(raw)
    quality_path.write_text(json.dumps(quality), encoding="utf-8")
    runtime_path.write_text(json.dumps(runtime), encoding="utf-8")
    assert main(["--dataset", str(dataset_path), "--quality-report", str(quality_path),
                 "--runtime-report", str(runtime_path)]) == 0
    assert json.loads(capsys.readouterr().out) == bound
    runtime["results"]["candidate"]["query"]["warm_batches"][0]["input_ids_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="batch evidence mismatch"):
        bind_nomic_runtime_benchmark(dataset_raw=raw, quality_report=quality, runtime_report=runtime)
    quality["baseline"]["identity"]["hardware_sha256"] = "e" * 64
    with pytest.raises(ValueError, match="identity mismatch"):
        bind_nomic_runtime_benchmark(dataset_raw=raw, quality_report=quality, runtime_report=runtime)
    quality["baseline"]["identity"] = dict(identities["baseline"])
    quality["baseline"]["identity"]["artifact_sha256"] = "e" * 64
    with pytest.raises(ValueError, match="identity mismatch"):
        bind_nomic_runtime_benchmark(dataset_raw=raw, quality_report=quality, runtime_report=runtime)


def test_runtime_identity_and_synthetic_evidence_cannot_be_substituted():
    raw, identities = fixture()
    owner = Owner()
    identities["candidate"]["hardware_sha256"] = "e" * 64
    with pytest.raises(ValueError, match="same hardware"):
        benchmark_owned_nomic_runtime(dataset_raw=raw, identities=identities, owner=owner)
    identities["candidate"]["hardware_sha256"] = identities["baseline"]["hardware_sha256"]
    with pytest.raises(ValueError, match="synthetic holdout"):
        benchmark_owned_nomic_runtime(dataset_raw=raw, identities=identities, owner=owner,
                                      evidence_class="operator-reviewed-local")
    assert not owner.opened
