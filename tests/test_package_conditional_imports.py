from tools.check_package_artifacts import _check_import_closure


def closure(files):
    members = {name: content.encode() for name, content in files.items()}
    return _check_import_closure(members, {"hub": "sample.cli:main"}, "fixture", members.__getitem__)


def test_conditional_and_function_imports_are_checked():
    errors = closure({
        "sample/__init__.py": "",
        "sample/cli.py": (
            "import sys\n"
            "if sys.platform == 'win32':\n    from .windows import run\n"
            "def main():\n    from .worker import run\n"
            "    __import__('sample.extra')\n"
        ),
        "sample/worker.py": "def run(): pass\n",
    })
    assert any("sample.windows" in error for error in errors)
    assert any("sample.extra" in error for error in errors)
    assert not any("sample.worker" in error for error in errors)


def test_type_only_and_unreachable_imports_do_not_enter_closure():
    assert closure({
        "sample/__init__.py": "",
        "sample/cli.py": (
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n    from .typing_only import T\n"
            "else:\n    from .runtime import run\n"
            "if not TYPE_CHECKING:\n    import sample.runtime\n"
            "else:\n    import sample.other_typing_only\n"
            "if True:\n    pass\nelse:\n    import sample.unreachable\n"
            "if False:\n    __import__('sample.dead')\n"
            "def main(): pass\n"
        ),
        "sample/runtime.py": "def run(): pass\n",
    }) == []


def test_reachable_conditional_module_is_parsed():
    errors = closure({
        "sample/__init__.py": "",
        "sample/cli.py": "def main():\n    from .worker import run\n",
        "sample/worker.py": "def broken(\n",
    })
    assert any("invalid internal module sample/worker.py" in error for error in errors)


def test_computed_imports_are_reported_without_claiming_resolution():
    files = {
        "sample/__init__.py": b"",
        "sample/cli.py": (b"import importlib\ndef main(name):\n"
                          b"    importlib.import_module(name)\n"
                          b"    __import__('sample', globals(), locals(), [], 1)\n"
                          b"    if False:\n        importlib.import_module(name)\n"),
    }
    unresolved = set()
    assert _check_import_closure(files, {"hub": "sample.cli:main"}, "fixture", files.__getitem__,
                                 unresolved=unresolved) == []
    assert unresolved == {"sample/cli.py:3", "sample/cli.py:4"}


def test_import_report_cli_preserves_errors_and_bounds_sites(tmp_path, monkeypatch, capsys):
    import json
    from tools import check_package_artifacts as gate

    def violations(root, directory, *, unresolved):
        unresolved.update(f"sample/cli.py:{i}" for i in range(300))
        return ["missing module"]

    monkeypatch.setattr(gate, "violations", violations)
    assert gate.main([str(tmp_path), "--import-report"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["unresolved_count"] == 300
    assert len(report["sites"]) == 256 and report["truncated"]
    assert report["errors"] == ["missing module"]
