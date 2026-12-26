import pytest

from local_ai_hub.services import LocalAIServices


@pytest.mark.parametrize("format_args", [{"format": "text"}, {"json_schema": {"type": "object"}}])
def test_review_does_not_override_custom_format(format_args):
    service = object.__new__(LocalAIServices)
    calls = []

    def delegate(payload):
        calls.append(payload)
        return {"success": True, "text": "review"}

    service.delegate = delegate
    result = service.review({"code": "pass", **format_args})
    assert result["success"] is True and result["review_status"] == "custom_format"
    assert result["review_consistency"]["usable"] is None
    assert "Follow the requested output format" in calls[0]["task"]
    assert "Return a JSON object with verdict" not in calls[0]["task"]
    assert all(calls[0][key] == value for key, value in format_args.items())
