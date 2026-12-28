import pytest

from tools.exact_search_performance_probe import run_probe


def test_tiny_exact_search_probe():
    report = run_probe(lines=12, files=3, match_every=4, runs=1)
    assert report["success"] is True
    assert len(report["samples"]) == 2
    assert all(sample["correct"] and sample["latency_ms"] >= 0 for sample in report["samples"])
    assert report["samples"][0]["returned_count"] > 0
    assert report["samples"][1]["returned_count"] == 0
    assert report["limitations"]


@pytest.mark.parametrize("match_every", [1, 7])
def test_probe_validates_dense_and_sparse_counts(match_every):
    report = run_probe(lines=40, files=2, match_every=match_every, runs=1)
    assert report["success"] is True
    hit, miss = report["samples"]
    assert hit["matching_lines"] == hit["expected_matching_lines"] == (39 // match_every + 1)
    assert hit["count_unit"] == "snippet_bucket"
    assert hit["total_matches"] == hit["expected_total_matches"]
    assert hit["retained_matches"] == hit["expected_retained_matches"]
    assert 0 < hit["retained_matches"] <= hit["total_matches"] <= hit["matching_lines"]
    assert miss["total_matches"] == miss["matching_lines"] == miss["retained_matches"] == 0


def test_probe_rejects_incorrect_total_even_when_count_exact(monkeypatch):
    from tools import exact_search_performance_probe as probe

    search = probe.RepositoryTools.search

    def incorrect_search(self, *args, **kwargs):
        result = search(self, *args, **kwargs)
        if result.get("total_matches", 0):
            result["total_matches"] = 1
        return result

    monkeypatch.setattr(probe.RepositoryTools, "search", incorrect_search)
    report = run_probe(lines=40, files=2, match_every=1, runs=1)
    assert report["success"] is False
    assert report["samples"][0]["correct"] is False


def test_probe_rejects_non_checkout_source(monkeypatch, tmp_path):
    from tools import exact_search_performance_probe as probe

    monkeypatch.setattr(probe.repo_tools_module, "__file__", str(tmp_path / "repo_tools.py"))
    with pytest.raises(RuntimeError, match="requires checkout source"):
        run_probe(lines=1, files=1, runs=1)


def test_standalone_probe_prefers_checkout_to_installed_package(tmp_path):
    import os
    import subprocess
    import sys
    from tools.exact_search_performance_probe import SOURCE_ROOT

    package = tmp_path / "local_ai_hub"
    package.mkdir()
    (package / "__init__.py").write_text('raise RuntimeError("wrong package")\n', encoding="utf-8")
    script = ("from tools.exact_search_performance_probe import _verify_checkout_source; "
              "_verify_checkout_source()")
    subprocess.run([sys.executable, "-c", script], cwd=SOURCE_ROOT.parent,
                   env={**os.environ, "PYTHONPATH": str(tmp_path)}, check=True,
                   capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("args", [(0, 1, 1, 1), (10, 11, 1, 1),
                                  (100001, 1, 1, 1), (1, 1, 0, 1), (1, 1, 1, 6)])
def test_probe_rejects_out_of_bounds_inputs(args):
    with pytest.raises(ValueError):
        run_probe(*args)
