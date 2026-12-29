"""CASE136 checks concrete route evidence in a synthetic backend and client."""
import asyncio

from case_repo_stdio_support import index_fixture, repo_hub, repo_session
from tests.agent_fixture_support import bootstrap_project


def test_case136_cross_repo_contract_matches_source_calls(tmp_path, monkeypatch):
    backend = tmp_path / "backend"
    frontend = tmp_path / "frontend"
    assert bootstrap_project(backend) != bootstrap_project(frontend)
    sources = {
        backend / "orders.py": (
            "from fastapi import FastAPI\n"
            "app = FastAPI()\n"
            "@app.get('/api/orders')\n"
            "def list_orders():\n    return []\n"
            "@app.get('/api/stock')\n"
            "def stock():\n    return {}\n"
        ),
        frontend / "cart.js": (
            "export const orders = () => fetch('/api/orders');\n"
            "export const create = () => axios.post('/api/orders');\n"
            "export const total = () => fetch('/api/total');\n"
        ),
    }
    for path, code in sources.items():
        path.write_text(code, encoding="utf-8")

    async def exchange(config):
        async with repo_session(config) as call:
            return await call("cross_repo_contract", backend, path=str(frontend))

    with repo_hub(tmp_path, monkeypatch, backend, frontend) as (app, config, _):
        for path in sources:
            index_fixture(app, path.parent, [path.name])
        result = asyncio.run(exchange(config))

    assert all(path.read_text(encoding="utf-8") == code for path, code in sources.items())
    # Check only these literal call sites. Matching them does not establish
    # complete coverage of dynamically constructed client requests.
    assert result["matched_contracts_count"] == 1, result
    match, = result["matched"]
    assert (match["file"], match["line"], match["method"], match["path"], match["backend_handler"]) == (
        "cart.js", 1, "GET", "/api/orders", "list_orders",
    )
    issues = {(row["file"], row["line"], row["method"], row["path"]): row["issue"]
              for row in result["violations"]}
    assert "Method mismatch" in issues[("cart.js", 2, "POST", "/api/orders")]
    assert "not defined" in issues[("cart.js", 3, "GET", "/api/total")]
    assert result["violations_count"] == 2
    assert result["uncalled_backend_endpoints"] == ["/api/stock"]
