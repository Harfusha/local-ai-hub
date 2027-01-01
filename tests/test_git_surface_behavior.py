"""Verify Git observations and change analysis through public HTTP and MCP."""
import json
import subprocess
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen

import pytest

from local_ai_hub import client as client_module, mcp_server
from local_ai_hub.features import FeatureSet
from tests.test_http_post_repository_analysis_baseline import _post, public_http_hub


@pytest.fixture
def git_surface(public_http_hub):
    base, app, directory = public_http_hub
    root = directory / "repository"
    root.mkdir()
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE)
    git("init")
    git("config", "user.name", "Hub Test")
    git("config", "user.email", "hub-test@example.invalid")
    file = root / "payment.py"
    file.write_text("def settle(amount):\n    return amount\n", encoding="utf-8")
    (root / "consumer.py").write_text("from payment import settle\n\ndef process():\n    return settle(1)\n", encoding="utf-8")
    git("add", "payment.py", "consumer.py")
    git("commit", "-m", "Introduce payment settlement")
    file.write_text("def settle(amount, fee):\n    return amount + 1\n", encoding="utf-8")
    return base, app, str(root)


def _http(surface, method, path, **fields):
    base, _, root = surface
    payload = {"root": root, **fields}
    if method == "GET":
        with urlopen(f"{base}{path}?{urlencode(payload)}", timeout=15) as response:
            result = json.load(response)
            assert response.status == 200
    else:
        status, result = _post(base, path, payload)
        assert status == 200, result
    assert result["success"] is True, result
    return result


def _status(result):
    assert result["is_git"] is True
    assert "payment.py" in result["modified"]


def _diff(result):
    assert "payment.py" in result["changed_files"]
    assert "+    return amount + 1" in result["diff"]


def _history(result):
    assert any("Introduce payment settlement" in item["message"] for item in result["commits"])


def _changes(result):
    assert result["total_files"] == 1
    assert result["clusters"]
    assert "payment.py" in json.dumps(result["clusters"])


def test_http_get_git_status(git_surface):
    result = _http(git_surface, "GET", "/api/git/status")
    assert result["is_git"] is True
    _status(result)


def test_http_post_git_status(git_surface):
    result = _http(git_surface, "POST", "/api/git/status")
    assert result["is_git"] is True
    _status(result)


def test_http_get_git_diff(git_surface):
    result = _http(git_surface, "GET", "/api/git/diff")
    assert "payment.py" in result["changed_files"]
    _diff(result)


def test_http_post_git_diff(git_surface):
    result = _http(git_surface, "POST", "/api/git/diff")
    assert "payment.py" in result["changed_files"]
    _diff(result)


def test_http_get_git_history(git_surface):
    result = _http(git_surface, "GET", "/api/git/history_search", query="settlement")
    assert any("Introduce payment settlement" in item["message"] for item in result["commits"])
    _history(result)


def test_http_post_git_history(git_surface):
    result = _http(git_surface, "POST", "/api/git/history_search", query="settlement")
    assert any("Introduce payment settlement" in item["message"] for item in result["commits"])
    _history(result)


def test_http_repo_git_status(git_surface):
    result = _http(git_surface, "POST", "/api/repo/git_status")
    assert result["dirty"] is True and "payment.py" in result["changed_paths"]


def test_http_split_changes(git_surface):
    result = _http(git_surface, "POST", "/api/repo/split_changes")
    assert result["total_files"] == 1
    _changes(result)


def test_http_delta_pagination_returns_stable_complete_pages(git_surface):
    from pathlib import Path

    base = _http(git_surface, "POST", "/api/repo/split_changes", mode="summary")
    assert base["baseline_stored"] is True
    previous_revision = base["observed_change_set_id"]

    _, _, root = git_surface
    for name in ("alpha", "bravo", "charlie"):
        (Path(root) / f"{name}.py").write_text(f"VALUE = {name!r}\n", encoding="utf-8")

    current = _http(git_surface, "POST", "/api/repo/split_changes", mode="summary")
    current_revision = current["observed_change_set_id"]
    expected_keys = {
        group["group_key"] for group in current["clusters"]
    } - {
        group["group_key"] for group in base["clusters"]
    }
    assert len(expected_keys) > 1, current

    def page(offset, continuation_revision=None):
        return _http(
            git_surface,
            "POST",
            "/api/repo/split_changes",
            mode="delta",
            expected_revision=previous_revision,
            current_observed_change_set_id=current_revision,
            limit=1,
            offset=offset,
            continuation_revision=continuation_revision,
        )

    first = page(0)
    assert first["projection_mode"] == "delta"
    assert first["has_more"] is True
    assert first["next_offset"] == 1
    assert isinstance(first["continuation_revision"], str)
    first_keys = [group["group_key"] for group in first["clusters"]]
    assert len(first_keys) == 1

    replay = page(0)
    assert replay["clusters"] == first["clusters"]
    assert replay["continuation_revision"] == first["continuation_revision"]

    (Path(root) / "later.py").write_text("VALUE = 'later'\n", encoding="utf-8")

    all_keys = list(first_keys)
    all_groups = list(first["clusters"])
    cursor = first["next_offset"]
    continuation_revision = first["continuation_revision"]
    last = first
    while last["has_more"]:
        last = page(cursor, continuation_revision)
        all_keys.extend(group["group_key"] for group in last["clusters"])
        all_groups.extend(last["clusters"])
        cursor = last["next_offset"]
        continuation_revision = last["continuation_revision"]

    assert len(all_keys) == len(set(all_keys))
    assert set(all_keys) == expected_keys
    assert "later.py" not in json.dumps(all_groups)
    assert last["baseline_stored"] is True
    assert last["continuation_revision"] is None


