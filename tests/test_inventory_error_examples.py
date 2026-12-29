from pathlib import Path

from local_ai_hub.repo_tools import RepositoryTools


def test_inventory_read_failure_keeps_relative_example(tmp_path, monkeypatch):
    path = tmp_path / "module.py"
    path.write_text("value = 1", encoding="utf-8")
    tools = RepositoryTools({})
    monkeypatch.setattr(tools, "_root", lambda root: Path(root))
    monkeypatch.setattr(tools, "_iter_files_with_stat", lambda *a, **k: [(path, path.stat())])

    def fail_read(*args, **kwargs):
        raise OSError("private diagnostic")

    monkeypatch.setattr(tools, "_read_snapshot", fail_read)
    result = tools.file_inventory(str(tmp_path))
    assert not result["complete"]
    assert result["inventory_status"]["reasons"] == ["inventory_error"]
    assert result["inventory_status"]["examples"] == {"inventory_error": ["module.py"]}
    assert "private diagnostic" not in str(result)
