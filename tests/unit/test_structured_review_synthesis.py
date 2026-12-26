import json

from local_ai_hub.service_review_diff import _merge_review_segment_results, _review_text_error


def test_structured_segments_keep_their_contract_during_synthesis():
    report = json.dumps({"verdict": "pass", "findings": []})
    calls = []

    def delegate(payload):
        calls.append(payload)
        return {"success": True, "text": report}

    result, metadata = _merge_review_segment_results(
        [{"text": report}, {"text": report}], label="Review", task_type="review", chunked=True,
        synthesis_context_budget=6000, synthesis_task="Merge findings", max_output_tokens=1000,
        complexity="fast", delegate=delegate,
    )
    assert result == report and not metadata["degraded"]
    assert calls[0]["format"]["required"] == ["verdict", "findings"]


def test_review_json_rejects_contradictory_or_incomplete_findings():
    assert _review_text_error('{"verdict":"pass","findings":[]}') is None
    assert _review_text_error('{"verdict":"fail","findings":[]}') is not None
    assert _review_text_error('{"verdict":"fail","findings":[{}]}') is not None
