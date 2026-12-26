import subprocess

import pytest

from local_ai_hub.service_code_assist import validate_patch


def test_validate_deletion_and_header_like_content(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, capture_output=True)
    target = tmp_path / "file.txt"
    target.write_bytes(b"-- old heading\n")
    patch = "--- a/file.txt\n+++ /dev/null\n@@ -1 +0,0 @@\n--- old heading\n"
    result = validate_patch(None, {"root": str(tmp_path), "patch": patch})
    assert result["valid"] is True, result
    assert result["files_affected"] == ["file.txt"]
    assert target.read_bytes() == b"-- old heading\n"


@pytest.mark.parametrize("path", ["C:/outside.py", "a/../outside.py", "a/\x00bad.py"])
def test_validate_rejects_nonrelative_patch_paths(path):
    patch = f"--- {path}\n+++ b/file.py\n@@ -1 +1 @@\n-a\n+b\n"
    assert validate_patch(None, {"patch": patch})["syntax_valid"] is False


def test_validate_rejects_incomplete_hunk_without_workspace():
    patch = "--- a/file.py\n+++ b/file.py\n@@ -1,2 +1,2 @@\n-old\n+new\n"
    result = validate_patch(None, {"patch": patch})
    assert result["syntax_valid"] is False
    assert result["valid"] is False


def test_validate_rejects_unbounded_hunk_counts():
    patch = "--- a/file.py\n+++ b/file.py\n@@ -1," + "9" * 5000 + " +1 @@\n-a\n+b\n"
    assert validate_patch(None, {"patch": patch})["syntax_valid"] is False


def test_validate_checks_repository_scope_before_git(tmp_path, monkeypatch):
    from types import SimpleNamespace

    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    service = SimpleNamespace(config={"security": {"allowed_roots": [str(allowed)]}})
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected Git invocation"))
    patch = "--- a/file.py\n+++ b/file.py\n@@ -1 +1 @@\n-old\n+new\n"
    denied = validate_patch(service, {"root": str(outside), "patch": patch})
    assert denied["error_code"] == "root_not_allowed"
    assert denied["operation_not_started"] is True
    assert validate_patch(service, {"patch": patch})["valid"] is True
