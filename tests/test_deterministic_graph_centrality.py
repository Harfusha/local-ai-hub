import hashlib
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.preprocess import ProjectPreprocessor, _ensure_file_refs_revision_tracking
from local_ai_hub.repo_tools import RepositoryTools


def test_deterministic_engine_computes_in_degree_centrality(tmp_path: Path):
    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    engine = DeterministicEngine(cfg, RepositoryTools({}))

    root = str(tmp_path / "repo")
    Path(root).mkdir()

    # file_core is imported by 3 files: a, b, c
    # file_leaf is imported by 0 files
    (Path(root) / "core.py").write_text("class CoreEngine: pass\n", encoding="utf-8")
    (Path(root) / "a.py").write_text("from core import CoreEngine\n", encoding="utf-8")
    (Path(root) / "b.py").write_text("from core import CoreEngine\n", encoding="utf-8")
    (Path(root) / "c.py").write_text("from core import CoreEngine\n", encoding="utf-8")
    (Path(root) / "leaf.py").write_text("x = 1\n", encoding="utf-8")

    for path in ("core.py", "a.py", "b.py", "c.py", "leaf.py"):
        assert engine.update_file(root, path)["success"]

    ranks = engine.get_centrality_ranks(root)
    assert "core.py" in ranks
    assert "leaf.py" in ranks
    assert ranks["core.py"] > ranks["leaf.py"]
    assert ranks["core.py"] == 1.0
    assert ranks["leaf.py"] == 0.0


def _centrality_queue(tmp_path: Path, *, with_rag: bool = False):
    root_path = tmp_path / "repo"
    root_path.mkdir()
    root = str(root_path)
    db = tmp_path / "preprocess.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute("""CREATE TABLE file_refs(
            root TEXT, path TEXT, size INTEGER, card_key TEXT,
            last_accessed_at REAL, content_hash TEXT, needs_hash INTEGER,
            rag_hash TEXT, updated_at REAL, centrality_score REAL DEFAULT 0.0
        )""")
        _ensure_file_refs_revision_tracking(con, allow_create=True)
        for path, last_accessed_at, centrality_score in (
            ("recent_low.py", 1.0, 0.0),
            ("pending_high.py", 0.0, 0.9),
            ("pending_low.py", 0.0, 0.1),
        ):
            body = f"# {path}\n"
            (root_path / path).write_bytes(body.encode("utf-8"))
            con.execute(
                """INSERT INTO file_refs(
                    root,path,size,card_key,last_accessed_at,content_hash,
                    needs_hash,rag_hash,updated_at,centrality_score
                ) VALUES(?,?,?,NULL,?,?,0,NULL,0,?)""",
                (root, path, len(body), last_accessed_at,
                 hashlib.sha256(body.encode("utf-8")).hexdigest(), centrality_score),
            )
        con.commit()

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._connect = connect
    pre._db_lock = threading.RLock()
    pre.cfg = {"rag_files_per_step": 3}
    pre.repo_tools = RepositoryTools({})
    pre.learner = None
    pre._learned_priority_paths = lambda *_args: ()
    if with_rag:
        class Rag:
            def index_paths_step(self, root, *, workspace, paths, should_yield, content_overrides, **_kwargs):
                self.paths = paths
                return {"preempted": True}

        pre._stats_lock = threading.RLock()
        pre._stats = {"rag_steps": 0}
        pre._yield = lambda: False
        pre._audit_rag_sync_batch = lambda *_args: False
        pre._rag_reindex_paths = lambda *_args, **_kwargs: []
        pre.deterministic = None
        pre.rag = Rag()
    return pre, root


def test_file_card_queue_prioritizes_centrality_after_recent_use(tmp_path: Path):
    pre, root = _centrality_queue(tmp_path)

    paths = [row["path"] for row in pre._find_next_files(root, 3, enrich_cards=False)]

    assert paths == ["recent_low.py", "pending_high.py", "pending_low.py"]


def test_rag_queue_prioritizes_centrality_after_recent_use(tmp_path: Path):
    pre, root = _centrality_queue(tmp_path, with_rag=True)
    with closing(pre._connect()) as con:
        assert con.execute(
            "SELECT count(*) FROM file_refs WHERE root=? AND needs_hash=0 AND content_hash<>'' "
            "AND COALESCE(rag_hash,'')<>content_hash", (root,),
        ).fetchone()[0] == 3

    pre._step_rag({"root": root, "workspace": "fixture"})

    assert pre.rag.paths == ["recent_low.py", "pending_high.py", "pending_low.py"]
