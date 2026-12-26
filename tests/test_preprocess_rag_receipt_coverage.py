import hashlib
from contextlib import closing
from unittest.mock import MagicMock

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor, _NonRetryablePreprocessingError
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("receipt", [
    {"success": True, "processed_paths": []},
    {"success": True, "processed_paths": ["other.py"]},
    {"success": True, "processed_paths": [], "remaining_changed_paths": ["other.py"]},
])
def test_unaccounted_rag_paths_stop_without_acknowledging(tmp_path, receipt):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "example.py"
    source.write_text("value = 1\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    rag.index_paths_step.return_value = receipt
    prep = ProjectPreprocessor(config, services=MagicMock(), rag=rag, scheduler=MagicMock(),
                               runtime=MagicMock(), repo_tools=RepositoryTools(config))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        prep._yield = lambda: False
        prep._audit_rag_sync_batch = lambda *args: False
        prep._rag_reindex_paths = lambda *args, **kwargs: []
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,card_key,updated_at) "
                "VALUES(?,?,?,?,?,0,NULL,1,'',0)",
                (str(root.resolve()), source.name, digest, source.stat().st_size, source.stat().st_mtime_ns),
            )
            con.commit()
        with pytest.raises(_NonRetryablePreprocessingError) as error:
            prep._step_rag({"root": str(root.resolve()), "workspace": "workspace"})
        assert error.value.error_code == "rag_outcome_unknown"
        with closing(prep._connect()) as con:
            assert con.execute("SELECT rag_hash FROM file_refs WHERE root=?", (str(root.resolve()),)).fetchone()[0] is None
    finally:
        prep.close()
