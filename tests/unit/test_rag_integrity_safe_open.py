import os

import pytest

from local_ai_hub.preprocess_scheduler import PreprocessSchedulerMixin


def test_integrity_content_check_preserves_bom_and_empty_files(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "empty.txt").write_text(" \n\t", encoding="utf-16")
    (root / "source.txt").write_text("hello", encoding="utf-16")
    check = PreprocessSchedulerMixin._completed_rag_path_has_content
    assert not check(str(root), "empty.txt")
    assert check(str(root), "source.txt")


def test_integrity_content_check_fails_closed_when_open_is_rejected(tmp_path, monkeypatch):
    from local_ai_hub.rag import RAGStore

    root = tmp_path / "project"
    root.mkdir()
    (root / "source.txt").write_text("inside", encoding="utf-8")

    def reject_open(_root, _path):
        raise ValueError("unverified opened path")

    monkeypatch.setattr(RAGStore, "_safe_open_diagram", staticmethod(reject_open))
    with pytest.raises(ValueError, match="unverified opened path"):
        PreprocessSchedulerMixin._completed_rag_path_has_content(str(root), "source.txt")


def test_integrity_content_check_rejects_swap_after_lstat(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    target = root / "source.txt"
    target.write_text("inside", encoding="utf-8")
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_text("outside fixture", encoding="utf-8")
    link = tmp_path / "link-test"
    try:
        link.symlink_to(sentinel)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    link.unlink()
    original_lstat = os.lstat
    swapped = False

    def swap_after_lstat(path, *args, **kwargs):
        nonlocal swapped
        result = original_lstat(path, *args, **kwargs)
        if not swapped and os.fspath(path) == str(target):
            swapped = True
            target.unlink()
            target.symlink_to(sentinel)
        return result

    monkeypatch.setattr(os, "lstat", swap_after_lstat)
    with pytest.raises((OSError, ValueError)):
        PreprocessSchedulerMixin._completed_rag_path_has_content(str(root), "source.txt")
    assert swapped
