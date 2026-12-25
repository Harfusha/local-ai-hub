from __future__ import annotations

import math
import hashlib
import json
from pathlib import Path

import pytest

from tools.benchmark_rag_reranker import (
    _active_hub_pair_eligible,
    _benchmark_embeddings,
    _known_path_recall_at_k,
    _matched_reranking_metrics,
    _offline_reranker_indices,
    _offline_reranker_pair_eligible,
    _qualification_group_metrics,
    _qualification_source_pool,
    MAX_BENCHMARK_CASES,
    MAX_CASE_FILE_BYTES,
    MAX_EVIDENCE_PER_CASE,
    MAX_EXPECTED_PATHS_PER_CASE,
    MAX_QUERY_BYTES,
    _offline_embedding_candidates,
    benchmark_state_dir,
    load_benchmark_dataset,
    local_embedding_model_path,
    negative_candidate_summary,
    offline_device_metrics,
    offline_embedding_rank_summary,
    rank_embeddings,
    run_offline_qualification_candidate,
)


def _hub_rank_result(paths, *, applied):
    return {
        "success": True, "reranked": applied, "degraded": False, "fallback": None, "fallbacks": [],
        "component_status": {"reranker": "OK" if applied else "NOT_REQUESTED"},
        "results": [{"path": path, "text": path} for path in paths],
    }


def test_general_reranker_report_matches_actual_rank_denominators(tmp_path, monkeypatch):
    import tools.benchmark_rag_reranker as benchmark

    wanted, noise, other = "wanted.py", "noise.py", "other.py"
    cases = [{"id": name, "query": name, "expected_paths": [wanted]} for name in ("a", "b", "c", "d")]
    monkeypatch.setattr(benchmark, "load_benchmark_dataset", lambda *_: ({"cases": cases}, cases))
    source_paths = {"a": [noise, wanted], "b": [wanted], "c": [wanted], "d": [wanted]}
    model_paths = {"a": [wanted], "b": [noise], "c": [wanted], "d": [wanted]}
    lexical_paths = {"a": [wanted, noise], "b": [noise, other], "c": [noise, wanted], "d": [noise, wanted]}
    calls = []

    class Client:
        def __init__(self, **_):
            pass

        def post(self, path, payload, timeout):
            query = payload["query"]
            calls.append((path, query))
            if path == "/api/search":
                return {"success": True, "results": [{"path": p, "text": p} for p in lexical_paths[query]]}
            applied = payload["use_reranker"]
            result = _hub_rank_result((model_paths if applied else source_paths)[query], applied=applied)
            if query == "a" and applied:
                result["search_cache"] = {"hit": True}  # Valid returned quality, not fresh-inference proof.
            if query == "c" and applied:
                result.update(degraded=True, fallbacks=["source_read_uncertain"])
            if query == "d" and not applied:
                result.pop("component_status")
            return result

        def close(self):
            pass

    class Reranker:
        def __init__(self, _):
            pass

        def rerank(self, query, candidates, top_k):
            assert top_k == len(candidates) == 2
            indices = [1] if query == "c" else [1, 0]
            return {"success": True, "backend": "torch", "device": "cpu",
                    "results": [{"index": i, "score": 2.0 - n} for n, i in enumerate(indices)]}

    monkeypatch.setattr(benchmark, "HubClient", Client)
    monkeypatch.setattr(benchmark, "OfflineEvaluationReranker", Reranker)
    report = benchmark.run(tmp_path, tmp_path / "unused.toml", repeats=1)

    matched = report["metrics"]["matched_reranking"]
    active = matched["active_hub"]
    assert active["total_cases"] == 4 and active["eligible_cases"] == 2 and active["excluded_cases"] == 2
    assert active["coverage"] == .5
    assert active["baseline"]["cases"] == active["reranked"]["cases"] == 2
    assert active["baseline"]["mrr"] == .75 and active["reranked"]["mrr"] == .5
    assert active["reranked"]["hits"] == 1  # A genuine miss remains in the denominator.
    assert active["reranked"]["recall_at_8"] == active["reranked"]["hit_rate_at_8"] == .5
    offline = matched["offline"]
    assert offline["eligible_cases"] == 3 and offline["excluded_cases"] == 1 and offline["coverage"] == .75
    assert offline["baseline"]["cases"] == offline["reranked"]["cases"] == 3
    assert offline["baseline"]["mrr"] == offline["reranked"]["mrr"] == .5
    assert report["cases"][0]["baseline_rank"] == 1 and report["cases"][0]["active_hub_baseline_rank"] == 2
    assert report["cases"][0]["active_hub_samples"][0]["cache_hit"] is True
    assert report["cases"][2]["offline_reranker_available"] is True
    assert report["cases"][2]["offline_reranker_pair_eligible"] is False
    assert report["metrics"]["legacy_unmatched_metrics"] == ["baseline", "offline_reranked", "active_hub_reranker"]
    assert len(calls) == 12  # Existing two RAG requests and one lexical request per case, no new work.


