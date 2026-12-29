"""Provider-to-caller checks for literal runtime markers in generated source."""
import json

import pytest

from test_generation_execution_policy import MODEL, ROUTE, SYSTEM, _service


SOURCE = 'assert response == "[DONE]"\nvalue = "<plan>keep</plan><|im_end|></s>"'
PAYLOAD = json.dumps({"code": SOURCE})


@pytest.mark.parametrize("requested", [
    "json", {}, {"type": "object", "properties": {"code": {"const": SOURCE}}, "required": ["code"]},
])
def test_delegate_preserves_literal_markers_in_json_and_cache(tmp_path, requested):
    service, runtime, _ = _service(tmp_path)
    runtime.behavior = lambda **_: {**runtime.completed(), "response": PAYLOAD}
    for _ in range(2):
        result = service.delegate({"task": "Return JSON", "model": MODEL, "format": requested})
        assert result["success"], result
        assert result["text"] == PAYLOAD
        assert not result.get("thinking")
    assert len(runtime.calls) == 1


def test_schema_mode_applies_before_validation_and_strips_only_outer_markers(tmp_path):
    service, runtime, _ = _service(tmp_path)
    runtime.behavior = lambda **_: {**runtime.completed(), "response": "<think>outer</think>" + PAYLOAD + "<|im_end|>"}
    result = service._generate(MODEL, "fixture", SYSTEM, 128, 0.0, source="delegate:worker",
                               priority=5, route=ROUTE, format={"const": {"code": SOURCE}},
                               use_cache=False, validate_output_schema=False)
    assert result["success"], result
    assert result["text"] == PAYLOAD
    assert result["thinking"] == "outer"
