from __future__ import annotations

from types import SimpleNamespace
from typing import Any
import pytest

from local_ai_hub.tool_agent import ToolAwareLocalAgent, _safe_int, _safe_float
from local_ai_hub.trace_context import (
    clear_context,
    current_agent,
    current_request_id,
    current_trace_id,
    has_context,
    is_trace_active,
    set_metadata,
    scoped_context,
    _sanitize_ident,
)


@pytest.mark.parametrize("content", [
    '{"summary": , "actions": []}',
    '```json\n{"claim":"draft", "confidence": , "missing_evidence": []}\n```',
    '```json\n{"summary":"draft"}',
    '{"summary":"first","summary":"second"}',
    '{"summary":"draft","confidence":NaN}',
])
def test_tool_agent_rejects_malformed_declared_json(content):
    result = ToolAwareLocalAgent._invalid_json_answer(content, "worker", "local")
    assert result["success"] is False
    assert result["error_code"] == "model_output_invalid_json"
    assert result["terminal"] is True and result["retryable"] is False
    assert result["_cacheable"] is False


@pytest.mark.parametrize("content", [
    '{"summary":"draft","actions":[]}',
    '```json\n{"summary":"draft"}\n```',
    '1. Inspect the source.\n2. Run the tests.',
])
def test_tool_agent_accepts_valid_json_and_plain_text(content):
    assert ToolAwareLocalAgent._invalid_json_answer(content, "worker", "local") is None


@pytest.mark.parametrize(("role", "content"), [
    ("worker", '{"claim":"unrelated"}'),
    ("worker", '{"summary":42,"actions":["edit"]}'),
    ("critic", '{"summary":""}'),
    ("explorer", '{"hypotheses":[],"confidence":"high"}'),
    ("worker", '{"role":"critic","summary":"draft"}'),
])
def test_tool_agent_rejects_wrong_role_shape(role, content):
    result = ToolAwareLocalAgent._invalid_json_answer(content, role, "local")
    assert result["error_code"] == "model_output_invalid_shape"
    assert result["success"] is False


class DummyServices:
    def __init__(self) -> None:
        self.config = {}


class DummyPreprocessor:
    def lookup(self, root: str, query: str, limit: int = 5) -> dict[str, Any]:
        return {"root": root, "query": query, "limit": limit}


class DummyRag:
    def search(self, query: str, workspace: str, limit: int, flag: bool) -> dict[str, Any]:
        return {"query": query, "results": []}


def test_safe_numeric_helpers() -> None:
    assert _safe_int(10) == 10
    assert _safe_int(True, default=5) == 5
    assert _safe_int(False, default=5) == 5
    assert _safe_int(float("nan"), default=7) == 7
    assert _safe_int(float("inf"), default=7) == 7
    assert _safe_int("42") == 42
    assert _safe_int("invalid", default=3) == 3
    assert _safe_int(-5, default=1, min_val=1) == 1
    assert _safe_int(100, default=1, max_val=50) == 50

    assert _safe_float(3.14) == 3.14
    assert _safe_float(True, default=1.0) == 1.0
    assert _safe_float(float("nan"), default=0.5) == 0.5
    assert _safe_float(float("inf"), default=0.5) == 0.5
    assert _safe_float("2.5") == 2.5
    assert _safe_float("bad", default=0.1) == 0.1
    assert _safe_float(-1.0, default=0.0, min_val=0.0) == 0.0
    assert _safe_float(2.0, default=1.0, max_val=1.0) == 1.0


def test_tool_aware_local_agent_init_defensive() -> None:
    # None config or malformed config
    agent = ToolAwareLocalAgent(
        None,  # type: ignore[arg-type]
        DummyServices(),
        DummyPreprocessor(),
        DummyRag(),
    )
    assert agent.enabled is True
    assert agent.max_steps == 3
    assert agent.max_calls == 6
    assert agent.max_tool_chars == 6500
    assert agent.pre_context_chars == 2800
    assert agent.semantic_bypass_confidence == 0.94
    assert agent.is_enabled() is True
    assert agent.total_runs() == 0

    # Malformed local_tools values
    bad_cfg = {
        "local_tools": {
            "enabled": True,
            "max_steps": float("nan"),
            "max_tool_calls": -99,
            "max_tool_result_chars": "invalid",
            "preprocessed_context_chars": float("inf"),
            "semantic_bypass_confidence": 2.5,  # must be clamped to 1.0
        }
    }
    agent2 = ToolAwareLocalAgent(
        bad_cfg,
        DummyServices(),
        DummyPreprocessor(),
        DummyRag(),
    )
    assert agent2.max_steps == 3
    assert agent2.max_calls == 1  # clamped to min_val 1
    assert agent2.max_tool_chars == 6500
    assert agent2.pre_context_chars == 2800
    assert agent2.semantic_bypass_confidence == 1.0


