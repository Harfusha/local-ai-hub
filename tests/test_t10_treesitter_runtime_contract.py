from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

import local_ai_hub.treesitter_parser as treesitter_parser


def _simulate_windows_python_313(monkeypatch) -> None:
    monkeypatch.setattr(treesitter_parser, "_INIT_ATTEMPTED", False)
    monkeypatch.setattr(treesitter_parser, "_PARSERS", {})
    monkeypatch.setattr(treesitter_parser, "_LANGUAGES", {})
    monkeypatch.setattr(treesitter_parser, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(treesitter_parser, "sys", SimpleNamespace(version_info=(3, 13)))


def test_windows_python_312_uses_available_language_pack_for_java_and_cpp(monkeypatch) -> None:
    _simulate_windows_python_313(monkeypatch)
    monkeypatch.setattr(treesitter_parser, "sys", SimpleNamespace(version_info=(3, 12)))
    requested: list[str] = []
    pack = ModuleType("tree_sitter_language_pack")
    pack.has_language = lambda name: name in {"java", "cpp"}
    pack.get_language = lambda name: f"language:{name}"

    def get_parser(name: str) -> object:
        requested.append(name)
        return object()

    pack.get_parser = get_parser
    monkeypatch.setitem(sys.modules, "tree_sitter_language_pack", pack)

    assert treesitter_parser._init_treesitter() is True
    assert treesitter_parser.is_treesitter_available("java") is True
    assert treesitter_parser.is_treesitter_available("cpp") is True
    assert requested == ["java", "cpp"]


def test_windows_python_313_keeps_legacy_binding_fallback_disabled(monkeypatch) -> None:
    _simulate_windows_python_313(monkeypatch)
    monkeypatch.setitem(sys.modules, "tree_sitter_language_pack", None)

    assert treesitter_parser._init_treesitter() is False
    assert treesitter_parser._PARSERS == {}


def test_php_parser_emits_namespace_use_dependency_edges() -> None:
    pytest.importorskip("tree_sitter_language_pack")
    source = (
        "<?php\nnamespace App;\nuse App\\Services\\InvoiceService;\n"
        "use App\\Billing\\{Invoice as InvoiceRecord, Client};\nclass Controller {}\n"
    )

    script = "\n".join((
        "import json, sys",
        "from pathlib import Path",
        "sys.path.insert(0, str(Path.cwd() / 'src'))",
        "from local_ai_hub.code_index import CodeIndex",
        "source = json.load(sys.stdin)",
        "_, _, edges, diagnostic = object.__new__(CodeIndex)._parse_file_content_report(source, 'php')",
        "print(json.dumps({'edges': edges, 'diagnostic': diagnostic}))",
    ))
    process = subprocess.run(
        [sys.executable, "-c", script],
        input=json.dumps(source),
        capture_output=True,
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        timeout=40,
        check=True,
    )
    result = json.loads(process.stdout)
    diagnostic = result["diagnostic"]

    assert diagnostic["fallback_used"] is False
    assert result["edges"] == [
        {"src": "<module>", "dst": "App\\Services\\InvoiceService", "kind": "imports", "line": 3},
        {"src": "<module>", "dst": "App\\Billing\\Invoice", "kind": "imports", "line": 4},
        {"src": "<module>", "dst": "App\\Billing\\Client", "kind": "imports", "line": 4},
    ]
