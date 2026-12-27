"""Each whole-prefix fit reuses only its own unchanged raw token measurement."""
from __future__ import annotations

import copy
import json

import pytest

from local_ai_hub import mcp_response_budget as budget
from local_ai_hub import token_accounting as accounting
from local_ai_hub.mcp_wire import _build_mcp_budget_payload


def _page(kind: str, count: int) -> dict:
    common = {"success": True, "root": "/fixture", "query": "needle", "limit": 24,
              "offset": 0, "returned_count": count, "total_matches": count, "has_more": False,
              "runtime": {"private": "ignored Ω漢" * 80}, "_lah_private": ["not agent data"],
              "coverage": {"complete": True}}
    if kind == "relation":
        common.update(count=count, caller_count=count, symbol="needle", callers=[
            {"caller": f"caller_{index}", "callee": "needle", "path": "src/fixture.py",
             "line": index + 1, "snippet": "Ω漢" * 40} for index in range(count)],
            coverage={"complete": True, "scope": "indexed_edges", "returned": count, "offset": 0, "limit": 24})
    elif kind == "code_index":
        common.update(terms=["needle"], symbols=[
            {"name": f"needle_{index}", "kind": "function", "path": "src/fixture.py", "line": index + 1,
             "end_line": index + 2, "matched_terms": ["needle"], "signature": "Ω漢" * 40}
            for index in range(count)])
    else:
        common.update(count_exact=True, coverage_complete=True, results=[
            {"path": f"src/{index}.py", "start_line": 1, "end_line": 2, "score": 1.0,
             "text": "Ω漢" * 80, "evidence_id": f"evidence-{index}"} for index in range(count)])
    return common


def _invoke(raw: dict, kind: str, wire: bool, cap: int):
    if wire:
        return _build_mcp_budget_payload("local_ai_repo", {"action": "callers" if kind == "relation" else kind,
            "query": "needle", "root": "/fixture", "max_response_tokens": cap,
            "response_profile": "compact"}, raw)
    if kind == "relation":
        return budget._relation_prefix_fitting(raw, raw, "callers", raw["callers"], cap)
    if kind == "code_index":
        return budget._code_index_prefix_fitting(raw, raw, raw["symbols"], cap, wire_budget=True,
                                                identity={"root": "/fixture", "query": "needle"})
    return budget._search_prefix_fitting(raw, raw, raw["results"], cap, wire_budget=True)


@pytest.mark.parametrize("kind", ["relation", "code_index", "search"])
@pytest.mark.parametrize("wire", [False, True])
@pytest.mark.parametrize("count", [0, 24])
def test_exact_prefix_accounting_measures_its_raw_page_once(monkeypatch, kind, wire, count):
    raw = _page(kind, count)
    initial = copy.deepcopy(raw)
    cap = 4096 if count == 0 else 1024
    original_strip = accounting._strip_accounting_noise
    observed = []

    def traced(value, *, depth=0):
        if depth == 0:
            observed.append(value)
        return original_strip(value, depth=depth)

    monkeypatch.setattr(accounting, "_strip_accounting_noise", traced)
    with monkeypatch.context() as legacy:
        # None invokes the exact old measurement inside every account_projection.
        legacy.setattr(budget, "_projection_raw_tokens", lambda _raw: None)
        legacy.setattr(accounting, "_projection_raw_tokens", lambda _raw: None)
        baseline = _invoke(raw, kind, wire, cap)
    before = len(observed)
    observed.clear()
    candidate = _invoke(raw, kind, wire, cap)
    assert candidate == baseline and raw == initial
    assert len(observed) == 1
    if count == 0:
        assert before == 1
    else:
        assert before > 1
    if not wire:
        assert observed[0] is raw
    # A new invocation must measure again, not reuse process/global state.
    observed.clear()
    assert _invoke(raw, kind, wire, cap) == candidate
    assert len(observed) == 1


def test_projection_measurement_qualifies_exact_raw_and_preserves_invalid_fallback(monkeypatch):
    raw = {"results": [{"text": "Ω漢" * 100, "_lah_private": "ignore me"}],
           "workspace_cache": {"private": "ignore me" * 500},
           "runtime": {"existing_measurement": "retained by the original accounting policy"}}
    visible = {"success": True, "text": "Ω"}
    measured = accounting._projection_raw_tokens(raw)
    assert measured == accounting.json_tokens({"results": [{"text": "Ω漢" * 100}], "runtime": raw["runtime"]})
    expected = accounting.account_projection(raw, visible)
    for invalid in (None, True, -1, "invalid"):
        assert accounting.account_projection(raw, visible, _raw_tokens=invalid) == expected
    assert accounting.account_projection(raw, visible, _raw_tokens=measured) == expected
    changed = {**raw, "results": [{"text": "Ω漢" * 200}]}
    assert accounting._projection_raw_tokens(changed) > measured
    assert accounting.account_projection(changed, visible, _raw_tokens=accounting._projection_raw_tokens(changed)) != expected
    assert accounting.account_projection(raw, "non-dict", _raw_tokens=measured) == "non-dict"

    class Broken(dict):
        def items(self):
            raise ValueError("unmeasurable fixture")
    broken = Broken({"text": "unavailable"})
    assert accounting._projection_raw_tokens(broken) is None
    assert accounting.account_projection(broken, visible) is visible


@pytest.mark.parametrize("kind", ["relation", "code_index", "search"])
def test_invalid_wire_budget_does_not_measure_or_project_prefix(monkeypatch, kind):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("invalid request must not measure raw page")
    monkeypatch.setattr(budget, "_projection_raw_tokens", forbidden)
    monkeypatch.setattr(accounting, "_projection_raw_tokens", forbidden)
    _contents, result = _invoke(_page(kind, 24), kind, True, 64)
    assert result["success"] is False and result["status_code"] == 400
