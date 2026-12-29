"""CASE136 call_graph_diff using two committed revisions of a disposable project."""

import asyncio
import json
import os
import subprocess
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path

from case_repo_stdio_support import repo_hub, repo_session


def test_call_graph_diff_http_preserves_revision_analysis_completeness(tmp_path, monkeypatch):
    root = tmp_path / "fixture"
    root.mkdir()
    # Keep Git discovery, index, signing and hooks isolated from the developer checkout.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def git(*args):
        return subprocess.run(
            ["git", "-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "-c", "user.name=Fixture",
             "-c", "user.email=fixture@example.invalid", *args],
            cwd=root, env=env, check=True, capture_output=True, text=True, timeout=10,
        ).stdout

    git("init", "--quiet")
    assert Path(git("rev-parse", "--show-toplevel").strip()).resolve() == root.resolve()
    library = root / "pricing.py"
    library.write_text("def price(units, rate=1):\n    return units * rate\n", encoding="utf-8")
    (root / "consumer.py").write_text(
        "from pricing import price\nstandard = price(3)\ncustom = price(3, 5)\n", encoding="utf-8",
    )
    git("add", "--", "pricing.py", "consumer.py")
    git("commit", "-qm", "Optional rate")
    base = git("rev-parse", "HEAD").strip()
    library.write_text("def price(units, rate):\n    return units * rate\n", encoding="utf-8")
    git("add", "--", "pricing.py")
    git("commit", "-qm", "Require explicit rate")
    head = git("rev-parse", "HEAD").strip()
    assert base != head and git("rev-parse", "HEAD^").strip() == base
    assert git("status", "--porcelain") == ""
    diff = git("diff", "--no-color", base, head, "--", "pricing.py")
    assert "-def price(units, rate=1):" in diff and "+def price(units, rate):" in diff

    async def exchange():
        async with repo_session(config) as call:
            graph = await call("call_graph_diff", root, diff=diff)
            semantic = await call("semantic_diff", root, old_code=git("show", f"{base}:pricing.py"),
                                  new_code=git("show", f"{head}:pricing.py"))
            return graph, semantic

    with repo_hub(tmp_path, monkeypatch, root) as (_, config, server):
        with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=10)) as client:
            client.request("POST", "/api/repo/call_graph_diff", json.dumps({"root": str(root), "diff": diff}),
                           {"Content-Type": "application/json", "Connection": "close"})
            with client.getresponse() as response:
                body = json.loads(response.read())
                assert response.status == 200 and body["success"] is True, body
        graph, semantic = asyncio.run(exchange())

    assert graph["analysis_complete"] is True, graph
    assert graph["breaking_callers"] == body["breaking_callers"], graph
    assert semantic["logic_edits_detected"] is True, semantic
    assert semantic["behavior_equivalence_proven"] is False, semantic

    assert body["analysis_complete"] is True, body
    assert not body.get("truncated") and not body.get("partial"), body
    assert [change["symbol"] for change in body["modified_symbols"]] == ["price"], body
    assert body["impacted_files"] == ["consumer.py"], body
    caller, = body["breaking_callers"]
    assert (caller["file"], caller["line"], caller["callee"]) == ("consumer.py", 2, "price")
    assert caller["snippet"] == "price(3)" and "Missing required" in caller["reason"]
    assert git("rev-parse", "HEAD").strip() == head
    assert git("status", "--porcelain") == ""
