from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

from local_ai_hub.operational_mode import set_operational_mode


def _copy_test_configuration(destination: Path) -> None:
    source = Path(__file__).parent
    shutil.copyfile(source / "conftest.py", destination / "conftest.py")
    package = destination / "tests"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    shutil.copyfile(source / "offline_support.py", package / "offline_support.py")


def test_critical_selection_ignores_parent_directory_name(tmp_path: Path) -> None:
    child_dir = tmp_path / "critical-host"
    child_dir.mkdir()
    _copy_test_configuration(child_dir)
    (child_dir / "test_probe.py").write_text(
        "def test_security_probe(): pass\ndef test_plain_probe(): pass\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", "critical",
         "--rootdir", str(child_dir), "--confcutdir", str(child_dir)],
        cwd=child_dir,
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "test_probe.py::test_security_probe" in result.stdout
    assert "test_probe.py::test_plain_probe" not in result.stdout


def test_pytest_collection_ignores_inherited_operator_gaming(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    operator_state = tmp_path / "operator-state"
    operator_config = tmp_path / "operator.toml"
    operator_config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n\n"
        "[server]\n"
        'bind = "127.0.0.1"\n'
        "port = 11435\n"
        "state_dir = " + json.dumps(operator_state.as_posix()) + "\n",
        encoding="utf-8",
    )
    set_operational_mode(operator_state, "gaming")
    operator_config_bytes = operator_config.read_bytes()
    operator_state_path = operator_state / "operational_mode.json"
    operator_state_bytes = operator_state_path.read_bytes()
    parent_config = ("LOCAL_AI_CONFIG" in os.environ, os.environ.get("LOCAL_AI_CONFIG"))

    child_dir = tmp_path / "isolated-pytest"
    child_dir.mkdir()
    _copy_test_configuration(child_dir)
    (child_dir / "test_probe.py").write_text(
        textwrap.dedent(
            '''
            import json
            import os
            import tempfile
            from pathlib import Path

            from local_ai_hub import mcp_server
            from local_ai_hub.config import load_config
            from local_ai_hub.operational_mode import load_operational_mode, set_operational_mode

            _DEFAULT_CONFIG_ENV = os.environ["LOCAL_AI_CONFIG"]
            _DEFAULT = load_config()
            _DEFAULT_STATE = Path(_DEFAULT["server"]["state_dir"]).resolve()
            _OPERATOR_CONFIG = Path(os.environ["LOCAL_AI_OPERATOR_CONFIG"]).resolve()
            _OPERATOR_STATE = Path(os.environ["LOCAL_AI_OPERATOR_STATE"]).resolve()

            def test_collection_loaded_private_active_mcp_config():
                assert Path(_DEFAULT["_config_path"]).resolve() == Path(os.environ["LOCAL_AI_CONFIG"]).resolve()
                assert Path(_DEFAULT["_config_path"]).resolve() != _OPERATOR_CONFIG
                assert Path(_DEFAULT["_config_path"]).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
                assert _DEFAULT_STATE.is_relative_to(Path(_DEFAULT["_config_path"]).resolve().parent)
                assert _DEFAULT_STATE != _OPERATOR_STATE
                assert _DEFAULT["server"]["port"] != 11435
                assert _DEFAULT["server"]["bind"] == "127.0.0.1"
                assert _DEFAULT["server"]["auto_start_ollama"] is False
                assert load_operational_mode(_OPERATOR_STATE).mode == "gaming"
                assert load_operational_mode(_DEFAULT_STATE).mode == "active"
                assert Path(mcp_server.CFG["server"]["state_dir"]).resolve() == _DEFAULT_STATE
                assert mcp_server._operational_mode_rejection("run") is None

            def test_cli_override_can_change_the_current_process_config(tmp_path, monkeypatch):
                import sys
                from tools import hubctl

                explicit_config = tmp_path / "offline-cli.toml"
                monkeypatch.setattr(hubctl, "status", lambda *_args: {"running": False})
                monkeypatch.setattr(hubctl, "load_config", lambda _path: {})
                monkeypatch.setattr(hubctl, "_activity_mode_request", lambda **_kwargs: {
                    "success": False, "error": "offline",
                })
                monkeypatch.setattr(sys, "argv", [
                    "hubctl.py", "status", "--config", str(explicit_config),
                ])

                assert hubctl.main() == 0
                assert os.environ["LOCAL_AI_CONFIG"] == str(explicit_config)

            def test_next_test_keeps_the_original_config_after_cli_override():
                assert os.environ["LOCAL_AI_CONFIG"] == _DEFAULT_CONFIG_ENV
                assert load_config()["_config_path"] == _DEFAULT["_config_path"]

            def test_explicit_gaming_config_still_blocks(tmp_path, monkeypatch):
                state_dir = tmp_path / "intentional-gaming-state"
                config_path = tmp_path / "intentional-gaming.toml"
                config_path.write_text(
                    chr(10).join(
                        [
                            "[local_ai_hub]",
                            "config_schema_version = 1",
                            "",
                            "[server]",
                            'bind = "127.0.0.1"',
                            f"port = {_DEFAULT['server']['port']}",
                            "auto_start_ollama = false",
                            "state_dir = " + json.dumps(state_dir.as_posix()),
                        ]
                    )
                    + chr(10),
                    encoding="utf-8",
                )
                set_operational_mode(state_dir, "gaming")
                monkeypatch.setenv("LOCAL_AI_CONFIG", str(config_path))
                explicit = load_config()
                monkeypatch.setattr(mcp_server, "CFG", explicit)
                assert Path(explicit["server"]["state_dir"]).resolve() == state_dir.resolve()
                rejection = mcp_server._operational_mode_rejection("run")
                assert rejection["error_code"] == "operational_mode_blocked"
                assert rejection["retryable"] is True
            '''
        ),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["LOCAL_AI_CONFIG"] = str(operator_config)
    env["LOCAL_AI_OPERATOR_CONFIG"] = str(operator_config)
    env["LOCAL_AI_OPERATOR_STATE"] = str(operator_state)
    search_path = [str(root / "src"), str(root)]
    if env.get("PYTHONPATH"):
        search_path.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(search_path)
    runner = textwrap.dedent(
        """
        import os
        import sys
        import pytest

        before = ("LOCAL_AI_CONFIG" in os.environ, os.environ.get("LOCAL_AI_CONFIG"))
        assert before[0] and before[1] == sys.argv[-2]
        child_dir = sys.argv[-1]
        result = pytest.main([
            "-q", "--confcutdir", child_dir, "--rootdir", child_dir, child_dir,
        ])
        after = ("LOCAL_AI_CONFIG" in os.environ, os.environ.get("LOCAL_AI_CONFIG"))
        if after != before:
            raise SystemExit("pytest_unconfigure did not restore LOCAL_AI_CONFIG")
        raise SystemExit(int(result))
        """
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            runner,
            str(operator_config),
            str(child_dir),
        ],
        cwd=child_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )

    assert ("LOCAL_AI_CONFIG" in os.environ, os.environ.get("LOCAL_AI_CONFIG")) == parent_config
    assert operator_config.read_bytes() == operator_config_bytes
    assert operator_state_path.read_bytes() == operator_state_bytes
    assert result.returncode == 0, result.stdout + "\n" + result.stderr
    assert "4 passed" in result.stdout


