from __future__ import annotations

import pytest

from local_ai_hub.benchmark import run_isolated_measurements


def test_isolated_measurements_separate_cold_warm_calls_memory_and_tokens() -> None:
    calls = 0

    def operation() -> dict[str, int | str]:
        nonlocal calls
        calls += 1
        payload = bytearray(256 * calls)
        assert payload
        return {"tokens_generated": 3, "payload": "not persisted"}

    result = run_isolated_measurements(
        operation,
        workload_id="fixed-fixture-v1",
        environment_id="isolated-python-v1",
        warmups=2,
        repeats=4,
    )

    assert calls == 7
    assert result["call_count"] == 7
    assert result["measured_call_count"] == 5
    assert result["warmup_call_count"] == 2
    assert result["cold_basis"] == "first_invocation_of_supplied_callable"
    assert result["environment"]["python_version"]
    assert result["environment"]["python_implementation"]
    assert result["environment"]["os"]
    assert result["environment"]["cpu_count"]
    assert len(result["sample_records"]) == 5
    assert [sample["phase"] for sample in result["sample_records"]] == [
        "cold",
        "warm",
        "warm",
        "warm",
        "warm",
    ]
    assert result["cold"]["phase"] == "cold"
    assert result["cold"]["latency_ns"] >= 0
    assert result["cold"]["python_peak_bytes"] >= 256
    assert result["cold"]["process_rss_before_bytes"] > 0
    assert result["cold"]["process_rss_after_bytes"] > 0
    assert isinstance(result["cold"]["process_rss_delta_bytes"], int)
    assert result["warm"]["samples"] == 4
    assert result["warm"]["call_count"] == 4
    assert result["warm"]["p50_latency_ns"] >= 0
    assert result["warm"]["p95_latency_ns"] >= result["warm"]["p50_latency_ns"]
    assert result["warm"]["peak_python_bytes"] >= 256
    assert result["tokens_total"] == 15
    assert result["token_samples"] == 5
    assert result["warm"]["max_process_rss_after_bytes"] > 0
    assert result["memory_scope"] == [
        "python_tracemalloc_peak",
        "process_rss_before_after",
    ]
    assert "payload" not in result
    assert "savings" not in result


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"workload_id": "", "environment_id": "env"}, "workload_id is required"),
        ({"workload_id": "work", "environment_id": ""}, "environment_id is required"),
        ({"workload_id": "work", "environment_id": "env", "warmups": -1}, "warmups"),
        ({"workload_id": "work", "environment_id": "env", "repeats": 0}, "repeats"),
        ({"workload_id": "work", "environment_id": "env", "repeats": True}, "repeats"),
    ],
)
def test_isolated_measurements_validate_reproducibility_inputs(kwargs, error) -> None:
    with pytest.raises(ValueError, match=error):
        run_isolated_measurements(lambda: {}, **kwargs)


def test_isolated_measurements_reports_tokens_unavailable_without_estimating() -> None:
    result = run_isolated_measurements(
        lambda: {"tokens_generated": "unknown"},
        workload_id="fixed-fixture-v1",
        environment_id="isolated-python-v1",
        warmups=0,
        repeats=1,
    )

    assert result["tokens_total"] is None
    assert result["token_samples"] == 0
