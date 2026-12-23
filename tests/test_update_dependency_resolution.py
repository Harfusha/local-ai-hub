import hashlib
from pathlib import Path
import subprocess
import sys
import venv
import zipfile

import pytest

from tools import update_install


def _wheel(directory, name, version, *, requires=(), files=None):
    normalized = name.replace("-", "_")
    info = f"{normalized}-{version}.dist-info"
    wheel = directory / f"{normalized}-{version}-py3-none-any.whl"
    metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
    metadata += "".join(f"Requires-Dist: {requirement}\n" for requirement in requires)
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(f"{info}/METADATA", metadata + "\n")
        archive.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nGenerator: fixture\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        archive.writestr(f"{info}/RECORD", "")
        for path, content in (files or {}).items():
            archive.writestr(path, content)
    return wheel


def test_hashed_bootstrap_and_application_dependencies_resolve_offline(tmp_path, monkeypatch):
    available = tmp_path / "available"
    available.mkdir()
    bootstrap = _wheel(available, "fixture-bootstrap", "1.0")
    _wheel(available, "fixture-dependency", "1.0")
    application = _wheel(
        available, "fixture-app", "1.0", requires=("fixture-dependency>=1.0",),
        files={"local_ai_hub/__init__.py": "",
               "local_ai_hub/__main__.py": "print('Local AI Hub 1.0')\n"},
    )
    requirements = tmp_path / "bootstrap.txt"
    digest = hashlib.sha256(bootstrap.read_bytes()).hexdigest()
    requirements.write_text(f"fixture-bootstrap==1.0 --hash=sha256:{digest}\n", encoding="utf-8")
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()

    def run(command, *, timeout, capture=False):
        if "download" in command:
            command = [*command, "--no-index", "--find-links", str(available)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        assert result.returncode == 0, result.stdout + result.stderr
        return result

    monkeypatch.setattr(update_install, "run", run)
    update_install.prepare_dependencies(Path(sys.executable), requirements, application, wheelhouse)
    environment = tmp_path / "venv"
    venv.EnvBuilder(with_pip=True).create(environment)
    python = environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    update_install.install_runtime(python, requirements, application, wheelhouse, "1.0")
    assert len(list(wheelhouse.glob("*.whl"))) == 3


def test_bootstrap_hash_mismatch_stops_before_application_resolution(tmp_path, monkeypatch):
    available = tmp_path / "available"
    available.mkdir()
    _wheel(available, "fixture-bootstrap", "1.0")
    application = _wheel(available, "fixture-app", "1.0")
    requirements = tmp_path / "bootstrap.txt"
    requirements.write_text("fixture-bootstrap==1.0 --hash=sha256:" + "0" * 64 + "\n", encoding="utf-8")
    calls = []

    def run(command, *, timeout):
        calls.append(command)
        return subprocess.run([*command, "--no-index", "--find-links", str(available)],
                              capture_output=True, text=True, timeout=timeout, check=True)

    monkeypatch.setattr(update_install, "run", run)
    with pytest.raises(subprocess.CalledProcessError) as error:
        update_install.prepare_dependencies(Path(sys.executable), requirements, application, tmp_path / "out")
    assert "HASH" in error.value.stderr.upper()
    assert len(calls) == 1
