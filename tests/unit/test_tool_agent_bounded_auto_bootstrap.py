"""Ordinary automatic bootstrap keeps complete evidence and independent status."""

from contextlib import nullcontext
import copy
import inspect
import json
import threading
from types import SimpleNamespace

import local_ai_hub.tool_agent as module
from local_ai_hub.tool_agent import ToolAwareLocalAgent

ROOT = "fixture-root"
TASK = "Explain fixture calculations"


def _bootstrap():
    return {
        "deterministic": {
            "success": True, "root": ROOT, "intent": "architecture", "terms": ["fixture"],
            "facts": [
                {"path": "fixture/long.py", "kind": "fixture", "value": "long č" * 1000},
                {"path": "fixture/value.py", "kind": "fixture", "value": "Returns two", "line": 2},
            ],
            "evidence": [{"evidence_id": "E" + "0" * 20, "path": "fixture/value.py",
                          "start_line": 1, "end_line": 2}],
            "confidence": 0.6, "direct_answer": False, "requires_synthesis": True,
            "deterministic": True, "generation": 1,
        },
        "code_index": {
            "success": True, "root": ROOT, "query": TASK, "terms": ["fixture"],
            "total_matches": 3, "returned_count": 3, "offset": 0, "limit": 12,
            "symbols": [
                {"path": "fixture/a.py", "name": "a", "line": 1},
                {"path": "fixture/large.py", "name": "b", "signature": "b" * 6000, "line": 1},
                {"path": "fixture/c.py", "name": "c", "line": 3},
            ],
            "confidence": 0.4, "stale": True, "has_more": False, "truncated": False,
            "coverage": {"complete": False, "scope": "indexed_symbol_candidates"},
            "freshness": {"status": "stale_candidates", "complete": False},
            "truncation": {"candidate_cap_reached": False},
        },
    }


def _run(monkeypatch, bootstrap, cap, *, explicit=False):
    requests, queries = [], []

    def result_for(key, root, query, limit):
        queries.append((key, root, query, limit))
        return copy.deepcopy(bootstrap[key])

    def request(endpoint, payload, **_kwargs):
        assert endpoint == "/api/chat"
        requests.append(copy.deepcopy(payload))
        return {"done": True, "message": {"content": "Fixture response."}, "eval_count": 1}

    for name in ("current_deadline", "current_execution_budget", "observer",
                 "inference_attempt_callback", "resource_device_for_model"):
        monkeypatch.setattr(module, name, lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "generation_boundary", lambda *_args, **_kwargs: nullcontext())
    monkeypatch.setattr(module, "_native_tool_format_unavailable", lambda *_args: False)

    agent = ToolAwareLocalAgent.__new__(ToolAwareLocalAgent)
    agent.config = {}
    agent.enabled = True
    agent.bootstrap_deterministic_tools = True
    agent.auto_register_project = False
    agent.max_steps = 2
    agent.max_calls = 6
    agent.pre_context_chars = 0
    agent.max_tool_chars = cap
    agent.runs = agent.tool_calls = agent.cache_hits = agent.failures = 0
    agent.external_tools = None
    agent._record_model_response = lambda *_args: None
    agent.preprocessor = SimpleNamespace(
        touch_if_registered=lambda *_args: None, context_revision=lambda *_args: "fixture-rev",
        compact_context=lambda *_args: "",
    )
    agent.rag = SimpleNamespace(workspace_id=lambda value: value)
    agent.services = SimpleNamespace(
        config={}, repo_tools=SimpleNamespace(_root=lambda value: value),
        deterministic_query=lambda *args: result_for("deterministic", *args),
        code_query=lambda *args: result_for("code_index", *args),
        scheduler=SimpleNamespace(submit=lambda *_args, execute, **_kwargs: execute()),
        runtime=SimpleNamespace(request_interruptible=request),
        _battery_context_budget_factor=lambda: 1.0, _available_vram_mb=lambda: None,
    )
    agent.model_policy = SimpleNamespace(
        resolve_task_strategy=lambda *_args, **_kwargs: "fast",
        apply_payload=lambda _model, payload, **_kwargs: (payload, None),
    )
    result = inspect.unwrap(ToolAwareLocalAgent.run)(
        agent, "fixture-model", "explorer", TASK, ROOT, 128, 5,
        cancel_event=threading.Event(), tool_capability_observation=True,
        **({"bootstrap": bootstrap} if explicit else {}),
    )
    assert result["success"] is True and len(requests) == 1
    assert queries == ([] if explicit else [
        ("deterministic", ROOT, TASK, 16), ("code_index", ROOT, TASK, 12),
    ])
    user = requests[0]["messages"][1]["content"]
    context = user.split("PRECOMPUTED INTELLIGENCE:\n", 1)[1]
    return context, result, agent._trim(bootstrap), requests[0]


