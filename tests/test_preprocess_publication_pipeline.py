import contextlib
import hashlib
import time
from types import SimpleNamespace
from pathlib import Path

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.rag import RAGStore


class FixtureEmbeddings:
    def embed(self, texts, **_kwargs):
        return {"success": True, "embeddings": [[1.0, 0.0, 0.0] for _ in texts]}


class RecordingRag(RAGStore):
    def __init__(self, config):
        super().__init__(config, FixtureEmbeddings())
        self.published = {}

    def _embedding_route_matches(self, *_args, **_kwargs):
        # This isolated test uses deterministic fixture vectors.
        return True

    def index_paths_step(self, root, *, workspace, paths, **options):
        result = super().index_paths_step(root, workspace=workspace, paths=paths, **options)
        assert result["success"], result
        for path in result.get("processed_paths", []):
            self.published[path] = hashlib.sha256((Path(root) / path).read_bytes()).hexdigest()
        return result


def test_pending_request_survives_actual_publication_pipeline(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "example.py"
    source.write_text("value = 42\n", encoding="utf-8", newline="\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    rag = RecordingRag(config)
    repo = RepositoryTools(config)
    code = CodeIndex(config, repo)
    deterministic = DeterministicEngine(config, repo, code)
    pre = ProjectPreprocessor(config, None, rag,
                              SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                              None, repo, code_index=code, deterministic=deterministic)
    try:
        now = time.time()
        with contextlib.closing(pre._connect()) as con:
            con.execute("""INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source,
                inventory_request_generation,inventory_completed_generation)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(root), "ws", "waiting", "hash", 1, 0, now, now, 0, 0, 0, "test", 3, 3))
            con.execute("""INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at)
                VALUES(?,?,?,?,?,?,?,?)""", (str(root), source.name, "old", 1, 1, 1, 1, now))
            con.commit()
        assert pre.request_project_inventory(str(root), content_recheck=True)
        phases = []
        for _ in range(12):
            row = dict(pre._project_row(str(root)))
            phases.append(row["phase"])
            if row["phase"] == "inventory":
                break
            assert pre._step(row)
        else:
            raise AssertionError("publication did not reach follow-up inventory")
        assert phases[:3] == ["hash", "hash", "code_index"]
        assert "deterministic" in phases and "lexical" in phases and "rag" in phases
        assert rag.published == {source.name: digest}
        with contextlib.closing(rag._connect()) as con:
            indexed = con.execute("SELECT source_hash FROM files WHERE workspace=? AND path=?",
                                  ("ws", source.name)).fetchone()
            assert indexed is not None and indexed[0] == hashlib.sha1(source.read_bytes()).hexdigest()
        for index in (code, deterministic):
            with contextlib.closing(index._connect()) as con:
                indexed = con.execute("SELECT content_hash FROM files WHERE root=? AND path=?",
                                      (str(root), source.name)).fetchone()
                assert indexed is not None and indexed[0] == digest
        with contextlib.closing(pre._read_connection()) as con:
            ref = con.execute("SELECT content_hash,rag_hash,needs_hash FROM file_refs WHERE root=? AND path=?",
                              (str(root), source.name)).fetchone()
            assert tuple(ref) == (digest, digest, 0)
        assert row["inventory_request_generation"] == 4
        assert row["inventory_completed_generation"] == 3
        assert row["inventory_content_recheck_generation"] == 4
    finally:
        pre.close()
        code.close()


def test_watcher_event_during_hash_does_not_starve_publication(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "example.py"
    source.write_text("value = 42\n", encoding="utf-8", newline="\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    repo = RepositoryTools(config)
    rag = RecordingRag(config)
    code = CodeIndex(config, repo)
    deterministic = DeterministicEngine(config, repo, code)
    pre = ProjectPreprocessor(config, None, rag,
                              SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                              None, repo, code_index=code, deterministic=deterministic)
    try:
        now = time.time()
        with contextlib.closing(pre._connect()) as con:
            con.execute("""INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source,
                inventory_request_generation,inventory_completed_generation)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(root), "ws", "queued", "hash", 1, 0, now, now, 0, 0, 0, "test", 3, 3))
            con.execute("""INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at)
                VALUES(?,?,?,?,?,?,?,?)""", (str(root), source.name, "old", 1, 1, 1, 1, now))
            con.commit()
        original_hash = repo._hash_file_only

        def hash_with_event(path):
            result = original_hash(path)
            (root / "new.py").write_text("changed = True\n", encoding="utf-8")
            with pre._dirty_lock:
                pre._dirty_paths.setdefault(str(root), set()).add("new.py")
            return result

        monkeypatch.setattr(repo, "_hash_file_only", hash_with_event)
        for _ in range(12):
            row = dict(pre._project_row(str(root)))
            if row["phase"] == "inventory":
                break
            assert pre._step(row)
        else:
            raise AssertionError("publication starved by watcher event")
        assert rag.published == {source.name: digest}
        assert row["inventory_request_generation"] == 4
        assert row["inventory_completed_generation"] == 3
        assert row["inventory_content_recheck_generation"] == 4
        assert pre._dirty_paths_pending(str(root))
    finally:
        pre.close()
        code.close()
        rag.close() if hasattr(rag, "close") else None
