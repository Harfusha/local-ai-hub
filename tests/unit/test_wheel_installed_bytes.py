import hashlib
import zipfile

import pytest

from tools.wheel_smoke import SmokeError, _verify_wheel_contents


def _wheel(tmp_path, extra=None):
    wheel = tmp_path / "local_ai_hub-1.0-py3-none-any.whl"
    site = tmp_path / "site"
    package = site / "local_ai_hub"
    package.mkdir(parents=True)
    (package / "__init__.py").write_bytes(b"version = 1\n")
    (package / "module.py").write_bytes(b"value = 2\n")
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("local_ai_hub/__init__.py", b"version = 1\n")
        archive.writestr("local_ai_hub/module.py", b"value = 2\n")
        if extra:
            archive.writestr(extra, b"unexpected")
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    return wheel, site, digest


def test_installed_package_must_match_archive(tmp_path):
    wheel, site, digest = _wheel(tmp_path)
    assert _verify_wheel_contents(wheel.as_uri(), digest, site) == 2
    (site / "local_ai_hub" / "module.py").write_bytes(b"value = 3\n")
    with pytest.raises(SmokeError, match="differs from wheel"):
        _verify_wheel_contents(wheel.as_uri(), digest, site)


def test_changed_wheel_and_missing_installed_files_are_rejected(tmp_path):
    wheel, site, digest = _wheel(tmp_path)
    with pytest.raises(SmokeError, match="wheel bytes differ"):
        _verify_wheel_contents(wheel.as_uri(), "0" * 64, site)
    (site / "local_ai_hub" / "module.py").unlink()
    with pytest.raises(SmokeError, match="missing or outside"):
        _verify_wheel_contents(wheel.as_uri(), digest, site)


def test_archive_path_traversal_is_rejected(tmp_path):
    wheel, site, digest = _wheel(tmp_path, "local_ai_hub/../escape.py")
    with pytest.raises(SmokeError, match="invalid package path"):
        _verify_wheel_contents(wheel.as_uri(), digest, site)
