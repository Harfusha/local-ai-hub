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
