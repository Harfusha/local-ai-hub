import pytest

from local_ai_hub.recipe_autotuning import plan_recipe_tuning
from local_ai_hub.recipe_candidate_store import RecipeCandidateStore, TrustedRecipeEvidence, canonical_experiment_identity

def test_retrieval_evaluation_rejects_incomplete_or_unjudged_rankings():
    from local_ai_hub.recipe_metrics import evaluate_retrieval_rankings

    dataset = {"corpus_sha256": "d" * 64, "queries": [
        {"id": "q", "query": "example", "judgments": {"a": True, "b": False}},
    ]}
    for ranking in ({}, {"q": []}, {"q": ["unknown"]}, {"q": ["a"], "extra": ["b"]}):
        with pytest.raises(ValueError, match="ranking_incomplete"):
            evaluate_retrieval_rankings(dataset, ranking, metric="recall_at_k", k=1)
    assert evaluate_retrieval_rankings(dataset, {"q": ["b", "a"]}, metric="mean_reciprocal_rank", k=2)["score"] == 0.5
    assert 0 < evaluate_retrieval_rankings(dataset, {"q": ["b", "a"]}, metric="ndcg_at_k", k=2)["score"] < 1


def test_retrieval_evaluation_reports_false_inclusions_and_omissions():
    from local_ai_hub.recipe_metrics import evaluate_retrieval_rankings

    dataset = {
        "corpus_sha256": "d" * 64,
        "queries": [{"id": "q", "query": "synthetic query",
                     "judgments": {"relevant-1": True, "negative": False, "relevant-2": True}}],
    }
    result = evaluate_retrieval_rankings(
        dataset, {"q": ["negative", "relevant-1"]}, metric="recall_at_k", k=2
    )

    assert result["true_positives_at_k"] == 1
    assert result["false_inclusions_at_k"] == 1
    assert result["false_omissions_at_k"] == 1
    assert result["precision_at_k"] == 0.5
    assert result["recall_at_k"] == 0.5


def test_embedding_tuning_requires_declared_runtime_and_retrieval_quality(tmp_path):
    candidate, spec = inputs("embedding")
    candidate["recipe"].update(dimensions=768, pooling="mean", transfer_compression="none")
    candidate["runtime_supported_parameters"] += [
        "embedding_batch_size", "embedding_parallelism", "dimensions", "pooling", "transfer_compression",
    ]
    candidate["experiment_options"] = [
        {"parameters": {"embedding_batch_size": 16}},
        {"parameters": {"embedding_parallelism": 2}},
        {"parameters": {"dimensions": 512}},
        {"parameters": {"pooling": "cls"}},
        {"parameters": {"transfer_compression": "int8"}},
        {"parameters": {"dimensions": True}},
        {"parameters": {"pooling": "invented"}},
        {"parameters": {"transfer_compression": "unknown"}},
    ]
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100)
    without = plan(store, candidate, spec)
    assert without["baseline"]["status"] == "retrieval_evidence_required"
    assert without["proposals"] == [] and without["pareto_frontier"] == []
    from local_ai_hub.recipe_metrics import evaluate_retrieval_rankings
    dataset = {"corpus_sha256": "d" * 64, "queries": [
        {"id": "q", "query": "example", "judgments": {"a": True, "b": False}},
    ]}
    quality = evaluate_retrieval_rankings(dataset, {"q": ["a"]}, metric="recall_at_k", k=1)
    spec["workload"]["data_sha256"] = quality["dataset_sha256"]
    spec["methodology"].update(retrieval_quality_metric="recall_at_k", retrieval_k=1, retrieval_query_count=1)
    record(store, candidate, spec, {}, duration=100, quality=quality["score"], retrieval_quality=quality)
    proposals = plan(store, candidate, spec, max_proposals=8)["proposals"]
    assert len(proposals) == 5
    assert [p["embedding_space_review_required"] for p in proposals] == [False, False, True, True, True]
    assert all(p["execution_authorized"] is False for p in proposals)
    record(store, candidate, spec, {"dimensions": 512}, duration=70, quality=quality["score"], retrieval_quality=quality)
    frontier = plan(store, candidate, spec)["pareto_frontier"]
    assert any(p["embedding_space_review_required"] for p in frontier)
    bad = {**quality, "dataset_sha256": "e" * 64}
    record(store, candidate, spec, {"pooling": "cls"}, duration=60, quality=quality["score"], retrieval_quality=bad)
    assert canonical_experiment_identity(candidate, {**spec, "config": {"pooling": "cls"}}) not in {
        p["id"] for p in plan(store, candidate, spec)["pareto_frontier"]
    }