def test_known_path_recall_distinguishes_one_of_two_labels_from_a_hit():
    expected = ["a.py", "b.py", "a.py"]
    recall = _known_path_recall_at_k(["a.py", "a.py"], expected, k=8)
    assert recall == .5
    row = {"active_hub_pair_eligible": True, "active_hub_baseline_rank": None,
           "active_hub_reranker_rank": 1,
           "active_hub_baseline_rank_known_path_recall_at_8": 0.0,
           "active_hub_reranker_rank_known_path_recall_at_8": recall}
    quality = _matched_reranking_metrics([row])["active_hub"]["reranked"]
    assert quality["hit_rate_at_8"] == 1 and quality["recall_at_8"] == .5
    embeddings = offline_embedding_rank_summary([{
        "expected_paths": expected, "offline_embedding_rank": 1,
        "offline_embedding_ranked_paths": ["a.py", "a.py"],
        "offline_embedding_metrics": {"successful_repeats": 1},
        "offline_embedding_samples": [{"success": True}],
    }], model_configured=True)
    assert embeddings["hit_rate_at_8"] == 1 and embeddings["known_path_recall_at_8"] == .5
    assert embeddings["legacy_recall_semantics"] == "first_relevant_hit_rate"
    assert _known_path_recall_at_k(["noise.py", "a.py"], expected, k=1) == 0


def test_matched_reranking_without_eligible_rows_has_unknown_quality_not_zero():
    for pair in _matched_reranking_metrics([{}]).values():
        assert pair["coverage"] == 0 and pair["eligible_cases"] == 0
        assert pair["baseline"]["mrr"] is None and pair["reranked"]["mrr"] is None
        assert pair["baseline"]["cases"] == pair["reranked"]["cases"] == 0


@pytest.mark.parametrize("override", [
    {"reranked": False}, {"degraded": True}, {"fallback": "stale"}, {"fallbacks": ["stale"]},
    {"component_status": {"reranker": "BACKEND_UNAVAILABLE"}}, {"outcome_unknown": True}, {"results": []},
])
def test_pair_eligibility_rejects_unproven_active_hub_rankings(override):
    source = _hub_rank_result(["wanted.py"], applied=False)
    reranked = {**_hub_rank_result(["wanted.py"], applied=True), **override}
    assert not _active_hub_pair_eligible(source, reranked)


@pytest.mark.parametrize("override", [
    {"results": [{"index": 0, "score": 1.0}]},
    {"results": [{"index": 0, "score": 1.0}, {"index": 0, "score": 0.0}]},
    {"results": [{"index": 0, "score": 1.0}, {"index": 2, "score": 0.0}]},
    {"results": [{"index": 0, "score": 0.0}, {"index": 1, "score": 1.0}]},
    {"results": [{"index": 0, "score": float("nan")}, {"index": 1, "score": 0.0}]},
    {"device": "cuda:0"}, {"fallback": "other_model"}, {"success": False},
])
def test_pair_eligibility_rejects_unproven_offline_rankings(override):
    candidates = [{"path": "a.py"}, {"path": "b.py"}]
    result = {"success": True, "backend": "torch", "device": "cpu",
              "results": [{"index": 0, "score": 1.0}, {"index": 1, "score": 0.0}], **override}
    indices = _offline_reranker_indices(result, len(candidates))
    assert not _offline_reranker_pair_eligible(result, candidates, indices, requested_device="cpu")


def test_embedding_quality_summary_reports_recall_mrr_and_ndcg() -> None:
    rows = [
        {
            "expected_paths": ["relevant-a", "relevant-b"],
            "offline_embedding_rank": 2,
            "offline_embedding_ranked_paths": ["noise", "relevant-a", "relevant-b"],
            "offline_embedding_metrics": {"successful_repeats": 2},
            "offline_embedding_samples": [{"success": True}, {"success": True}],
        },
        {
            "expected_paths": ["relevant-c"],
            "offline_embedding_rank": 1,
            "offline_embedding_ranked_paths": ["relevant-c"],
            "offline_embedding_metrics": {"successful_repeats": 1},
            "offline_embedding_samples": [{"success": True}],
        },
        {
            "expected_paths": ["unmeasured"],
            "offline_embedding_rank": None,
            "offline_embedding_ranked_paths": [],
            "offline_embedding_metrics": {"successful_repeats": 0},
        },
    ]

    summary = offline_embedding_rank_summary(rows, model_configured=True)

    assert summary["recall_at_5"] == 1.0
    assert summary["recall_at_10"] == 1.0
    assert summary["mrr"] == pytest.approx(0.75)
    expected_first_ndcg = (
        1 / math.log2(3) + 1 / math.log2(4)
    ) / (1 + 1 / math.log2(3))
    assert summary["ndcg_at_10"] == pytest.approx((expected_first_ndcg + 1) / 2)
    assert summary["cases"] == 2


