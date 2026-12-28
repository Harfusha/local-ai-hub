import pytest

from tools.pipeline_performance_probe import run_probe


@pytest.mark.parametrize("files,timeout", [(0, 10), (100_001, 10), (True, 10), (1, 0), (1, 3601)])
def test_probe_rejects_out_of_bounds_work(files, timeout):
    with pytest.raises(ValueError):
        run_probe(files, timeout)


def test_probe_runs_isolated_cold_and_warm_indexing():
    result = run_probe(2, timeout=30)
    assert result["scope"] == "synthetic_cpu_indexing"
    assert result["files"] == 2
    for phase in ("cold", "warm"):
        measurement = result["phases"][phase]
        assert measurement["steps"] > 0
        assert measurement["elapsed_seconds"] > 0
        assert measurement["after"]["rss_bytes"] > 0
    assert result["limitations"]
