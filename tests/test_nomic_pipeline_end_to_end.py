from __future__ import annotations

import hashlib
import json
import uuid

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from tools.model_training.orchestrator_adapters import (
    enqueue_nomic_contrastive,
    register_nomic_contrastive_trainer,
    run_nomic_contrastive,
)
from tools.model_training.retrieval_split_export import export_reviewed_splits
from tools.model_training.train_nomic_v2_moe import main as create_training_manifest


def _reviewed_sources(tmp_path):
    group_domain = b"local-ai-hub:retrieval-project-group:v1\0"
    group_scheme = "project-id-sha256-v1"
    paths = []
    for project in ("synthetic-project-a", "synthetic-project-b", "synthetic-project-c"):
        positive = f"positive {hashlib.sha256((project + '-positive').encode()).hexdigest()}"
        negative = f"negative {hashlib.sha256((project + '-negative').encode()).hexdigest()}"
        project_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, project))
        group_id = hashlib.sha256(group_domain + project_uuid.encode("ascii")).hexdigest()
        row = {
            "triplet_id": f"review-{project}",
            "split": "train",
            "query": f"query {hashlib.sha256((project + '-query').encode()).hexdigest()}",
            "positive": positive,
            "negative": negative,
            "project_id": group_id,
            "group_id": group_id,
            "negative_group_id": group_id,
            "group_id_scheme": group_scheme,
            "query_group_id": f"query-family-{project}",
            "positive_source_sha256": hashlib.sha256(positive.encode()).hexdigest(),
            "negative_source_sha256": hashlib.sha256(negative.encode()).hexdigest(),
            "label_source": "human_reviewed",
            "label_reference": f"synthetic-review-receipt-{project}",
        }
        payload = (json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
        export = tmp_path / f"retrieval-reviewed-{project}.jsonl"
        export.write_bytes(payload)
        manifest = tmp_path / f"retrieval-reviewed-{project}.manifest.json"
        manifest.write_text(json.dumps({
            "schema": "retrieval-reviewed-train-v2",
            "group_id_scheme": group_scheme,
            "rows": 1,
            "content_sha256": hashlib.sha256(payload).hexdigest(),
            "label_source": "human_reviewed",
            "document_identity_mode": "exact_code_identity.v1",
            "independent_evaluation_required": True,
            "candidate_ids": [f"synthetic-candidate-{project}"],
        }), encoding="utf-8")
        paths.append(manifest)
    return paths


def test_synthetic_export_manifest_and_durable_job_contract(tmp_path):
    # All rows and review references here are test-only synthetic fixtures.
    source_manifests = _reviewed_sources(tmp_path)
    dataset_path = tmp_path / "approved-triplets.jsonl"
    exported = export_reviewed_splits(source_manifests, dataset_path, seed=29)
    assert exported["row_counts"] == {"train": 1, "validation": 1, "holdout": 1}

    run_manifest_path = tmp_path / "nomic-run.json"
    assert create_training_manifest([
        "--dataset-jsonl", str(dataset_path),
        "--base-model-revision", "a" * 40,
        "--dry-run",
        "--output-manifest", str(run_manifest_path),
    ]) == 0
    run_manifest = json.loads(run_manifest_path.read_text(encoding="utf-8"))
    assert run_manifest["dataset_input"]["sha256"] == exported["dataset_sha256"]
    assert run_manifest["dataset_validation"]["disjoint_checks_passed"] is True

    orchestrator = TrainingOrchestrator(ModelPipelineStore(tmp_path / "pipeline.sqlite3"))
    calls = []

    def fake_train(manifest, *, dataset_path, allow_model_download):
        calls.append((manifest, dataset_path, allow_model_download))
        return {"task_type": "embedding_nomic_contrastive", "activated": False}

    register_nomic_contrastive_trainer(orchestrator, train=fake_train)
    queued = enqueue_nomic_contrastive(
        orchestrator, "synthetic-nomic-job", run_manifest_path, dataset_path=dataset_path,
    )
    assert queued["state"] == "queued"
    completed = run_nomic_contrastive(
        orchestrator, "synthetic-nomic-job", admit=lambda _recipe: True,
    )
    assert completed["state"] == "complete"
    assert completed["dataset_sha256"] == exported["dataset_sha256"]
    assert calls == [(run_manifest_path.resolve(), dataset_path.resolve(), False)]
