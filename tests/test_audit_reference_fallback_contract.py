"""Fallback references retain caller locations and honest index coverage."""

from __future__ import annotations

import copy
import sqlite3
from types import SimpleNamespace

import pytest

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.external_tools import ExternalCodeIntelligence
from local_ai_hub.repo_tools import RepositoryTools


def _fallback(index, root, *, limit=20):
    service = object.__new__(ExternalCodeIntelligence)
    service.code_index = index
    return service._fallback_code_index(
        str(root), "references", "target", "defs.py", limit=limit,
        reason="serena_unavailable_for_fixture",
    )


def test_reference_fallback_honors_large_limit(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "calls.py").write_text("def run():\n" + "    target()\n" * 150, encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    assert index.update_files_batch(str(root), ["calls.py"])["success"]
    result = _fallback(index, root, limit=150)
    assert result["references_count"] == 150
    assert result["has_more"] is False and result["truncated"] is False


def test_reference_next_limit_fits_remaining_window(tmp_path, monkeypatch):
    from local_ai_hub import code_index_symbols

    monkeypatch.setattr(code_index_symbols, "MAX_PAGE_WINDOW", 203)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "calls.py").write_text("def run():\n" + "    target()\n" * 205, encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    assert index.update_files_batch(str(root), ["calls.py"])["success"]
    page = index.find_referencing_symbols(str(root), "target", limit=100, offset=100)
    assert page["next_offset"] == 200 and page["next_limit"] == 3
    last = index.find_referencing_symbols(str(root), "target", limit=3, offset=200)
    assert last["references_count"] == 3 and last["window_exhausted"]
    assert "next_offset" not in last


@pytest.mark.parametrize("count", [100, 101])
def test_reference_cap_reports_only_observed_overflow(tmp_path, count):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "calls.py").write_text("def run():\n" + "    target()\n" * count, encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    assert index.update_files_batch(str(root), ["calls.py"])["success"]
    for result in (
        index.find_referencing_symbols(str(root), "target"),
        index.find_referencing_symbols(str(root), "target", path="calls.py"),
        _fallback(index, root, limit=100),
    ):
        assert result["references_count"] == len(result["references"]) == 100
        assert result["references"][-1]["line"] == 101
        assert result["has_more"] is (count > 100)
        assert result["truncated"] is (count > 100)


def test_reference_pages_preserve_locations_and_cache_scope(tmp_path):
    from local_ai_hub.service_coordination import ServiceCoordinationMixin

    root = tmp_path / "repo"
    root.mkdir()
    module = root / "calls.py"
    module.write_text("def run():\n" + "    target()\n" * 205, encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    assert index.update_files_batch(str(root), ["calls.py"])["success"]
    service = ServiceCoordinationMixin()
    service.code_index = index
    service._code_index_generation = lambda: 1
    cache = {}

    def cached(operation, project, params, compute):
        key = (operation, project, tuple(sorted(params.items())))
        if key not in cache:
            cache[key] = compute()
        return cache[key]

    service._repo_cached = cached
    for path in (None, "calls.py"):
        pages = [service.code_find_referencing_symbols(str(root), "target", path=path, offset=offset)
                 for offset in (0, 100, 200)]
        assert [p.get("next_offset") for p in pages] == [100, 200, None]
        assert [p["references_count"] for p in pages] == [100, 100, 5]
        assert [p.get("next_limit") for p in pages] == [100, 100, None]
        assert pages[-1]["total_matches"] == 205
        assert [r["line"] for p in pages for r in p["references"]] == list(range(2, 207))
    assert service.code_find_referencing_symbols(str(root), "target", limit=1)["references_count"] == 1
    assert len(cache) == 4
    module.write_text("def run(): pass\n", encoding="utf-8")
    stale = service.code_find_referencing_symbols(str(root), "target", path="calls.py", offset=100)
    assert stale["status_code"] == 409 and stale["references"] == []


@pytest.mark.parametrize("limit, offset", [(True, 0), (0, 0), (201, 0), (1, -1), (2, 2047)])
def test_reference_page_rejects_invalid_bounds(limit, offset):
    result = CodeIndex.find_referencing_symbols(None, ".", "target", limit=limit, offset=offset)
    assert result["status_code"] == 400 and result["terminal"] and not result["retryable"]


def test_real_index_fallback_finds_multiple_callers_instead_of_definition(tmp_path):
    root = tmp_path / "repository"
    root.mkdir()
    sources = {
        "defs.py": "def target(value):\n    return value\n",
        "calls_one.py": "from defs import target\ndef first():\n    return target(1)\n",
        "calls_two.py": "from defs import target\ndef second():\n    return target(2) + target(3)\n",
    }
    for name, text in sources.items():
        (root / name).write_text(text, encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "index-state")}}
    index = CodeIndex(config, RepositoryTools(config))
    indexed = index.update_files_batch(str(root), list(sources))
    assert indexed["success"] is True, indexed
    raw = index.find_referencing_symbols(str(root), "target")
    result = _fallback(index, root)
    assert result["success"] is True, result
    assert result["references"] == raw["references"]
    locations = {(item["path"], item["line"]) for item in result["references"]}
    assert {("calls_one.py", 3), ("calls_two.py", 3)} <= locations
    assert all(path != "defs.py" for path, _line in locations)
    assert "matches" not in result
    assert result["returned_count"] == len(raw["references"])
    assert result["fallback_used"] is True
    assert result["coverage"] == {"complete": False, "scope": "indexed_lexical_references"}
    limited = _fallback(index, root, limit=1)
    assert limited["references"] == raw["references"][:1]
    assert limited["has_more"] is True and limited["truncated"] is True
    assert limited["references_count"] == limited["returned_count"] == 1
    assert limited["coverage"]["complete"] is False


