from __future__ import annotations

import asyncio
import json
import subprocess
from http.server import ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from local_ai_hub import http_server, mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.deterministic_security import DeterministicSecurityMixin


@pytest.fixture
def git_status_loopback(tmp_path, monkeypatch):
    """Real Git porcelain -> authorized HTTP -> HubClient -> registered MCP."""
    root = tmp_path / "repo"
    root.mkdir()

    def git(*args, expected=0):
        result = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, check=False,
        )
        assert result.returncode == expected, result.stderr.decode(errors="replace")
        return result

    git("init", "-q", "-b", "fixture-main")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    for path in ("src/conflict.py", "other/conflict.py", "src/old.py",
                 "other/old.py", "clean/untouched.py"):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path + "\n", encoding="utf-8")
    (root / "dst").mkdir()
    git("add", ".")
    git("commit", "-qm", "base")
    git("checkout", "-qb", "fixture-side")
    for path in ("src/conflict.py", "other/conflict.py"):
        (root / path).write_text("side\n", encoding="utf-8")
    git("commit", "-qam", "side")
    git("checkout", "-q", "fixture-main")
    for path in ("src/conflict.py", "other/conflict.py"):
        (root / path).write_text("main\n", encoding="utf-8")
    git("commit", "-qam", "main")
    git("merge", "--no-edit", "fixture-side", expected=1)
    git("mv", "src/old.py", "dst/new.py")
    git("mv", "other/old.py", "other/new.py")

    engine = SimpleNamespace(_root=lambda value: value)
    get_status = DeterministicSecurityMixin.git_status.__get__(engine)
    observations = []
    def observed_status(value):
        result = get_status(value)
        observations.append(result)
        return result
    engine.git_status = observed_status
    state = tmp_path / "state"
    state.mkdir()
    config = {"server": {"state_dir": str(state), "bind": "127.0.0.1"},
              "security": {"allowed_roots": [str(root)]}, "telemetry": {"mode": "off"}}
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config=config, deterministic=engine))
    monkeypatch.setattr(mcp_server.FEATURES, "repo", True)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    calls = []

    class CountingHandler(http_server.Handler):
        def do_GET(self):
            calls.append(urlsplit(self.path).path)
            return super().do_GET()

    with ThreadingHTTPServer(("127.0.0.1", 0), CountingHandler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = HubClient(auto_start=False)
        client._http_host, client._http_port = server.server_address
        client.base_url = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setattr(mcp_server, "CLIENT", client)

        def call(path, *, success=True, **paging):
            args = {"action": "git_status", "root": str(root),
                    "max_response_tokens": 2000, "response_profile": "compact", **paging}
            if path is not None:
                args["path"] = path
            before = len(calls)
            raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", args))
            contents, structured = raw
            result = json.loads(contents[0].text)
            assert result == structured
            assert calls[before:] == ["/api/git/status"]
            assert len(observations) == before + 1
            assert result.get("success") is success, result
            return result, observations[-1]

        try:
            yield call
        finally:
            client._drop_connection()
            server.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive()


def test_nested_git_root_scopes_real_http_and_mcp_paths(git_status_loopback, tmp_path):
    root = tmp_path / "repo"
    src = root / "src"
    result, observed = git_status_loopback("./conflict.py", root=str(src))
    assert observed["conflicts"] == ["conflict.py"]
    assert observed["staged"] == ["old.py"]
    assert observed["renames"] == []
    assert result["conflicts"] == ["conflict.py"]
    assert result["clean"] is False
    clean, observed = git_status_loopback(None, root=str(root / "clean"), file_offset=0)
    assert clean["entries"] == []
    assert observed["conflicts"] == []
    assert observed["staged"] == []


@pytest.mark.parametrize("scope,find,renames,clean", [
    ("src/conflict.py", ["src/conflict.py"], [], False),
    ("src/old.py", [], [{"from": "src/old.py", "to": "dst/new.py", "kind": "rename"}], False),
    ("dst/new.py", [], [{"from": "src/old.py", "to": "dst/new.py", "kind": "rename"}], False),
    ("clean", [], [], True),
])
def test_scoped_real_git_status_conflicts_and_rename_endpoints(git_status_loopback, scope, find, renames, clean):
    result, observed = git_status_loopback(scope)
    assert observed["status_complete"] is True
    assert observed["conflicts"] == ["other/conflict.py", "src/conflict.py"]
    assert len(observed["renames"]) == 2
    assert result.get("clean") is clean
    assert result.get("conflict_count") == len(find)
    assert result.get("conflicts", []) == find
    assert result.get("renames", []) == renames
    assert result.get("status_complete") is True
    assert result.get("truncated") is not True
    assert "other/" not in json.dumps(result)


def test_scoped_real_git_status_normalizes_aliases_before_deciding_clean(git_status_loopback, tmp_path):
    for scope in ("./src/conflict.py", "src//./conflict.py", str(tmp_path / "repo/src/conflict.py")):
        result, _ = git_status_loopback(scope)
        assert result["clean"] is False
        assert result["conflicts"] == ["src/conflict.py"]
        assert "other/" not in json.dumps(result)
    root, _ = git_status_loopback(".")
    assert root["clean"] is False and root["conflict_count"] == 2
    renamed, _ = git_status_loopback("./src/old.py")
    assert renamed["clean"] is False and renamed["rename_count"] == 1


def test_real_git_status_pages_reach_hidden_names_and_refuse_changed_inventory(git_status_loopback, tmp_path):
    root = tmp_path / "repo"
    names = [f"změna {i:03}.txt" for i in range(61)]
    for name in names:
        (root / name).write_text("fixture", encoding="utf-8")
    page, observed = git_status_loopback(None, file_offset=0)
    revision = page["inventory_revision"]
    assert page["has_more"] and page["next_offset"] == len(page["entries"])
    entries = list(page["entries"])
    while page["has_more"]:
        page, _ = git_status_loopback(None, file_offset=page["next_offset"], expected_revision=revision)
        assert page["file_offset"] == len(entries) and page["returned_count"] > 0
        entries.extend(page["entries"])
    assert page["next_offset"] is None and len(entries) == page["total_entries"]
    assert [row["path"] for row in entries if row["kind"] == "untracked"] == names
    assert [row for row in entries if row["kind"] == "rename"] == observed["renames"]
    (root / "late.txt").write_text("later", encoding="utf-8")
    refused, _ = git_status_loopback(None, success=False, file_offset=1, expected_revision=revision)
    assert refused["error_code"] == "git_status_inventory_changed" and "entries" not in refused


def test_unscoped_real_git_status_is_unchanged(git_status_loopback):
    result, observed = git_status_loopback(None)
    assert result["conflict_count"] == 2
    assert result["conflicts"] == observed["conflicts"]
    assert result["renames"] == observed["renames"]
    assert "clean" not in result and "rename_count" not in result


def _canonical_status(**changes):
    return {"success": True, "is_git": True, "status_complete": True,
            "modified": [], "modified_count": 0, "staged": [], "staged_count": 0,
            "untracked": [], "untracked_count": 0, "conflicts": [], "conflict_count": 0,
            "renames": [], **changes}


def test_scope_matches_windows_aliases_without_folding_posix_names():
    from local_ai_hub.mcp_tools_repo import _scope_git_status

    status = _canonical_status(root=r"C:\repo", modified=["Src/Name.py"], modified_count=1)
    for scope in (r".\src\name.py", "c:/REPO/src/Name.py", "Src/./Name.py"):
        result = _scope_git_status(status, scope)
        assert result["clean"] is False and result["modified"] == ["Src/Name.py"]
    status.update(root="/repo", modified=["Src/Name.py", " file "], modified_count=2)
    assert _scope_git_status(status, "src/name.py")["clean"] is True
    assert _scope_git_status(status, " file ")["modified"] == [" file "]
    failed = _scope_git_status({**status, "success": False, "terminal": False}, "clean")
    assert "clean" not in failed and failed["terminal"] is False
    assert "Src/Name.py" not in str(failed)


@pytest.mark.parametrize("scope", ["../outside", "folder/../src", "/repo2/file", "D:/repo/file", "a\\..\\b", "a\x00b"])
def test_unresolvable_scope_never_reports_clean_or_exposes_other_paths(scope):
    from local_ai_hub.mcp_tools_repo import _scope_git_status

    status = _canonical_status(root="/repo", modified=["other/private.py"], modified_count=1)
    result = _scope_git_status(status, scope)
    assert result["success"] is False
    assert "clean" not in result and "other/private.py" not in str(result)


def test_git_status_pages_refuse_incomplete_inputs_and_preserve_empty_inventory():
    from local_ai_hub.git_status_page import status_page, valid_page

    raw = _canonical_status(root="/fixture", branch="main")
    page = status_page(raw, "", 0, None)
    assert valid_page(page)
    assert page["entries"] == [] and page["has_more"] is False and page["next_offset"] is None
    for changes in ({"truncated": True}, {"modified_count": 1}, {"status_complete": False},
                    {"staged_count": True}, {"renames": [{"kind": "rename", "from": "old"}]}):
        result = status_page({**raw, **changes}, "", 0, None)
        assert result["error_code"] == "git_status_incomplete" and "entries" not in result
    for scope, branch in (("sub", "main"), ("", "other")):
        result = status_page({**raw, "branch": branch}, scope, 0, page["inventory_revision"])
        assert result["error_code"] == "git_status_inventory_changed" and "entries" not in result


def test_copy_source_is_not_dirty_and_malformed_rename_is_not_clean():
    from local_ai_hub.mcp_tools_repo import _scope_git_status
    payload = _canonical_status(staged=["dst/new.py"], staged_count=1,
                                renames=[{"from": "src/original.py", "to": "dst/new.py", "kind": "copy"}])
    source = _scope_git_status(payload, "src/original.py")
    assert source["clean"] is True and source["rename_count"] == 0
    destination = _scope_git_status(payload, "dst/new.py")
    assert destination["clean"] is False and destination["rename_count"] == 1
    assert destination["renames"] == payload["renames"]

    malformed = _scope_git_status(_canonical_status(renames=[
        {"from": "other/private.py", "to": None, "kind": "rename"},
        {"from": "other/hidden.py", "to": "src/invalid.py", "kind": ["rename"]},
    ]), "src")
    assert malformed.get("clean") is not True
    assert malformed["status_complete"] is False and malformed["truncated"] is True
    assert "rename_count" not in malformed and "other/private.py" not in str(malformed)
    incomplete = _scope_git_status(_canonical_status(status_complete=False), "src")
    assert incomplete.get("clean") is not True and incomplete["status_complete"] is False
    nonrepo = _scope_git_status(_canonical_status(is_git=False), "src")
    assert nonrepo["success"] is True and nonrepo["status_complete"] is True
    assert "clean" not in nonrepo and nonrepo.get("truncated") is not True


@pytest.mark.parametrize("max_tokens", [500, 3000])
def test_scoped_conflict_and_rename_counts_survive_response_budget(monkeypatch, tmp_path, max_tokens):
    conflicts = [f"src/conflicted-long-path-{i:03}.py" for i in range(67)]
    renames = [{"from": f"src/removed-long-path-{i:03}.py", "to": f"dst/new-long-path-{i:03}.py",
                "kind": "rename"} for i in range(67)]
    payload = _canonical_status(
        conflicts=[*conflicts, "other/unrelated-conflict.py"], conflict_count=68,
        staged=[row["to"] for row in renames] + ["other/unrelated-new.py"], staged_count=68,
        renames=[*renames, {"from": "other/unrelated-old.py", "to": "other/unrelated-new.py", "kind": "rename"}],
    )
    calls = []
    def get(path, **_kwargs):
        calls.append(path)
        return payload
    monkeypatch.setattr(mcp_server.FEATURES, "repo", True)
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(get=get))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    args = {"action": "git_status", "root": str(tmp_path), "path": "src",
            "max_response_tokens": max_tokens, "response_profile": "compact"}
    contents, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", args))
    assert json.loads(contents[0].text) == result
    assert len(calls) == 1
    assert result["success"] is True
    assert result["clean"] is False and result["status_complete"] is True
    assert result["conflict_count"] == result["rename_count"] == 67
    assert result.get("truncated") is True or result.get("response_budget", {}).get("truncated") is True
    assert all(row in renames for row in result.get("renames", []))
    assert all(path in conflicts for path in result.get("conflicts", []))
    assert "other/" not in json.dumps(result)