def test_repo_search_records_only_server_returned_indexed_and_rag_sources(tmp_path) -> None:
    root = str(tmp_path)
    recorded = []

    class Evidence:
        def put_many(self, _root, items):
            return [{**item, "evidence_id": "E" + "0" * 20} for item in items]

        def record_source_provenance(self, evidence_id, *, root, source_code):
            recorded.append((evidence_id, root, source_code))
            return True

    agent = ToolAwareLocalAgent.__new__(ToolAwareLocalAgent)
    agent.services = SimpleNamespace(repo_search=lambda *_args, **_kwargs: {
        "root": root,
        "result_source": "hybrid",
        "results": [{"path": "sample.py", "text": "value = 1", "sources": ["lexical", "rag"]}],
    })
    agent.evidence = Evidence()

    result = agent._execute_tool("repo_search", {"query": "value"}, root, root)

    assert result["progressive_disclosure"] is True
    assert {row[2] for row in recorded} == {"indexed", "rag"}
    assert all(row[:2] == ("E" + "0" * 20, root) for row in recorded)


def test_evidence_get_records_artifact_source(tmp_path) -> None:
    root = str(tmp_path)
    evidence_id = "E" + "0" * 20
    recorded = []

    class Evidence:
        def get(self, received_id, *, verify, root):
            assert received_id == evidence_id
            assert verify is True
            return {"success": True, "evidence_id": received_id, "root": root, "stale": False}

        def record_source_provenance(self, received_id, *, root, source_code):
            recorded.append((received_id, root, source_code))
            return True

    agent = ToolAwareLocalAgent.__new__(ToolAwareLocalAgent)
    agent.evidence = Evidence()

    result = agent._execute_tool("evidence_get", {"evidence_id": evidence_id}, root, root)

    assert result["success"] is True
    assert recorded == [(evidence_id, root, "artifact")]


def test_tool_result_truncation_stays_within_configured_character_limit() -> None:
    agent = ToolAwareLocalAgent(
        {"local_tools": {"max_tool_result_chars": 800}},
        DummyServices(),
        DummyPreprocessor(),
        DummyRag(),
    )

    result = agent._trim({"value": "x" * 2000})

    assert len(result) <= agent.max_tool_chars
    assert result.endswith("[…tool result truncated…]")


def test_tool_aware_local_agent_inspection_and_clear_stats() -> None:
    agent = ToolAwareLocalAgent(
        {},
        DummyServices(),
        DummyPreprocessor(),
        DummyRag(),
    )
    agent.runs = 5
    agent.cache_hits = 3
    agent.tool_calls = 10
    agent.failures = 1
    agent.semantic_bypasses = 2
    assert agent.total_runs() == 5

    agent.clear_stats()
    assert agent.total_runs() == 0
    assert agent.runs == 0
    assert agent.cache_hits == 0
    assert agent.tool_calls == 0
    assert agent.failures == 0
    assert agent.semantic_bypasses == 0


def test_tool_aware_local_agent_execute_tool_sanitization() -> None:
    agent = ToolAwareLocalAgent({}, DummyServices(), DummyPreprocessor(), DummyRag())
    # Null byte in tool name
    res = agent._execute_tool("preprocessed_context\x00", {"query": "test\x00"}, "C:/root", "ws")
    assert res.get("query") == "test"

    # Non-dict args
    res2 = agent._execute_tool("preprocessed_context", None, "C:/root", "ws")  # type: ignore[arg-type]
    assert res2.get("query") == ""

    # Unknown tool
    res3 = agent._execute_tool("nonexistent_tool", {}, "C:/root", "ws")
    assert res3["success"] is False
    assert "unknown local tool" in res3["error"]


