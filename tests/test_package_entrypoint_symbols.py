import tomllib
from pathlib import Path

from tools.check_package_artifacts import (
    _check_import_closure,
    _check_script_modules,
    required_contents,
)


def test_console_scripts_require_declared_functions_without_importing():
    files = {"pkg/cli.py": b"raise RuntimeError('must never import')\ndef main(): pass\n"}
    assert _check_script_modules(files, {"cli": "pkg.cli:main"}, "wheel", files.__getitem__) == []
    assert "not declared" in _check_script_modules(
        files, {"cli": "pkg.cli:missing"}, "wheel", files.__getitem__)[0]
    files["pkg/cli.py"] = b"def invalid(:"
    assert "invalid console script module" in _check_script_modules(
        files, {"cli": "pkg.cli:main"}, "wheel", files.__getitem__)[0]


def test_console_script_rejects_later_module_scope_rebinding():
    for suffix in ("main = None", "from other import main", "if flag:\n    main = None", "del main",
                   "try:\n    run()\nexcept Exception as main:\n    pass",
                   "match value:\n    case [*main]:\n        pass"):
        files = {"pkg/cli.py": ("def main(): pass\n" + suffix + "\n").encode()}
        errors = _check_script_modules(files, {"cli": "pkg.cli:main"}, "wheel", files.__getitem__)
        assert "may be rebound" in errors[0]
    files = {"pkg/cli.py": b"def main(): pass\ndef helper():\n    main = None\n"}
    assert _check_script_modules(files, {"cli": "pkg.cli:main"}, "wheel", files.__getitem__) == []


def test_entrypoint_import_closure_checks_transitive_internal_modules_without_importing():
    files = {
        "pkg/__init__.py": b"",
        "pkg/cli.py": b"from .service import run\ndef main(): pass\n",
        "pkg/service.py": b"from .missing import run\nraise RuntimeError('never import')\n",
    }
    scripts = {"cli": "pkg.cli:main"}
    assert _check_import_closure(files, scripts, "wheel", files.__getitem__) == [
        "wheel: missing or ambiguous internal module: pkg.missing"
    ]
    files["pkg/missing.py"] = b"def run(): pass\n"
    assert _check_import_closure(files, scripts, "wheel", files.__getitem__) == []


def test_entrypoint_import_closure_ignores_conditional_and_external_imports():
    files = {"pkg/__init__.py": b"", "pkg/cli.py": (
        b"import external\nif False:\n    from .optional import feature\ndef main(): pass\n"
    )}
    assert _check_import_closure(files, {"cli": "pkg.cli:main"}, "wheel", files.__getitem__) == []


def test_project_console_scripts_declare_source_functions():
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = project["project"]["scripts"]
    files = {}
    for target in scripts.values():
        name = target.split(":")[0].replace(".", "/") + ".py"
        files[name] = (root / "src" / name).read_bytes()
    assert _check_script_modules(files, scripts, "source", files.__getitem__) == []


def test_project_console_script_import_closure_includes_constant_dynamic_modules():
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    wheel_files, _ = required_contents(root)

    assert _check_import_closure(
        wheel_files,
        project["project"].get("scripts", {}),
        "source",
        wheel_files.__getitem__,
    ) == []
