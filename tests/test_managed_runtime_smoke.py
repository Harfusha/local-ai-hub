"""Exercise a disposable managed Hub without model services or shared state."""
import json
import os
from pathlib import Path
import shutil
import site
import socket
import subprocess
import sys
import sysconfig
import time
import tomllib
import venv
from urllib.error import URLError
from urllib.request import urlopen

import psutil
import pytest

from local_ai_hub.install_identity import read_install_identity, state_directory_lease, transfer_state_owner
from local_ai_hub.state_lifecycle import ensure_state_version
from tools.install_ownership import write_install_manifest
from tools.state_migrations import restore_state_backup, run_state_migrations
from tools.setup_runtime import SetupRuntimeTransaction
from tools.update_transaction import replace_install_payload
from tests.runtime_wheel_support import build_candidate_wheel


@pytest.mark.parametrize("installed_wheel", [False, pytest.param(True, marks=[pytest.mark.slow, pytest.mark.integration])])
def test_managed_restart_rejects_stale_same_version_source(tmp_path, installed_wheel):
    from tools.setup import verify_service_ready

    root = Path(__file__).resolve().parents[1]
    install = tmp_path / "install"
    state = tmp_path / "state"
    (install / "tools").mkdir(parents=True)
    (install / "skills").mkdir()
    (install / "plugins").mkdir()
    shutil.copytree(root / "src" / "local_ai_hub", install / "src" / "local_ai_hub",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("defaults.toml", "pyproject.toml"):
        shutil.copy2(root / name, install / name)
    shutil.copy2(root / "tools" / "service_entry.py", install / "tools" / "service_entry.py")
    service_python = Path(sys.executable)
    wheel_builds = 0
    dependency_paths = [sysconfig.get_path("purelib")]
    user_site = site.getusersitepackages()
    if user_site in sys.path and Path(user_site).is_dir():
        dependency_paths.append(user_site)
    def create_runtime():
        nonlocal service_python, purelib
        venv.EnvBuilder(with_pip=True).create(install / ".venv")
        service_python = install / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        purelib = subprocess.check_output(
            [str(service_python), "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
            text=True, timeout=30,
        ).strip()
        # Reuse development dependencies without changing the host environment.
        (Path(purelib) / "fixture-dependencies.pth").write_text(
            "\n".join(dict.fromkeys(dependency_paths)) + "\n", encoding="utf-8",
        )

    purelib = ""
    if installed_wheel:
        create_runtime()

    def install_wheel(*, fresh=False):
        nonlocal wheel_builds
        if not installed_wheel:
            return
        wheel_builds += 1
        wheel = build_candidate_wheel(install, root, tmp_path / f"wheel-build-{wheel_builds}")
        result = subprocess.run(
            [str(service_python), "-I", "-m", "pip", "--disable-pip-version-check", "install",
             "--no-index", "--no-deps", "--no-compile",
             "--ignore-installed" if wheel_builds == 1 or fresh else "--force-reinstall", str(wheel)],
            capture_output=True, text=True, timeout=120,
        )
        assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]
        probe = subprocess.run(
            [str(service_python), "-I", "-c",
             "import runpy,sys; from pathlib import Path; "
             "m=runpy.run_path(sys.argv[1]); "
             "assert m['_service_source'](Path(sys.argv[2])) == Path(sys.argv[3]).resolve()",
             str(install / "tools/service_entry.py"), str(install), purelib],
            capture_output=True, text=True, timeout=30,
        )
        assert probe.returncode == 0, probe.stdout + probe.stderr

    install_wheel()
    write_install_manifest(install)
    with state_directory_lease(state) as lease:
        ensure_state_version(state)
        transfer_state_owner(lease, expected_owner=None, new_owner=read_install_identity(install))

    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    config = install / "config.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n"
        f"[server]\nbind = \"127.0.0.1\"\nport = {port}\nstate_dir = {json.dumps(str(state))}\n"
        "[headless]\nmanage_ollama = false\n"
        "[mcp_http]\nenabled = false\n[ollama]\nenabled = false\n"
        "[llama_cpp]\nmode = \"off\"\n[preprocessing]\nenabled = false\n"
        "[rag]\nenabled = false\n[laya]\nenabled = false\n[telemetry]\nmode = \"off\"\n",
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("LOCAL_AI_")}
    source_paths = [str(install / "src")] + ([] if installed_wheel else dependency_paths)
    env.update(LOCAL_AI_CONFIG=str(config), PYTHONPATH=os.pathsep.join(source_paths), PYTHONNOUSERSITE="1",
               PYTHONDONTWRITEBYTECODE="1", HOME=str(tmp_path), USERPROFILE=str(tmp_path),
               APPDATA=str(tmp_path / "appdata"), LOCALAPPDATA=str(tmp_path / "localappdata"))
    log_path = tmp_path / "service-output.log"

    def start():
        with log_path.open("ab") as log:
            process = subprocess.Popen([str(service_python), "-B", str(install / "tools" / "service_entry.py")],
                                       cwd=install, env=env, stdout=log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 90
        try:
            while time.monotonic() < deadline and process.poll() is None:
                error_log = state / "logs" / "hub_stderr.log"
                if error_log.exists():
                    with error_log.open("rb") as stream:
                        stream.seek(max(0, error_log.stat().st_size - 4000))
                        error = stream.read(4000).decode("utf-8", errors="replace")
                    if "Traceback (most recent call last)" in error:
                        pytest.fail("isolated Hub startup failed: " + error)
                try:
                    with urlopen(f"http://127.0.0.1:{port}/ready", timeout=1) as response:
                        ready = json.load(response)
                    if ready.get("ready"):
                        return process, ready
                except (OSError, URLError, ValueError):
                    pass
                time.sleep(0.25)
        except BaseException:
            stop(process)
            raise
        stop(process)
        pytest.fail("isolated Hub did not start: " + log_path.read_text(encoding="utf-8", errors="replace")[-2000:])

    def stop(process):
        (state / "service.disabled").touch()
        try:
            process.wait(timeout=25)
        except subprocess.TimeoutExpired:
            parent = psutil.Process(process.pid)
            children = parent.children(recursive=True)
            for child in reversed(children):
                child.kill()
            process.kill()
            process.wait(timeout=10)

    process, ready = start()
    try:
        assert ready["runtime_source_sha256"]
        verify_service_ready(install)
        changed = install / "src" / "local_ai_hub" / "__init__.py"
        original = changed.read_bytes()
        with changed.open("ab") as stream:
            stream.write(b"\n# isolated candidate change\n")
        with pytest.raises(RuntimeError, match="readiness"):
            verify_service_ready(install)
    finally:
        stop(process)
    changed.write_bytes(original)
    candidate = tmp_path / "candidate"
    for name in ("src", "tools", "skills", "plugins"):
        shutil.copytree(install / name, candidate / name)
    for name in ("defaults.toml", "pyproject.toml"):
        shutil.copy2(install / name, candidate / name)
    candidate_source = candidate / "src" / "local_ai_hub" / "__init__.py"
    with candidate_source.open("ab") as stream:
        stream.write(b"\n# isolated candidate change\n")
    files = ("defaults.toml", "pyproject.toml")
    applied, detail = replace_install_payload(candidate, install, config, files)
    assert applied, detail
    install_wheel()
    (state / "service.disabled").unlink()
    process, restarted = start()
    try:
        assert restarted["runtime_source_sha256"] != ready["runtime_source_sha256"]
        verify_service_ready(install)
    finally:
        stop(process)
    candidate_source.write_bytes(original)
    sentinel = state / "smoke-sentinel.txt"
    sentinel.write_text("before activation", encoding="utf-8")
    backups = []

    def failed_activation():
        with state_directory_lease(state) as lease:
            result = run_state_migrations(state, backup_current=True, create_backup=True, lease=lease)
        backups.extend(result["backups"])
        assert backups
        sentinel.write_text("failed candidate state", encoding="utf-8")
        return False, "injected activation failure"

    def restore_state():
        with state_directory_lease(state) as lease:
            restore_state_backup(state, Path(backups[0]), lease=lease)
        return True, "state restored"

    applied, detail = replace_install_payload(
        candidate, install, config, files, after_swap=failed_activation, before_rollback=restore_state,
    )
    assert not applied and "injected activation failure" in detail
    assert sentinel.read_text(encoding="utf-8") == "before activation"
    from local_ai_hub.runtime_source_identity import package_source_fingerprint
    assert package_source_fingerprint(install / "src" / "local_ai_hub") == restarted["runtime_source_sha256"]
    applied, detail = replace_install_payload(candidate, install, config, files)
    assert applied, detail
    install_wheel()
    (state / "service.disabled").unlink()
    process, restored = start()
    try:
        assert restored["runtime_source_sha256"] == ready["runtime_source_sha256"]
        verify_service_ready(install)
    finally:
        stop(process)

    if installed_wheel:
        # Exercise the actual runtime transaction with two distinct wheel
        # versions. The failed candidate runs before the old venv is restored.
        original_version = tomllib.loads((install / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        candidate_version = original_version + "+upgradefixture"
        project_file = candidate / "pyproject.toml"
        project_text = project_file.read_text(encoding="utf-8")
        version_line = f'version = "{original_version}"'
        assert project_text.count(version_line) == 1
        project_file.write_text(project_text.replace(version_line, f'version = "{candidate_version}"', 1),
                                encoding="utf-8")
        old_version = original_version.encode()
        assert old_version in original
        candidate_source.write_bytes(original.replace(old_version, candidate_version.encode(), 1))

        def installed_version():
            return subprocess.check_output(
                [str(service_python), "-I", "-c",
                 "from importlib.metadata import version; print(version('local-ai-hub'))"],
                text=True, timeout=30,
            ).strip()

        assert installed_version() == original_version
        runtime = SetupRuntimeTransaction(install, copy_reusable_runtime=False)
        runtime.prepare()

        def activate_versioned_candidate():
            create_runtime()
            install_wheel(fresh=True)
            assert installed_version() == candidate_version
            (state / "service.disabled").unlink()
            child, candidate_ready = start()
            try:
                verify_service_ready(install)
                assert candidate_ready["runtime_source_sha256"] != ready["runtime_source_sha256"]
            finally:
                stop(child)
            return False, "injected versioned activation failure"

        try:
            applied, detail = replace_install_payload(
                candidate, install, config, files,
                after_swap=activate_versioned_candidate, before_rollback=runtime.rollback,
            )
            assert not applied and "injected versioned activation failure" in detail
            assert installed_version() == original_version
            assert sentinel.read_text(encoding="utf-8") == "before activation"
            (state / "service.disabled").unlink()
            child, previous_ready = start()
            try:
                assert previous_ready["runtime_source_sha256"] == ready["runtime_source_sha256"]
                verify_service_ready(install)
            finally:
                stop(child)
        finally:
            restored_runtime, reason = runtime.rollback()
            assert restored_runtime, reason
            cleaned, reason = runtime.cleanup()
            assert cleaned, reason


def test_legacy_state_migration_and_verified_restore(tmp_path):
    from contextlib import closing
    import sqlite3

    from local_ai_hub.state_lifecycle import CURRENT_STATE_VERSION, read_state_version
    from tests.test_state_migration_registry import _state_with_v6_agent_schema

    state = tmp_path / "legacy-state"
    _state_with_v6_agent_schema(state)
    def database_contents():
        uri = (state / "agent_state.sqlite").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            return (list(connection.iterdump()), connection.execute("PRAGMA user_version").fetchone(),
                    connection.execute("PRAGMA integrity_check").fetchone())

    original = database_contents()
    with state_directory_lease(state) as lease:
        migrated = run_state_migrations(state, create_backup=True, lease=lease)
        assert read_state_version(state) == CURRENT_STATE_VERSION
        assert migrated["backups"]
        restore_state_backup(state, Path(migrated["backups"][0]), lease=lease)
    assert read_state_version(state) == 6
    assert database_contents() == original
