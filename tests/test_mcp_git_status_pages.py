from __future__ import annotations

import asyncio
from copy import deepcopy
import json

import pytest

from local_ai_hub import mcp_server


def _canonical_status(root: str) -> dict:
    modified = [f"modified/{index:03d}.py" for index in range(65)]
    staged = [f"staged/{index:03d}.py" for index in range(3)]
    untracked = [f"untracked/{index:03d}.py" for index in range(4)]
    conflicts = [f"conflicts/{index:03d}.py" for index in range(2)]
    renames = [
        {"from": "renames/old.py", "to": "renames/new.py", "kind": "rename"},
        {"from": "copies/source.py", "to": "copies/new.py", "kind": "copy"},
    ]
    return {
        "success": True,
        "is_git": True,
        "root": root,
        "branch": "fixture-main",
        "status_complete": True,
        "modified": modified,
        "modified_count": len(modified),
        "staged": staged,
        "staged_count": len(staged),
        "untracked": untracked,
        "untracked_count": len(untracked),
        "conflicts": conflicts,
        "conflict_count": len(conflicts),
        "renames": renames,
    }


def _expected_entries(status: dict) -> list[dict]:
    entries = []
    for kind in ("modified", "staged", "untracked", "conflicts"):
        entry_kind = "conflict" if kind == "conflicts" else kind
        entries.extend({"kind": entry_kind, "path": path} for path in status[kind])
    entries.extend(
        {"kind": row["kind"], "from": row["from"], "to": row["to"]}
        for row in status["renames"]
    )
    return entries


@pytest.fixture
def status_client(monkeypatch, tmp_path):
    status = _canonical_status(str(tmp_path))
    calls = []

    def get(*args, **kwargs):
        calls.append((args, kwargs))
        return deepcopy(status)

    monkeypatch.setattr(mcp_server.CLIENT, "get", get)
    monkeypatch.setattr(mcp_server.FEATURES, "repo", True)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)

    def call(*, profile: str, budget: int, offset: int = 0,
             revision: str | None = None, path: str | None = None):
        args = {
            "action": "git_status",
            "root": str(tmp_path),
            "max_response_tokens": budget,
            "response_profile": profile,
            "file_offset": offset,
        }
        if revision is not None:
            args["expected_revision"] = revision
        if path is not None:
            args["path"] = path
        contents, structured = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", args))
        result = json.loads(contents[0].text)
        assert result == structured
        return result

    return status, calls, call


@pytest.mark.parametrize(("profile", "budget"), [("minimal", 600), ("compact", 2000)])
def test_git_status_pages_cover_canonical_inventory_without_gaps(status_client, profile, budget):
    status, _calls, call = status_client
    expected = _expected_entries(status)
    page = call(profile=profile, budget=budget)
    revision = page["inventory_revision"]
    observed = []
    offset = 0

    for _ in range(len(expected) + 2):
        assert page["inventory_revision"] == revision
        assert page["total_entries"] == len(expected)
        assert page["returned_count"] == len(page["entries"])
        assert page["returned_count"] > 0
        assert page["file_offset"] == offset
        observed.extend(page["entries"])
        if not page["has_more"]:
            assert page["next_offset"] is None
            break
        assert page["next_offset"] == offset + page["returned_count"]
        offset = page["next_offset"]
        page = call(profile=profile, budget=budget, offset=offset, revision=revision)
    else:
        pytest.fail("git_status pagination did not terminate")

    assert observed == expected


def test_git_status_rejects_nonzero_offset_without_inventory_revision(status_client):
    _status, calls, call = status_client
    result = call(profile="minimal", budget=600, offset=1)
    assert not calls
    assert result["success"] is False
    assert result.get("entries", []) == []


def test_git_status_rejects_stale_revision_after_inventory_changes(status_client):
    status, _calls, call = status_client
    first = call(profile="compact", budget=2000)
    assert first["has_more"] is True
    status["modified"][0] = "modified/replaced-after-first-page.py"
    result = call(
        profile="compact",
        budget=2000,
        offset=first["next_offset"],
        revision=first["inventory_revision"],
    )
    assert result["success"] is False
    assert result.get("entries", []) == []


def test_git_status_page_cannot_clip_a_long_name_and_advance(status_client):
    status, _, call = status_client
    status["modified"][0] = "long/" * 500 + "end.py"
    refused = call(profile="compact", budget=512)
    assert refused["success"] is False and refused["status_code"] == 413
    assert "next_offset" not in refused and "entries" not in refused


def test_git_status_page_scope_filters_the_canonical_inventory(status_client):
    _status, _calls, call = status_client
    page = call(profile="minimal", budget=600, path="modified")
    revision = page["inventory_revision"]
    observed = []
    offset = 0
    for _ in range(67):
        assert page["inventory_revision"] == revision
        observed.extend(page["entries"])
        if not page["has_more"]:
            break
        offset = page["next_offset"]
        page = call(
            profile="minimal", budget=600, path="modified",
            offset=offset, revision=revision,
        )
    else:
        pytest.fail("scoped git_status pagination did not terminate")

    assert len(observed) == 65
    assert all(
        row["kind"] == "modified" and row["path"].startswith("modified/")
        for row in observed
    )
