import hashlib

import pytest

from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


def test_hash_uses_verified_handle_and_rejects_unverified_open(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"source text\n")
    tools = RepositoryTools({"server": {"state_dir": str(tmp_path / "state")}})
    assert tools._hash_file_only(source) == hashlib.sha256(source.read_bytes()).hexdigest()
    tools.invalidate_snapshot(source)

    def reject_open(_root, _path):
        raise ValueError("unverified path")

    monkeypatch.setattr(RAGStore, "_safe_open_diagram", staticmethod(reject_open))
    with pytest.raises(OSError, match="could not be verified"):
        tools._hash_file_only(source)


def test_hash_rejects_symlink_swap_before_open(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_text("inside", encoding="utf-8")
    sentinel = tmp_path / "sentinel"
    sentinel.write_text("outside fixture", encoding="utf-8")
    link = tmp_path / "link-test"
    try:
        link.symlink_to(sentinel)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    link.unlink()
    original_open = RAGStore._safe_open_diagram

    def swap_then_open(root, path):
        source.unlink()
        source.symlink_to(sentinel)
        return original_open(root, path)

    monkeypatch.setattr(RAGStore, "_safe_open_diagram", staticmethod(swap_then_open))
    tools = RepositoryTools({"server": {"state_dir": str(tmp_path / "state")}})
    with pytest.raises(OSError):
        tools._hash_file_only(source)
