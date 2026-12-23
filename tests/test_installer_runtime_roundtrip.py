"""Exercise the setup runtime transaction with real, isolated Python environments."""
import json
import os
import subprocess
import venv

from tools.setup import verify_installed_runtime
from tools.setup_runtime import SetupRuntimeTransaction


def test_runtime_update_rollback_reopens_previous_environment(tmp_path):
    install = tmp_path / "install"
    package = install / "src" / "local_ai_hub"
    package.mkdir(parents=True)

    def payload(version):
        source = package / "__init__.py"
        source.write_text(f'__version__ = "{version}"\n', encoding="utf-8")
        # Reproduce same-size edits within one filesystem timestamp tick.
        os.utime(source, (1_700_000_000, 1_700_000_000))
        (install / "pyproject.toml").write_text(
            f'[project]\nname = "local-ai-hub"\nversion = "{version}"\n', encoding="utf-8",
        )

    def create_runtime():
        environment = install / ".venv"
        venv.EnvBuilder(with_pip=False, symlinks=False).create(environment)
        python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        site = subprocess.run(
            [str(python), "-I", "-c", "import json,site; print(json.dumps(site.getsitepackages()))"],
            check=True, capture_output=True, text=True, timeout=30,
        )
        from pathlib import Path
        location = Path(json.loads(site.stdout)[0])
        location.mkdir(parents=True, exist_ok=True)
        (location / "hub-test-source.pth").write_text(str(install / "src") + "\n", encoding="utf-8")
        return python

    payload("1.0.0")
    python = create_runtime()
    verify_installed_runtime(python, install)
    subprocess.run([str(python), "-I", "-c", "import local_ai_hub"], check=True, timeout=30)
    transaction = SetupRuntimeTransaction(install, copy_reusable_runtime=False)
    transaction.prepare()
    payload("2.0.0")
    candidate = create_runtime()
    verify_installed_runtime(candidate, install)
    restored, _ = transaction.rollback()
    assert restored and transaction.failed.is_dir()
    # Payload rollback is coordinated separately from the runtime transaction.
    payload("1.0.0")
    verify_installed_runtime(python, install)
    assert transaction.cleanup()[0]
