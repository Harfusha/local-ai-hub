"""Deferred current-protocol boundary tests with fake transport only."""

from types import SimpleNamespace

import pytest

from local_ai_hub import mcp_server


def canonical_context():
    return {
        "success": True, "complete": True, "text": "current context",
        "context_id": "context-1", "etag": "etag-1", "evidence_ids": ["E-1"],
    }


def load_context(monkeypatch, tmp_path, response):
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(post=lambda *a, **k: response))
    return mcp_server._load_task_context(task_id="task-1", root=str(tmp_path), context="input")


@pytest.mark.parametrize("response", [
    {"success": True, "complete": True, "text": "old flat context"},
    {"success": True, "task_context": canonical_context()},
    {"success": 1, "complete": True, "task_context": canonical_context()},
    {"success": True, "complete": "true", "task_context": canonical_context()},
    {"success": True, "complete": True, "task_context": {"text": "partial"}},
    {"success": True, "complete": True, "task_context": {**canonical_context(), "text": 7}},
])
def test_context_protocol_rejects_missing_or_coercive_fields(monkeypatch, tmp_path, response):
    text, metadata = load_context(monkeypatch, tmp_path, response)
    assert text == ""
    assert metadata["success"] is False
    assert metadata["terminal"] is True
    assert metadata["retryable"] is False


def test_context_uses_nested_text_and_preserves_current_receipt(monkeypatch, tmp_path):
    response = {"success": True, "complete": True, "text": "unused flat text", "task_context": canonical_context()}
    text, metadata = load_context(monkeypatch, tmp_path, response)
    assert "current context" in text and "unused flat text" not in text
    assert metadata == {"success": True, "context_id": "context-1", "etag": "etag-1", "evidence_ids": ["E-1"]}


def test_context_preserves_actual_retryable_failure(monkeypatch, tmp_path):
    text, metadata = load_context(monkeypatch, tmp_path, {
        "success": False, "terminal": False, "retryable": True, "error": "busy",
    })
    assert text == "" and metadata["error"] == "busy"
    assert metadata["retryable"] is True


@pytest.mark.parametrize("value", ["raw text", {"text": "implicit success"}, {"success": 1, "text": "coerced"}])
def test_semantic_status_must_be_explicit_boolean(value):
    result = mcp_server._quality_check_semantic_result(value, task="review", context="")
    assert result["success"] is False and result["error_code"] == "invalid_semantic_result"


def test_answer_is_not_a_semantic_text_alias():
    result = mcp_server._quality_check_semantic_result({"success": True, "answer": "old"}, task="review", context="")
    assert result["success"] is False and result["error_code"] == "empty_semantic_result"
    assert "text" not in result


def test_canonical_semantic_text_and_explicit_failure_remain_supported():
    for value in ({"success": True, "text": "current"}, {"success": False, "retryable": True, "error": "busy"}):
        assert mcp_server._quality_check_semantic_result(value, task="review", context="") == value


@pytest.mark.parametrize("review_source", [None, "source excerpt"])
@pytest.mark.parametrize("reason", ["invalid_citation", "malformed_finding", "verdict_contradiction", None, ["invalid"]])
def test_invalid_review_remains_visible_with_verification_warning(review_source, reason):
    result = mcp_server._quality_check_semantic_result(
        {"success": True, "text": "unverified model output",
         "semantic_quality": {"usable": False, "reason": reason}},
        task="review", context="", review_source=review_source,
    )
    assert result["success"] is True
    assert result["text"] == "unverified model output"
    assert result["review_status"] == "requires_verification"
    assert result["semantic_quality"]["usable"] is False
    assert result["quality_warning"]


def test_malformed_structured_review_is_not_returned_as_success():
    result = mcp_server._quality_check_semantic_result(
        {"success": True, "text": '```json\n{"verdict":"fail", "findings": ,}\n```'},
        task="review", context="", review_source="src/example.py:1 example",
    )
    assert result["success"] is False
    assert result["error_code"] == "semantic_output_unverified"
    assert result["text"] == '```json\n{"verdict":"fail", "findings": ,}\n```'


def test_plain_review_requires_explicit_text_format():
    value = {"success": True, "text": "No findings."}
    structured = mcp_server._quality_check_semantic_result(value, task="review", context="", review_source="pass")
    plain = mcp_server._quality_check_semantic_result(
        value, task="review", context="", review_source="pass", allow_text_review=True,
    )
    assert structured["success"] is False
    assert plain["success"] is True and plain["text"] == "No findings."


def test_custom_review_format_retains_nonstandard_json_as_advisory():
    result = mcp_server._quality_check_semantic_result(
        {"success": True, "text": '{"custom":"ok"}'}, task="review", context="",
        review_source="pass", custom_review_format=True,
    )
    assert result["success"] is True
    assert result["review_status"] == "requires_verification"
    assert result["semantic_quality"]["usable"] is False


@pytest.mark.parametrize("state", [None, "completed", "failed"])
def test_job_identity_alone_is_not_semantic_output(state):
    value = {"success": True, "job_id": "job-1"}
    if state is not None:
        value["state"] = state
    result = mcp_server._quality_check_semantic_result(value, task="reason", context="")
    assert result["success"] is False
    assert result["error_code"] == "empty_semantic_result"
    assert result["job_id"] == "job-1"

def test_queued_job_identity_remains_a_pending_acknowledgement():
    result = mcp_server._quality_check_semantic_result(
        {"success": True, "job_id": "job-1", "state": "queued"}, task="reason", context="",
    )
    assert result["success"] is True and result["job_id"] == "job-1"


@pytest.mark.parametrize("value", ["  \n", False, {}, []])
def test_empty_semantic_payload_is_not_success(value):
    result = mcp_server._quality_check_semantic_result(
        {"success": True, "text": value}, task="reason", context="",
    )
    assert result["success"] is False and result["error_code"] == "empty_semantic_result"


def test_numeric_result_can_be_zero():
    value = {"success": True, "result": 0}
    assert mcp_server._quality_check_semantic_result(value, task="reason", context="") == value


@pytest.mark.parametrize("response", [None, {"success": False, "terminal": True}])
def test_terminal_context_failure_never_advertises_retry(monkeypatch, tmp_path, response):
    text, metadata = load_context(monkeypatch, tmp_path, response)
    assert text == "" and metadata["terminal"] is True and metadata["retryable"] is False
