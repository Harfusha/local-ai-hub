"""Keep benchmark-only legacy reference code reachable and verifiable."""

import importlib.util
import json
import sys
from pathlib import Path


def test_context_etag_benchmark_keeps_legacy_reference_live(
    capsys, monkeypatch
):
    benchmark_path = (
        Path(__file__).resolve().parents[2]
        / "benchmarks"
        / "bench_context_element_identity.py"
    )
    spec = importlib.util.spec_from_file_location(
        "bench_context_element_identity", benchmark_path
    )
    assert spec is not None and spec.loader is not None
    benchmark = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(benchmark)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(benchmark_path),
            "--iterations",
            "100",
            "--allocation-samples",
            "5",
        ],
    )
    benchmark.main()

    result = json.loads(capsys.readouterr().out)
    assert result["benchmark"] == "context-etag-legacy-streaming"
    assert set(result["fixed_contexts"]) == {"small", "large"}
    for measurement in result["fixed_contexts"].values():
        assert measurement["etag"]
        assert {
            "legacy_p50_us",
            "legacy_p95_us",
            "stream_p50_us",
            "stream_p95_us",
        } <= measurement["latency"].keys()
        assert set(measurement["peak_allocations"]) == {"legacy", "stream"}
