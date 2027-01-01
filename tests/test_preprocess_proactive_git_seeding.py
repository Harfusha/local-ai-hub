import json
from pathlib import Path
from contextlib import closing
from unittest.mock import MagicMock
import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("fail_single_file", [False, True])
@pytest.mark.parametrize(
    "evidence_state", ["empty", "missing", "timeout", "invalid-result", "usage-write-failure"],
)
def test_proactive_git_seeding_splits_timeouts_and_keeps_progress(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, fail_single_file: bool, evidence_state: str,
):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "main.py").write_text("import helper\n", encoding="utf-8")
    (root / "helper.py").write_text("def run(): pass\n", encoding="utf-8")

    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": True},
    }
    services = MagicMock()
    evidence_mock = MagicMock()
    # Evidence store returns empty list (no agent interaction yet)
    evidence_mock.recent_paths.return_value = []
    if evidence_state == "missing":
        services.evidence_store = object()
    else:
        services.evidence_store = evidence_mock
        if evidence_state == "timeout":
            evidence_mock.recent_paths.side_effect = TimeoutError
        elif evidence_state == "invalid-result":
            evidence_mock.recent_paths.return_value = None

    code_index = MagicMock()
    if evidence_state == "usage-write-failure":
        code_index.record_usage.side_effect = OSError("temporary evidence store failure")
    calls = []
    indexed = set()

    code_index.files_needing_reindex.side_effect = lambda _root, refs: [
        (path, digest) for path, digest in refs if path not in indexed
    ]

    def update_files_batch(_root, items):
        calls.append([path for path, _digest in items])
        if len(items) > 1 or (fail_single_file and len(calls) == 2):
            raise TimeoutError
        indexed.update(path for path, _digest in items)
        return {"files_processed": 1}

    code_index.update_files_batch.side_effect = update_files_batch
    code_index.prune.return_value = {"success": True}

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
    transitions = []
    prep._set_project = lambda _root, **values: transitions.append(values)

    # Prepopulate file_refs
    with prep._db_lock, closing(prep._connect()) as con:
        con.execute(
            "INSERT INTO file_refs(root, path, content_hash, size, needs_hash, generation, updated_at) "
            "VALUES(?, ?, ?, ?, 0, 1, 0.0)",
            (str(root), "main.py", "hash1", 20),
        )
        con.execute(
            "INSERT INTO file_refs(root, path, content_hash, size, needs_hash, generation, updated_at) "
            "VALUES(?, ?, ?, ?, 0, 1, 0.0)",
            (str(root), "helper.py", "hash2", 20),
        )
        con.commit()

    # Run _step_code_index
    row = {"root": str(root), "generation": 1}
    stepped = prep._step_code_index(row)
    assert stepped is True

    # Assert code_index received main.py and/or helper.py as proactive seeds!
    assert code_index.update_files_batch.called
    assert [len(batch) for batch in calls] == [2, 1, 1]
    indexed_paths = [path for batch in calls for path in batch if len(batch) == 1]
    assert "main.py" in indexed_paths or "helper.py" in indexed_paths
    if fail_single_file:
        assert calls[1][0] != calls[2][0]
        assert f"Code-index file timed out; deferring {calls[1][0]}" in caplog.text
        assert transitions[-1]["phase"] == "deterministic"
        assert transitions[-1]["status"] == "queued"
        stats = json.loads(transitions[-1]["stats_json"])
        assert stats["code_index_deferred"] and stats["code_index_timeout_deferred"]
        assert prep._stats["code_index_files"] == 1
        # The next graph pass consumes only the failed file.
        stats["code_index_retry"] = True
        assert prep._step_code_index({**row, "stats_json": json.dumps(stats)})
        assert calls[-1] == calls[1]
        assert transitions[-1]["phase"] == "complete"
        assert prep._stats["code_index_files"] == 2
    else:
        assert transitions[-1]["phase"] == "deterministic"
