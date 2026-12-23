import json
import tomllib
from pathlib import Path

from local_ai_hub.reachability_analysis import analyze_reachability
from local_ai_hub.deterministic import DeterministicEngine


def test_analyze_reachability_skips_ambiguous_names_and_finds_transitive_calls():
    defs = {
        "main.py:1:entry": {"name": "entry", "file": "main.py", "line": 1},
        "lib.py:1:used": {"name": "used", "file": "lib.py", "line": 1},
        "lib.py:4:deep": {"name": "deep", "file": "lib.py", "line": 4},
        "a.py:1:shared": {"name": "shared", "file": "a.py", "line": 1},
        "b.py:1:shared": {"name": "shared", "file": "b.py", "line": 1},
        "dead.py:1:unused": {"name": "unused", "file": "dead.py", "line": 1},
    }
    defs_by_name = {
        "entry": ["main.py:1:entry"],
        "used": ["lib.py:1:used"],
        "deep": ["lib.py:4:deep"],
        "shared": ["a.py:1:shared", "b.py:1:shared"],
        "unused": ["dead.py:1:unused"],
    }
    module_calls = {"main.py": {"used", "shared"}, "lib.py": {"deep"}}

    ambiguous, reachable, ambiguous_symbols, unreachable = analyze_reachability(
        defs, defs_by_name, module_calls, ["main.py"]
    )

    assert ambiguous == {"shared"}
    assert reachable == {"lib.py:1:used", "lib.py:4:deep"}
    assert {item["file"] for item in ambiguous_symbols} == {"a.py", "b.py"}
    assert [item["name"] for item in unreachable] == ["entry", "unused"]


def test_reachability_dead_code_preserves_report_shape(tmp_path):
    (tmp_path / "main.py").write_text("def main():\n    used()\n", encoding="utf-8")
    (tmp_path / "lib.py").write_text("def used():\n    deep()\n\ndef deep():\n    pass\n", encoding="utf-8")
    (tmp_path / "dead.py").write_text("def unused():\n    pass\n", encoding="utf-8")
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["success"] is True
    assert result["complete"] is True
    assert result["reachable_symbols_count"] == 2
    assert {item["name"] for item in result["unreachable_symbols"]} == {"main", "unused"}


def test_reachability_seeds_declared_console_script_functions_in_src_layout(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\n'
        '[project.scripts]\nfixture = "pkg.cli:main"\n'
        '[tool.setuptools]\npackage-dir = {"" = "src"}\n',
        encoding="utf-8",
    )
    package = tmp_path / "src" / "pkg"
    package.mkdir(parents=True)
    (package / "cli.py").write_text(
        "def main():\n    helper()\n\ndef unused():\n    pass\n",
        encoding="utf-8",
    )
    (package / "service.py").write_text("def helper():\n    pass\n", encoding="utf-8")
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is True
    assert "src/pkg/cli.py" in result["entrypoints"]
    assert {item["name"] for item in result["unreachable_symbols"]} == {"unused"}
    assert result["reachable_symbols_count"] == 2


def test_reachability_seeds_console_script_functions_in_package_init(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\n'
        '[project.scripts]\nfixture = "pkg.cli:main"\n',
        encoding="utf-8",
    )
    package = tmp_path / "pkg" / "cli"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        "def main():\n    helper()\n\ndef unused():\n    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "pkg" / "service.py").write_text("def helper():\n    pass\n", encoding="utf-8")
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is True
    assert "pkg/cli/__init__.py" in result["entrypoints"]
    assert {item["name"] for item in result["unreachable_symbols"]} == {"unused"}
    assert result["reachable_symbols_count"] == 2


def test_reachability_marks_ambiguous_module_and_package_targets_incomplete(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\n'
        '[project.scripts]\nfixture = "pkg.cli:main"\n',
        encoding="utf-8",
    )
    package = tmp_path / "pkg" / "cli"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("def main():\n    pass\n", encoding="utf-8")
    module = tmp_path / "pkg" / "cli.py"
    module.write_text("def main():\n    pass\n", encoding="utf-8")
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is False
    assert {"pkg/cli.py", "pkg/cli/__init__.py"}.issubset(set(result["entrypoints"]))
    assert result["unreachable_symbols"] == []
    assert result["ambiguous_symbols_count"] == 2
    assert result["reachable_symbols_count"] == 2


def test_reachability_marks_ambiguous_target_incomplete_when_one_form_lacks_callable(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\n'
        '[project.scripts]\nfixture = "pkg.cli:main"\n',
        encoding="utf-8",
    )
    package = tmp_path / "pkg" / "cli"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("def different():\n    pass\n", encoding="utf-8")
    module = tmp_path / "pkg" / "cli.py"
    module.write_text("def main():\n    pass\n", encoding="utf-8")
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is False
    assert any("console-script entrypoints" in warning for warning in result["warnings"])


def test_reachability_marks_unresolved_console_script_incomplete(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\n'
        '[project.scripts]\nfixture = "pkg.cli:missing"\n',
        encoding="utf-8",
    )
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "cli.py").write_text("def main():\n    pass\n", encoding="utf-8")
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is False
    assert any("console-script entrypoints" in warning for warning in result["warnings"])


def test_reachability_seeds_package_init_console_script_in_src_layout(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\n'
        '[project.scripts]\nfixture = "pkg.cli:main"\n'
        '[tool.setuptools]\npackage-dir = {"" = "src"}\n',
        encoding="utf-8",
    )
    package = tmp_path / "src" / "pkg" / "cli"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        "def main():\n    helper()\n\ndef unused():\n    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "pkg" / "service.py").write_text(
        "def helper():\n    pass\n", encoding="utf-8",
    )
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is True
    assert "src/pkg/cli/__init__.py" in result["entrypoints"]
    assert {item["name"] for item in result["unreachable_symbols"]} == {"unused"}
    assert result["reachable_symbols_count"] == 2


def test_reachability_seeds_all_declared_project_console_scripts(tmp_path):
    repository_root = Path(__file__).resolve().parents[2]
    project = tomllib.loads((repository_root / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = project["project"]["scripts"]
    script_modules: dict[str, set[str]] = {}
    script_lines = ["[project]", 'name = "fixture"', "", "[project.scripts]"]
    for script_name, target in scripts.items():
        module, separator, callable_name = target.partition(":")
        assert separator and callable_name.isidentifier()
        script_lines.append(f"{json.dumps(script_name)} = {json.dumps(target)}")
        script_modules.setdefault(module, set()).add(callable_name)
    (tmp_path / "pyproject.toml").write_text("\n".join(script_lines) + "\n", encoding="utf-8")

    expected_modules = set()
    for module, callables in script_modules.items():
        relative = Path("src") / (module.replace(".", "/") + ".py")
        expected_modules.add(relative.as_posix())
        module_path = tmp_path / relative
        module_path.parent.mkdir(parents=True, exist_ok=True)
        functions = "\n\n".join(f"def {name}():\n    pass" for name in sorted(callables))
        module_path.write_text(functions + "\n", encoding="utf-8")

    engine = object.__new__(DeterministicEngine)
    result = engine.reachability_dead_code(str(tmp_path))

    assert expected_modules.issubset(set(result["entrypoints"]))
    assert result["total_symbols"] == len(scripts)
    assert result["reachable_symbols_count"] == len(scripts)