def test_test_result_cache_invalidation_and_guards(tmp_path: Path) -> None:
    """LAH-037: Verify test result cache opt-in, strict invalidation, and CI/env guards."""
    root = Path(__file__).resolve().parents[1]
    child_dir = tmp_path / "cache-test-root"
    child_dir.mkdir()
    tests_dir = child_dir / "tests"
    tests_dir.mkdir()
    src_dir = child_dir / "src" / "local_ai_hub"
    src_dir.mkdir(parents=True)

    # Copy real conftest.py
    shutil.copyfile(root / "tests" / "conftest.py", tests_dir / "conftest.py")
    shutil.copyfile(root / "tests" / "offline_support.py", tests_dir / "offline_support.py")
    (tests_dir / "__init__.py").write_text("", encoding="utf-8")
    (child_dir / "pyproject.toml").write_text("[project]\nname='test'\nversion='1.0'\n", encoding="utf-8")
    fixture_dir = tests_dir / "fixtures"
    fixture_dir.mkdir()
    fixture_file = fixture_dir / "expected.txt"
    fixture_file.write_text("10", encoding="utf-8")
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    (src_dir / "shared_feature.py").write_text("VALUE = 10\n", encoding="utf-8")

    test_file = tests_dir / "test_feature.py"
    test_file.write_text(
        textwrap.dedent("""
            from local_ai_hub.shared_feature import VALUE
            from pathlib import Path
            def test_val():
                assert VALUE == 10
                assert Path(__file__).with_name('fixtures').joinpath('expected.txt').read_text() == '10'
        """),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env.pop("CI", None)
    env.pop("NO_TEST_CACHE", None)
    env.pop("RUN_ALL_TESTS", None)
    env.pop("RUN_FULL_SUITE", None)
    env.pop("COVERAGE_FILE", None)
    env["PYTHONPATH"] = str(child_dir / "src")

    def run_pytest(*args: str, extra_env: dict[str, str] | None = None) -> tuple[int, str]:
        run_env = env.copy()
        if extra_env:
            run_env.update(extra_env)
        p = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "--rootdir", str(child_dir), str(test_file), *args],
            cwd=child_dir,
            env=run_env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return p.returncode, p.stdout + "\n" + p.stderr

    # 1. First run with --test-result-cache -> runs test and passes (1 passed)
    code1, out1 = run_pytest("--test-result-cache")
    assert code1 == 0, out1
    assert "1 passed" in out1

    # 2. Second run without file change -> deselected, cached
    code2, out2 = run_pytest("--test-result-cache")
    assert code2 == 0, out2
    assert "1 deselected" in out2

    # 3. Guard: NO_TEST_CACHE=1 disables cache -> test runs fresh
    code3, out3 = run_pytest("--test-result-cache", extra_env={"NO_TEST_CACHE": "1"})
    assert code3 == 0, out3
    assert "1 passed" in out3
    assert "deselected" not in out3

    # 4. Guard: CI=true disables cache -> test runs fresh
    code4, out4 = run_pytest("--test-result-cache", extra_env={"CI": "true"})
    assert code4 == 0, out4
    assert "1 passed" in out4
    assert "deselected" not in out4

    # 5. Invalidation: Mutating shared source module invalidates cached result
    (src_dir / "shared_feature.py").write_text("VALUE = 10  # modified comment\n", encoding="utf-8")
    code5, out5 = run_pytest("--test-result-cache")
    assert code5 == 0, out5
    assert "1 passed" in out5
    assert "deselected" not in out5

    # A non-Python fixture change must also invalidate a previously passed test.
    fixture_file.write_text("11", encoding="utf-8")
    code6, out6 = run_pytest("--test-result-cache")
    assert code6 != 0 and "1 failed" in out6, out6

