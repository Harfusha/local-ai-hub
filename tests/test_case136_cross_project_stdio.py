"""Use real project identities and both local indexes for CASE136."""
import asyncio

from case_repo_stdio_support import repo_hub, repo_session
from tests.agent_fixture_support import bootstrap_project


def test_cross_project_callers_and_coverage(tmp_path, monkeypatch):
    backend = tmp_path / "backend"
    client = tmp_path / "client"
    roots = [str(backend), str(client)]
    assert bootstrap_project(backend) != bootstrap_project(client)
    sources = {
        backend / "pricing.py": "def calculate_invoice(units):\n    return units * 5\n",
        client / "cart.py": "from pricing import calculate_invoice\ntotal = calculate_invoice(3)\n",
        backend / "shared.py": "def same_location(): return 1\n",
        client / "shared.py": "def same_location(): return 2\n",
    }
    for path, code in sources.items():
        path.write_text(code, encoding="utf-8")

    async def exchange(config):
        async with repo_session(config) as call:
            graph = await call("cross_project_graph", backend, project_roots=roots)
            symbols = await call("cross_project_symbols", backend, project_roots=roots, query="calculate_invoice")
            impact = await call("cross_project_impact", backend, project_roots=roots, query="calculate_invoice")
            collisions = await call("cross_project_symbols", backend, project_roots=roots, query="same_location")
            return graph, symbols, impact, collisions

    with repo_hub(tmp_path, monkeypatch, backend, client) as (app, config, _):
        for path in sources:
            for index in (app.services.deterministic, app.code_index):
                result = index.update_files_batch(str(path.parent), [path.name])
                assert result["success"], result
        graph, symbols, impact, collisions = asyncio.run(exchange(config))

    assert graph["projects"] == 2, graph
    assert {row["root"] for row in graph["coverage"]["roots"]} == set(roots), graph
    assert all(row["indexed_file_rows"] == 2 for row in graph["coverage"]["roots"])
    assert graph["coverage"]["observation_complete"] is False
    assert {(hit["repo"], hit["path"], hit["line"], hit["name"]) for hit in collisions["symbols"]} == {
        (root, "shared.py", 1, "same_location") for root in roots
    }
    assert any(row["name"] == "calculate_invoice" and row["repo"] == roots[0]
               for row in symbols["symbols"]), symbols
    assert impact["origin_repo"] == roots[0], impact
    assert impact["impacted_repos"] == [roots[1]], impact
    assert impact["cross_boundary_references_count"] >= 1
    assert all(path.read_text(encoding="utf-8") == code for path, code in sources.items())
