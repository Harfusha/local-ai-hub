"""Import resolution, test selection and build requirements on a fresh fixture."""
import asyncio
from pathlib import Path

from case_repo_stdio_support import index_fixture, repo_hub, repo_session
from tests.agent_fixture_support import bootstrap_project


def test_indexed_import_affected_tests_and_build_requirements(tmp_path, monkeypatch):
    root = tmp_path / "alpha"
    bootstrap_project(root)
    fixture = Path(__file__).resolve().parents[1] / "docs/agent-evaluation/fixtures/alpha"
    files = {
        "src/demo_core/consumer.py": (fixture / "src/demo_core/consumer.py").read_bytes(),
        "src/demo_core/paths.py": (fixture / "src/demo_core/paths.py").read_bytes(),
        "src/demo_core/__init__.py": b"",
        "tests/test_consumer.py": b"from demo_core.consumer import load_project\ndef test_load(): assert callable(load_project)\n",
        "tests/test_unrelated.py": b"def test_other(): assert True\n",
        "pyproject.toml": b'[build-system]\nrequires = ["maturin>=1"]\nbuild-backend = "maturin"\n',
    }
    for path, content in files.items():
        (root / path).parent.mkdir(exist_ok=True, parents=True)
        (root / path).write_bytes(content)

    async def exchange(config):
        async with repo_session(config) as call:
            imports = await call("resolve_imports", root, query="load_project")
            affected = await call("affected_tests", root, path="src/demo_core/consumer.py")
            environment = await call("env_compat", root)
            return imports, affected, environment

    with repo_hub(tmp_path, monkeypatch, root) as (app, config, _):
        index_fixture(app, root, files)
        imports, affected, environment = asyncio.run(exchange(config))

    resolved, = imports["resolved_imports"]
    assert imports["complete"] is True and imports["resolved_count"] == 1
    assert resolved["symbol"] == "load_project" and resolved["path"] == "src/demo_core/consumer.py"
    assert resolved["export_validation"] == "top_level_python_declaration"
    assert affected["indexed_test_candidates"] == ["tests/test_consumer.py"]
    assert affected["selection_complete"] is False and affected["selection_uncertain"] is True
    assert affected["selection_fallback"] == "complete_test_matrix"
    assert sorted(affected["test_files"]) == ["tests/test_consumer.py", "tests/test_unrelated.py"]
    assert "Rust compiler (cargo)" in environment["toolchain_requirements"]
    assert all((root / path).read_bytes() == content for path, content in files.items())


def test_env_compat_ignores_manifest_prose_and_flags_unreadable_metadata(tmp_path, monkeypatch):
    root = tmp_path / "manifest"
    root.mkdir()
    pyproject = root / "pyproject.toml"
    node = root / "package.json"
    pyproject.write_text('# formerly used maturin and cython\n[project]\nname = "pybind11-examples"\n', encoding="utf-8")
    node.write_text('{"description":"No node-gyp required"}', encoding="utf-8")
    with repo_hub(tmp_path, monkeypatch, root) as (app, _, _):
        engine = app.services.deterministic
        assert engine.env_compat(str(root))["toolchain_requirements"] == []
        pyproject.write_text('[build-system]\nrequires = ["Setuptools_Rust>=1", "Cython"]\n', encoding="utf-8")
        node.write_text('{"devDependencies":{"node-gyp":"^10"}}', encoding="utf-8")
        with monkeypatch.context() as missing:
            missing.setattr("local_ai_hub.deterministic_editing.shutil.which", lambda name: None)
            requirements = engine.env_compat(str(root))
        assert len(requirements["toolchain_requirements"]) == 3
        assert not requirements["ready"] and "cargo" in requirements["warnings"][0]
        node.write_text('{"scripts":{"install":"npx node-gyp rebuild"}}', encoding="utf-8")
        assert any("node-gyp" in item for item in engine.env_compat(str(root))["toolchain_requirements"])
        pyproject.write_text("[build-system", encoding="utf-8")
        node.write_text("{", encoding="utf-8")
        invalid = engine.env_compat(str(root))
        assert invalid["ready"] is False and len(invalid["warnings"]) == 2, invalid
