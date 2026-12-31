from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from local_ai_hub import code_index_demand
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.project_config import ProjectConfigError
from local_ai_hub.repo_tools import RepositoryTools


def test_ordinary_project_indexes_all_allowed_files_in_bounded_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    def unavailable(*_args, **_kwargs):
        raise OSError("temporary dependency lookup failure")

    monkeypatch.setattr(code_index_demand, "one_hop_related_files", unavailable)
    monkeypatch.setattr(code_index_demand, "two_hop_related_files", unavailable)
    root = tmp_path / "repo"
    root.mkdir()
    paths = [f"module_{index:03}.py" for index in range(300)]
    for path in paths:
        (root / path).write_text(f"def symbol_{path[7:10]}(): return 1\n", encoding="utf-8")

    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True, "code_index_files_per_step": 8, "demand_hops": 1},
    }
    services = MagicMock()
    services.evidence_store.recent_paths.return_value = []
    code_index = MagicMock()
    indexed = {}
    batches = []
    code_index.prune.return_value = {"success": True}
    code_index.files_needing_reindex.side_effect = lambda _root, refs: [
        (path, digest) for path, digest in refs if indexed.get(path) != digest
    ]

    def update_files_batch(_root, items):
        batches.append([path for path, _digest in items])
        indexed.update(items)
        return {"files_processed": len(items), "cached": 0}

    code_index.update_files_batch.side_effect = update_files_batch
    prep = ProjectPreprocessor(
        cfg,
        services=services,
        rag=MagicMock(),
        scheduler=MagicMock(),
        runtime=MagicMock(),
        repo_tools=RepositoryTools(cfg),
        code_index=code_index,
    )
    prep._init_db()
    prep._missing_refs_checked_generations.add((str(root), 1))
    prep._project_path_allowed = lambda *_args, **_kwargs: True
    prep._record_progress = lambda *_args: None
    transitions = []
    prep._set_project = lambda _root, **values: transitions.append(values)
    with prep._db_lock, closing(prep._connect()) as con:
        con.executemany(
            "INSERT INTO file_refs(root, path, content_hash, size, needs_hash, generation, updated_at) "
            "VALUES(?, ?, ?, ?, 0, 1, 0.0)",
            [(str(root), path, f"hash-{index}", 64) for index, path in enumerate(paths)],
        )
        con.commit()

    row = {"root": str(root), "generation": 1}
    for _ in range(50):
        assert prep._step_code_index(row) is True
        if transitions and transitions[-1].get("phase") == "deterministic":
            break

    assert set(indexed) == set(paths)
    assert batches and all(1 <= len(batch) <= 8 for batch in batches)
    assert transitions[-1]["phase"] == "deterministic"


def test_completed_eviction_rebuild_clears_marker_after_coverage_pass(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "module.py").write_text("def restored_symbol(): return 1\n", encoding="utf-8")
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True},
    }
    services = MagicMock()
    services.evidence_store.recent_paths.return_value = []
    code_index = MagicMock()
    code_index.prune.return_value = {"success": True}
    code_index.files_needing_reindex.return_value = []
    prep = ProjectPreprocessor(
        cfg, services, MagicMock(), MagicMock(), MagicMock(), RepositoryTools(cfg), code_index,
    )
    prep._init_db()
    prep._project_path_allowed = lambda *_args, **_kwargs: True
    transitions = []
    prep._set_project = lambda _root, **values: transitions.append(values)
    with closing(prep._connect()) as con, con:
        con.execute(
            "INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,updated_at) "
            "VALUES(?,?,?,32,0,1,0)",
            (str(root), "module.py", "hash-module"),
        )

    assert prep._step_code_index({
        "root": str(root), "generation": 1, "last_error": "code_index_evicted",
    }) is True
    assert transitions[-1] == {
        "phase": "deterministic", "last_error": None, "retry_after": 0.0,
    }
    prep.close()


@pytest.mark.parametrize("failure", ["no_progress", "project_config"])
def test_code_index_waits_instead_of_skipping_incomplete_work(tmp_path: Path, failure: str):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "module.py").write_text("def symbol(): return 1\n", encoding="utf-8")
    source_stat = (root / "module.py").stat()
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True, "code_index_files_per_step": 1},
    }
    services = MagicMock()
    services.evidence_store.recent_paths.return_value = []
    code_index = MagicMock()
    code_index.prune.return_value = {"success": True}
    code_index.files_needing_reindex.return_value = [("module.py", "hash-module")]
    if failure == "project_config":
        code_index.update_files_batch.side_effect = ProjectConfigError("invalid_config")
        expected_error = "code_index_project_configuration_error"
    else:
        code_index.update_files_batch.return_value = {"files_processed": 0, "cached": 0}
        expected_error = "code_index_batch_made_no_progress"
    prep = ProjectPreprocessor(
        cfg,
        services=services,
        rag=MagicMock(),
        scheduler=MagicMock(),
        runtime=MagicMock(),
        repo_tools=RepositoryTools(cfg),
        code_index=code_index,
    )
    prep._init_db()
    prep._missing_refs_checked_generations.add((str(root), 1))
    prep._project_path_allowed = lambda *_args, **_kwargs: True
    prep._record_progress = lambda *_args: None
    transitions = []
    prep._set_project = lambda _root, **values: transitions.append(values)
    with prep._db_lock, closing(prep._connect()) as con:
        con.execute(
            "INSERT INTO file_refs(root, path, content_hash, size, mtime_ns, needs_hash, generation, updated_at) "
            "VALUES(?, ?, ?, ?, ?, 0, 1, 0.0)",
            (str(root), "module.py", "hash-module", source_stat.st_size, source_stat.st_mtime_ns),
        )
        con.commit()

    assert prep._step_code_index({"root": str(root), "generation": 1}) is True
    assert transitions[-1]["phase"] == "code_index"
    assert transitions[-1]["status"] == "queued"
    assert transitions[-1]["retry_after"] == transitions[-1]["next_check_at"] > 0
    assert transitions[-1]["last_error"] == expected_error


