import hashlib
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


def test_hash_repair_survives_restart_before_new_inventory(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "changed.py"
    source.write_text("def oldneedle():\n    return 'oldneedle'\n", encoding="utf-8")
    sibling = root / "pending.py"
    root_text = str(root.resolve())
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "fs_watcher_enabled": False, "disable_llm_card_synthesis": True,
                          "idle_diagnostics_enabled": False, "hot_queries_enabled": False, "rag_files_per_step": 1,
                          "prefer_deterministic_modules": True, "prefer_deterministic_project": True},
        "code_intelligence": {"preprocess_serena": False},
        "rag": {"dedup_near_duplicates": False},
    }

    def open_preprocessor():
        tools = RepositoryTools(config)
        rag = RAGStore(config)
        rag._embedding_retrieval_route = lambda *args, **kwargs: None
        services = SimpleNamespace(repo_profile=lambda _root: {"validation_commands": []}, repo_map=tools.repo_map)
        scheduler = SimpleNamespace(
            background_allowed=lambda: True, foreground_busy=lambda: False,
            acquire_background_cpu=lambda *_args, **_kwargs: {"state": "accepted", "lease_id": "fixture"},
            release_background_cpu=lambda *_args: None,
        )
        prep = ProjectPreprocessor(config, services, rag, scheduler, None, tools)
        prep.enabled = True
        return prep, rag

    def lookup(store, workspace, query):
        report = store.search(query, workspace=workspace, lexical_only=True, source_root=root_text)
        assert report["success"], report
        return report["results"]

    def advance(prep, phase="complete"):
        for _ in range(150):
            row = dict(prep._project_row(root_text))
            if (row["phase"] == phase
                    and row["inventory_completed_generation"] >= row["inventory_request_generation"]):
                return row
            assert prep._run_project_step(row) is not None, dict(prep._project_row(root_text))
        raise AssertionError(f"preprocessing did not converge: {dict(prep._project_row(root_text))}")

    prep, rag = open_preprocessor()
    try:
        assert prep.register(root_text)["success"]
        # A subsequent inventory has an explicit generation to resume.
        assert prep.request_project_inventory(root_text, content_recheck=True)
        initial = advance(prep)
        assert initial["inventory_completed_generation"] > 0
        assert any("oldneedle" in item["text"] for item in lookup(rag, initial["workspace"], "oldneedle"))
        # Change the source twice, so the first RAG batch observes a real
        # inventory mismatch with a larger sibling still awaiting its turn.
        source.write_bytes(b"def interim(): return 1\n")
        sibling.write_bytes(b"def sibling(): return 'still pending after the first batch'\n")
        assert prep.request_project_inventory(root_text, content_recheck=True)
        ready = advance(prep, "rag")
        source.write_bytes(b"def newneedle(): return 'newneedle'\n")
        assert prep.request_project_inventory(root_text, content_recheck=True)
        assert prep._run_project_step(ready) is True
        with closing(prep._connect()) as con:
            pending = con.execute(
                "SELECT path,needs_hash FROM file_refs WHERE root=? "
                "AND coalesce(rag_hash,'')<>content_hash ORDER BY path", (root_text,),
            ).fetchall()
            assert [tuple(row) for row in pending] == [("changed.py", 1), ("pending.py", 0)]
        selected = prep._next_cpu_project(rebalance=False, cpu_index_only=True)
        assert selected is not None
        snapshot = dict(selected)
        assert snapshot["root"] == root_text and snapshot["phase"] == "rag"
        assert snapshot["inventory_request_generation"] > snapshot["inventory_completed_generation"]
        assert prep._run_project_step(snapshot, cpu_index_only=True) is True
        repaired = dict(prep._project_row(root_text))
        assert repaired["phase"] == "hash"
        assert repaired["inventory_request_generation"] == snapshot["inventory_request_generation"]
        assert repaired["inventory_completed_generation"] == snapshot["inventory_completed_generation"]
    finally:
        prep.close()

    prep, rag = open_preprocessor()
    try:
        finished = advance(prep)
        assert finished["status"] == "complete"
        assert finished["inventory_completed_generation"] >= snapshot["inventory_request_generation"]
        with closing(prep._connect()) as con:
            ref = con.execute(
                "SELECT content_hash,rag_hash,needs_hash FROM file_refs WHERE root=? AND path='changed.py'",
                (root_text,),
            ).fetchone()
        expected = hashlib.sha256(source.read_bytes()).hexdigest()
        assert tuple(ref) == (expected, expected, 0)
        workspace = finished["workspace"]
        assert workspace == initial["workspace"]
        assert any("sibling" in item["text"] for item in lookup(rag, workspace, "sibling"))
        assert any("newneedle" in item["text"] for item in lookup(rag, workspace, "newneedle"))
        for stale in ("oldneedle", "interim"):
            assert all(stale not in item["text"] for item in lookup(rag, workspace, stale))
    finally:
        prep.close()
