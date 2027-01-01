import pytest

from local_ai_hub.recipe_candidate_store import (
    RecipeCandidateStore, TrustedRecipeEvidence, canonical_experiment_identity,
)
from local_ai_hub.recipe_stock_command import (
    RecipeStockCommandFactory, create_recipe_stock_smoke, resolve_stock_recipe_profile,
)
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


def _experiment():
    candidate = selected_stock_recipe_candidates("embedding")[1]
    spec = {
        "role": "embedding",
        "workload": {"suite_id": "test", "data_sha256": "a" * 64},
        "seed": 1,
        "methodology": {"id": "test-v1"},
        "config": candidate["experiment_options"][0]["parameters"],
    }
    return candidate, spec, canonical_experiment_identity(candidate, spec)


def test_catalog_variant_accepts_mixed_unchanged_fields():
    from local_ai_hub.recipe_stock_command import catalog_recipe_variant

    base = {"recipe": {"threads": 4, "threads_batch": 4},
            "experiment_options": [{"parameters": {"threads": 4, "threads_batch": 2}},
                                   {"parameters": {"threads": 5}},
                                   {"parameters": {"unknown": 2}}]}
    assert catalog_recipe_variant(base, {"threads": 4, "threads_batch": 2}) == {
        "threads": 4, "threads_batch": 2,
    }
    for recipe in ({"threads": 5, "threads_batch": 4}, {"threads": 4, "threads_batch": 2, "unknown": 2}):
        with pytest.raises(ValueError, match="config_unsupported"):
            catalog_recipe_variant(base, recipe)


def test_combined_catalog_variants_can_be_projected_without_allowing_new_values():
    from local_ai_hub.recipe_stock_command import catalog_recipe_variant

    candidate = next(c for c in selected_stock_recipe_candidates("preprocessing")
                     if c["id"] == "gemma-cpu-short-4k")
    changes = {"flash_attention": "on", "cache_type_k": "q8_0"}
    recipe = {**candidate["recipe"], **changes}
    assert catalog_recipe_variant(candidate, recipe) == changes
    with pytest.raises(ValueError, match="config_unsupported"):
        catalog_recipe_variant(candidate, {**recipe, "cache_type_k": "q4_0"})
    with pytest.raises(ValueError, match="config_unsupported"):
        catalog_recipe_variant(candidate, {**recipe, "threads": True})

    projected = {**candidate, "recipe": recipe, "experiment_options": [], "qualification_status": "qualified"}
    spec = {"role": "preprocessing", "workload": {"suite_id": "test", "data_sha256": "a" * 64},
            "seed": 1, "methodology": {"id": "test-v1"}, "config": recipe}
    identity = canonical_experiment_identity(projected, spec)
    resolved = resolve_stock_recipe_profile(projected, spec, identity, authorized_experiment_id=identity)
    assert all(resolved["route_settings"][key] == value for key, value in changes.items())


def test_cpu_attention_variants_resolve_only_for_declared_profile():
    from local_ai_hub.recipe_stock_command import catalog_recipe_variant

    candidate = next(c for c in selected_stock_recipe_candidates("preprocessing")
                     if c["id"] == "gemma-cpu-short-4k")
    for mode in ("on", "off"):
        change = {"flash_attention": mode}
        assert any(option["parameters"] == change for option in candidate["experiment_options"])
        assert catalog_recipe_variant(candidate, {**candidate["recipe"], **change}) == change
        spec = {"role": "preprocessing", "workload": {"suite_id": "test", "data_sha256": "a" * 64},
                "seed": 1, "methodology": {"id": "test-v1"}, "config": change}
        identity = canonical_experiment_identity(candidate, spec)
        resolved = resolve_stock_recipe_profile(candidate, spec, identity, authorized_experiment_id=identity)
        assert resolved["route_settings"]["flash_attention"] == mode
    other = {**candidate, "source_profile_id": "other"}
    with pytest.raises(ValueError, match="config_unsupported"):
        catalog_recipe_variant(other, {**candidate["recipe"], "flash_attention": "on"})
    with pytest.raises(ValueError, match="config_unsupported"):
        catalog_recipe_variant(candidate, {**candidate["recipe"], "flash_attention": "invalid"})


