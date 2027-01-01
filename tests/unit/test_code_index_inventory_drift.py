from contextlib import closing
from pathlib import Path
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


def test_inventory_known_drift_wins_over_access_error(tmp_path, monkeypatch):
    denied = tmp_path / "denied.py"
    changed = tmp_path / "changed.py"
    missing = tmp_path / "missing.py"
    for path in (denied, changed, missing):
        path.write_text("x = 1\n", encoding="utf-8")
    rows = {}
    for path in (denied, changed, missing):
        stat = path.stat()
        rows[path.name] = {"path": path.name, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    changed.write_text("x = 123456\n", encoding="utf-8")
    missing.unlink()
    resolve = Path.resolve

    def guarded_resolve(path, *args, **kwargs):
        if path.name == denied.name:
            raise PermissionError("synthetic access failure")
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", guarded_resolve)
    assert _inventory_matches_files(str(tmp_path), [rows[denied.name]]) is None
    for other in (changed, missing):
        for order in ((denied, other), (other, denied)):
            assert _inventory_matches_files(str(tmp_path), [rows[path.name] for path in order]) is False


def test_step_requeues_inventory_when_access_error_and_drift_coexist(tmp_path, monkeypatch):
    for denied_name, changed_name in (("a.py", "b.py"), ("b.py", "a.py")):
        root = tmp_path / (denied_name + "-repo")
        root.mkdir()
        denied, changed = root / denied_name, root / changed_name
        for path in (denied, changed):
            path.write_text("x = 1\n", encoding="utf-8")
        cfg = {"server": {"state_dir": str(tmp_path / (denied_name + "-state"))},
               "preprocessing": {"enabled": True}}
        services = MagicMock()
        services.evidence_store.recent_paths.return_value = []
        index = MagicMock()
        index.prune.return_value = {"success": True}
        index.files_needing_reindex.side_effect = lambda _root, refs: refs
        parsed = False

        def parse_batch(*_args, **_kwargs):
            nonlocal parsed
            changed.write_text("x = 123456\n", encoding="utf-8")
            parsed = True
            return {"files_processed": 2, "cached": 0}

        index.update_files_batch.side_effect = parse_batch
        prep = ProjectPreprocessor(cfg, services, MagicMock(), MagicMock(), MagicMock(), RepositoryTools(cfg), index)
        resolve = Path.resolve

        def guarded_resolve(path, *args, **kwargs):
            if parsed and path == denied:
                raise PermissionError("synthetic access failure")
            return resolve(path, *args, **kwargs)

        try:
            prep._init_db()
            prep._project_path_allowed = lambda *_args, **_kwargs: True
            prep._record_progress = lambda *_args: None
            transitions = []
            prep._set_project = lambda _root, **values: transitions.append(values)
            with closing(prep._connect()) as con, con:
                for path in (denied, changed):
                    stat = path.stat()
                    con.execute(
                        "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at) "
                        "VALUES(?,?,?,?,?,0,1,0)",
                        (str(root), path.name, "old-hash", stat.st_size, stat.st_mtime_ns),
                    )
            with monkeypatch.context() as patch:
                patch.setattr(Path, "resolve", guarded_resolve)
                assert prep._step_code_index({"root": str(root), "generation": 1})
            assert parsed
            assert transitions[-1]["phase"] == "inventory"
            assert transitions[-1]["last_error"] == "code_index_inventory_stale"
        finally:
            prep.close()