def test_ordinary_oversized_auto_bootstrap_preserves_whole_rows_and_status(monkeypatch):
    bootstrap = _bootstrap()
    before = copy.deepcopy(bootstrap)
    context, result, _legacy, request = _run(monkeypatch, bootstrap, 2200)
    value, end = json.JSONDecoder().raw_decode(context)
    assert end <= 2200
    assert result["tool_agent"]["direct_synthesis"] is False
    assert request.get("tools")
    assert result["tool_agent"]["bootstrap_sources"] == ["code_index", "deterministic"]
    assert value["deterministic"]["facts"] == before["deterministic"]["facts"][1:]
    assert value["deterministic"]["evidence"] == before["deterministic"]["evidence"]
    assert value["code_index"]["symbols"] == [before["code_index"]["symbols"][i] for i in (0, 2)]
    for key in ("deterministic", "code_index"):
        row_lists = {"facts", "evidence"} if key == "deterministic" else {"symbols"}
        assert {k: v for k, v in value[key].items() if k not in row_lists} == {
            k: v for k, v in before[key].items() if k not in row_lists
        }
    assert value["prompt_projection"] == {
        "complete": False, "counts_scope": "original_source_results",
        "omitted_rows": {"deterministic.evidence": 0, "deterministic.facts": 1, "code_index.symbols": 1},
    }
    assert bootstrap == before


def test_small_bootstrap_and_explicit_or_direct_oversized_bootstrap_are_unchanged(monkeypatch):
    bootstrap = _bootstrap()
    context, result, legacy, _ = _run(monkeypatch, bootstrap, 30000)
    assert context.startswith(legacy) and json.JSONDecoder().raw_decode(context)[0] == bootstrap
    assert result["tool_agent"]["direct_synthesis"] is False
    context, result, legacy, _ = _run(monkeypatch, bootstrap, 2200, explicit=True)
    assert context.startswith(legacy)
    assert result["tool_agent"]["direct_synthesis"] is False
    direct = copy.deepcopy(bootstrap)
    direct["deterministic"].update(direct_answer=True, confidence=0.99)
    context, result, legacy, request = _run(monkeypatch, direct, 2200)
    assert context.startswith(legacy)
    assert result["tool_agent"]["direct_synthesis"] is True
    assert not request.get("tools")


def test_bootstrap_projection_preserves_legacy_if_known_status_cannot_fit_or_shape_unknown():
    from local_ai_hub.tool_agent import _bounded_ordinary_bootstrap

    baseline = _bootstrap()
    assert _bounded_ordinary_bootstrap(baseline, 256) is None
    assert _bounded_ordinary_bootstrap({**baseline, "serena": {}}, 2200) is None
    for changes in ({"direct_answer": None}, {"facts": ["not a typed fact"]},
                    {"success": "unknown"}):
        candidate = copy.deepcopy(baseline)
        candidate["deterministic"].update(changes)
        assert _bounded_ordinary_bootstrap(candidate, 2200) is None
    candidate = copy.deepcopy(baseline)
    candidate["code_index"]["exact_duplicate_rows_at"] = {"symbols": "deterministic.code_index.symbols"}
    assert _bounded_ordinary_bootstrap(candidate, 2200) is None
    candidate = copy.deepcopy(baseline)
    candidate["code_index"]["freshness"]["details"] = "status " * 2000
    assert _bounded_ordinary_bootstrap(candidate, 2200) is None



def test_bounded_nested_graph_retains_original_rows_and_metadata():
    from local_ai_hub.tool_agent import _bounded_ordinary_bootstrap

    baseline = _bootstrap()
    baseline["deterministic"]["code_index"] = {
        "confidence": 0.6,
        "symbols": [{"path": "fixture/long-symbol.py", "signature": "x" * 4000},
                    {"path": "fixture/nested.py", "name": "nested", "line": 2}],
    }
    before = copy.deepcopy(baseline)
    text = _bounded_ordinary_bootstrap(baseline, 2500)
    assert text is not None and len(text) <= 2500
    value = json.loads(text)
    assert value["deterministic"]["code_index"] == {
        "confidence": 0.6,
        "symbols": before["deterministic"]["code_index"]["symbols"][1:],
    }
    assert value["prompt_projection"]["omitted_rows"]["deterministic.code_index.symbols"] == 1
    assert value["code_index"]["symbols"] == [before["code_index"]["symbols"][i] for i in (0, 2)]
    assert baseline == before
