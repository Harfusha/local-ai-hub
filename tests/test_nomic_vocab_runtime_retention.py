import os
from types import SimpleNamespace

import pytest

from tests import test_nomic_vocab_runtime_identity as fixtures
from tools import nomic_vocab_runtime_identity as identity


fixture_identity = fixtures.fixture_identity
windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows retained file sharing")


def retained_paths(fixture):
    root = fixture["runtime_root"]
    return [fixture["manifest_path"], *sorted(root.iterdir()), fixture["model_path"]]


def assert_released(paths):
    for path in paths:
        moved = path.with_name(path.name + ".moved")
        path.rename(moved)
        moved.rename(path)


@windows_only
def test_retention_allows_read_denies_write_and_rename(fixture_identity):
    paths = retained_paths(fixture_identity)
    with identity.retain_runtime_identity(**fixture_identity) as result:
        assert result["files_retained"] == 5
        assert result["snapshot_only"] is False
        for path in paths:
            assert path.read_bytes()
            with pytest.raises(OSError):
                with path.open("r+b"):
                    pass
            with pytest.raises(OSError):
                path.rename(path.with_name(path.name + ".moved"))
    assert_released(paths)


@windows_only
def test_body_exception_releases_all_handles(fixture_identity):
    paths = retained_paths(fixture_identity)
    with pytest.raises(RuntimeError, match="body failure"):
        with identity.retain_runtime_identity(**fixture_identity):
            raise RuntimeError("body failure")
    assert_released(paths)


@windows_only
def test_partial_acquisition_failure_releases_prior_handles(fixture_identity):
    paths = retained_paths(fixture_identity)
    with fixture_identity["model_path"].open("r+b"):
        with pytest.raises((OSError, ValueError)):
            with identity.retain_runtime_identity(**fixture_identity):
                pytest.fail("writable model must not be retained")
        assert_released(paths[:-1])
    assert_released(paths)


@windows_only
def test_extra_runtime_file_on_exit_is_rejected(fixture_identity):
    paths = retained_paths(fixture_identity)
    extra = fixture_identity["runtime_root"] / "unexpected.dll"
    with pytest.raises(ValueError):
        with identity.retain_runtime_identity(**fixture_identity):
            extra.write_bytes(b"unexpected")
    assert_released(paths)


def test_non_windows_fails_closed(fixture_identity, monkeypatch):
    # Replace the module's OS reference without changing pathlib's global OS.
    monkeypatch.setattr(identity, "os", SimpleNamespace(name="posix"))
    with pytest.raises((OSError, ValueError, NotImplementedError)):
        with identity.retain_runtime_identity(**fixture_identity):
            pytest.fail("retention must require Windows")
