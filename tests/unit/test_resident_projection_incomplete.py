from types import SimpleNamespace

import pytest

from local_ai_hub.resident_model_projection import resident_model_snapshot


@pytest.mark.parametrize("bad", [None, {}, {"name": " "}, {"name": "warming", "backend": "llama.cpp-cuda", "status": "loading"}])
def test_invalid_or_transitional_rows_never_report_complete_empty_inventory(bad):
    runtime = SimpleNamespace(loaded_model_inventory=lambda **kwargs: {
        "backend_available": True, "complete": True,
        "models": [{"name": "resident", "backend": "ollama"}, bad],
    })
    result = resident_model_snapshot(runtime)
    assert result["loaded_models_available"] is False
    assert result["loaded_model_inventory_partial"] is True
    assert [row["name"] for row in result["loaded_model_details"]] == ["resident"]


def test_unavailable_inventory_is_unknown():
    def failed(**kwargs):
        raise TimeoutError("provider unavailable")

    result = resident_model_snapshot(SimpleNamespace(loaded_model_inventory=failed))
    assert result["loaded_models_available"] is False
    assert result["loaded_model_inventory_partial"] is False
    assert result["loaded_model_details"] == []