def test_declared_retrieval_metric_requires_matching_observed_quality(tmp_path):
    candidate, spec = inputs("embedding")
    spec["methodology"].update(retrieval_quality_metric="recall_at_k", retrieval_k=5, retrieval_query_count=2)
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100)
    assert plan(store, candidate, spec)["proposals"] == []
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStoreError
    with pytest.raises(RecipeCandidateStoreError, match="retrieval_quality_invalid"):
        record(store, candidate, spec, {"threads": 2}, duration=80,
               retrieval_quality={"complete": False})


@pytest.mark.parametrize("metric", [None, [], "latency_ms"])
def test_embedding_space_changes_reject_missing_or_invalid_retrieval_metric(tmp_path, metric):
    candidate, spec = inputs("embedding")
    spec["methodology"]["retrieval_quality_metric"] = metric
    candidate["runtime_supported_parameters"] += ["dimensions"]
    candidate["experiment_options"] = [{"parameters": {"dimensions": 512}}]
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100)
    assert plan(store, candidate, spec)["proposals"] == []



def inputs(role="preprocessing"):
    candidate = {"id": "test", "qualification_status": "candidate", "role": role,
                 "model_identity": {"id": "model", "revision": "r", "sha256": "a" * 64},
                 "runtime_identity": {"id": "runtime", "version": "v", "closure_sha256": "b" * 64},
                 "capability_predicates": {"requires": ["avx2"]},
                 "recipe": {"threads": 4, "threads_batch": 4, "batch_size": 512, "ubatch_size": 256},
                 "runtime_supported_parameters": ["threads", "threads_batch", "batch_size", "ubatch_size"],
                 "experiment_options": [{"parameters": {"threads": 2}}, {"parameters": {"threads_batch": 2}},
                                        {"parameters": {"ubatch_size": 999}}, {"parameters": {"unknown": 1}}]}
    spec = {"role": role, "workload": {"suite_id": "suite", "data_sha256": "c" * 64},
            "seed": 0, "methodology": {"id": "quality-v1"}}
    return candidate, spec


def record(store, candidate, spec, overrides, *, duration, quality=0.95, energy=None, ram=None, vram=None,
           retrieval_quality=None):
    spec = {**spec, "config": overrides}
    identity = canonical_experiment_identity(candidate, spec)
    measurements = [{"measurement_id": f"repeat-{i}", "experiment_id": identity, "candidate_id": candidate["id"],
                     "model_id": "model", "model_revision": "r", "model_sha256": "a" * 64,
                     "runtime_id": "runtime", "runtime_version": "v", "runtime_sha256": "b" * 64,
                     "receipt_sha256": str(i + 1) * 64, "completed": True, "truncated": False,
                     "fallback_used": False, "synthetic": False, "native_execution": True,
                     "physical_device_placement": True, "cleanup_confirmed": True,
                     "quality_score": quality, "duration_ms": duration + i, "energy_j": energy,
                     "peak_memory_mib": ram, "peak_vram_mib": vram,
                     **({"retrieval_quality": retrieval_quality} if retrieval_quality is not None else {})} for i in range(3)]
    store.record_experiment(candidate, spec, evidence=TrustedRecipeEvidence._from_trusted_caller(measurements))
    return identity


