"""Exercise a disposable wheel install through the desktop bridge and registered MCP."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import venv

if __package__:
    from .candidate_check import ROOT, _changed_paths, candidate_identity
    from .desktop_cargo import desktop_invocation
else:
    from candidate_check import ROOT, _changed_paths, candidate_identity
    from desktop_cargo import desktop_invocation


TESTS = ("tests/test_business_logic_query_projection.py", "tests/test_business_logic_record_pages.py",
         "tests/test_business_logic_export.py", "tests/test_desktop_business_logic_export.py",
         "tests/test_business_logic_sql_graph.py", "tests/test_business_logic_python_graph.py",
         "tests/test_business_logic_js_graph.py", "tests/test_business_logic_csharp_graph.py",
         "tests/test_business_logic_rust_graph.py", "tests/test_business_logic_go_graph.py",
         "tests/test_module_link_cache.py")
SUPPORT = ("tests/__init__.py", "tests/conftest.py", "tests/offline_support.py",
           "tests/agent_fixture_support.py", "tests/source_desktop_command.py",
           "tests/test_agent_tasks.py", "pyproject.toml", "defaults.toml")
MIGRATION_TESTS = ("tests/test_git_first_task_scope_migration.py",
                   "tests/test_repo_knowledge_sync.py", "tests/test_agent_t08_migration_recovery.py",
                   "tests/test_e2e_git_first_agent_os.py", "tests/test_agent_state_projection_rebuild.py",
                   "tests/test_state_migration_registry.py", "tests/test_state_migrations_resilience.py")
DIAGNOSTICS_TESTS = ("tests/test_desktop_diagnostics_roundtrip.py", "tests/test_diagnostics_real_http_export.py")
BOOTSTRAP_REQUIREMENTS = "tools/release-pip-requirements.txt"


def _dependency_install_check(base: Path, wheel: Path, package: Path) -> int:
    """Run the production dependency resolver and installer in a disposable venv."""
    if __package__:
        from .update_install import install_runtime, prepare_dependencies
    else:
        from update_install import install_runtime, prepare_dependencies

    environment = base / "dependency-venv"
    venv.EnvBuilder(with_pip=True).create(environment)
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    wheelhouse = base / "dependency-wheelhouse"
    wheelhouse.mkdir()
    requirements = base / BOOTSTRAP_REQUIREMENTS
    version = tomllib.loads((package / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    prepare_dependencies(python, requirements, wheel, wheelhouse)
    install_runtime(python, requirements, wheel, wheelhouse, version)
    return len(list(wheelhouse.glob("*.whl")))


def _copy_candidate_input(source: Path, target: Path, expected_digest: str | None) -> None:
    """Reject missing or changed inputs before building the disposable wheel."""
    if expected_digest is None:
        raise ValueError(f"Candidate input is not a regular fingerprinted file: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    with target.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected_digest:
        raise ValueError(f"Candidate input changed while staging: {source}")


def _installed_console_checks(base: Path, env: dict[str, str]) -> list[str]:
    """Run safe, explicit smoke contracts against the installed script wrappers."""
    contracts = {
        "local-ai-hub": (["--help"], "", "usage:"),
        "laya-dataset-merge": (["--help"], "", "usage:"),
        "tokcount": (["--help"], "", "usage:"),
        "trim-run": ([], "wheel smoke\n", "wheel smoke"),
        "repo-map": (["--help"], "", "usage:"),
        "local-ai-hub-business-export": (["--help"], "", "usage:"),
    }
    declared = tomllib.loads((base / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    if set(declared) != set(contracts):
        raise ValueError("Console script smoke contracts differ from declared scripts")
    passed = []
    for name, (args, stdin, expected) in contracts.items():
        filename = name + ".exe" if os.name == "nt" else name
        matches = [base / "site" / directory / filename for directory in ("Scripts", "bin")
                   if (base / "site" / directory / filename).is_file()]
        if len(matches) != 1:
            raise RuntimeError(f"Installed console script missing: {name}")
        executable = matches[0]
        result = subprocess.run(
            [str(executable), *args], cwd=base, env={**env, "PYTHONPATH": str(base / "site")},
            input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        if result.returncode or expected not in result.stdout.lower():
            raise RuntimeError(f"Installed console script smoke failed: {name} (exit {result.returncode})")
        passed.append(name)
    return passed


def _installed_tests(migration: bool = False, diagnostics: bool = False) -> int:
    # Executed in a fresh interpreter. conftest and the bridge add their own
    # src directory to sys.path, so run them in a tree without a src checkout.
    site = Path("site").resolve()
    sys.path.insert(0, str(site))
    import local_ai_hub
    import pytest

    if not Path(local_ai_hub.__file__).resolve().is_relative_to(site):
        raise RuntimeError("The installed Hub package was shadowed")
    selected = (*TESTS, *MIGRATION_TESTS) if migration else TESTS
    if diagnostics:
        selected = (*selected, *DIAGNOSTICS_TESTS)
    # Pytest clears its basetemp on startup. Give it a new owned directory.
    with tempfile.TemporaryDirectory(prefix="hub-pytest-") as temporary:
        result = pytest.main(["-q", "-n", "0", "--tb=short", "-p", "no:cacheprovider",
                              "--basetemp", str(Path(temporary) / "base"), *selected])
    modules = [module for name, module in tuple(sys.modules.items())
               if name.startswith("local_ai_hub.") and getattr(module, "__file__", None)]
    if not modules or any(not Path(module.__file__).resolve().is_relative_to(site) for module in modules):
        raise RuntimeError("A Hub module was loaded outside the disposable installation")
    print(json.dumps({"installed_modules": len(modules)}), flush=True)
    return int(result)


def _desktop_check(base: Path, env: dict[str, str]) -> int:
    test = "business_observation_review_through_python_bridge"
    command, child_env = desktop_invocation(
        ["test", "--offline", "--locked", "--manifest-path", "desktop/Cargo.toml",
         "-j", "1", test, "--", "--ignored", "--format", "pretty"], env, root=ROOT,
    )
    result = subprocess.run(
        command, cwd=ROOT, timeout=900, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
        env={**child_env, "PYTHON": sys.executable, "PYTHONPATH": str(base / "site"),
             "HUB_TEST_BRIDGE_ROOT": str(base)},
    )
    print(result.stdout, flush=True)
    # A renamed or filtered-out test also returns zero from Cargo.
    return result.returncode or int(f"::{test} ... ok" not in result.stdout)


def main(*, desktop: bool = False, migration: bool = False, diagnostics: bool = False,
         dependencies: bool = False) -> int:
    before = candidate_identity(ROOT, include_file_fingerprints=True, include_content_hashes=True)
    with tempfile.TemporaryDirectory(prefix="hub-wheel-check-") as work:
        base = Path(work)
        build = base / "package"
        for name in before["file_fingerprints"]:
            source = ROOT / name
            package_input = name.startswith(("src/local_ai_hub/", "browser_bridge/")) or name in (
                "pyproject.toml", "README.md", "LICENSE", "MANIFEST.in",
            )
            test_input = name in (*SUPPORT, *TESTS, *MIGRATION_TESTS, *DIAGNOSTICS_TESTS, BOOTSTRAP_REQUIREMENTS) or (name.startswith("tools/") and name.endswith(".py"))
            if not (package_input or test_input):
                continue
            expected_digest = before["file_content_sha256"].get(name)
            if expected_digest is None and not source.exists() and not source.is_symlink():
                continue  # The captured candidate already records this path as missing.
            if expected_digest is None or not source.is_file():
                raise ValueError(f"Candidate input is no longer a regular file: {name}")
            if not source.resolve().is_relative_to(ROOT.resolve()):
                raise ValueError("Package input outside checkout")
            for directory, selected in ((build, package_input), (base, test_input)):
                if selected:
                    target = directory / name
                    _copy_candidate_input(source, target, expected_digest)

        env = {**os.environ, "PIP_NO_INDEX": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
        env.pop("PYTHONPATH", None)
        def pip(*args: str) -> None:
            subprocess.run([sys.executable, "-m", "pip", "--isolated", "-q", *args,
                            "--no-deps", "--no-index", "--no-cache-dir"],
                           cwd=base, env=env, check=True, timeout=180)

        pip("wheel", "--no-build-isolation", "--wheel-dir", ".", "./package")
        wheel, = base.glob("*.whl")
        wheel_hash = hashlib.sha256(wheel.read_bytes()).hexdigest()
        pip("install", "--target", "site", str(wheel))
        console_scripts = _installed_console_checks(base, env)
        tests = subprocess.run(
            [sys.executable, "-c", "from tools.knowledge_wheel_check import _installed_tests; "
             f"raise SystemExit(_installed_tests(migration={migration!r}, diagnostics={diagnostics!r}))"], cwd=base,
            env={**env, "PYTHONPATH": str(base / "site"),
                 "LOCAL_AI_HUB_TEST_INSTALLED_SITE": str(base / "site")}, timeout=420,
        )
        desktop_exit = _desktop_check(base, env) if desktop else None
        dependency_wheels = _dependency_install_check(base, wheel, build) if dependencies else None
    after = candidate_identity(ROOT, include_file_fingerprints=True, include_content_hashes=True)
    changed = _changed_paths(before, after)
    passed = tests.returncode == 0 and desktop_exit in (None, 0) and before == after
    print(json.dumps({"success": passed, "wheel_sha256": wheel_hash, "console_scripts": console_scripts,
                      "tests_exit": tests.returncode,
                      "dependency_wheels": dependency_wheels,
                      "desktop_exit": desktop_exit, "before": before["sha256"], "after": after["sha256"],
                      "changed_count": len(changed), "changed_paths": changed[:20]}))
    return int(not passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", action="store_true", help="Include the Rust editor save and readback test")
    parser.add_argument("--migration", action="store_true", help="Include isolated clone, projection and task migration tests")
    parser.add_argument("--diagnostics", action="store_true", help="Include desktop support archive roundtrip")
    parser.add_argument("--dependencies", action="store_true",
                        help="Resolve and install declared dependencies from the package index in a disposable venv")
    args = parser.parse_args()
    raise SystemExit(main(desktop=args.desktop, migration=args.migration, diagnostics=args.diagnostics,
                          dependencies=args.dependencies))