def test_cpu_attention_variant_builds_exact_native_arguments(monkeypatch, tmp_path):
    from local_ai_hub import managed_stock_smoke as smoke
    from local_ai_hub.selected_pack_installer import stock

    candidate = next(c for c in selected_stock_recipe_candidates("preprocessing")
                     if c["id"] == "gemma-cpu-short-4k")
    profile = stock._profile(candidate["id"])
    monkeypatch.setattr(smoke, "_sha256_file", lambda _: (1, profile["runtime"]["executable_sha256"]))
    flags = frozenset({
        "--n-gpu-layers", "--ctx-size", "--parallel", "--threads", "--threads-batch",
        "--batch-size", "--ubatch-size", "--cache-type-k", "--cache-type-v", "--flash-attn",
        "--fit", "--reasoning", "--offline", "--no-cache-prompt", "--no-context-shift",
        "--no-warmup", "--no-mmproj", "--host", "--port", "--alias",
    })
    factory = smoke.SelectedStockLlamaServerCommandFactory(option_probe=lambda _: flags)
    paths = {"model:" + candidate["recipe"]["model_filename"]: str(tmp_path / "model.gguf")}
    for mode in ("on", "off"):
        change = {"flash_attention": mode}
        spec = {"role": "preprocessing", "workload": {"suite_id": "test", "data_sha256": "a" * 64},
                "seed": 1, "methodology": {"id": "test-v1"}, "config": change}
        identity = canonical_experiment_identity(candidate, spec)
        command = RecipeStockCommandFactory(candidate, spec, identity, authorized_experiment_id=identity,
                                            stock_factory=factory)
        argv = command(profile, paths, tmp_path / "server", 12345, "test-model").argv
        assert argv[argv.index("--flash-attn") + 1] == mode


def test_cpu_key_cache_variant_builds_native_argument(monkeypatch, tmp_path):
    from local_ai_hub import managed_stock_smoke as smoke
    from local_ai_hub.recipe_stock_command import catalog_recipe_variant
    from local_ai_hub.selected_pack_installer import stock

    candidate = next(c for c in selected_stock_recipe_candidates("preprocessing")
                     if c["id"] == "gemma-cpu-short-4k")
    change = {"cache_type_k": "q8_0"}
    assert any(option["parameters"] == change for option in candidate["experiment_options"])
    assert catalog_recipe_variant(candidate, {**candidate["recipe"], **change}) == change
    with pytest.raises(ValueError, match="config_unsupported"):
        catalog_recipe_variant(candidate, {**candidate["recipe"], "cache_type_k": "q4_0"})
    profile = stock._profile(candidate["id"])
    monkeypatch.setattr(smoke, "_sha256_file", lambda _: (1, profile["runtime"]["executable_sha256"]))
    flags = frozenset({
        "--n-gpu-layers", "--ctx-size", "--parallel", "--threads", "--threads-batch",
        "--batch-size", "--ubatch-size", "--cache-type-k", "--cache-type-v", "--flash-attn",
        "--fit", "--reasoning", "--offline", "--no-cache-prompt", "--no-context-shift",
        "--no-warmup", "--no-mmproj", "--host", "--port", "--alias",
    })
    factory = smoke.SelectedStockLlamaServerCommandFactory(option_probe=lambda _: flags)
    paths = {"model:" + candidate["recipe"]["model_filename"]: str(tmp_path / "model.gguf")}
    spec = {"role": "preprocessing", "workload": {"suite_id": "test", "data_sha256": "a" * 64},
            "seed": 1, "methodology": {"id": "test-v1"}, "config": change}
    identity = canonical_experiment_identity(candidate, spec)
    command = RecipeStockCommandFactory(candidate, spec, identity, authorized_experiment_id=identity,
                                        stock_factory=factory)
    argv = command(profile, paths, tmp_path / "server", 12345, "test-model").argv
    assert argv[argv.index("--cache-type-k") + 1] == "q8_0"
    assert argv[argv.index("--cache-type-v") + 1] == "f16"


