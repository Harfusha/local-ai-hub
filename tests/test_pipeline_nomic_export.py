import hashlib
import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.teacher_adjudication import adjudicate_review
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
from local_ai_hub.training_teacher_worker import TeacherQueueWorker
from tools.model_training.nomic_training_runner import _load_inputs
from tools.model_training.pipeline_nomic_export import export_nomic_triplets, write_nomic_run


def fixture_manifest(tmp_path, *, negative_first=False, rank_known=True,
                    group_id_scheme="project-id-sha256-v1"):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    cases = [
        ("Find arithmetic addition", "def add(a,b): return a+b", "class Garden: flowers = []"),
        ("Find invoice payment status", "SELECT paid FROM invoices", "def render_tree(node): pass"),
        ("Find network retry backoff", "delay = min(60, 2 ** attempt)", "struct Pixel { int red; }"),
    ]
    for index, (query, positive, negative) in enumerate(cases):
        group = hashlib.sha256(f"fixture-repo-{index}".encode()).hexdigest()
        sample = {"task_types": ["embedding"], "contract_version": "nomic-retrieval-observation-v1",
                  "group_id": group, "provenance": {"source": "synthetic-fixture", "repository_sha256": group,
                      "group_id_scheme": group_id_scheme,
                      **({"candidate_order": "retrieval_observed_not_judged"} if rank_known else {})},
                  "input": {"query": query, "candidate_ids": ["n", "p"] if negative_first else ["p", "n"],
                            "candidate_texts": [negative, positive] if negative_first else [positive, negative]}}
        record = store.record(sample, capture_authorized=True)
        queue = store.enqueue_teacher(record["record_id"], "embedding", capture_authorized=True)

        def generate(_task, _prompt):
            return {"ideal_output": "p > n", "label": {"positive_ids": ["p"], "negative_ids": ["n"]},
                    "reason": "Synthetic relevance judgment.", "confidence": .9, "evidence": []}

        worker = TeacherQueueWorker(store, "fixture-worker", generate, model_id="primary",
                                    model_revision="r1", admit=lambda _: True)
        assert worker.run_one(queue["queue_id"])["status"] == "verified"
        handle = prepare_review(store, queue["queue_id"], "secondary", "r2")
        assert run_review(store, handle, generate)["status"] == "agreement"
        revision = review_status(store, queue["queue_id"])[0]["revision"]
        adjudicate_review(store, queue["queue_id"], "secondary", "r2", handle["primary_sha256"],
                          expected_revision=revision, decision="primary", reviewer="fixture-human",
                          reason="Synthetic fixture checked.", human_confirmed=True)
    return store.build_manifest(task_type="embedding")


