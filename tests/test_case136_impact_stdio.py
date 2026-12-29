"""CASE136 impact scope through a checkout-backed stdio child and loopback Hub."""
import asyncio
import os
from pathlib import Path
import subprocess

from case_repo_stdio_support import repo_hub, repo_session
from local_ai_hub import http_server


def test_case136_impact_reads_index_and_head_scopes_without_git_changes(tmp_path, monkeypatch):
    src = Path(__file__).resolve().parents[1] / "src"
    assert Path(http_server.__file__).resolve().is_relative_to(src)
    root = tmp_path / "impact"
    root.mkdir()
    for key in list(os.environ):
        if key.upper().startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "0")

    def git(*args):
        return subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-c", "user.name=Fixture",
             "-c", "user.email=fixture@example.invalid", *args],
            cwd=root, check=True, capture_output=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout

    git("init", "-q")
    assert Path(os.fsdecode(git("rev-parse", "--show-toplevel").strip())).resolve() == root.resolve()
    files = ("index_only.py", "both.py", "worktree_only.py")
    for name in files:
        (root / name).write_bytes(b"def value(): return 0\n")
    git("add", "--", *files)
    git("commit", "-qm", "Synthetic baseline")
    for name in files:
        (root / name).write_bytes(b"def value(): return 1\n")
    git("add", "--", "index_only.py", "both.py")
    # Undo the edit on disk only. Neither scope equals the unstaged diff.
    (root / "index_only.py").write_bytes(b"def value(): return 0\n")
    expected = {True: ["both.py", "index_only.py"], False: ["both.py", "worktree_only.py"]}
    assert git("diff", "--cached", "--name-only").decode().splitlines() == expected[True]
    assert git("diff", "--name-only", "HEAD").decode().splitlines() == expected[False]

    def snapshot():
        return (git("rev-parse", "HEAD"), (root / ".git/index").read_bytes(),
                git("ls-files", "--stage", "-z"),
                git("status", "--porcelain=v1", "-z", "--untracked-files=all"),
                tuple((root / name).read_bytes() for name in files))

    before = snapshot()
    observed = []

    class Handler(http_server.Handler):
        def _read_json(self, *args, **kwargs):
            payload = super()._read_json(*args, **kwargs)
            if self.path == "/api/repo/impact":
                observed.append((payload["root"], payload["staged"]))
            return payload

    async def exchange(config):
        async with repo_session(config) as call:
            for staged, paths in expected.items():
                data = await call("impact", root, staged=staged)
                assert sorted(data["changed_files"]) == paths, data
                assert snapshot() == before

    with repo_hub(tmp_path, monkeypatch, root, handler=Handler) as (_, config, _):
        asyncio.run(exchange(config))
    assert observed == [(str(root), True), (str(root), False)]
    assert snapshot() == before
