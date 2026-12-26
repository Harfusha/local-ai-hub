import time
from contextlib import closing
from unittest.mock import MagicMock

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore


@pytest.mark.parametrize("phase", ["sync_audit", "completed_reconciliation"])
def test_lexical_zero_chunk_records_require_empty_source(tmp_path, phase):
    root = tmp_path / "project"
    root.mkdir()
    (root / "nonempty.md").write_text("Useful content\n", encoding="utf-8")
    (root / "empty.md").write_text("  \n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}}
    rag = RAGStore(config)
    with closing(rag._connect()) as con:
        con.executemany(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES('workspace',?,0,0,'cache','hash','en',NULL,0)",
            [("empty.md",), ("nonempty.md",)],
        )
        con.commit()
    prep = ProjectPreprocessor(config, services=MagicMock(), rag=rag, scheduler=MagicMock(),
                               runtime=MagicMock(), repo_tools=MagicMock())
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        resolved = str(root.resolve())
        with closing(prep._connect()) as con:
            con.executemany(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,card_key,updated_at) "
                "VALUES(?,?,'hash',0,0,0,'hash',1,'',0)",
                [(resolved, "empty.md"), (resolved, "nonempty.md")],
            )
            con.execute("UPDATE projects SET status='complete',phase='complete',paused=0,next_check_at=0 WHERE root=?", (resolved,))
            generation = con.execute("SELECT generation FROM projects WHERE root=?", (resolved,)).fetchone()[0]
            con.commit()
        prep._project_phase_allowed = lambda *args: True
        if phase == "sync_audit":
            prep._audit_rag_sync_batch(resolved, "workspace")
        else:
            prep._reconcile_completed_rag_candidate(
                {"root": resolved, "workspace": "workspace", "generation": generation, "next_check_at": 0}, time.time(),
            )
        with closing(prep._connect()) as con:
            refs = dict(con.execute("SELECT path,rag_hash FROM file_refs WHERE root=?", (resolved,)))
        assert refs == {"empty.md": "hash", "nonempty.md": None}
    finally:
        prep.close()