def plan(store, candidate, spec, **kwargs):
    return plan_recipe_tuning(store, candidate, spec, **{"quality_floor": 0.9,
        "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1, **kwargs})


def test_discovery_and_tuning_exclude_role_incompatible_options(tmp_path):
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    candidate, spec = inputs("embedding")
    candidate.update(model_id="model", backend_id="llama_cpp:build:cpu")
    candidate["recipe"]["cache_type_k"] = "f16"
    candidate["runtime_supported_parameters"].append("cache_type_k")
    candidate["experiment_options"] = [{"id": "kv", "parameters": {"cache_type_k": "q8_0"}},
                                       {"id": "threads", "parameters": {"threads": 2}}]
    from local_ai_hub.recipe_metrics import evaluate_retrieval_rankings
    dataset = {"corpus_sha256": "d" * 64, "queries": [
        {"id": "q", "query": "example", "judgments": {"a": True, "b": False}},
    ]}
    quality = evaluate_retrieval_rankings(dataset, {"q": ["a"]}, metric="recall_at_k", k=1)
    spec["workload"]["data_sha256"] = quality["dataset_sha256"]
    spec["methodology"].update(retrieval_quality_metric="recall_at_k", retrieval_k=1, retrieval_query_count=1)
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100, quality=quality["score"], retrieval_quality=quality)
    tuning = plan(store, candidate, spec)
    assert [row["scheduler_input"]["spec"]["config"] for row in tuning["proposals"]] == [{"threads": 2}]
    assert tuning["excluded_options"] == [{"option_id": "kv", "reason": "model_role_incompatible"}]
    discovery = build_recipe_discovery_plan(hardware={"capabilities": {}}, candidates=[candidate], role="embedding")
    assert [row["option_id"] for row in discovery["fallback_guidance"]["candidates"][0]["optimization_options"]] == ["threads"]


def test_tuning_requires_positive_capability_evidence_for_options(tmp_path):
    candidate, spec = inputs()
    candidate["experiment_options"] = [
        {"id": "known", "parameters": {"threads": 2}, "requires": ["avx2"]},
        {"id": "unknown", "parameters": {"threads_batch": 2}, "requires": ["npu"]},
        {"id": "unsupported", "parameters": {"batch_size": 256}, "requires": ["cuda"]},
        {"id": "malformed", "parameters": {"ubatch_size": 128}, "requires": "avx2"},
    ]
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100)
    result = plan(store, candidate, spec, capability_status={"avx2": "supported", "cuda": "unsupported"})
    assert [row["scheduler_input"]["spec"]["config"] for row in result["proposals"]] == [{"threads": 2}]
    excluded = {row["option_id"]: row for row in result["excluded_options"]}
    assert excluded["unknown"]["capabilities"] == {"npu": "unknown"}
    assert excluded["unsupported"]["capabilities"] == {"cuda": "unsupported"}
    assert excluded["malformed"]["reason"] == "invalid_capability_requirements"

    from local_ai_hub.recipe_autotuning import plan_discovery_tuning
    discovery = {"schema": "hub-recipe-discovery-plan/1",
                 "hardware": {"capability_status": {"avx2": "supported", "cuda": "unsupported"}},
                 "benchmark": {"max_experiments": 4, "candidate_schedules": [
                     {"candidate_id": candidate["id"], "schedule": [
                         {"scheduler_input": {"candidate": candidate, "spec": spec}}]}]}}
    policy = {"quality_floor": 0.9, "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1}
    integrated = plan_discovery_tuning(store, discovery, policy)["tuning"]
    assert integrated["proposals"] == result["proposals"]
    assert integrated["excluded_options"] == result["excluded_options"]


def test_declared_cache_and_attention_options_require_measured_improvements(tmp_path):
    candidate, spec = inputs()
    candidate["recipe"].update(cache_type_k="f16", flash_attention="auto")
    candidate["runtime_supported_parameters"] += ["cache_type_k", "flash_attention"]
    candidate["experiment_options"] = [
        {"parameters": {"cache_type_k": "q8_0"}},
        {"parameters": {"flash_attention": "on"}},
        {"parameters": {"cache_type_v": "q4_0"}},
        {"parameters": {"cache_type_k": "arbitrary"}},
        {"parameters": {"flash_attention": True}},
    ]
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100)
    singles = plan(store, candidate, spec)["proposals"]
    assert [p["scheduler_input"]["spec"]["config"] for p in singles] == [
        {"cache_type_k": "q8_0"}, {"flash_attention": "on"},
    ]
    a = record(store, candidate, spec, {"cache_type_k": "q8_0"}, duration=70)
    b = record(store, candidate, spec, {"flash_attention": "on"}, duration=80)
    combined = plan(store, candidate, spec)["proposals"]
    assert len(combined) == 1 and combined[0]["kind"] == "combined"
    assert combined[0]["components"] == sorted([a, b])
    assert combined[0]["execution_authorized"] is False