@pytest.mark.parametrize("backend_success", [True, False])
def test_reference_fallback_preserves_backend_outcome_and_partiality(tmp_path, backend_success):
    raw = {
        "success": backend_success, "references": [{"path": "calls.py", "line": 8, "symbol": "target"}],
        "has_more": True, "partial": True, "complete": False,
        "coverage": {"complete": False, "scope": "backend-subset"},
    }
    if not backend_success:
        raw.update(error="index unavailable", terminal=True, retryable=False, status_code=503)
    original = copy.deepcopy(raw)
    calls = []

    def references(*args, **kwargs):
        calls.append((args, kwargs))
        return raw

    def definitions(*_args, **_kwargs):
        pytest.fail("reference fallback attempted a definition lookup")

    result = _fallback(SimpleNamespace(find_referencing_symbols=references, find_symbol=definitions), tmp_path)
    assert result["success"] is backend_success
    assert result["references"] == raw["references"]
    assert result["partial"] is True and result["complete"] is False
    assert result["has_more"] is True and result["coverage"]["complete"] is False
    if not backend_success:
        for name in ("error", "terminal", "retryable", "status_code"):
            assert result[name] == raw[name]
    assert calls == [((str(tmp_path), "target"), {})]
    assert raw == original


@pytest.mark.parametrize("malformed", [None, [], {"success": True, "references": "not-a-list"}])
def test_malformed_reference_backend_cannot_become_success(tmp_path, malformed):
    result = _fallback(SimpleNamespace(find_referencing_symbols=lambda *_args: malformed), tmp_path)
    assert result["success"] is False
    assert "code_index_error:ValueError" in result["degraded_reason"]
    assert result.get("references", []) == []


def test_reference_index_database_error_remains_explicit(tmp_path):
    def broken(*_args):
        raise sqlite3.OperationalError("fixture reference index read failure")

    result = _fallback(SimpleNamespace(find_referencing_symbols=broken), tmp_path)
    assert result["success"] is False
    assert result["error"] == "fixture reference index read failure"
    assert "code_index_error:OperationalError" in result["degraded_reason"]
    assert result.get("references", []) == []
