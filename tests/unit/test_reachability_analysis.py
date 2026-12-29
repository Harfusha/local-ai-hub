import json
import tomllib
from pathlib import Path

import pytest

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


def test_reachability_preserves_warning_order_independent_of_result_limit(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project.scripts]\ncli = "missing:main"\n', encoding="utf-8")
    (tmp_path / "broken.py").write_text("def broken(\n", encoding="utf-8")
    for filename in ("one.py", "two.py"):
        (tmp_path / filename).write_text("def duplicate(): pass\n", encoding="utf-8")
    (tmp_path / "main.py").write_text(
        "import importlib, types\n"
        "def load(name): return importlib.import_module(name)\n"
        "plugin = types.ModuleType('fixture.plugin')\n"
        "plugin.entry()\n",
        encoding="utf-8",
    )
    engine = object.__new__(DeterministicEngine)

    for limit, truncated in ((1, True), (100, False)):
        result = engine.reachability_dead_code(str(tmp_path), limit=limit)
        assert result["complete"] is False
        assert result["truncated"] is truncated
        assert result["ambiguous_symbols_count"] == 2
        assert len(result["ambiguous_symbols"]) == min(limit, 2)
        assert result["warnings"] == [
            "Duplicate symbol names make reachability ambiguous; affected symbols were excluded from reachable and dead-code counts.",
            "Some Python files could not be parsed; reachability results may be incomplete.",
            "Some declared console-script entrypoints could not be resolved; reachability results may be incomplete.",
            "Some Python modules are imported using runtime-derived names; dead-code reachability may be incomplete.",
            "Some calls dispatch through dynamic ModuleType objects; dead-code reachability may be incomplete.",
        ]


def test_reachability_marks_runtime_derived_import_module_as_incomplete(tmp_path):
    (tmp_path / "main.py").write_text(
        "import importlib as loader\n"
        "def main(module_name):\n"
        "    return loader.import_module(module_name)\n",
        encoding="utf-8",
    )
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is False
    assert result["unresolved_dynamic_imports_count"] == 1
    assert result["unresolved_dynamic_imports"] == [{"file": "main.py", "line": 3}]
    assert any("runtime-derived names" in warning for warning in result["warnings"])


def test_reachability_keeps_reassigned_top_level_import_name_unresolved(tmp_path):
    (tmp_path / "main.py").write_text(
        "import importlib\n"
        "import os\n"
        "_MODULE = 'fixture.plugin'\n"
        "_MODULE = os.environ.get('PLUGIN_MODULE', _MODULE)\n"
        "importlib.import_module(_MODULE)\n",
        encoding="utf-8",
    )
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is False
    assert result["unresolved_dynamic_imports"] == [{"file": "main.py", "line": 5}]


def test_reachability_keeps_shadowed_import_names_unresolved(tmp_path):
    (tmp_path / "main.py").write_text(
        "import importlib\n"
        "MODULE = 'fixture.plugin'\n"
        "def main(MODULE):\n"
        "    importlib.import_module(MODULE)\n",
        encoding="utf-8",
    )
    result = object.__new__(DeterministicEngine).reachability_dead_code(str(tmp_path))
    assert result["complete"] is False
    assert result["unresolved_dynamic_imports"] == [{"file": "main.py", "line": 4}]


def test_reachability_keeps_pattern_and_exception_bindings_unresolved(tmp_path):
    (tmp_path / "main.py").write_text(
        "import importlib\n"
        "MODULE = 'fixture.plugin'\n"
        "def main(value):\n"
        "    match value:\n"
        "        case {'module': MODULE}:\n"
        "            importlib.import_module(MODULE)\n"
        "def other():\n"
        "    try: pass\n"
        "    except Exception as MODULE:\n"
        "        importlib.import_module(MODULE)\n",
        encoding="utf-8",
    )
    result = object.__new__(DeterministicEngine).reachability_dead_code(str(tmp_path))
    assert result["unresolved_dynamic_imports"] == [
        {"file": "main.py", "line": 6}, {"file": "main.py", "line": 10}
    ]


def test_reachability_resolves_literal_import_name_but_marks_module_return_incomplete(tmp_path):
    (tmp_path / "main.py").write_text(
        "from importlib import import_module as load_module\n"
        "_MODULE = '.plugin'\n"
        "_PACKAGE = 'fixture'\n"
        "def main():\n"
        "    return load_module(_MODULE, _PACKAGE)\n",
        encoding="utf-8",
    )
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is False
    assert result["unresolved_dynamic_imports_count"] == 0
    assert result["unresolved_module_dispatches"] == [{"file": "main.py", "line": 5}]


def test_reachability_keeps_literal_import_incomplete_for_module_type_getattr_dispatch(tmp_path):
    (tmp_path / "main.py").write_text(
        "import importlib as loader\n"
        "_PLUGIN = 'fixture.plugin'\n"
        "def load_plugin():\n"
        "    return loader.import_module(_PLUGIN)\n"
        "def main():\n"
        "    plugin = load_plugin()\n"
        "    return getattr(plugin, 'entry')()\n",
        encoding="utf-8",
    )
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is False
    assert result["unresolved_dynamic_imports_count"] == 0
    assert result["unresolved_module_dispatches_count"] == 1
    assert result["unresolved_module_dispatches"] == [{"file": "main.py", "line": 4}]
    assert any("dynamic ModuleType objects" in warning for warning in result["warnings"])