def test_native_smoke_uses_authorized_recipe_command_without_launching():
    from local_ai_hub.managed_stock_smoke import NativeStockPackSmoke

    candidate, spec, identity = _experiment()
    smoke = create_recipe_stock_smoke("server", candidate, spec, identity, authorized_experiment_id=identity)
    assert isinstance(smoke, NativeStockPackSmoke)
    assert isinstance(smoke.command_factory, RecipeStockCommandFactory)
    with pytest.raises(ValueError, match="not_authorized"):
        create_recipe_stock_smoke("server", candidate, spec, identity, authorized_experiment_id="wrong")


def test_combined_command_requires_verified_improvements(tmp_path):
    candidate, spec, _ = _experiment()
    spec = {key: value for key, value in spec.items() if key != "config"}
    spec["methodology"] = {"id": "test-v1", "retrieval_quality_metric": "ndcg_at_k",
                           "retrieval_k": 10, "retrieval_query_count": 40}
    store = RecipeCandidateStore(tmp_path)
    policy = {"quality_floor": 0.9, "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1}

    def record(config, duration):
        current = {**spec, "config": config}
        identity = canonical_experiment_identity(candidate, current)
        model, runtime = candidate["model_identity"], candidate["runtime_identity"]
        measurements = [
            {"measurement_id": f"repeat-{i}", "experiment_id": identity, "candidate_id": candidate["id"],
             "model_id": model["id"], "model_revision": model["revision"], "model_sha256": model["sha256"],
             "runtime_id": runtime["id"], "runtime_version": runtime["version"],
             "runtime_sha256": runtime["closure_sha256"], "receipt_sha256": str(i + 1) * 64,
             "completed": True, "truncated": False, "fallback_used": False, "synthetic": False,
             "native_execution": True, "physical_device_placement": True, "cleanup_confirmed": True,
             "quality_score": 0.95, "duration_ms": duration + i,
             "retrieval_quality": {"complete": True, "dataset_sha256": spec["workload"]["data_sha256"],
                                   "metric": "ndcg_at_k", "k": 10, "query_count": 40, "score": 0.95}}
            for i in range(3)
        ]
        store.record_experiment(candidate, current, evidence=TrustedRecipeEvidence._from_trusted_caller(measurements))

    left, right = [row["parameters"] for row in candidate["experiment_options"][:2]]
    combined = {**left, **right}
    current = {**spec, "config": combined}
    identity = canonical_experiment_identity(candidate, current)
    with pytest.raises(ValueError, match="config_unsupported"):
        resolve_stock_recipe_profile(candidate, current, identity, authorized_experiment_id=identity,
                                     tuning_store=store, tuning_policy=policy)
    record(candidate["recipe"], 100)
    record(left, 70)
    record(right, 80)
    profile = resolve_stock_recipe_profile(candidate, current, identity, authorized_experiment_id=identity,
                                           tuning_store=store, tuning_policy=policy)
    for key, value in combined.items():
        assert profile["route_settings"][key] == value
    calls = []
    command = RecipeStockCommandFactory(candidate, current, identity, authorized_experiment_id=identity,
        tuning_store=store, tuning_policy=policy, stock_factory=lambda p, *args: calls.append(p))
    command({"profile_id": candidate["id"]}, {}, "server", 1234, "model")
    assert calls[0]["route_settings"] == profile["route_settings"]


def test_catalog_option_delegates_to_existing_command_factory():
    candidate, spec, identity = _experiment()
    calls = []

    def factory(profile, paths, executable, port, model_id):
        calls.append(profile)
        return "invocation"

    command = RecipeStockCommandFactory(candidate, spec, identity, authorized_experiment_id=identity,
                                        stock_factory=factory)
    assert command({"profile_id": candidate["id"]}, {}, "server", 1234, "model") == "invocation"
    key, value = next(iter(spec["config"].items()))
    assert calls[0]["route_settings"][key] == value
    assert candidate["recipe"][key] > value
    with pytest.raises(ValueError, match="profile_mismatch"):
        command({"profile_id": "other"}, {}, "server", 1234, "model")


def test_rejects_unapproved_or_non_catalog_settings():
    candidate, spec, identity = _experiment()
    with pytest.raises(ValueError, match="not_authorized"):
        resolve_stock_recipe_profile(candidate, spec, identity, authorized_experiment_id="wrong")
    spec = {**spec, "config": {"threads": 999}}
    identity = canonical_experiment_identity(candidate, spec)
    with pytest.raises(ValueError, match="config_unsupported"):
        resolve_stock_recipe_profile(candidate, spec, identity, authorized_experiment_id=identity)
    candidate = {**candidate, "recipe": {**candidate["recipe"], "threads": 999}}
    identity = canonical_experiment_identity(candidate, spec)
    with pytest.raises(ValueError, match="candidate_mismatch"):
        resolve_stock_recipe_profile(candidate, spec, identity, authorized_experiment_id=identity)


def test_catalog_option_builds_real_native_command_without_launch(monkeypatch, tmp_path):
    from local_ai_hub import managed_stock_smoke as smoke
    from local_ai_hub.selected_pack_installer import stock

    candidate, spec, identity = _experiment()
    profile = stock._profile(candidate["source_profile_id"])
    monkeypatch.setattr(smoke, "_sha256_file", lambda path: (1, profile["runtime"]["executable_sha256"]))
    flags = frozenset({
        "--ctx-size", "--parallel", "--threads", "--threads-batch", "--batch-size", "--ubatch-size",
        "--cache-type-k", "--cache-type-v", "--cache-ram", "--flash-attn", "--pooling",
        "--embd-normalize", "--fit", "--load-mode", "--lazy-mode", "--n-gpu-layers",
        "--gpu-layers", "--embedding", "--host", "--port", "--alias",
        *(arg for arg in profile["execution"].get("native_args", ()) if arg.startswith("--")),
    })
    factory = RecipeStockCommandFactory(
        candidate, spec, identity, authorized_experiment_id=identity,
        stock_factory=smoke.SelectedStockLlamaServerCommandFactory(option_probe=lambda path: flags),
    )
    filename = candidate["recipe"]["model_filename"]
    invocation = factory(profile, {f"model:{filename}": str(tmp_path / filename)}, tmp_path / "server", 1234, "test")
    key, value = next(iter(spec["config"].items()))
    flag = {"context_length": "--ctx-size", "threads": "--threads", "threads_batch": "--threads-batch",
            "batch_size": "--batch-size", "ubatch_size": "--ubatch-size"}[key]
    assert invocation.argv[invocation.argv.index(flag) + 1] == str(value)
    assert invocation.model_path == str(tmp_path / filename)


def test_discovery_schedule_keeps_blocked_followups_without_rewriting_baseline_identity():
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    candidate, spec, _ = _experiment()
    plan = build_recipe_discovery_plan(
        hardware={"capabilities": {}, "available_resources": {},
                  "static_capabilities": {"os": "windows", "architecture": "amd64"}}, candidates=[candidate],
        role="embedding", benchmark_suite={
            "suite_id": spec["workload"]["suite_id"], "data_sha256": spec["workload"]["data_sha256"],
            "seed": spec["seed"], "methodology": spec["methodology"],
        },
    )
    schedule = plan["benchmark"]["schedule"]
    assert len(schedule) > 1
    baseline = schedule[0]
    source = baseline["scheduler_input"]
    assert source is not None
    profile = resolve_stock_recipe_profile(
        source["candidate"], source["spec"], baseline["experiment_id"],
        authorized_experiment_id=baseline["experiment_id"],
    )
    assert profile["profile_id"] == candidate["id"]
    assert baseline["execution_authorized"] is False
    assert all(row["scheduler_input"] is None and row["status"] == "baseline_required"
               and row["execution_authorized"] is False for row in schedule[1:])


def test_baseline_preserves_full_catalog_route():
    candidate, spec, _ = _experiment()
    spec = {**spec, "config": candidate["recipe"]}
    identity = canonical_experiment_identity(candidate, spec)
    profile = resolve_stock_recipe_profile(candidate, spec, identity, authorized_experiment_id=identity)
    assert profile["route_settings"] == candidate["recipe"]
