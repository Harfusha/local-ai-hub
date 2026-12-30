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


@pytest.mark.parametrize("bad", [[], {}, [1], {"state": "measured"}, True, 0, 1.0, None, ""])
def test_malformed_optional_runner_memory_labels_do_not_break_resident_inventory(bad):
    runtime = SimpleNamespace(loaded_model_inventory=lambda **kwargs: {
        "backend_available": True, "complete": True,
        "models": [
            {
                "name": "cpu-resident", "backend": "ollama", "size": 1024, "size_vram": 0,
                "runner_memory_status": bad, "runner_memory_effective_state": bad,
                "runner_memory_effective": {"bytes": 1024},
            },
            {
                "name": "native-resident", "backend": "llama.cpp-cuda", "status": "loaded",
                "size_bytes": 2048, "vram_bytes": 1536, "cpu_bytes": 512,
                "placement_observed": True, "placement_source": "runner_memory_effective",
                "runner_memory_status": "measured", "runner_memory_effective_state": "observed",
                "runner_memory_effective": {"bytes": 2048},
            },
        ],
    })
    result = resident_model_snapshot(runtime)
    assert result["loaded_models_available"] is True
    assert result["loaded_model_inventory_partial"] is False
    cpu, native = result["loaded_model_details"]
    assert cpu["runner_memory_status"] == "unavailable"
    assert cpu["runner_memory_effective_state"] == "unknown"
    assert cpu["runner_memory_effective"] is None
    assert cpu["placement_observed"] is True
    assert (cpu["size_bytes"], cpu["vram_bytes"], cpu["cpu_bytes"]) == (1024, 0, 1024)
    assert native["runner_memory_status"] == "measured"
    assert native["runner_memory_effective_state"] == "observed"
    assert native["runner_memory_effective"] == {"bytes": 2048}
    assert (native["size_bytes"], native["vram_bytes"], native["cpu_bytes"]) == (2048, 1536, 512)
