"""Setup and runtime must agree when Windows TEMP uses an 8.3 alias."""
from pathlib import Path
import os

import pytest

from local_ai_hub.install_identity import read_install_identity
from tools import install_ownership


@pytest.mark.skipif(os.name != "nt", reason="Windows 8.3 path expansion")
def test_setup_manifest_and_runtime_agree_on_short_temp_root(tmp_path, monkeypatch):
    actual = (tmp_path / "Runner Account" / "Local AI Hub").resolve()
    actual.mkdir(parents=True)
    requested = tmp_path / "RUNNER~1" / "Local AI Hub"
    other = tmp_path / "Other"
    other.mkdir()
    original_resolve, original_stat = Path.resolve, Path.stat

    # Simulate the filesystem alias without requiring 8.3 creation on this volume.
    def resolve(path, *args, **kwargs):
        return original_resolve(actual if path == requested else path, *args, **kwargs)

    def stat(path, *args, **kwargs):
        return original_stat(actual if path == requested else path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    monkeypatch.setattr(Path, "stat", stat)
    assert install_ownership._canonical(requested) == actual
    install_ownership.write_install_manifest(requested)
    owner = read_install_identity(actual)
    assert owner.install_root == actual
    assert install_ownership.read_install_manifest(requested)["install_id"] == owner.install_id
    install_ownership.write_install_manifest(requested)
    assert read_install_identity(actual) == owner
    assert install_ownership._canonical(requested / "pending" / "asset") == actual / "pending" / "asset"
    with monkeypatch.context() as patch:
        original_check = install_ownership._is_link_or_reparse
        patch.setattr(install_ownership, "_is_link_or_reparse",
                      lambda path: path == requested.parent or original_check(path))
        with pytest.raises(ValueError, match="reparse point"):
            install_ownership.write_install_manifest(requested)

    monkeypatch.setattr(Path, "resolve", lambda path, **kw: other if path == requested else original_resolve(path, **kw))
    with pytest.raises(ValueError, match="identity"):
        install_ownership.write_install_manifest(requested)
    assert read_install_identity(actual) == owner


@pytest.mark.skipif(os.name != "nt", reason="Windows 8.3 path expansion")
def test_native_short_name_setup_install_and_repair(tmp_path):
    import ctypes

    parent = tmp_path / "Runner Account With Spaces"
    parent.mkdir()
    buffer = ctypes.create_unicode_buffer(32768)
    count = ctypes.windll.kernel32.GetShortPathNameW(str(parent), buffer, len(buffer))
    assert 0 < count < len(buffer)
    short = Path(buffer.value)
    if short == parent.resolve():
        pytest.skip("volume does not assign short names")
    requested = short / "Local AI Hub"
    requested.mkdir()
    actual = (parent / "Local AI Hub").resolve(strict=True)
    install_ownership.write_install_manifest(requested)
    first = read_install_identity(requested)
    assert first.install_root == actual
    install_ownership.write_install_manifest(actual)
    assert read_install_identity(requested) == first
    assert install_ownership.read_install_manifest(requested)["install_id"] == first.install_id
