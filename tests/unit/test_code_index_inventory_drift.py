from contextlib import closing
from unittest.mock import MagicMock

from local_ai_hub.preprocess_code_index import _inventory_matches_files
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_inventory_check_detects_changed_or_missing_files(tmp_path):
    source = tmp_path / "sample.py"
    source.write_text("x = 1\n", encoding="utf-8")
    stat = source.stat()
    row = {"path": "sample.py", "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    assert _inventory_matches_files(str(tmp_path), [row])
    source.write_text("x = 12345\n", encoding="utf-8")
    assert not _inventory_matches_files(str(tmp_path), [row])
    source.unlink()
    assert not _inventory_matches_files(str(tmp_path), [row])


def test_inventory_check_rejects_paths_outside_root(tmp_path):
    stat = tmp_path.parent.stat()
    assert not _inventory_matches_files(str(tmp_path), [
        {"path": "..", "size": stat.st_size, "mtime_ns": stat.st_mtime_ns},
    ])


def test_stale_inventory_requeues_instead_of_repeating_successful_parse(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "module.py"
    source.write_text("x = 1\n", encoding="utf-8")
    stat = source.stat()
    source.write_text("x = 12345\n", encoding="utf-8")
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": True}}
    services = MagicMock()
    services.evidence_store.recent_paths.return_value = []
    index = MagicMock()
    index.prune.return_value = {"success": True}
    index.files_needing_reindex.side_effect = lambda _root, refs: refs
    index.update_files_batch.return_value = {"files_processed": 1, "cached": 0}
    prep = ProjectPreprocessor(cfg, services, MagicMock(), MagicMock(), MagicMock(), RepositoryTools(cfg), index)
    try:
        prep._init_db()
        prep._missing_refs_checked_generations.add((str(root), 1))
        prep._project_path_allowed = lambda *_args, **_kwargs: True
        prep._record_progress = lambda *_args: None
        transitions = []
        prep._set_project = lambda _root, **values: transitions.append(values)
        with closing(prep._connect()) as con, con:
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at) "
                "VALUES(?,?,?,?,?,0,1,0)",
                (str(root), "module.py", "old-hash", stat.st_size, stat.st_mtime_ns),
            )
        assert prep._step_code_index({"root": str(root), "generation": 1})
        assert transitions[-1]["phase"] == "inventory"
        assert transitions[-1]["last_error"] == "code_index_inventory_stale"
    finally:
        prep.close()
