import hashlib
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


class _Noop:
    def _battery_context_budget_factor(self):
        return 1.0

    def __getattr__(self, _name):
        return lambda *_args, **_kwargs: None


@pytest.mark.parametrize("requested", [1, 2])
def test_pending_inventory_cannot_admit_rag_to_cpu_index_lane(tmp_path, monkeypatch, requested):
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {}}
    rag = SimpleNamespace(index_reset=False, workspace_id=lambda _path: "workspace")
    repo = RepositoryTools(cfg)
    index = CodeIndex(cfg, repo)
    prep = ProjectPreprocessor(cfg, _Noop(), rag, _Noop(), _Noop(), repo, index)
    root = tmp_path / "project"
    root.mkdir()

    def forbidden(*_args, **_kwargs):
        pytest.fail("CPU-only admission must not enter RAG indexing")

    monkeypatch.setattr(prep, "_background_work_allowed", lambda: True)
    monkeypatch.setattr(prep, "_cpu_index_allow_foreground", lambda: False)
    monkeypatch.setattr(prep, "scheduler", SimpleNamespace(
        acquire_background_cpu=lambda *_a, **_kw: {"state": "accepted", "lease_id": "test"},
        release_background_cpu=lambda *_a: None,
    ))
    monkeypatch.setattr(prep, "_step_rag", forbidden)
    monkeypatch.setattr(rag, "index_paths_step", forbidden, raising=False)
    try:
        source = root / "pending.py"
        source.write_bytes(b"def call(): return old_target()\n")
        assert index.update_file(str(root), source.name)["success"]
        source.write_bytes(b"def call(): return repaired_target()\n")
        stat = source.stat()
        now = time.time()
        with closing(prep._connect()) as con, con:
            con.execute("""INSERT INTO projects(root,workspace,status,phase,generation,
                registered_at,updated_at,inventory_completed_generation,inventory_request_generation,
                retry_after,next_check_at) VALUES(?,?,'queued','rag',1,?,?,1,?,0,0)""",
                        (str(root), "workspace", now, now, requested))
        stale = dict(prep._project_row(str(root)))
        assert prep._next_cpu_project(rebalance=False, cpu_index_only=True) is None
        prep._run_project_step(stale, cpu_index_only=True)
        unchanged = prep._project_row(str(root))
        assert unchanged["phase"] == "rag"
        assert unchanged["generation"] == 1
        assert unchanged["inventory_completed_generation"] == 1
        assert unchanged["inventory_request_generation"] == requested

        with closing(prep._connect()) as con, con:
            con.execute("""INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at)
                VALUES(?,?,?,?,?,1,1,?)""", (str(root), source.name, "a" * 64, stat.st_size, stat.st_mtime_ns, now))
        selected = prep._next_cpu_project(rebalance=False, cpu_index_only=True)
        assert selected is not None and selected["root"] == str(root)
        assert prep._run_project_step(dict(selected), cpu_index_only=True) is True
        updated = prep._project_row(str(root))
        assert updated["phase"] == "hash"
        assert updated["generation"] == 1
        assert updated["inventory_completed_generation"] == 1
        assert updated["inventory_request_generation"] == requested

        for _ in range(10):
            step = dict(prep._project_row(str(root)))
            if step["phase"] == "deterministic":
                break
            assert step["phase"] in ("hash", "code_index")
            assert prep._run_project_step(step, cpu_index_only=True) is True
        assert prep._project_row(str(root))["phase"] == "deterministic"
        with closing(prep._connect()) as con:
            ref = con.execute("SELECT content_hash,needs_hash,rag_hash FROM file_refs WHERE root=?",
                              (str(root),)).fetchone()
            assert tuple(ref) == (hashlib.sha256(source.read_bytes()).hexdigest(), 0, None)
        assert not index.find_callers(str(root), "old_target")["callers"]
        calls = index.find_callers(str(root), "repaired_target")["callers"]
        assert [(item["path"], item["line"]) for item in calls] == [(source.name, 1)]
    finally:
        prep.close()
        index.close()
