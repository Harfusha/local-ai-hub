"""Synthetic-only source-bound retrieval through reviewed Nomic export."""
from contextlib import closing
import hashlib
import json
import subprocess
from uuid import NAMESPACE_URL, uuid5

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.laya_training_collector import LayaTrainingCollector
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.project_identity import persist_git_project_id
from local_ai_hub.rag import RAGStore
from local_ai_hub.retrieval_candidates import RetrievalCandidateStore
from local_ai_hub.retrieval_observation_capture import stage_retrieval_observation
from local_ai_hub.teacher_adjudication import adjudicate_review
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
from local_ai_hub.training_teacher_worker import TeacherQueueWorker
from tools.model_training.pipeline_nomic_export import export_nomic_triplets, write_nomic_run


def test_source_bound_capture_review_and_export(tmp_path, monkeypatch):
    cases = (
        ("Find railway signal handling", "def signal_red(): return 'stop'", "class Dough: pass"),
        ("Find ceramic kiln control", "def kiln_heat(): return 900", "struct Piano { int keys; };"),
        ("Find network retry delay", "def retry_delay(): return 2 ** 3", "class Garden: flowers = []"),
        ("Find orchard capacity", "def orchard_capacity(trees): return len(trees)", "class Lantern: color = 'blue'"),
    )
    roots = [tmp_path / f"project-{i}" for i in range(len(cases))]
    for index, root in enumerate(roots):
        (root / ".local-ai-hub").mkdir(parents=True)
        project_key = "shared-clone-family" if index < 2 else f"local-ai-hub-test-project-{index}"
        project_id = str(uuid5(NAMESPACE_URL, project_key))
        (root / ".local-ai-hub" / "project.json").write_text(
            json.dumps({"schema_version": 1, "project_id": project_id}), encoding="utf-8"
        )
        subprocess.run(["git", "-C", str(root), "init"], check=True, capture_output=True, text=True)
        persist_git_project_id(root, project_id)
        (root / "src").mkdir()
    state = tmp_path / "state"
    rag = RAGStore({"server": {"state_dir": str(state)}})
    pipeline = ModelPipelineStore(state / "pipeline.sqlite3")
    collector = LayaTrainingCollector(enabled=True, mode="personal",
        personal_roots=[str(root) for root in roots],
        personal_code_roots=[str(root / "src") for root in roots])
    collector.bind_retrieval_store(RetrievalCandidateStore(AgentStateStore(state / "agent.sqlite3"),
        model_pipeline=pipeline, capture_personal_roots=roots))
    enqueue = collector._queue_shared_embedding

    def synthetic_capture(sample):
        # Isolated fixture data must never be presented as production evidence.
        sample["provenance"]["source"] = "synthetic-fixture"
        return enqueue(sample)

    monkeypatch.setattr(collector, "_queue_shared_embedding", synthetic_capture)
    try:
        for root, (query, positive, negative) in zip(roots, cases, strict=True):
            workspace = rag.workspace_id(str(root))
            candidates = []
            with closing(rag._connect()) as con:
                con.execute("INSERT INTO rag_meta VALUES (?,?)",
                            (rag._workspace_root_identity_key(workspace), rag._project_root_identity(root)))
                for index, text in enumerate((positive, negative)):
                    rel = f"src/file{index}.py"
                    path = root / rel
                    path.write_text(text, encoding="utf-8")
                    stat = path.stat()
                    digest = hashlib.sha256(text.encode()).hexdigest()
                    source_hash = hashlib.sha1(path.read_bytes(), usedforsecurity=False).hexdigest()
                    con.execute("INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash) VALUES (?,?,?,?,?,?)",
                                (workspace, rel, stat.st_mtime_ns, stat.st_size, source_hash, source_hash))
                    con.execute("INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding) VALUES (?,?,?,?,?,?)",
                                (workspace, rel, 0, digest, text, "[]"))
                    con.execute("INSERT INTO project_file_owners VALUES (?,?,?)", (workspace, str(root.resolve()), rel))
                    candidates.append({"path": rel, "chunk_no": 0, "content_hash": digest, "text": text})
                con.commit()
            assert stage_retrieval_observation(rag, collector, root, workspace, query, candidates,
                                               index_revision="fixture-index-v1"), json.dumps(collector.get_stats()["retrieval_candidates"])
        assert collector.flush()
        with pipeline._connect() as con:
            queues = con.execute("SELECT queue_id FROM teacher_queue ORDER BY queue_id").fetchall()
        assert len(queues) == len(cases)

        def generate(_task, prompt):
            ids = prompt["input"]["candidate_ids"]
            label = {"positive_ids": [ids[0]], "negative_ids": [ids[1]]}
            return {"ideal_output": label, "label": label, "reason": "Synthetic fixture",
                    "confidence": .9, "evidence": []}

        worker = TeacherQueueWorker(pipeline, "fixture", generate, model_id="primary",
                                    model_revision="r1", admit=lambda _: True)
        for queue in queues:
            queue_id = queue["queue_id"]
            assert worker.run_one(queue_id)["status"] == "verified"
            handle = prepare_review(pipeline, queue_id, "secondary", "r2")
            assert run_review(pipeline, handle, generate)["status"] == "agreement"
            revision = review_status(pipeline, queue_id)[0]["revision"]
            adjudicate_review(pipeline, queue_id, "secondary", "r2", handle["primary_sha256"],
                              expected_revision=revision, decision="primary", reviewer="fixture-human",
                              reason="Synthetic fixture review", human_confirmed=True)
        manifest = pipeline.build_manifest(task_type="embedding")
        examples_by_query = {example["sample"]["input"]["query"]: example
                             for example in manifest["examples"]}
        first_clone = examples_by_query[cases[0][0]]
        second_clone = examples_by_query[cases[1][0]]
        assert first_clone["group_id"] == second_clone["group_id"]
        assert first_clone["split"] == second_clone["split"]
        assert len({example["group_id"] for example in manifest["examples"]}) == 3
        provenance_rows = [
            (example["sample"].get("provenance", {}).get("source"),
             example["sample"].get("provenance", {}).get("group_id_scheme"),
             example["sample"].get("provenance", {}).get("repository_sha256"), example["group_id"])
            for example in manifest["examples"]
        ]
        assert all(source == "synthetic-fixture" and scheme == "project-id-sha256-v1"
                   and repository_hash == group for source, scheme, repository_hash, group in provenance_rows), provenance_rows
        rows = export_nomic_triplets(manifest, synthetic_fixture=True)
        assert len(rows) == len(cases)
        assert {row["split"] for row in rows} == {"train", "validation", "holdout"}
        assert all(row["label_source"] == "synthetic_verified" for row in rows)
        assert all(len(e["sample"]["provenance"]["index_revision_sha256"]) == 64 for e in manifest["examples"])
        write_nomic_run(manifest, tmp_path / "export", base_model_revision="a" * 40, synthetic_fixture=True)
        assert json.loads((tmp_path / "export" / "run-manifest.json").read_text(encoding="utf-8"))["data_class"] == "synthetic-fixture"
    finally:
        collector.close()