def test_offline_embedding_quality_requires_successful_final_ranking():
    base = {"expected_paths": ["wanted.py"], "offline_embedding_rank": None,
            "offline_embedding_ranked_paths": [], "offline_embedding_metrics": {"successful_repeats": 1}}
    success = {**base, "offline_embedding_rank": 1, "offline_embedding_ranked_paths": ["wanted.py"],
               "offline_embedding_samples": [{"success": True}]}
    failed_final = {**base, "offline_embedding_samples": [{"success": True}, {"success": False}]}
    successful_miss = {**base, "offline_embedding_samples": [{"success": True}],
                       "offline_embedding_ranked_paths": ["noise.py"]}
    summary = offline_embedding_rank_summary([success, failed_final, successful_miss, base], model_configured=True)
    assert summary["cases"] == summary["eligible_cases"] == 2
    assert summary["excluded_cases"] == 2 and summary["coverage"] == .5
    assert summary["mrr"] == summary["known_path_recall_at_8"] == .5
    assert summary["hits"] == 1
    assert failed_final["offline_embedding_metrics"]["successful_repeats"] == 1
    assert offline_embedding_rank_summary([failed_final, base], model_configured=True) is None


def test_candidate_group_gate_rejects_one_group_regression() -> None:
    rows = []
    for language, baseline, candidate in (("en", 1.0, 0.0), ("cs", 0.0, 1.0)):
        rows.append({
            "language": language,
            "success": True,
            "expected_paths": ["wanted.py"],
            "metrics": {
                "baseline": {"ndcg_at_8": baseline, "mrr": baseline, "recall_at_8": baseline},
                "reranked": {"ndcg_at_8": candidate, "mrr": candidate, "recall_at_8": candidate},
            },
        })
    rows.append({
        "category": "negative_only", "success": True, "expected_paths": [],
        "metrics": {
            "baseline": {"negative_correct": False},
            "reranked": {"negative_correct": True},
        },
    })

    grouped, passed = _qualification_group_metrics(rows)

    assert passed is False
    assert grouped["language"]["en"]["non_degrading"] is False
    assert grouped["language"]["cs"]["non_degrading"] is True
    assert grouped["category"]["negative_only"]["non_degrading"] is True


@pytest.mark.parametrize("data,expected", [
    ({"cases": [{}] * (MAX_BENCHMARK_CASES + 1)}, "case count exceeds"),
    ({"cases": [{"query": "q" * (MAX_QUERY_BYTES + 1)}]}, "query exceeds"),
    ({"cases": [{"query": "q", "evidence": [{}] * (MAX_EVIDENCE_PER_CASE + 1)}]}, "evidence count exceeds"),
    ({"cases": [{"query": "q", "expected_paths": ["x"] * (MAX_EXPECTED_PATHS_PER_CASE + 1)}]}, "expected path count exceeds"),
])
def test_benchmark_dataset_rejects_oversized_case_counts_queries_and_evidence(
        tmp_path, data, expected):
    case_file = tmp_path / "cases.json"
    case_file.write_text(json.dumps({"schema_version": 1, **data}), encoding="utf-8")

    with pytest.raises(ValueError, match=expected):
        load_benchmark_dataset(tmp_path, case_file)


def test_benchmark_dataset_rejects_oversized_case_file_before_parsing(tmp_path) -> None:
    case_file = tmp_path / "cases.json"
    case_file.write_bytes(b" " * (MAX_CASE_FILE_BYTES + 1))

    with pytest.raises(ValueError, match="case file exceeds"):
        load_benchmark_dataset(tmp_path, case_file)