def test_trace_context_sanitize_ident_edge_cases() -> None:
    # NaN, Inf, negative limit
    for limit in (float("nan"), -5, True):
        with pytest.raises(ValueError):
            _sanitize_ident("hello world", limit=limit)
    assert _sanitize_ident("hello world", limit=5) == "hello"
    assert _sanitize_ident(None) == ""
    assert _sanitize_ident("abc\x00def") == "abcdef"


def test_trace_context_set_metadata_non_mapping() -> None:
    clear_context()
    # Non-mapping input must not crash
    token = set_metadata("not-a-mapping")  # type: ignore[arg-type]
    assert token is not None
    token2 = set_metadata(12345)  # type: ignore[arg-type]
    assert token2 is not None
    token3 = set_metadata([("a", 1)])  # type: ignore[arg-type]
    assert token3 is not None
    clear_context()


def test_trace_context_helpers() -> None:
    clear_context()
    assert has_context() is False
    assert is_trace_active() is False
    assert current_request_id() == ""
    assert current_trace_id() == ""
    assert current_agent() == ""

    with scoped_context(request_id="req-99", trace_id="tr-88", agent="ag-77"):
        assert has_context() is True
        assert is_trace_active() is True
        assert current_request_id() == "req-99"
        assert current_trace_id() == "tr-88"
        assert current_agent() == "ag-77"

    assert has_context() is False
    assert is_trace_active() is False


def _duplicate_bootstrap_fixture():
    import copy

    root = "fixture-root"
    symbols = [
        {"name": f"sample_{i}", "kind": "function", "path": f"src/sample_{i}.py",
         "line": i + 1, "end_line": i + 4, "signature": "def sample_" + str(i) + "(" + "x" * 100 + "):",
         "matched_terms": ["sample"]}
        for i in range(5)
    ]
    cache = {"stale": False, "degraded": False, "fingerprint": "fixture-generation"}
    return {
        "deterministic": {
            "success": True, "root": root, "intent": "symbols", "confidence": 0.90,
            "direct_answer": False, "requires_synthesis": False,
            "code_index": {"symbols": copy.deepcopy(symbols), "confidence": 0.90},
            "evidence": [{"evidence_id": "E" + "0" * 20, "path": "src/sample_0.py",
                          "start_line": 1, "end_line": 4}], "workspace_cache": dict(cache),
        },
        "code_index": {
            "success": True, "root": root, "query": "Find sample symbol", "limit": 12,
            "total_matches": len(symbols), "returned_count": len(symbols), "offset": 0,
            "symbols": copy.deepcopy(symbols), "confidence": 0.90, "stale": False, "has_more": False,
            "truncated": False, "truncation": {"candidate_cap_reached": False},
            "coverage": {"complete": False, "scope": "indexed_symbol_candidates"},
            "freshness": {"status": "stat_current_candidates", "complete": True},
            "workspace_cache": dict(cache),
        },
    }


def test_exact_bootstrap_projection_preserves_rows_and_independent_metadata():
    import copy
    from local_ai_hub.tool_agent import _bootstrap_prompt_projection

    original = _duplicate_bootstrap_fixture()
    before = copy.deepcopy(original)
    projected = _bootstrap_prompt_projection(original)
    assert original == before
    assert projected["deterministic"] == original["deterministic"]
    assert projected["code_index"]["exact_duplicate_rows_at"] == {
        "symbols": "deterministic.code_index.symbols",
    }
    assert "symbols" not in projected["code_index"]
    assert {key: value for key, value in projected["code_index"].items()
            if key != "exact_duplicate_rows_at"} == {
        key: value for key, value in original["code_index"].items() if key != "symbols"
    }


