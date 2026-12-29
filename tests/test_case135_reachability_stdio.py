"""Compare CASE135 compact results with complete fixture lists."""
from __future__ import annotations

import asyncio
from pathlib import Path

from case_repo_stdio_support import repo_hub, repo_session


def test_reachability_limit_keeps_counts_and_distinct_symbol_lists(tmp_path, monkeypatch):
    fixture = Path(__file__).resolve().parents[1] / "docs/agent-evaluation/fixtures/alpha"
    root = tmp_path / "alpha"
    for item in fixture.rglob("*"):
        if item.suffix not in {".py", ".md", ".php"} or ".serena" in item.parts:
            continue
        target = root / item.relative_to(fixture)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(item.read_bytes())

    async def exchange(config):
        async with repo_session(config) as call:
            return await call("reachability_dead_code", root, limit=1, response_profile="compact")

    with repo_hub(tmp_path, monkeypatch, root) as (app, config, _):
        full = app.services.deterministic.reachability_dead_code(str(root))
        page = asyncio.run(exchange(config))

    assert page["success"] and page["request_id"]
    assert full["complete"] is page["complete"] is False
    assert page["truncated"] is True
    # Compact output suppresses envelope diagnostics. Absence is not false.
    assert "response_budget" not in page
    assert page["total_symbols"] == full["total_symbols"] == 15
    assert page["reachable_symbols_count"] == full["reachable_symbols_count"] == 4
    for key, expected, name, line in (
        ("unreachable_symbols", 7, "post_task", 4),
        ("ambiguous_symbols", 4, "checkpoint_task", 9),
    ):
        assert page[key + "_count"] == len(full[key]) == expected
        assert page[key] == full[key][:1]
        assert page[key][0]["name"] == name
        assert page[key][0]["file"] == "src/demo_api/routes.py"
        assert page[key][0]["line"] == line
    assert page["dead_code_count"] == page["unreachable_symbols_count"]
    assert page["total_symbols"] == (
        page["reachable_symbols_count"] + page["dead_code_count"] + page["ambiguous_symbols_count"]
    )
