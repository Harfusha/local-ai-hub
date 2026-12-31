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


@pytest.mark.parametrize("backend", ["llama.cpp-cpu", "llama.cpp-cuda", "llama.cpp-sycl"])
def test_resident_native_row_keeps_actual_served_alias_and_loaded_status(backend):
    # The producer maps the logical name but reports the actual runner alias.
    # Residency and alias are independent of unmeasured weight placement.
    row = {
        "name": "qwen2.5-coder:3b", "model": "qwen2.5-coder:3b",
        "served_model": "hub-qwen-3", "backend": backend, "status": "loaded",
        "placement_observed": False,
    }
    runtime = SimpleNamespace(loaded_model_inventory=lambda **_kw: {
        "backend_available": True, "complete": True, "models": [row],
    })
    result = resident_model_snapshot(runtime)
    assert result["loaded_models_available"] is True
    detail, = result["loaded_model_details"]
    assert detail["name"] == "qwen2.5-coder:3b"
    assert detail["served_model"] == "hub-qwen-3"
    assert detail["status"] == "loaded"
    assert detail["placement_observed"] is False
    assert "status" in row and row["served_model"] == "hub-qwen-3"


@pytest.mark.parametrize("alias", [None, "", "two words", "a\tb", 3, "a" * 257])
def test_unreported_or_malformed_native_alias_is_not_inferred(alias):
    row = {"name": "logical", "backend": "llama.cpp-cuda", "status": "loaded"}
    if alias is not None:
        row["served_model"] = alias
    result = resident_model_snapshot(SimpleNamespace(loaded_model_inventory=lambda **_kw: {
        "backend_available": True, "complete": True, "models": [row],
    }))
    detail, = result["loaded_model_details"]
    assert detail["status"] == "loaded"
    assert detail["name"] == "logical"
    assert "served_model" not in detail


def test_native_alias_only_exposed_for_confirmed_known_runner_rows():
    rows = [
        {"name": "warming", "served_model": "warming-alias", "backend": "llama.cpp-cuda", "status": "loading"},
        {"name": "other", "served_model": "other-alias", "backend": "unknown", "status": "loaded"},
        {"name": "basalt", "served_model": "basalt-alias", "backend": "basalt-cuda", "status": "loaded"},
        {"name": "ollama", "served_model": "external-label", "backend": "ollama"},
    ]
    result = resident_model_snapshot(SimpleNamespace(loaded_model_inventory=lambda **_kw: {
        "backend_available": True, "complete": True, "models": rows,
    }))
    assert result["loaded_models_available"] is False
    assert result["loaded_model_inventory_partial"] is True
    assert [row["name"] for row in result["loaded_model_details"]] == ["other", "basalt", "ollama"]
    other, basalt, ollama = result["loaded_model_details"]
    assert "served_model" not in other and "status" not in other
    assert basalt["served_model"] == "basalt-alias" and basalt["status"] == "loaded"
    assert "served_model" not in ollama and "status" not in ollama
