import json

import pytest

from local_ai_hub import token_router
from local_ai_hub import state_paths


@pytest.mark.parametrize("score", [
    None, True, False, float("nan"), float("inf"), float("-inf"),
    -0.1, 1.1, "NaN", "Infinity", "not a score", {}, [],
])
def test_invalid_selector_scores_are_discarded(score):
    payload = json.dumps({"ranges": [{"start": 2, "end": 3, "score": score}]})
    assert token_router.LosslessTokenRouter._parse_ranges(payload, 5, 8, 0) == []


def test_missing_score_and_valid_score_are_preserved():
    payload = '{"ranges":[{"start":2,"end":3},{"start":4,"end":5,"score":0.8}]}'
    assert token_router.LosslessTokenRouter._parse_ranges(payload, 5, 8, 0) == [
        (2, 3, 0.5), (4, 5, 0.8),
    ]


@pytest.mark.parametrize("payload", [
    "not JSON", '{"ranges":null}', '{"ranges":[null, 1, {}]}',
    '{"ranges":[{"start":1e999,"end":2,"score":0.5}]}',
    '{"ranges":[{"start":1,"end":2,"score":null}]}',
])
def test_malformed_selector_output_uses_deterministic_ranges(monkeypatch, tmp_path, payload):
    class FakeServices:
        def _generate(self, *args, **kwargs):
            return {"success": True, "text": payload}

    monkeypatch.setattr(state_paths, "configured_state_dir", lambda config: tmp_path)
    monkeypatch.setattr(token_router, "is_retired_model_on_host", lambda model: False)
    router = token_router.LosslessTokenRouter({"models": {"primary": "fake-model"}}, FakeServices())
    text = "unrelated line\nneedle relevant line\nother line"
    result = router.route_text(text, "needle", force_local=True)
    assert result["success"] is True
    assert result["local_selector_used"] is False
    assert result["selector_fallback"] is True
    assert "needle relevant line" in result["context"]
    assert router.fallbacks == 1


def test_non_mapping_selector_response_uses_fallback(monkeypatch, tmp_path):
    class FakeServices:
        def _generate(self, *args, **kwargs):
            return None

    monkeypatch.setattr(state_paths, "configured_state_dir", lambda config: tmp_path)
    monkeypatch.setattr(token_router, "is_retired_model_on_host", lambda model: False)
    router = token_router.LosslessTokenRouter({"models": {"primary": "fake-model"}}, FakeServices())
    result = router.route_text("needle relevant line\nother line", "needle", force_local=True)
    assert result["success"] is True
    assert result["selector_fallback"] is True
    assert "needle relevant line" in result["context"]