def test_full_scan_indexes_late_symbols_in_real_code_index(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True, "code_index_files_per_step": 3},
    }
    services = MagicMock()
    services.evidence_store.recent_paths.return_value = []
    repo_tools = RepositoryTools(cfg)
    code_index = CodeIndex(cfg, repo_tools)
    prep = ProjectPreprocessor(
        cfg,
        services=services,
        rag=MagicMock(),
        scheduler=MagicMock(),
        runtime=MagicMock(),
        repo_tools=repo_tools,
        code_index=code_index,
    )
    prep._init_db()
    prep._missing_refs_checked_generations.add((str(root), 1))
    prep._project_path_allowed = lambda *_args, **_kwargs: True
    prep._record_progress = lambda *_args: None
    transitions = []
    prep._set_project = lambda _root, **values: transitions.append(values)
    paths = []
    try:
        for index in range(12):
            path = root / f"module_{index:02}.py"
            path.write_text(f"def unique_symbol_{index:02}(): return {index}\n", encoding="utf-8")
            paths.append((path.relative_to(root).as_posix(), repo_tools._hash_file_only(path), path.stat().st_size))
        with prep._db_lock, closing(prep._connect()) as con:
            con.executemany(
                "INSERT INTO file_refs(root, path, content_hash, size, needs_hash, generation, updated_at) "
                "VALUES(?, ?, ?, ?, 0, 1, 0.0)",
                [(str(root), path, digest, size) for path, digest, size in paths],
            )
            con.commit()

        row = {"root": str(root), "generation": 1}
        for _ in range(12):
            assert prep._step_code_index(row) is True
            if transitions and transitions[-1].get("phase") == "deterministic":
                break

        late = code_index.find_symbol(str(root), "unique_symbol_11")
        assert late["success"] is True
        assert late["symbols"]
        assert late["symbols"][0]["path"] == "module_11.py"
        assert transitions[-1]["phase"] == "deterministic"
    finally:
        prep.close()
        code_index.close()


def test_one_budget_limited_file_does_not_block_smaller_files(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True, "code_index_files_per_step": 1},
    }
    services = MagicMock()
    services.evidence_store.recent_paths.return_value = []
    code_index = MagicMock()
    code_index.prune.return_value = {"success": True}
    indexed = set()
    retry_large = {"allowed": False}
    code_index.files_needing_reindex.side_effect = lambda _root, refs: [
        (path, digest) for path, digest in refs if path not in indexed
    ]

    def update_files_batch(_root, items):
        paths = {path for path, _digest in items}
        if "a_large.py" in paths and not retry_large["allowed"]:
            return {"success": False, "budget_limited": True, "files_processed": 0, "cached": 0}
        indexed.update(paths)
        return {"success": True, "budget_limited": False, "files_processed": len(paths), "cached": 0}

    code_index.update_files_batch.side_effect = update_files_batch
    prep = ProjectPreprocessor(
        cfg,
        services=services,
        rag=MagicMock(),
        scheduler=MagicMock(),
        runtime=MagicMock(),
        repo_tools=RepositoryTools(cfg),
        code_index=code_index,
    )
    prep._init_db()
    prep._missing_refs_checked_generations.add((str(root), 1))
    prep._project_path_allowed = lambda *_args, **_kwargs: True
    prep._record_progress = lambda *_args: None
    transitions = []
    prep._set_project = lambda _root, **values: transitions.append(values)
    try:
        refs = []
        for path in ("a_large.py", "z_small.py"):
            source = root / path
            source.write_text(f"def {path[:-3].replace('-', '_')}(): return 1\n", encoding="utf-8")
            refs.append((str(root), path, f"hash-{path}", source.stat().st_size))
        with prep._db_lock, closing(prep._connect()) as con:
            con.executemany(
                "INSERT INTO file_refs(root, path, content_hash, size, needs_hash, generation, updated_at) "
                "VALUES(?, ?, ?, ?, 0, 1, 0.0)",
                refs,
            )
            con.commit()

        row = {"root": str(root), "generation": 1}
        for _ in range(5):
            assert prep._step_code_index(row) is True
            if transitions and transitions[-1].get("phase") == "deterministic":
                break
        assert "z_small.py" in indexed
        assert "a_large.py" not in indexed
        assert transitions[-1]["phase"] == "deterministic"
        assert '"code_index_deferred":true' in transitions[-1]["stats_json"]

        retry_large["allowed"] = True
        row["stats_json"] = '{"code_index_deferred":true,"code_index_retry":true}'
        assert prep._step_code_index(row) is True
        assert transitions[-1]["phase"] == "complete"
        assert indexed == {"a_large.py", "z_small.py"}
    finally:
        prep.close()
