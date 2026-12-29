"""Check CASE136 hotspot ranking against an isolated, known Git history."""
import asyncio
import os
import subprocess

from case_repo_stdio_support import index_fixture, repo_hub, repo_session
from tests.agent_fixture_support import bootstrap_project


def test_hotspots_rank_recent_commits_with_equal_source_complexity(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    for key in tuple(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)

    def git(*args):
        subprocess.run(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
            cwd=root, check=True, capture_output=True, timeout=10,
        )

    git("init", "--template=")
    bootstrap_project(root)
    # Give both files one branch. Put the busier one last alphabetically.
    quiet, busy = "archive.py", "pricing.py"
    sources = {quiet: "def archive(age):\n    if age > 30:\n        return True\n    return False\n"}
    (root / quiet).write_text(sources[quiet], encoding="utf-8")
    for price in (3, 5, 7):
        sources[busy] = f"def price_for(units):\n    if units > 0:\n        return units * {price}\n    return 0\n"
        (root / busy).write_text(sources[busy], encoding="utf-8")
        git("add", "--", quiet, busy)
        git("commit", "-m", f"Set price to {price}", "--", quiet, busy)

    async def exchange(config):
        async with repo_session(config) as call:
            return await call("hotspots", root, days=30, limit=2)

    with repo_hub(tmp_path, monkeypatch, root) as (app, config, _):
        index_fixture(app, root, sources)
        result = asyncio.run(exchange(config))

    assert [(row["path"], row["churn_commits"]) for row in result["hotspots"]] == [
        (busy, 3), (quiet, 1),
    ], result
    first, second = result["hotspots"]
    assert first["hotspot_score"] > second["hotspot_score"] > 0
    for row in result["hotspots"]:
        source = sources[row["path"]]
        assert row["complexity"] == 2
        assert row["lines_of_code"] == len(source.splitlines())
        assert (root / row["path"]).read_text(encoding="utf-8") == source
