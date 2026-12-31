from contextlib import closing, nullcontext
import hashlib
from types import SimpleNamespace

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.laya_training_collector import LayaTrainingCollector
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.rag import RAGStore
from local_ai_hub.retrieval_candidates import RetrievalCandidateStore
from local_ai_hub.service_repo_search import _repo_rag_search
from local_ai_hub.training_teacher_worker import TeacherQueueWorker


def test_search_captures_only_consented_current_sources_without_teacher_labels(tmp_path, monkeypatch):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    state = tmp_path / "state"
    rag = RAGStore({"server": {"state_dir": str(state)}})
    workspace = rag.workspace_id(str(root))
    candidates = []
    with closing(rag._connect()) as con:
        con.execute("INSERT INTO rag_meta VALUES (?,?)",
                    (rag._workspace_root_identity_key(workspace), rag._project_root_identity(root)))
        for index in range(3):
            rel = f"src/file{index}.py"
            path = root / rel
            text = f"def operation{index}(): return {index}"
            path.write_text(text, encoding="utf-8")
            stat = path.stat()
            source_hash = hashlib.sha1(path.read_bytes(), usedforsecurity=False).hexdigest()
            chunk_hash = hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()
            con.execute("INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash) VALUES (?,?,?,?,?,?)",
                        (workspace, rel, stat.st_mtime_ns, stat.st_size, source_hash, source_hash))
            con.execute("INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding) VALUES (?,?,?,?,?,?)",
                        (workspace, rel, 0, chunk_hash, text, "[]"))
            con.execute("INSERT INTO project_file_owners VALUES (?,?,?)", (workspace, str(root.resolve()), rel))
            candidates.append({"path": rel, "chunk_no": 0, "content_hash": chunk_hash, "text": text})
        con.commit()
    monkeypatch.setattr(rag, "search", lambda *_a, **_kw: {
        "success": True, "results": candidates, "index_revision": "fixture-revision"})
    monkeypatch.setattr(rag, "revision", lambda **_: "fixture-revision")
    monkeypatch.setattr(rag, "_project_path_decision", lambda *_a, **_kw: (True, "text"))
    pipeline = ModelPipelineStore(state / "pipeline.sqlite3")
    collector = LayaTrainingCollector(enabled=True, mode="personal", personal_roots=[str(root)],
                                      personal_code_roots=[str(root / "src")])
    collector.bind_retrieval_store(RetrievalCandidateStore(AgentStateStore(state / "agent.sqlite3"),
        model_pipeline=pipeline, capture_personal_roots=[root]))
    service = SimpleNamespace(config={"features": {"rag": True}, "rag": {}}, rag=rag,
        scheduler=SimpleNamespace(auxiliary_foreground=lambda _: nullcontext(True)), training_collector=collector)
    try:
        results, meta = _repo_rag_search(service, str(root), "operation", 3)
        assert meta["success"] and len(results) == 3, meta
        assert collector.flush()
        assert collector.get_stats()["shared_embedding_capture"]["persisted"] == 1
        with pipeline._connect() as con:
            row = con.execute("SELECT record_id,stage,sample_json FROM examples").fetchone()
            assert row["stage"] == "raw"
            queued = con.execute("SELECT queue_id,task,status FROM teacher_queue").fetchone()
            assert queued["task"] == "embedding" and queued["status"] == "queued"
        def teacher(task, prompt):
            assert task == "embedding"
            ids = prompt["input"]["candidate_ids"]
            return {"ideal_output": {"positive_ids": [ids[0]], "negative_ids": [ids[1]]},
                    "label": {"positive_ids": [ids[0]], "negative_ids": [ids[1]]},
                    "reason": "Synthetic fixture judgment", "confidence": .8, "evidence": []}
        worker = TeacherQueueWorker(pipeline, "fixture-worker", teacher, model_id="fixture",
                                    model_revision="fixture-v1", admit=lambda _: True)
        assert worker.run_one(queued["queue_id"])["status"] == "verified"
        assert pipeline.get_record(row["record_id"], retrieval_authorized=True)["stage"] == "candidate"
        with pytest.raises(ValueError, match="no approved examples"):
            pipeline.build_manifest(task_type="embedding")
        # A changed source cannot silently become a labeled or captured example.
        (root / "src/file0.py").write_text("changed", encoding="utf-8")
        _repo_rag_search(service, str(root), "different query", 3)
        assert collector.flush()
        assert collector.get_stats()["shared_embedding_capture"]["persisted"] == 1
        assert pipeline.delete_record(row["record_id"], deletion_authorized=True)
        assert pipeline.get_teacher_job(queued["queue_id"], retrieval_authorized=True) is None
    finally:
        collector.close()