@pytest.mark.parametrize("index_digest", [None, "", "z" * 64])
def test_real_export_rejects_missing_or_invalid_index_provenance(tmp_path, index_digest):
    # Simulate the metadata boundary only. No fixture is exported as real data.
    manifest = fixture_manifest(tmp_path)
    for example in manifest["examples"]:
        example["sample"]["provenance"]["source"] = "authorized-local-rag"
        example["sample"]["provenance"]["index_revision_sha256"] = index_digest
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    manifest["sha256"] = hashlib.sha256(json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()
    with pytest.raises(ValueError, match="pinned index revision"):
        export_nomic_triplets(manifest)


def test_nomic_export_rejects_legacy_teacher_approval_without_bound_review(tmp_path):
    manifest = fixture_manifest(tmp_path)
    for example in manifest["examples"]:
        approval = next(event for event in example["events"] if event.get("stage") == "approved")
        for key in ("decision", "human_approved", "approved_proposal", "review_receipt"):
            approval.pop(key, None)
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    manifest["sha256"] = hashlib.sha256(json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()
    with pytest.raises(ValueError, match="approved embedding proposal lacks review receipt"):
        export_nomic_triplets(manifest, synthetic_fixture=True)


def test_reviewed_negative_above_positive_is_marked_by_observed_rank(tmp_path):
    rows = export_nomic_triplets(fixture_manifest(tmp_path, negative_first=True), synthetic_fixture=True)
    assert len(rows) == 3
    assert all(row["hard_negative"] is True and row["hard_negative_basis"] == "observed_retrieval_rank"
               for row in rows)


def test_unrecorded_rank_cannot_establish_hard_negative(tmp_path):
    rows = export_nomic_triplets(fixture_manifest(tmp_path, negative_first=True, rank_known=False),
                                 synthetic_fixture=True)
    assert all(row["hard_negative"] is False and row["hard_negative_basis"] == "unassessed" for row in rows)


def test_checkout_local_group_cannot_enter_nomic_split_export(tmp_path):
    manifest = fixture_manifest(tmp_path, group_id_scheme="checkout-path-train-only-v1")
    with pytest.raises(ValueError, match="repository-bound authorized source"):
        export_nomic_triplets(manifest, synthetic_fixture=True)


def test_synthetic_export_is_sealed_and_cannot_be_mistaken_for_real_data(tmp_path):
    manifest = fixture_manifest(tmp_path)
    with pytest.raises(ValueError, match="authorized source"):
        export_nomic_triplets(manifest)
    rows = export_nomic_triplets(manifest, synthetic_fixture=True)
    assert len(rows) == 3 and {row["label_source"] for row in rows} == {"synthetic_verified"}
    assert all(row["hard_negative"] is False for row in rows)
    receipt = write_nomic_run(manifest, tmp_path / "export", base_model_revision="a" * 40, synthetic_fixture=True)
    run, splits, _ = _load_inputs(tmp_path / "export" / "run-manifest.json", tmp_path / "export" / "triplets.jsonl")
    assert receipt["rows"] == 3 and run["data_class"] == "synthetic-fixture"
    assert all(len(splits[key]) == 1 for key in ("train", "validation", "holdout"))

    from local_ai_hub.training_orchestrator import TrainingOrchestrator
    from tools.model_training.orchestrator_adapters import enqueue_nomic_contrastive, register_nomic_contrastive_trainer

    orchestrator = TrainingOrchestrator(ModelPipelineStore(tmp_path / "jobs.sqlite3"))
    calls = []

    def fixture_train(path, *, dataset_path, allow_model_download):
        calls.append((path, dataset_path, allow_model_download))
        return {"task_type": "embedding_nomic_contrastive", "synthetic_fixture": True}

    register_nomic_contrastive_trainer(orchestrator, train=fixture_train)
    run_path, data_path = tmp_path / "export" / "run-manifest.json", tmp_path / "export" / "triplets.jsonl"
    enqueue_nomic_contrastive(orchestrator, "fixture-job", run_path, dataset_path=data_path)
    result = orchestrator.run("fixture-job", admit=lambda _: True)
    assert result["state"] == "complete" and calls == [(run_path, data_path, False)]
    from tools.model_training.nomic_training_runner import make_local_nomic_trainer

    trainer = make_local_nomic_trainer(model_store_root=tmp_path / "models",
                                      snapshot_root=tmp_path / "models" / "snapshots",
                                      output_root=tmp_path / "models" / "output")
    with pytest.raises(ValueError, match="synthetic fixtures cannot enter real"):
        trainer(run_path, dataset_path=data_path)
    assert write_nomic_run(manifest, tmp_path / "export", base_model_revision="a" * 40,
                           synthetic_fixture=True) == receipt
    manifest["examples"][0]["group_id"] = "changed"
    with pytest.raises(ValueError, match="seal mismatch"):
        export_nomic_triplets(manifest, synthetic_fixture=True)


def test_direct_human_retrieval_labels_export_without_teacher_claim(tmp_path):
    store = ModelPipelineStore(tmp_path / "human-reviewed.sqlite3")
    cases = [
        ("Find arithmetic addition", "def add(a,b): return a+b", "class Garden: flowers = []"),
        ("Find invoice payment status", "SELECT paid FROM invoices", "def render_tree(node): pass"),
        ("Find network retry backoff", "delay = min(60, 2 ** attempt)", "struct Pixel { int red; }"),
    ]
    for index, (query, positive, negative) in enumerate(cases):
        group = hashlib.sha256(f"reviewed-repository-{index}".encode()).hexdigest()
        positive_id = hashlib.sha256(positive.encode()).hexdigest()
        negative_id = hashlib.sha256(negative.encode()).hexdigest()
        labels = {"positive_ids": [positive_id], "negative_ids": [negative_id]}
        judgment_id = hashlib.sha256(f"reviewed-judgment-{index}".encode()).hexdigest()
        sample = {
            "task_types": ["embedding"],
            "contract_version": "nomic-retrieval-observation-v1",
            "group_id": group,
            "provenance": {
                "source": "authorized-local-rag",
                "repository_sha256": group,
                "group_id_scheme": "project-id-sha256-v1",
                "candidate_order": "retrieval_observed_not_judged",
                "judgment_id": judgment_id,
                "source_sha256": {
                    positive_id: hashlib.sha256(positive.encode()).hexdigest(),
                    negative_id: hashlib.sha256(negative.encode()).hexdigest(),
                },
            },
            "quality": {"status": "human_reviewed", "label_source": "human_reviewed"},
            "input": {
                "query": query,
                "candidate_ids": [negative_id, positive_id],
                "candidate_texts": [negative, positive],
                "contract_version": "nomic-retrieval-observation-v1",
            },
            "result": labels,
        }
        record = store.record(sample, capture_authorized=True)
        store.transition(record["record_id"], "normalized", {"source_current": True})
        store.transition(record["record_id"], "candidate", {
            "source": "human_reviewed_retrieval", "label_source": "human_reviewed",
            "judgment_id": judgment_id,
        })
        store.transition(record["record_id"], "approved", {
            "reviewer": "local_operator",
            "reason": "Explicit source-current retrieval relevance review.",
            "label": json.dumps(labels, sort_keys=True),
            "label_source": "human_reviewed",
            "human_approved": True,
            "decision": "human_approved",
            "judgment_id": judgment_id,
        })

    manifest = store.build_manifest(task_type="embedding")
    for field, value in (("human_approved", None), ("judgment_id", "0" * 64)):
        unbound = json.loads(json.dumps(manifest))
        unbound_approval = next(event for event in unbound["examples"][0]["events"]
                                if event.get("stage") == "approved")
        if field == "human_approved":
            unbound_approval.pop(field)
        else:
            unbound_approval[field] = value
        unbound.pop("sha256")
        unbound["sha256"] = hashlib.sha256(json.dumps(
            unbound, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode()).hexdigest()
        with pytest.raises(ValueError, match="invalid direct human-reviewed embedding labels"):
            export_nomic_triplets(unbound)
    with pytest.raises(ValueError, match="forward-available splits"):
        write_nomic_run(manifest, tmp_path / "reviewed-export", base_model_revision="a" * 40)
    assert not (tmp_path / "reviewed-export").exists()
    rows = export_nomic_triplets(manifest)

    assert len(rows) == 3
    assert all(row["label_source"] == "human_reviewed" for row in rows)
    assert all(row["hard_negative"] is True for row in rows)
    assert {row["positive"] for row in rows} == {case[1] for case in cases}
    assert {row["negative"] for row in rows} == {case[2] for case in cases}

    # Simulate reviewed provenance and chronological availability in a fixture.
    manifest.pop("sha256")
    manifest["split_policy"] = "forward_available_v1"
    for row in manifest["examples"]:
        timestamp = {"train": 10, "dev": 20, "test": 30}[row["split"]]
        row["capture_time"] = timestamp
        row["events"][-1]["created_at"] = timestamp + 1
    manifest["sha256"] = hashlib.sha256(json.dumps(
        manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()
    from tools.model_training.pipeline_nomic_export import validate_nomic_training_approval

    output = tmp_path / "reviewed-export"
    write_nomic_run(manifest, output, base_model_revision="a" * 40)
    approved = tmp_path / "approved.json"
    approved.write_text(json.dumps(manifest), encoding="utf-8")
    run = json.loads((output / "run-manifest.json").read_text(encoding="utf-8"))
    assert validate_nomic_training_approval(run, approved) == approved.resolve()
    from tools.model_training.artifact_identity import sha256_file
    from tools.model_training.training_preflight import preflight

    run_path, dataset_path = output / "run-manifest.json", output / "triplets.jsonl"
    before = {path: sha256_file(path) for path in (run_path, dataset_path, approved)}
    result = preflight("nomic", run_path, before[run_path], approved=approved, dataset=dataset_path)
    assert result["inputs"] == "validated"
    assert result["split_counts"] == {"train": 1, "validation": 1, "holdout": 1}
    assert result["training"] == "not_started"
    assert before == {path: sha256_file(path) for path in before}
    with pytest.raises(ValueError, match="approved source manifest"):
        validate_nomic_training_approval(run, None)
    with pytest.raises(ValueError, match="dataset differs"):
        validate_nomic_training_approval({**run, "dataset_input": {"sha256": "0" * 64, "row_count": 3}}, approved)
    with pytest.raises(ValueError, match="pipeline identity mismatch"):
        validate_nomic_training_approval({**run, "approved_pipeline_sha256": "0" * 64}, approved)

    from local_ai_hub.training_orchestrator import TrainingOrchestrator
    from tools.model_training.orchestrator_adapters import enqueue_nomic_contrastive, register_nomic_contrastive_trainer

    calls = []
    orchestrator = TrainingOrchestrator(store)

    def fake_train(*args, **kwargs):
        calls.append(True)
        return {"task_type": "embedding_nomic_contrastive"}

    register_nomic_contrastive_trainer(orchestrator, train=fake_train)
    enqueue_nomic_contrastive(orchestrator, "reviewed-fixture", output / "run-manifest.json",
                              dataset_path=output / "triplets.jsonl", approved_manifest_path=approved)
    approved.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        orchestrator.run("reviewed-fixture", admit=lambda _: True)
    assert not calls