def test_bootstrap_projection_abstains_on_nonidentical_or_uncertain_graph_rows():
    import copy
    from local_ai_hub.tool_agent import _bootstrap_prompt_projection

    baseline = _duplicate_bootstrap_fixture()
    for changes in (
        {"stale": True}, {"stale": None}, {"success": False}, {"root": "other-root"},
        {"has_more": True}, {"truncation": {"candidate_cap_reached": True}}, {"truncation": None},
        {"workspace_cache": {"stale": True, "degraded": False}},
        {"symbols": baseline["code_index"]["symbols"][:-1]},
        {"symbols": list(reversed(baseline["code_index"]["symbols"]))},
        {"symbols": [{**row, "different": True} for row in baseline["code_index"]["symbols"]]},
    ):
        candidate = copy.deepcopy(baseline)
        candidate["code_index"].update(changes)
        assert _bootstrap_prompt_projection(candidate) == candidate
    for changes in ({"stale": True}, {"degraded": True}, {"success": False}):
        candidate = copy.deepcopy(baseline)
        candidate["deterministic"].update(changes)
        assert _bootstrap_prompt_projection(candidate) == candidate
    candidate = copy.deepcopy(baseline)
    candidate["code_index"].pop("stale")
    assert _bootstrap_prompt_projection(candidate) == candidate
    candidate = copy.deepcopy(baseline)
    candidate["deterministic"]["code_index"]["symbols"] = [{"n": 1}]
    candidate["code_index"]["symbols"] = [{"n": True}]
    assert _bootstrap_prompt_projection(candidate) == candidate
    candidate = copy.deepcopy(baseline)
    candidate["deterministic"]["code_index"]["symbols"] = []
    candidate["code_index"]["symbols"] = []
    assert _bootstrap_prompt_projection(candidate) == candidate
    candidate = copy.deepcopy(baseline)
    candidate["deterministic"]["code_index"]["symbols"] = [{"n": 1}]
    candidate["code_index"]["symbols"] = [{"n": 1}]
    assert _bootstrap_prompt_projection(candidate) == candidate


def test_auto_bootstrap_shrinks_actual_prompt_without_skipping_model_or_queries(monkeypatch):
    from contextlib import nullcontext
    import copy
    import inspect
    import json
    import threading
    import local_ai_hub.tool_agent as module

    baseline = _duplicate_bootstrap_fixture()
    root = baseline["deterministic"]["root"]
    requests, queries = [], []

    def result_for(key, received_root, query, limit):
        queries.append((key, received_root, query, limit))
        return copy.deepcopy(baseline[key])

    def request(_endpoint, payload, **_kwargs):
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
    # This cap fits the exact projection, not the duplicate graph row lists.
    full = module.json_dumps(baseline, ensure_ascii=False, separators=(",", ":"), default=str)
    agent.max_tool_chars = len(full) - 300
    run = inspect.unwrap(ToolAwareLocalAgent.run)
    result = run(agent, "fixture-model", "explorer", "Find sample symbol", root, 128, 5,
                 cancel_event=threading.Event(), tool_capability_observation=True)
    assert result["success"] is True
    assert len(requests) == 1
    assert len(queries) == 2 and [row[-1] for row in queries] == [16, 12]
    assert result["tool_agent"]["bootstrap_sources"] == ["code_index", "deterministic"]
    assert result["tool_agent"]["direct_synthesis"] is False
    prompt = requests[0]["messages"][1]["content"]
    assert "[…tool result truncated…]" not in prompt
    context = prompt.split("PRECOMPUTED INTELLIGENCE:\n", 1)[1]
    value, _end = json.JSONDecoder().raw_decode(context)
    assert value["deterministic"] == baseline["deterministic"]
    assert value["code_index"]["exact_duplicate_rows_at"] == {
        "symbols": "deterministic.code_index.symbols",
    }
    assert "symbols" not in value["code_index"]
    assert value["code_index"]["freshness"] == baseline["code_index"]["freshness"]
    assert value["code_index"]["coverage"] == baseline["code_index"]["coverage"]

    # Explicit caller-supplied bootstrap keeps its original structure.
    requests.clear()
    queries.clear()
    agent.max_tool_chars = len(full) + 100
    result = run(agent, "fixture-model", "explorer", "Find sample symbol", root, 128, 5,
                 cancel_event=threading.Event(), bootstrap=baseline, tool_capability_observation=True)
    assert result["success"] is True and len(requests) == 1 and not queries
    context = requests[0]["messages"][1]["content"].split("PRECOMPUTED INTELLIGENCE:\n", 1)[1]
    value, _end = json.JSONDecoder().raw_decode(context)
    assert value == baseline
