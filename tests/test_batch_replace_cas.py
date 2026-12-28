from __future__ import annotations

import hashlib
from pathlib import Path
import pytest
from local_ai_hub.deterministic import DeterministicEngine


def test_batch_replace_cas_success(tmp_path: Path):
    target = tmp_path / "code.py"
    target.write_text("def hello():\n    return 'old'\n", encoding="utf-8")
    original_sha = hashlib.sha256(target.read_bytes()).hexdigest()

    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    res = engine.batch_replace(
        str(tmp_path),
        [{"path": "code.py", "old": "return 'old'", "new": "return 'new'", "expected_sha256": original_sha}],
    )
    assert res["success"] is True, f"Failed: {res}"
    assert res["applied"] is True
    assert "code.py" in res["sha256"]
    assert target.read_text(encoding="utf-8") == "def hello():\n    return 'new'\n"


def test_batch_replace_cas_conflict(tmp_path: Path):
    target = tmp_path / "code.py"
    target.write_text("def hello():\n    return 'old'\n", encoding="utf-8")
    wrong_sha = "0" * 64

    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    res = engine.batch_replace(
        str(tmp_path),
        [{"path": "code.py", "old": "return 'old'", "new": "return 'new'", "expected_sha256": wrong_sha}],
    )
    assert res["success"] is False
    assert res["conflict"] is True
    assert "CAS conflict" in res["error"]
    assert target.read_text(encoding="utf-8") == "def hello():\n    return 'old'\n"


@pytest.mark.parametrize("change_first", [False, True])
def test_batch_replace_preserves_concurrent_edits_without_manual_hash(tmp_path, monkeypatch, change_first):
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    first.write_bytes(b"old first")
    second.write_bytes(b"old second")
    write_bytes = Path.write_bytes

    def concurrent_write(path, data):
        result = write_bytes(path, data)
        if path == first and data == b"new first":
            write_bytes(second, b"other second")
            if change_first:
                write_bytes(first, b"other first")
        return result

    monkeypatch.setattr(Path, "write_bytes", concurrent_write)
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    result = engine.batch_replace(str(tmp_path), [
        {"path": "first.txt", "old": "old first", "new": "new first"},
        {"path": "second.txt", "old": "old second", "new": "new second"},
    ])
    assert result["success"] is False and result["conflict"] is True
    assert second.read_bytes() == b"other second"
    assert first.read_bytes() == (b"other first" if change_first else b"old first")
    assert result["rollback_unconfirmed"] == (["first.txt"] if change_first else [])


def test_batch_replace_preserves_mixed_line_endings_and_reports_byte_digest(tmp_path):
    target = tmp_path / "mixed.txt"
    target.write_bytes(b"first\r\nold\nlast\r\n")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    result = engine.batch_replace(str(tmp_path), [
        {"path": "mixed.txt", "old": "old\nlast", "new": "new\nlast", "expected_sha256": digest},
        {"path": "mixed.txt", "old": "first", "new": "start"},
    ])
    assert result["success"] is True
    assert target.read_bytes() == b"start\r\nnew\r\nlast\r\n"
    assert result["sha256"]["mixed.txt"] == hashlib.sha256(target.read_bytes()).hexdigest()


def test_batch_replace_returns_typed_4xx_status_codes(tmp_path: Path):
    import subprocess

    target = tmp_path / "sample.py"
    target.write_text("alpha = 1\nbeta = 1\n", encoding="utf-8")
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})

    missing_file = engine.batch_replace(
        str(tmp_path), [{"path": "missing.py", "old": "a", "new": "b"}],
    )
    assert missing_file["status_code"] == 404
    assert missing_file["error_code"] == "batch_replace_file_not_found"
    assert missing_file["terminal"] is True and missing_file["retryable"] is False

    outside = engine.batch_replace(
        str(tmp_path), [{"path": "../outside.py", "old": "a", "new": "b"}],
    )
    assert outside["status_code"] == 400
    assert outside["error_code"] == "batch_replace_path_outside_root"

    missing_target = engine.batch_replace(
        str(tmp_path), [{"path": "sample.py", "old": "gamma = 9", "new": "gamma = 10"}],
    )
    assert missing_target["status_code"] == 409
    assert missing_target["error_code"] == "batch_replace_target_missing"

    ambiguous = engine.batch_replace(
        str(tmp_path), [{"path": "sample.py", "old": "= 1", "new": "= 2"}],
    )
    assert ambiguous["status_code"] == 422
    assert ambiguous["error_code"] == "batch_replace_target_ambiguous"

    syntax_err = engine.batch_replace(
        str(tmp_path), [{"path": "sample.py", "old": "alpha = 1", "new": "def broken(:"}],
    )
    assert syntax_err["status_code"] == 422
    assert syntax_err["error_code"] == "batch_replace_syntax_error"

    cas_conflict = engine.batch_replace(
        str(tmp_path), [{"path": "sample.py", "old": "alpha = 1", "new": "alpha = 2", "expected_sha256": "0" * 64}],
    )
    assert cas_conflict["status_code"] == 409
    assert cas_conflict["error_code"] == "batch_replace_cas_conflict"

    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "--", "sample.py"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "init"], check=True)
    target.write_text("alpha = 99\nbeta = 1\n", encoding="utf-8")
    dirty_conflict = engine.batch_replace(
        str(tmp_path), [{"path": "sample.py", "old": "alpha = 99", "new": "alpha = 100"}],
    )
    assert dirty_conflict["status_code"] == 409
    assert dirty_conflict["error_code"] == "batch_replace_dirty_hunk_conflict"
    assert dirty_conflict["terminal"] is True and dirty_conflict["retryable"] is False
