from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("error", [None, "deleted_path_changed_before_publish"])
def test_missing_path_cleanup_cannot_touch_replacement_workspace(tmp_path, error):
    root = tmp_path / "project"
    root.mkdir()
    key = str(root)
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    calls = []

    def step(_root, *, workspace, paths, **options):
        assert workspace == "original"
        calls.append(paths)
        if paths:
            return {"success": True, "processed_paths": []}
        assert options["deleted_paths"] == ["gone.py"]
        # The replacement has the same root, path and digest. Its publication
        # took place while the old RAG store was resolving the deletion.
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET workspace='replacement',registered_at=2")
            con.execute("UPDATE file_refs SET rag_hash=content_hash")
        if error:
            return {"success": False, "retryable": True, "error_code": error}
        return {"success": True}

    rag = SimpleNamespace(index_paths_step=step)
    prep = ProjectPreprocessor(config, Mock(), rag, Mock(), Mock(), RepositoryTools(config))
    prep._yield = lambda: False
    try:
        with closing(prep._connect()) as con, con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
                "VALUES(?,'original','running','rag',1,1)", (key,),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,generation,updated_at) "
                "VALUES(?,'gone.py','same',3,0,1)", (key,),
            )
            con.execute(
                "INSERT INTO source_index(root,path,content_hash,text,updated_at) "
                "VALUES(?,'gone.py','same','new',1)", (key,),
            )
        progress = prep._step_rag(dict(prep._project_row(key)))
        assert calls == [["gone.py"], []]
        with closing(prep._connect()) as con:
            refs = con.execute("SELECT content_hash,rag_hash,needs_hash FROM file_refs").fetchall()
            assert [tuple(row) for row in refs] == [("same", "same", 0)]
            assert con.execute("SELECT text FROM source_index").fetchone()[0] == "new"
        assert progress is False
    finally:
        prep.close()
