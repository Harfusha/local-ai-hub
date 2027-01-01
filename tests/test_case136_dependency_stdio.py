"""Exercise CASE136 import cycles and call dependencies through the real stdio client."""

import ast
import asyncio
from pathlib import Path

from case_repo_stdio_support import index_fixture, repo_hub, repo_session
from tests.agent_fixture_support import bootstrap_project


def test_case136_cycle_and_dependency_slice_exclude_disconnected_sources(tmp_path, monkeypatch):
    root = tmp_path / "synthetic"
    bootstrap_project(root)
    sources = {
        "cart.py": "import pricing\n\ndef subtotal(units):\n    return apply_rate(units)\n\n"
                   "def apply_rate(units):\n    return unit_rate() * units\n\ndef unit_rate():\n    return 7\n",
        "pricing.py": "import cart\n\ndef quote(units):\n    return cart.subtotal(units)\n",
        "archive.py": "import storage\n\ndef archive():\n    return storage.persist()\n",
        "storage.py": "def persist():\n    return True\n",
    }
    sources["requirements.txt"] = "sample-package==1.2.3\n"
    for path, code in sources.items():
        (root / path).write_text(code, encoding="utf-8")

    async def exchange(config):
        async with repo_session(config) as call:
            cycles = await call("circular_dependencies", root, language="python")
            dependencies = await call("dependency_slice", root, query="subtotal", path="cart.py", depth=2)
            audit = await call("audit_dependencies", root)
            return cycles, dependencies, audit

    with repo_hub(tmp_path, monkeypatch, root) as (app, config, _):
        index_fixture(app, root, sources)
        monkeypatch.setattr(
            app.services.deterministic,
            "_osv_audit",
            lambda _dependencies: ([], "offline test fixture"),
        )
        cycles, dependencies, audit = asyncio.run(exchange(config))

    assert cycles["complete"] is True and cycles["truncated"] is False, cycles
    assert cycles["has_cycles"] and cycles["cycles_found"] == 1, cycles
    cycle, = cycles["cycles"]
    assert cycle["cycle"] == ["cart", "pricing", "cart"]
    assert {Path(path) for path in cycle["files"]} == {root / "cart.py", root / "pricing.py"}
    for module, target in zip(cycle["cycle"], cycle["cycle"][1:]):
        imports = ast.parse(sources[f"{module}.py"]).body[0]
        assert isinstance(imports, ast.Import) and imports.names[0].name == target

    # Compare exact fixture definitions independently of any completeness metadata.
    assert (dependencies["file"], dependencies["symbol"], dependencies["line"]) == ("cart.py", "subtotal", 3)
    assert dependencies["dependencies_found"] == ["apply_rate", "unit_rate"]
    expected = ast.parse(sources["cart.py"]).body[1:]
    actual = ast.parse(dependencies["sliced_code"]).body
    assert [ast.dump(node) for node in actual] == [ast.dump(node) for node in expected]
    assert audit["success"] is True, audit
    assert audit["root"] == str(root.resolve()), audit
    assert audit["total_dependencies"] == 1, audit
    assert audit["vulnerability_count"] == 0, audit
    assert audit["audit_coverage"] == "limited_static_signatures", audit
    assert audit["advisory_data_current"] is False, audit
    assert audit["advisory_error"] == "offline test fixture", audit
    assert all((root / path).read_text(encoding="utf-8") == code for path, code in sources.items())
