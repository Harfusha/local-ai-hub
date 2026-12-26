from types import SimpleNamespace
import builtins
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import pytest

from local_ai_hub import treesitter_parser as module


def test_native_javascript_module_walk_survives_repeated_collection():
    if importlib.util.find_spec("tree_sitter_language_pack") is None:
        pytest.skip("optional tree-sitter language pack is not installed")
    root = Path(__file__).resolve().parents[1]
    script = """
import gc
from pathlib import Path
from local_ai_hub.treesitter_parser import _worker_parse
files = list(Path('tools/opencode_goal').glob('*.js'))
assert files
for _ in range(10):
    for path in files:
        result = _worker_parse(path.read_text(encoding='utf-8'), 'javascript', module_links_only=True)
        assert result['status'] == 'ok', (path, result['status'])
        gc.collect()
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root / "src") + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run([sys.executable, "-X", "faulthandler", "-c", script], cwd=root,
                            env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_windows_313_does_not_import_native_pack_after_verified_access_violation(monkeypatch):
    monkeypatch.setattr(module, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(module, "sys", SimpleNamespace(version_info=(3, 13, 2)))
    monkeypatch.setattr(module, "_INIT_ATTEMPTED", False)
    monkeypatch.setattr(module, "_PARSERS", {})
    monkeypatch.setattr(module, "_LANGUAGES", {})
    monkeypatch.setattr(module, "_WORKER_DISABLED_CAUSE", "verified_access_violation")
    monkeypatch.setattr(module, "_WORKER_POOL", None)
    imports = []
    original_import = builtins.__import__

    def capture_import(name, *args, **kwargs):
        if name.startswith("tree_sitter"):
            imports.append(name)
            raise ImportError("native backend must not be loaded")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", capture_import)
    assert module._init_treesitter() is False
    result = module.parse_treesitter_with_status("def example():\n    return 42\n", "python")
    assert result["result"] is None
    assert result["status"] == "unavailable"
    assert imports == []


def test_python_symbols_and_calls_survive_native_backend_guard(monkeypatch):
    from local_ai_hub.code_index import CodeIndex

    monkeypatch.setattr(module, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(module, "sys", SimpleNamespace(version_info=(3, 13, 2)))
    monkeypatch.setattr(module, "_INIT_ATTEMPTED", False)
    monkeypatch.setattr(module, "_PARSERS", {})
    monkeypatch.setattr(module, "_WORKER_DISABLED_CAUSE", "verified_access_violation")
    monkeypatch.setattr(module, "_WORKER_POOL", None)
    index = object.__new__(CodeIndex)
    index.repo_tools = SimpleNamespace(max_file_bytes=2_000_000)
    symbols, references, edges, diagnostic = index._parse_file_content_report(
        "def callee():\n    return 42\ndef caller():\n    return callee()\n", "python"
    )
    assert {item["name"] for item in symbols} >= {"caller", "callee"}
    assert any(item["name"] == "callee" for item in references)
    assert any(item["kind"] == "calls" and item["dst"] == "callee" for item in edges)
    assert diagnostic["fallback_used"] is True