def test_tuning_requires_stable_baseline_and_combines_only_measured_improvements(tmp_path):
    candidate, spec = inputs()
    store = RecipeCandidateStore(tmp_path)
    assert [p["kind"] for p in plan(store, candidate, spec)["proposals"]] == ["baseline"]
    record(store, candidate, spec, {}, duration=100)
    assert [p["kind"] for p in plan(store, candidate, spec)["proposals"]] == ["single", "single"]
    first = record(store, candidate, spec, {"threads": 2}, duration=70)
    record(store, candidate, spec, {"threads_batch": 2}, duration=110)
    assert plan(store, candidate, spec)["proposals"] == []

    other = RecipeCandidateStore(tmp_path / "other")
    record(other, candidate, spec, {}, duration=100)
    a = record(other, candidate, spec, {"threads": 2}, duration=70)
    b = record(other, candidate, spec, {"threads_batch": 2}, duration=80)
    proposals = plan(other, candidate, spec)["proposals"]
    assert len(proposals) == 1
    assert proposals[0]["kind"] == "combined"
    assert proposals[0]["components"] == sorted([a, b])
    assert proposals[0]["execution_authorized"] is False
    assert first == a
    record(other, candidate, spec, {"threads": 2, "threads_batch": 2}, duration=60)
    frontier = plan(other, candidate, spec)
    assert frontier["recommended_experiment_id"] == canonical_experiment_identity(
        candidate, {**spec, "config": {"threads": 2, "threads_batch": 2}}
    )
    assert len(frontier["pareto_frontier"]) == 1


def test_tuning_combines_verified_improving_pairs_with_third_change(tmp_path):
    candidate, spec = inputs()
    candidate["recipe"]["context_length"] = 8192
    candidate["runtime_supported_parameters"].append("context_length")
    candidate["experiment_options"].append({"parameters": {"context_length": 4096}})
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100)
    a = record(store, candidate, spec, {"threads": 2}, duration=80)
    b = record(store, candidate, spec, {"threads_batch": 2}, duration=85)
    c = record(store, candidate, spec, {"context_length": 4096}, duration=90)
    pair = record(store, candidate, spec, {"threads": 2, "threads_batch": 2}, duration=70)
    result = plan(store, candidate, spec, max_proposals=16)
    triple = {"threads": 2, "threads_batch": 2, "context_length": 4096}
    identity = canonical_experiment_identity(candidate, {**spec, "config": triple})
    proposals = [p for p in result["proposals"] if p["experiment_id"] == identity]
    assert len(proposals) == 1
    assert proposals[0]["components"] == sorted([pair, c])
    assert proposals[0]["execution_authorized"] is False
    record(store, candidate, spec, triple, duration=60)
    assert plan(store, candidate, spec)["recommended_experiment_id"] == identity


def test_unchanged_parameters_do_not_schedule_redundant_experiments(tmp_path):
    candidate, spec = inputs()
    candidate["experiment_options"] = [
        {"parameters": {"threads": 4}},
        {"parameters": {"threads": 4, "threads_batch": 2}},
        {"parameters": {"threads_batch": 2}},
    ]
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100)
    proposals = plan(store, candidate, spec)["proposals"]
    assert len(proposals) == 1
    proposed = proposals[0]["scheduler_input"]["spec"]
    assert canonical_experiment_identity(candidate, proposed) == canonical_experiment_identity(
        candidate, {**spec, "config": {"threads_batch": 2}}
    )


def test_energy_priority_combines_measured_energy_improvements(tmp_path):
    candidate, spec = inputs()
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100, energy=100)
    a = record(store, candidate, spec, {"threads": 2}, duration=120, energy=80)
    b = record(store, candidate, spec, {"threads_batch": 2}, duration=130, energy=70)
    result = plan(store, candidate, spec, priorities=("energy", "quality", "speed"))
    assert result["recommended_experiment_id"] == b
    assert [p["components"] for p in result["proposals"] if p["kind"] == "combined"] == [sorted([a, b])]
    assert not [p for p in plan(store, candidate, spec, priorities=("speed", "quality", "energy"))["proposals"]
                if p["kind"] == "combined"]