def test_qualification_source_pool_enforces_count_and_total_byte_caps(tmp_path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_bytes(b"first")
    (root / "b.py").write_bytes(b"second")
    cases = [{"expected_paths": ["a.py", "b.py"], "evidence": []}]

    with pytest.raises(ValueError, match="source count exceeds"):
        _qualification_source_pool(root, cases, max_files=1)
    with pytest.raises(ValueError, match="source total exceeds"):
        _qualification_source_pool(root, cases, max_total_bytes=5)


def test_negative_candidate_summary_counts_only_successful_lexical_queries() -> None:
    summary = negative_candidate_summary([
        {"candidate_source": "lexical", "candidate_count": 3},
        {"candidate_source": "lexical_empty", "candidate_count": 0},
        {"candidate_source": "rag_fallback", "candidate_count": 5},
        {"candidate_source": "lexical_unavailable", "candidate_count": 0},
    ])

    assert summary == {
        "negative_cases": 4,
        "lexical_cases_evaluated": 2,
        "candidate_false_positive_cases": 1,
        "candidate_false_positive_rate": 0.5,
    }


def test_source_anchored_dataset_covers_bilingual_polyglot_plan() -> None:
    root = Path(__file__).resolve().parents[2]
    dataset, cases = load_benchmark_dataset(root)
    by_id = {case["id"]: case for case in dataset["cases"]}

    assert len(dataset["cases"]) == 50
    assert len(cases) == 45
    assert dataset["case_set"] == "agent-search-manual-2026-12-01-v4"
    assert sum(case["language"] == "cs" for case in cases) == 20
    assert sum(case["language"] == "en" for case in cases) == 19
    assert sum(case["language"] == "symbol" for case in cases) == 6
    assert by_id["english-czech-audit-typescript"]["expected_paths"] == [
        "docs/AUDIT_ROUND_3_2026-11-08.md",
    ]
    assert by_id["czech-cakephp-detection"]["expected_paths"] == [
        "src/local_ai_hub/repo_tools_workspace.py",
    ]
    assert by_id["english-php8-outline"]["expected_paths"] == [
        "tests/test_php_js_ts_support.py",
    ]


class _SearchClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def post(self, path, payload, timeout):
        self.calls.append((path, payload, timeout))
        return self.response


def test_offline_candidates_use_lexical_pool_even_when_rag_has_candidates(tmp_path) -> None:
    client = _SearchClient({"success": True, "results": [{"path": "lexical.md", "text": "Lexical"}]})
    source = {"results": [{"path": "rag.md", "text": "RAG"}], "result_source": "rag"}

    candidates, candidate_source = _offline_embedding_candidates(client, tmp_path, "find setup", source)

    assert candidates == client.response["results"]
    assert candidate_source == "lexical"
    assert client.calls == [(
        "/api/search",
        {"root": str(tmp_path), "query": "find setup", "search_mode": "lexical", "limit": 10, "offset": 0},
        30,
    )]


def test_offline_candidates_use_rag_when_lexical_search_fails(tmp_path) -> None:
    client = _SearchClient({"success": False, "results": [], "error": "offline"})
    source = {"results": [{"path": "rag.md", "text": "RAG"}], "result_source": "rag"}

    candidates, candidate_source = _offline_embedding_candidates(
        client, tmp_path, "find setup", source,
    )

    assert candidates == source["results"]
    assert candidate_source == "rag_fallback"
    assert client.calls == [(
        "/api/search",
        {"root": str(tmp_path), "query": "find setup", "search_mode": "lexical", "limit": 10, "offset": 0},
        30,
    )]


def test_offline_candidates_distinguish_successful_empty_lexical_results(tmp_path) -> None:
    client = _SearchClient({"success": True, "results": []})
    source = {"results": [{"path": "rag.md", "text": "RAG"}]}

    candidates, candidate_source = _offline_embedding_candidates(
        client, tmp_path, "unknown query", source,
    )

    assert candidates == []
    assert candidate_source == "lexical_empty"
    assert len(client.calls) == 1


def test_offline_candidates_fall_back_on_missing_lexical_result_list(tmp_path) -> None:
    source = {"results": [{"path": "rag.md", "text": "RAG"}]}
    candidates, candidate_source = _offline_embedding_candidates(
        _SearchClient({"success": True}), tmp_path, "unknown response", source,
    )
    assert candidates == source["results"]
    assert candidate_source == "rag_fallback"


def test_offline_cuda_metrics_report_cpu_fallback_and_successful_throughput() -> None:
    report = offline_device_metrics(
        "cuda",
        {"device": "cpu", "backend": "torch"},
        [
            {"latency_ms": 100.0, "phase": "cold", "success": True},
            {"latency_ms": 200.0, "phase": "warm", "success": True},
            {"latency_ms": 900.0, "phase": "rejected", "success": False},
        ],
        candidate_count=4,
    )

    assert report["requested_device"] == "cuda"
    assert report["actual_device"] == "cpu"
    assert report["fallback_observed"] is True
    assert report["latency"] == {"median_ms": 150.0, "p95_ms": 200.0}
    assert report["cold_latency_ms"] == 100.0
    assert report["warm_latency"] == {"median_ms": 200.0, "p95_ms": 200.0}
    assert report["candidates_per_second"] == pytest.approx(4 * 2 * 1000 / 300)
    assert report["successful_repeats"] == 2


def test_offline_cuda_metrics_leave_actual_device_unknown_on_admission_failure() -> None:
    report = offline_device_metrics(
        "cuda",
        {"success": False, "error_code": "gpu_reserved"},
        [{"latency_ms": 1.0, "phase": "rejected", "success": False}],
        candidate_count=4,
    )

    assert report["actual_device"] is None
    assert report["fallback_observed"] is None
    assert report["candidates_per_second"] is None
    assert report["successful_repeats"] == 0


def test_offline_cpu_metrics_do_not_report_cuda_fallback() -> None:
    report = offline_device_metrics(
        "cpu",
        {"device": "cpu", "backend": "torch"},
        [{"latency_ms": 50.0, "phase": "cold", "success": True}],
        candidate_count=2,
    )

    assert report["fallback_observed"] is None
    assert report["candidates_per_second"] == 40.0


def test_offline_metrics_do_not_count_empty_candidate_noop_as_device_success() -> None:
    report = offline_device_metrics(
        "cuda",
        {"success": True, "device": "cuda", "backend": "torch"},
        [{"latency_ms": 0.001, "phase": "cold", "success": True}],
        candidate_count=0,
    )

    assert report["actual_device"] is None
    assert report["backend"] is None
    assert report["fallback_observed"] is None
    assert report["latency"] == {"median_ms": None, "p95_ms": None}
    assert report["cold_latency_ms"] is None
    assert report["warm_latency"] == {"median_ms": None, "p95_ms": None}
    assert report["candidates_per_second"] is None
    assert report["successful_repeats"] == 0


def test_cpu_benchmark_keeps_isolated_state_without_reading_hub_config(tmp_path) -> None:
    assert benchmark_state_dir(tmp_path / "missing.toml", "cpu", "isolated") == "isolated"


def test_cuda_benchmark_requires_absolute_shared_state_dir(tmp_path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text('[server]\nstate_dir = "state"\n', encoding="utf-8")

    with pytest.raises(ValueError, match="absolute server.state_dir"):
        benchmark_state_dir(config_path, "cuda", "isolated")


def _qualification_fixture(tmp_path: Path, case_count: int = 20) -> tuple[Path, Path]:
    cases = []
    for index in range(case_count):
        relative = f"src/source_{index:02}.py"
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"# anchor {index}\ndef function_{index}():\n    return {index}\n", encoding="utf-8")
        cases.append({
            "id": f"case-{index:02}", "query": f"function {index}",
            "language": "en", "expected_paths": [relative], "negative": False,
            "evidence": [{"path": relative, "anchor": f"function_{index}"}],
        })
    cases.append({
        "id": "negative-case", "query": "no matching source",
        "language": "en", "expected_paths": [], "negative": True,
        "evidence": [{"path": "src/source_00.py", "anchor": "function_0"}],
    })
    cases.append({
        "id": "negative-empty-case", "query": "no results",
        "language": "en", "expected_paths": [], "negative": True,
        "evidence": [{"path": "src/source_01.py", "anchor": "function_1"}],
    })
    case_file = tmp_path / "cases.json"
    case_file.write_text(json.dumps({
        "schema_version": 1, "case_set": "unit-qualification-v1", "cases": cases,
    }), encoding="utf-8")
    return tmp_path, case_file


def _install_fake_offline_retrieval(monkeypatch, *, model_digest: str | None = "a" * 64,
                                    fail_query: str | None = None,
                                    degraded_query: str | None = None,
                                    partial_index: bool = False,
                                    index_file_count_delta: int = 0):
    import tools.benchmark_rag_reranker as benchmark_module
    import local_ai_hub.embeddings as embeddings_module
    import local_ai_hub.rag as rag_module
    import local_ai_hub.model_capability_matrix as matrix_module
    import local_ai_hub.reranker_evaluation as evaluation_module

    observed_state_dirs = []
    observed_searches = []

    class FakeEmbeddingModel:
        def __init__(self, config):
            observed_state_dirs.append(Path(config["server"]["state_dir"]))

        def encode(self, texts, *, query=False, priority=3):
            return {
                "success": True, "model": "local-test-embedder", "model_digest": "d" * 64,
                "model_revision": "test-revision", "backend": "sentence-transformers",
                "device": "cpu", "embedding_space_id": "e" * 64,
                "embedding_dimension": 2, "normalized": True,
                "embeddings": [[1.0, 0.0] for _ in texts],
            }

        def close(self):
            return True

    class FakeOfflineReranker:
        active_backend = "torch"
        active_device = "cpu"

        def __init__(self, config, *, capture_stock_identity=False):
            from local_ai_hub.reranker_contracts import BGE_RERANKER, BGE_REVISION, BGE_WEIGHT_SHA256
            assert capture_stock_identity is True
            assert config["models"]["reranker"] == BGE_RERANKER
            assert config["models"]["reranker_revision"] == BGE_REVISION
            assert config["models"]["reranker_sha256"] == BGE_WEIGHT_SHA256
            assert config["models"]["allow_hf_downloads"] is False
            assert "_reranker_evaluation_only" not in config
            observed_state_dirs.append(Path(config["server"]["state_dir"]))
            self._snapshot_path = Path(config["server"]["state_dir"]) / "fake-reranker-snapshot"
            self._snapshot_path.mkdir()
            (self._snapshot_path / "config.json").write_text("{}", encoding="utf-8")
            (self._snapshot_path / "weights.safetensors").write_bytes(b"mock-only")

        def prewarm(self):
            return True

        def active_model_digest(self):
            return model_digest

        def active_runtime_fingerprint(self):
            return "b" * 64

        def active_model_name(self):
            return "local-test-reranker"

        def close(self):
            return True

    class FakeRAGStore:
        def __init__(self, config, services, reranker):
            self.services = services
            self.reranker = reranker
            self.search_flight = type("Cache", (), {"enabled": True})()
            observed_state_dirs.append(Path(config["server"]["state_dir"]))

        def workspace_id(self, root):
            return "isolated-test-workspace"

        def index(self, root, *, workspace):
            search_root[0] = Path(root)
            self.services.embed(["source text"], query=False)
            return {"success": True, "workspace": workspace,
                    "files": len(list(Path(root).rglob("*.py"))) + index_file_count_delta,
                    "skipped_files": 1 if partial_index else 0,
                    "read_uncertain_paths": ["missed.py"] if partial_index else []}

        def search(self, query, *, workspace, top_k, use_reranker, semantic_only):
            paths = sorted(Path(search_root[0]).rglob("*.py"))
            paths = [path.relative_to(search_root[0]).as_posix() for path in paths][:top_k]
            if query == "no results":
                paths = []
            ordered = paths
            observed_searches.append({"query": query, "workspace": workspace,
                                      "top_k": top_k, "reranked": use_reranker})
            if query == fail_query:
                return {"success": False, "reranked": False, "retrieval_mode": "semantic", "results": []}
            if query == degraded_query:
                return {"success": True, "reranked": False, "degraded": True,
                        "fallback": "embedding_backend", "results": []}
            return {"success": True, "reranked": use_reranker and bool(paths),
                    "retrieval_mode": "semantic", "results": [{"path": path} for path in ordered]}

    search_root = [None]
    monkeypatch.setattr(embeddings_module, "EmbeddingModel", FakeEmbeddingModel)
    monkeypatch.setattr(rag_module, "RAGStore", FakeRAGStore)
    monkeypatch.setattr(evaluation_module, "OfflineEvaluationReranker", FakeOfflineReranker)
    monkeypatch.setattr(benchmark_module, "OfflineEvaluationReranker", FakeOfflineReranker)
    monkeypatch.setattr(matrix_module, "host_fingerprint", lambda _hardware: "c" * 64)
    return observed_state_dirs, observed_searches


def test_offline_qualification_candidate_pairs_real_retrieval_and_reranker_in_isolated_state(tmp_path, monkeypatch):
    root, case_file = _qualification_fixture(tmp_path / "repo")
    embedding_path = tmp_path / "local-embedding"
    embedding_path.mkdir()
    observed_state_dirs, observed_searches = _install_fake_offline_retrieval(monkeypatch)

    report = run_offline_qualification_candidate(
        root, case_file=case_file, repeats=1, embedding_model_path=embedding_path,
        memory_budget_bytes=10**12,
    )

    assert report["candidate_status"] == "candidate_metrics_measured", report["qualification_blockers"]
    assert report["qualification_state"] == "grey"
    assert report["production_qualification"] is False
    assert report["operator_review"] == {"status": "pending", "required": True}
    assert report["host_receipt"] is None
    assert report["host_receipt_status"] == "not_recorded"
    assert report["baseline"]["status"] == "measured"
    assert report["baseline"]["paired_candidate_set_verified_per_case"] is True
    assert report["metrics"]["status"] == "measured_pair"
    assert report["metrics"]["baseline"]["measured_cases"] == 20
    assert report["metrics"]["reranked"]["measured_cases"] == 20
    assert report["metrics"]["reranked"]["latency_scope"] == "end_to_end_reranked_retrieval"
    assert "end_to_end_retrieval_latency_ms" in report["metrics"]["reranked"]
    assert all("reranked_retrieval_latency_ms" in sample for case in report["cases"]
               for sample in case["samples"])
    assert report["memory_measurements"]["status"] == "measured"
    assert report["memory_measurements"]["scope"].startswith("whole_benchmark_process")
    assert report["memory_measurements"]["memory_budget_bytes"] == 10**12
    assert "peak_ram_mb" not in report and "peak_vram_mb" not in report
    assert report["environment"]["loaded_snapshot_digest_sha256"] == "a" * 64
    assert report["environment"]["runtime_fingerprint_sha256"] == "b" * 64
    assert report["environment"]["embedding_model_digest_sha256"] == "d" * 64
    assert report["environment"]["host_fingerprint_sha256"] == "c" * 64
    assert len(observed_searches) == 44
    assert all(item["top_k"] == 16 for item in observed_searches)
    assert any(item["reranked"] is False for item in observed_searches)
    assert any(item["reranked"] is True for item in observed_searches)
    assert report["dataset"]["candidate_pool_policy"] == "union_of_expected_paths_and_source_anchored_evidence_paths"
    assert report["dataset"]["cases_in_distinct_case_set"] == 22
    assert report["dataset"]["case_ids_and_normalized_queries_disjoint_from_development"] is True
    assert any("not an independent corpus holdout" in limitation
               for limitation in report["limitations"])
    assert report["dataset"]["negative_cases"] == 2
    assert report["metrics"]["negative_baseline"]["measured_cases"] == 2
    assert report["metrics"]["negative_baseline"]["false_positive_rate"] == 0.5
    assert report["metrics"]["negative_reranked"]["false_positive_rate"] == 0.5
    assert any("not an independent corpus holdout" in item for item in report["limitations"])
    assert observed_state_dirs and all(not path.exists() for path in observed_state_dirs)


def test_candidate_case_digest_matches_parsed_bytes_if_file_changes_after_parse(tmp_path, monkeypatch):
    import tools.benchmark_rag_reranker as benchmark_module

    root, case_file = _qualification_fixture(tmp_path / "repo")
    original_bytes = case_file.read_bytes()
    original_digest = hashlib.sha256(original_bytes).hexdigest()
    embedding_path = tmp_path / "local-embedding"
    embedding_path.mkdir()
    _install_fake_offline_retrieval(monkeypatch)
    actual_loader = benchmark_module.load_benchmark_dataset

    def load_then_mutate(*args, **kwargs):
        result = actual_loader(*args, **kwargs)
        if args[1] == case_file:
            case_file.write_bytes(original_bytes + b" ")
        return result

    monkeypatch.setattr(benchmark_module, "load_benchmark_dataset", load_then_mutate)
    report = run_offline_qualification_candidate(
        root, case_file=case_file, repeats=1, embedding_model_path=embedding_path,
        memory_budget_bytes=10**12,
    )

    assert report["dataset"]["case_file_sha256"] == original_digest
    assert hashlib.sha256(case_file.read_bytes()).hexdigest() != original_digest


def test_offline_qualification_candidate_stays_incomplete_without_loaded_identity(tmp_path, monkeypatch):
    root, case_file = _qualification_fixture(tmp_path / "repo")
    embedding_path = tmp_path / "local-embedding"
    embedding_path.mkdir()
    _install_fake_offline_retrieval(monkeypatch, model_digest=None)

    report = run_offline_qualification_candidate(
        root, case_file=case_file, repeats=1, embedding_model_path=embedding_path,
        memory_budget_bytes=10**12,
    )

    assert report["candidate_status"] == "incomplete"
    assert report["qualification_state"] == "grey"
    assert report["production_qualification"] is False
    assert report["environment"]["loaded_snapshot_digest_sha256"] is None
    assert report["environment"]["identity_complete"] is False
    assert report["metrics"]["status"] == "insufficient_measured_cases"
    assert report["metrics"]["reranked"]["measured_cases"] == 0
    assert report["baseline"]["paired_candidate_set_verified_per_case"] is False
    assert all(not case["success"] for case in report["cases"])


def test_offline_qualification_candidate_does_not_claim_pairing_after_partial_run(tmp_path, monkeypatch):
    root, case_file = _qualification_fixture(tmp_path / "repo")
    embedding_path = tmp_path / "local-embedding"
    embedding_path.mkdir()
    _install_fake_offline_retrieval(monkeypatch, fail_query="no results")

    report = run_offline_qualification_candidate(
        root, case_file=case_file, repeats=1, embedding_model_path=embedding_path,
        memory_budget_bytes=10**12,
    )

    assert report["qualification_state"] == "grey"
    assert report["baseline"]["paired_candidate_set_verified_per_case"] is False
    failed_negative = next(case for case in report["cases"] if case["case_id"] == "negative-empty-case")
    assert failed_negative["success"] is False


def test_offline_qualification_candidate_rejects_successful_degraded_embedding_result(tmp_path, monkeypatch):
    root, case_file = _qualification_fixture(tmp_path / "repo")
    embedding_path = tmp_path / "local-embedding"
    embedding_path.mkdir()
    _install_fake_offline_retrieval(monkeypatch, degraded_query="function 0")

    report = run_offline_qualification_candidate(
        root, case_file=case_file, repeats=1, embedding_model_path=embedding_path,
        memory_budget_bytes=10**12,
    )

    first_positive = next(case for case in report["cases"] if case["case_id"] == "case-00")
    assert first_positive["success"] is False
    assert report["candidate_evaluation_passed"] is False
    assert report["candidate_status"] == "incomplete"


def test_offline_qualification_candidate_rejects_partial_index(tmp_path, monkeypatch):
    root, case_file = _qualification_fixture(tmp_path / "repo")
    embedding_path = tmp_path / "local-embedding"
    embedding_path.mkdir()
    _install_fake_offline_retrieval(monkeypatch, partial_index=True)

    report = run_offline_qualification_candidate(
        root, case_file=case_file, repeats=1, embedding_model_path=embedding_path,
        memory_budget_bytes=10**12,
    )

    assert report["dataset"]["index_completeness"]["status"] == "incomplete"
    assert report["candidate_evaluation_passed"] is False
    assert report["candidate_status"] == "incomplete"
    assert report["dataset"]["index_completeness"]["reason"].startswith("RAG index is partial:")


def test_offline_qualification_candidate_rejects_index_file_count_mismatch(tmp_path, monkeypatch):
    root, case_file = _qualification_fixture(tmp_path / "repo")
    embedding_path = tmp_path / "local-embedding"
    embedding_path.mkdir()
    _install_fake_offline_retrieval(monkeypatch, index_file_count_delta=-1)

    report = run_offline_qualification_candidate(
        root, case_file=case_file, repeats=1, embedding_model_path=embedding_path,
        memory_budget_bytes=10**12,
    )

    completeness = report["dataset"]["index_completeness"]
    assert completeness["status"] == "incomplete"
    assert completeness["indexed_files"] == completeness["source_pool_files"] - 1
    assert completeness["reason"].startswith("RAG index file count mismatch:")
    assert report["candidate_evaluation_passed"] is False


def test_offline_qualification_candidate_revalidates_anchors_on_snapshot_bytes(tmp_path, monkeypatch):
    import tools.benchmark_rag_reranker as benchmark_module

    root, case_file = _qualification_fixture(tmp_path / "repo")
    embedding_path = tmp_path / "local-embedding"
    embedding_path.mkdir()
    actual_source_pool = benchmark_module._qualification_source_pool

    def tampered_snapshot(*args, **kwargs):
        documents, digest = actual_source_pool(*args, **kwargs)
        documents[0]["_source_bytes"] = b"snapshot bytes without the declared source anchor"
        return documents, digest

    monkeypatch.setattr(benchmark_module, "_qualification_source_pool", tampered_snapshot)
    with pytest.raises(ValueError, match="source anchor missing"):
        run_offline_qualification_candidate(
            root, case_file=case_file, repeats=1, embedding_model_path=embedding_path,
            memory_budget_bytes=10**12,
        )


def test_cuda_benchmark_uses_explicit_shared_state_dir(tmp_path) -> None:
    shared_state = tmp_path / "hub-state"
    config_path = tmp_path / "config.toml"
    config_path.write_text(f'[server]\nstate_dir = "{shared_state.as_posix()}"\n', encoding="utf-8")

    assert benchmark_state_dir(config_path, "cuda", "isolated") == str(shared_state)


def test_rank_embeddings_uses_cosine_similarity_for_unnormalized_vectors() -> None:
    ranked = rank_embeddings(
        [3.0, 4.0],
        [[1.0, 0.0], [0.6, 0.8], [-3.0, -4.0]],
        [{"path": "off-axis"}, {"path": "match"}, {"path": "opposite"}],
    )

    assert [item["path"] for item in ranked] == ["match", "off-axis", "opposite"]


def test_rank_embeddings_rejects_invalid_or_inconsistent_vectors() -> None:
    with pytest.raises(ValueError, match="same nonzero dimension"):
        rank_embeddings([1.0, 0.0], [[1.0], [0.0]], [{}, {}])
    with pytest.raises(ValueError, match="finite nonzero norm"):
        rank_embeddings([0.0, 0.0], [[1.0, 0.0]], [{}])


def test_embedding_model_path_requires_existing_local_directory(tmp_path) -> None:
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    assert local_embedding_model_path(model_dir) == model_dir.resolve()

    with pytest.raises(ValueError, match="existing local directory"):
        local_embedding_model_path(tmp_path / "missing")


def test_embedding_benchmark_ranks_candidates_and_reports_device() -> None:
    class StubEmbeddingModel:
        def encode(self, texts, query=False):
            common = {
                "success": True, "backend": "sentence-transformers", "device": "cpu",
                "embedding_space_id": "local-model:v1",
            }
            if query:
                return {**common, "embeddings": [[1.0, 0.0]]}
            return {**common, "embeddings": [[0.0, 1.0], [1.0, 0.0]]}

    candidates = [{"path": "weak", "text": "weak"}, {"path": "match", "text": "match"}]
    ranked, samples, metrics, cold_recorded = _benchmark_embeddings(
        StubEmbeddingModel(), "query", candidates, repeats=2, requested_device="cpu",
    )

    assert [item["path"] for item in ranked] == ["match", "weak"]
    assert [sample["phase"] for sample in samples] == ["cold", "warm"]
    assert metrics["actual_device"] == "cpu"
    assert metrics["embedding_space_match"] is True
    assert metrics["successful_repeats"] == 2
    assert cold_recorded is True

    _ranked, later_samples, _metrics, _cold_recorded = _benchmark_embeddings(
        StubEmbeddingModel(), "next query", candidates, repeats=1, requested_device="cpu",
        cold_inference_recorded=cold_recorded,
    )
    assert later_samples[0]["phase"] == "warm"


def test_embedding_benchmark_discards_rank_if_admission_fails() -> None:
    class DeniedEmbeddingModel:
        def encode(self, texts, query=False):
            return {"success": False, "error_code": "gpu_reserved", "error": "GPU admission is unavailable"}

    ranked, samples, metrics, cold_recorded = _benchmark_embeddings(
        DeniedEmbeddingModel(), "query", [{"path": "match", "text": "match"}],
        repeats=2, requested_device="cuda",
    )

    assert ranked == []
    assert len(samples) == 1
    assert samples[0]["success"] is False
    assert metrics["actual_device"] is None
    assert metrics["fallback_observed"] is None
    assert cold_recorded is False


def test_embedding_benchmark_rejects_empty_candidate_set_without_inference() -> None:
    class UnexpectedEmbeddingModel:
        def encode(self, texts, query=False):
            raise AssertionError("empty-candidate benchmark must not run inference")

    ranked, samples, metrics, cold_recorded = _benchmark_embeddings(
        UnexpectedEmbeddingModel(), "query", [], repeats=2, requested_device="cuda",
    )

    assert ranked == []
    assert len(samples) == 1
    assert samples[0]["success"] is False
    assert samples[0]["error"] == "no_candidates"
    assert metrics["actual_device"] is None
    assert metrics["embeddings_per_second"] is None
    assert metrics["successful_repeats"] == 0
    assert cold_recorded is False