def test_reachability_marks_module_type_attribute_call_incomplete(tmp_path):
    (tmp_path / "main.py").write_text(
        "import types as type_factory\n"
        "plugin = type_factory.ModuleType('fixture.plugin')\n"
        "plugin.entry()\n",
        encoding="utf-8",
    )
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is False
    assert result["unresolved_module_dispatches"] == [{"file": "main.py", "line": 3}]


def test_reachability_marks_positional_dynamic_relative_package_unknown(tmp_path):
    (tmp_path / "main.py").write_text(
        "from importlib import import_module as load_module\n"
        "def main(package_name):\n"
        "    return load_module('.plugin', package_name)\n",
        encoding="utf-8",
    )
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is False
    assert result["unresolved_dynamic_imports"] == [{"file": "main.py", "line": 3}]


def test_reachability_marks_dynamic_builtin_and_relative_package_unknown(tmp_path):
    (tmp_path / "main.py").write_text(
        "import importlib\n"
        "def main(module_name, package_name):\n"
        "    importlib.import_module('.plugin', package=package_name)\n"
        "    return __import__(module_name)\n",
        encoding="utf-8",
    )
    engine = object.__new__(DeterministicEngine)

    result = engine.reachability_dead_code(str(tmp_path), limit=1)

    assert result["complete"] is False
    assert result["unresolved_dynamic_imports_count"] == 2
    assert result["unresolved_dynamic_imports"] == [{"file": "main.py", "line": 3}]
    assert result["truncated"] is True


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


@pytest.mark.parametrize("mutation", [
    "importlib.import_module = replacement",
    "setattr(importlib, 'import_module', replacement)",
    "delattr(importlib, 'import_module')",
])
def test_reachability_rejects_mutated_importlib(tmp_path, mutation):
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "plugin.py").write_text("def entry():\n    pass\n", encoding="utf-8")
    (tmp_path / "main.py").write_text(
        "import importlib\n" + mutation + "\n"
        "plugin = importlib.import_module('pkg.plugin')\n"
        "def main():\n    return getattr(plugin, 'entry')()\n", encoding="utf-8",
    )
    engine = object.__new__(DeterministicEngine)
    result = engine.reachability_dead_code(str(tmp_path))
    assert result["complete"] is False
    assert result["unresolved_dynamic_imports_count"] == 1
    assert result["unresolved_module_dispatches_count"] == 1


def test_reachability_follows_unescaped_literal_module_dispatch(tmp_path):
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "plugin.py").write_text(
        "def plugin_entry():\n    return plugin_helper()\n"
        "def plugin_helper():\n    return 1\n",
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text(
        "import importlib\n"
        "plugin = importlib.import_module('pkg.plugin')\n"
        "def main():\n    return getattr(plugin, 'plugin_entry')()\n"
        "if __name__ == '__main__':\n    main()\n",
        encoding="utf-8",
    )
    engine = object.__new__(DeterministicEngine)
    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is True
    assert result["unresolved_module_dispatches_count"] == 0
    assert result["reachable_symbols_count"] == 3
    assert result["unreachable_symbols_count"] == 0


def test_reachability_keeps_escaped_or_unknown_module_dispatch_incomplete(tmp_path):
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "plugin.py").write_text("def plugin_entry():\n    pass\n", encoding="utf-8")
    (tmp_path / "main.py").write_text(
        "import importlib\n"
        "plugin = importlib.import_module('pkg.plugin')\n"
        "def main():\n    consume(plugin)\n    return getattr(plugin, 'plugin_entry')()\n",
        encoding="utf-8",
    )
    engine = object.__new__(DeterministicEngine)
    result = engine.reachability_dead_code(str(tmp_path))

    assert result["complete"] is False
    assert result["unresolved_module_dispatches_count"] == 1


def test_reachability_keeps_rebound_or_decorated_module_targets_incomplete(tmp_path):
    for index, plugin_source in enumerate((
        "def plugin_entry():\n    pass\nplugin_entry = replacement\n",
        "@decorate\ndef plugin_entry():\n    pass\n",
        "from other import *\ndef plugin_entry():\n    pass\n",
    )):
        root = tmp_path / str(index)
        package = root / "pkg"
        package.mkdir(parents=True)
        (package / "plugin.py").write_text(plugin_source, encoding="utf-8")
        (root / "main.py").write_text(
            "import importlib\n"
            "plugin = importlib.import_module('pkg.plugin')\n"
            "def main():\n    return getattr(plugin, 'plugin_entry')()\n",
            encoding="utf-8",
        )
        engine = object.__new__(DeterministicEngine)
        result = engine.reachability_dead_code(str(root))
        assert result["complete"] is False
        assert result["unresolved_module_dispatches_count"] == 1