def test_unknown_energy_cannot_justify_a_combination(tmp_path):
    candidate, spec = inputs()
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100, energy=None)
    record(store, candidate, spec, {"threads": 2}, duration=70, energy=80)
    record(store, candidate, spec, {"threads_batch": 2}, duration=80, energy=70)
    result = plan(store, candidate, spec, priorities=("energy", "speed"))
    assert not [p for p in result["proposals"] if p["kind"] == "combined"]


def test_tuning_prioritizes_expected_gain_per_cost_with_a_bounded_budget(tmp_path):
    candidate, spec = inputs()
    candidate["experiment_options"][0].update(expected_gain=0.1, estimated_cost_ms=100)
    candidate["experiment_options"][1].update(expected_gain=0.05, estimated_cost_ms=10)
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100)
    result = plan(store, candidate, spec, max_proposals=1)
    assert len(result["proposals"]) == 1
    assert result["proposals"][0]["scheduler_input"]["spec"]["config"] == {"threads_batch": 2}


def test_tuning_preserves_energy_tradeoffs_and_respects_priorities(tmp_path):
    candidate, spec = inputs()
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100, energy=20)
    fast = record(store, candidate, spec, {"threads": 2}, duration=70, energy=30)
    efficient = record(store, candidate, spec, {"threads_batch": 2}, duration=80, energy=10)
    speed = plan(store, candidate, spec, priorities=["speed", "energy"])
    energy = plan(store, candidate, spec, priorities=["energy", "speed"])
    assert speed["recommended_experiment_id"] == fast
    assert energy["recommended_experiment_id"] == efficient
    assert {row["id"] for row in energy["pareto_frontier"]} == {fast, efficient}
    with pytest.raises(ValueError, match="policy_invalid"):
        plan(store, candidate, spec, priorities=["energy", "energy"])


def test_tuning_does_not_repeat_orphan_execution_claim(tmp_path):
    candidate, spec = inputs()
    store = RecipeCandidateStore(tmp_path)
    identity = canonical_experiment_identity(candidate, {**spec, "config": candidate["recipe"]})
    claims = tmp_path / "recipe-candidates" / "execution-claims"
    claims.mkdir(parents=True)
    (claims / (identity + ".claim")).write_text(identity, encoding="ascii")
    result = plan(store, candidate, spec)
    assert result["baseline"]["status"] == "attempted_unverified"
    assert result["proposals"] == []


def test_tuning_rejects_bad_policy_and_never_retries_unverified(tmp_path):
    candidate, spec = inputs()
    store = RecipeCandidateStore(tmp_path)
    store.record_experiment(candidate, spec, outcome={"status": "unknown"})
    assert plan(store, candidate, spec)["proposals"] == []
    with pytest.raises(ValueError, match="policy_invalid"):
        plan(store, candidate, spec, quality_floor=True)
    other = RecipeCandidateStore(tmp_path / "other")
    record(other, candidate, spec, {}, duration=100, quality=0.8)
    assert plan(other, candidate, spec)["baseline"]["status"] == "quality_or_stability_failed"
    assert plan(other, candidate, spec)["proposals"] == []


def test_discovery_tuning_shares_budget_across_candidates_and_cli(tmp_path):
    import json
    from local_ai_hub.recipe_autotuning import plan_discovery_tuning
    from tools.recipe_discovery import _tune_plan

    candidate, spec = inputs()
    schedules = []
    for name in ("first", "second", "third"):
        schedules.append({"candidate_id": name, "schedule": [{
            "scheduler_input": {"candidate": {**candidate, "id": name}, "spec": spec},
        }]})
    discovery = {"schema": "hub-recipe-discovery-plan/1", "benchmark": {
        "max_experiments": 2, "candidate_schedules": schedules,
    }}
    policy = {"quality_floor": 0.9, "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1}
    store = RecipeCandidateStore(tmp_path)
    result = plan_discovery_tuning(store, discovery, policy)
    assert [row["candidate_id"] for row in result["tuning_by_candidate"]] == ["first", "second"]
    assert result["tuning_deferred_candidate_ids"] == ["third"]
    assert all(len(row["tuning"]["proposals"]) == 1 for row in result["tuning_by_candidate"])
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"discovery": discovery, "policy": policy}), encoding="utf-8")
    assert _tune_plan(str(request), str(tmp_path)) == result
    schedules[0]["schedule"][0]["scheduler_input"]["candidate"]["id"] = "wrong"
    with pytest.raises(ValueError, match="discovery_invalid"):
        plan_discovery_tuning(store, discovery, policy)


