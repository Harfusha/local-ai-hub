import hashlib
import os
from types import SimpleNamespace

import pytest

from tools.knowledge_wheel_check import SUPPORT, _copy_candidate_input
from tools.release_check import candidate_identity


def test_staged_desktop_tests_include_their_command_helper():
    assert "tests/source_desktop_command.py" in SUPPORT


def test_staging_verifies_captured_content(tmp_path):
    source = tmp_path / "source.py"
    source.write_bytes(b"original")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    target = tmp_path / "stage" / "source.py"
    _copy_candidate_input(source, target, digest)
    assert target.read_bytes() == b"original"
    source.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed while staging"):
        _copy_candidate_input(source, target, digest)


def test_staging_rejects_unfingerprinted_inputs(tmp_path):
    source = tmp_path / "source.py"
    source.write_bytes(b"data")
    target = tmp_path / "stage" / "source.py"
    with pytest.raises(ValueError, match="not a regular fingerprinted file"):
        _copy_candidate_input(source, target, None)
    assert not target.exists()


def test_candidate_content_hashes_match_the_fingerprinted_bytes(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"candidate content")

    def git(command, **kwargs):
        args = command[3:]
        if args == ["rev-parse", "--show-toplevel"]:
            output = os.fsencode(tmp_path) + b"\n"
        elif args == ["rev-parse", "HEAD"]:
            output = b"a" * 40 + b"\n"
        elif args == ["ls-files", "--stage", "-z"]:
            output = b"100644 " + b"b" * 40 + b" 0\tsource.py\0"
        elif args == ["ls-files", "--others", "--exclude-standard", "-z"]:
            output = b""
        else:
            raise AssertionError(args)
        return SimpleNamespace(stdout=output)

    monkeypatch.setattr("tools.release_check.subprocess.run", git)
    plain = candidate_identity(tmp_path, include_file_fingerprints=True)
    bound = candidate_identity(tmp_path, include_file_fingerprints=True, include_content_hashes=True)
    assert plain["sha256"] == bound["sha256"]
    assert plain["file_fingerprints"] == bound["file_fingerprints"]
    assert bound["file_content_sha256"] == {"source.py": hashlib.sha256(source.read_bytes()).hexdigest()}