def test_delta_pagination_continuation_binds_snapshot_identity():
    from local_ai_hub.change_plan_delta import _continuation_revision

    result = {
        "root": "C:/repo",
        "git_snapshot_metadata": {"git_dir": "C:/repo/.git"},
        "snapshot_fingerprint": "fingerprint-a",
        "observed_change_set_id": "a" * 64,
    }
    empty = {}
    original = _continuation_revision(result, "b" * 64, empty, empty, 1)
    for changed in (
        {**result, "root": "C:/other"},
        {**result, "git_snapshot_metadata": {"git_dir": "C:/other/.git"}},
        {**result, "snapshot_fingerprint": "fingerprint-b"},
    ):
        assert _continuation_revision(changed, "b" * 64, empty, empty, 1) != original


@pytest.mark.parametrize("failure", ["session", "page"])
def test_delta_pagination_fails_closed_when_snapshot_persistence_fails(git_surface, monkeypatch, failure):
    from pathlib import Path
    from local_ai_hub import change_snapshot_sessions

    base = _http(git_surface, "POST", "/api/repo/split_changes", mode="summary")
    _, _, root = git_surface
    (Path(root) / "alpha.py").write_text("VALUE = 'alpha'\n", encoding="utf-8")
    (Path(root) / "bravo.py").write_text("VALUE = 'bravo'\n", encoding="utf-8")
    current = _http(git_surface, "POST", "/api/repo/split_changes", mode="summary")

    def fail_persistence(*_args, **_kwargs):
        raise OSError("snapshot persistence unavailable")

    if failure == "session":
        monkeypatch.setattr(change_snapshot_sessions, "read_finalized_observation", lambda *_a, **_k: None)
        monkeypatch.setattr(change_snapshot_sessions, "create_session", fail_persistence)
    else:
        monkeypatch.setattr(change_snapshot_sessions, "read_path_page", fail_persistence)
    status, result = _post(
        git_surface[0],
        "/api/repo/split_changes",
        {
            "root": root,
            "mode": "delta",
            "expected_revision": base["observed_change_set_id"],
            "current_observed_change_set_id": current["observed_change_set_id"],
            "limit": 1,
            "offset": 0,
        },
    )
    assert 400 <= status < 600
    assert result["success"] is False
    assert result.get("has_more") is not True
    assert result.get("continuation_revision") is None
    assert result.get("continuation_token") is None


@pytest.fixture
def git_mcp(git_surface, monkeypatch):
    base, _, root = git_surface
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"features": {"agent_os": True}}))
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *_a, **_kw: root)
    monkeypatch.setattr(mcp_server, "load_operational_mode",
                        lambda *_a, **_kw: mcp_server.OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kw: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *_a, **_kw: None)
    monkeypatch.setattr(mcp_server, "_client_root", lambda value: value)
    monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {"server": {"port": urlsplit(base).port}})
    client = client_module.HubClient(auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    try:
        yield root
    finally:
        client.close()


def _mcp(root, action, **kwargs):
    result = mcp_server.local_ai_repo(action=action, root=root, **kwargs)
    assert result["success"] is True, result
    return result


def test_mcp_git_status(git_mcp):
    result = _mcp(git_mcp, "git_status")
    assert result["is_git"] is True
    _status(result)


def test_mcp_git_diff(git_mcp):
    result = _mcp(git_mcp, "git_diff")
    assert "payment.py" in result["changed_files"]
    _diff(result)


def test_mcp_git_history(git_mcp):
    result = _mcp(git_mcp, "git_history_search", query="settlement")
    assert any("Introduce payment settlement" in item["message"] for item in result["commits"])
    _history(result)


def test_mcp_git_log(git_mcp):
    result = _mcp(git_mcp, "git_log", limit=5)
    assert any("Introduce payment settlement" in item["message"] for item in result["commits"])
    _history(result)


def test_mcp_split_changes(git_mcp):
    result = _mcp(git_mcp, "split_changes")
    assert result["total_files"] == 1
    _changes(result)


def test_mcp_review_diff(git_mcp):
    result = _mcp(git_mcp, "review_diff", mode="ast")
    assert result["mode"] == "ast" and "payment.py" in result["changed_files"]
    assert result["diff_facts"]["additions"] == 2


def test_mcp_call_graph_diff(git_mcp):
    result = _mcp(git_mcp, "call_graph_diff")
    assert result["analysis_complete"] is True
    assert "Found 1 breaking call site" in result["summary"]


def test_mcp_semantic_diff(git_mcp):
    result = _mcp(git_mcp, "semantic_diff", old_code="def settle(x):\n    return x\n",
                  new_code="def settle(x):\n    return x + 1\n")
    assert result["logic_edits_detected"] is True
    assert result["behavior_equivalence_proven"] is False