def test_discovery_tuning_uses_real_canonical_candidate_schedules(tmp_path):
    from local_ai_hub.recipe_autotuning import plan_discovery_tuning
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    candidate, _ = inputs()
    candidates = [{**candidate, "id": name, "model_id": "model@r", "backend_id": "runtime@v",
                   "roles": ["preprocessing"], "requires": [], "experiment_options": []}
                  for name in ("first", "second")]
    discovery = build_recipe_discovery_plan(
        hardware={"capabilities": [], "available_resources": {}}, candidates=candidates, role="preprocessing",
        benchmark_suite={"suite_id": "suite", "data_sha256": "c" * 64, "seed": 0,
                         "methodology": {"id": "quality-v1"}, "max_experiments": 2},
    )
    result = plan_discovery_tuning(RecipeCandidateStore(tmp_path), discovery, {
        "quality_floor": 0.9, "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1,
    })
    assert [row["candidate_id"] for row in result["tuning_by_candidate"]] == ["first", "second"]
    assert all(row["tuning"]["proposals"][0]["kind"] == "baseline" for row in result["tuning_by_candidate"])


def test_discovery_tuning_reserves_budget_for_later_candidates(monkeypatch, tmp_path):
    import local_ai_hub.recipe_autotuning as tuning

    allocations = []

    def plan_candidate(_store, candidate, _spec, *, max_proposals, **_policy):
        allocations.append(max_proposals)
        return {"proposals": [{}] * max_proposals, "activation_authorized": False}

    monkeypatch.setattr(tuning, "plan_recipe_tuning", plan_candidate)
    schedules = [{"candidate_id": str(i), "schedule": [{"scheduler_input": {
        "candidate": {"id": str(i)}, "spec": {},
    }}]} for i in range(3)]
    result = tuning.plan_discovery_tuning(RecipeCandidateStore(tmp_path), {
        "schema": "hub-recipe-discovery-plan/1",
        "benchmark": {"max_experiments": 6, "candidate_schedules": schedules},
    }, {"quality_floor": 0.9, "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1})
    assert allocations == [2, 2, 2]
    assert len(result["tuning_by_candidate"]) == 3
    assert result["tuning_deferred_candidate_ids"] == []


def test_tuning_ranks_measured_ram_and_vram_without_inventing_missing_values(tmp_path):
    candidate, spec = inputs()
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100, ram=100, vram=500)
    ram = record(store, candidate, spec, {"threads": 2}, duration=90, ram=80, vram=700)
    vram = record(store, candidate, spec, {"threads_batch": 2}, duration=90, ram=120, vram=300)
    assert plan(store, candidate, spec, priorities=("ram", "quality"))["recommended_experiment_id"] == ram
    assert plan(store, candidate, spec, priorities=("vram", "quality"))["recommended_experiment_id"] == vram
    unknown = record(store, candidate, spec, {"batch_size": 256}, duration=50)
    result = plan(store, candidate, spec, priorities=("ram", "speed"))
    assert result["recommended_experiment_id"] != unknown


def test_tuning_requires_primary_resource_evidence(tmp_path):
    candidate, spec = inputs()
    store = RecipeCandidateStore(tmp_path)
    record(store, candidate, spec, {}, duration=100)
    result = plan(store, candidate, spec, priorities=("ram", "speed"))
    assert result["pareto_frontier"]
    assert result["recommended_experiment_id"] is None
    assert result["recommendation_state"] == "priority_evidence_required"
