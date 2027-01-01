import threading

import pytest

from local_ai_hub.recipe_cpu_embedding_owner import CpuEmbeddingOwner
from local_ai_hub.recipe_cpu_preprocessing_owner import CpuPreprocessingOwner


def owner(monkeypatch, *, tokens=2, bad_model=False):
    value = CpuEmbeddingOwner.__new__(CpuEmbeddingOwner)
    value._lock = threading.RLock()
    value.request_timeout = 10
    value._alias = "pinned"
    value._identity = {"artifact_sha256": "a" * 64}
    value._binding = ({"recipe": {"context_length": 4096, "parallel": 1}}, {"config": {}})
    monkeypatch.setattr(value, "current", lambda _id: True)
    monkeypatch.setattr(value, "_listener_owned", lambda: True)
    monkeypatch.setattr(value, "_sample", lambda: (1024, 0))
    calls = []

    def post(path, body, experiment_id, deadline):
        calls.append((path, body))
        if path == "/tokenize":
            return {"tokens": list(range(tokens))}
        return {"model": "wrong" if bad_model else "pinned", "data": [
            {"index": i, "embedding": [float(i + 1), 1.0]} for i in reversed(range(len(body["input"])))]}

    monkeypatch.setattr(value, "_post_owned", post)
    return value, calls


def test_cpu_owner_limits_profile_and_role():
    candidate = {"source_profile_id": "nomic-notebook-cpu-batch8-t4"}
    assert CpuEmbeddingOwner.__new__(CpuEmbeddingOwner)._profile_allowed(candidate, {"role": "embedding"})
    assert not CpuEmbeddingOwner.__new__(CpuEmbeddingOwner)._profile_allowed(candidate, {"role": "preprocessing"})
    assert not CpuPreprocessingOwner.__new__(CpuPreprocessingOwner)._profile_allowed(candidate, {"role": "embedding"})


def test_cpu_comparison_requires_exact_authority_and_stage_bindings(monkeypatch):
    from local_ai_hub import recipe_cpu_embedding_owner as cpu, recipe_embedding_benchmark as benchmark
    from local_ai_hub import recipe_candidate_store as identities

    monkeypatch.setattr(benchmark, "embedding_comparison_identity", lambda *_a: "comparison")
    monkeypatch.setattr(identities, "canonical_experiment_identity", lambda candidate, _spec: candidate["id"])
    created = []
    monkeypatch.setattr(cpu, "CpuEmbeddingOwner", lambda **kw: created.append(kw) or object())
    monkeypatch.setattr(benchmark, "run_recipe_embedding_comparison", lambda *_a, **kw: {"authorized": kw["authorized_comparison_id"]})
    args = {"scheduler": object(), "stages": {"a": object(), "b": object()},
            "authority_current": lambda: True, "memory_limit_mib": 1024, "store": object(),
            "arms": {name: {"candidate": {"id": name}, "spec": {}} for name in ("a", "b")},
            "dataset_raw": b"dataset", "hardware_sha256": "c" * 64, "quality_floor": 0.9,
            "authorized_comparison_id": "wrong"}
    with pytest.raises(ValueError, match="authorization_required"):
        cpu.run_cpu_embedding_comparison(**args)
    assert created == []
    args["authorized_comparison_id"] = "comparison"
    with pytest.raises(ValueError, match="stages_invalid"):
        cpu.run_cpu_embedding_comparison(**{**args, "stages": {}})
    assert cpu.run_cpu_embedding_comparison(**args) == {"authorized": "comparison"}
    assert created[0]["authorized_ids"] == frozenset({"a", "b"})


def test_pinned_cpu_profile_resolves_catalog_variants_without_launch():
    from local_ai_hub.recipe_candidate_store import canonical_experiment_identity
    from local_ai_hub.recipe_stock_command import resolve_stock_recipe_profile
    from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates

    candidate = next(c for c in selected_stock_recipe_candidates("embedding")
                     if c["source_profile_id"] == "nomic-notebook-cpu-batch8-t4")
    for config in (candidate["recipe"], candidate["experiment_options"][0]["parameters"]):
        spec = {"role": "embedding", "config": config, "seed": 0,
                "workload": {"suite_id": "test", "data_sha256": "a" * 64},
                "methodology": {"id": "test"}}
        identity = canonical_experiment_identity(candidate, spec)
        profile = resolve_stock_recipe_profile(candidate, spec, identity, authorized_experiment_id=identity)
        assert profile["profile_id"] == "nomic-notebook-cpu-batch8-t4"
        assert profile["route_settings"]["gpu_layers"] == 0


def test_embedding_transport_prefixes_and_orders_batches(monkeypatch):
    value, calls = owner(monkeypatch)
    result = value.embed([f"text {i}" for i in range(10)], "query", "experiment")
    assert len(result["vectors"]) == 10 and result["vectors"][0] == [1.0, 1.0]
    assert result["identity"] == value._identity and result["vram_bytes"] == 0
    assert sum(path == "/tokenize" for path, _ in calls) == 10
    requests = [body for path, body in calls if path == "/v1/embeddings"]
    assert [len(body["input"]) for body in requests] == [8, 2]
    assert requests[0]["input"][0] == "search_query: text 0"
    assert all(body["add_special"] is True for path, body in calls if path == "/tokenize")


def test_embedding_rejects_truncation_wrong_identity_and_double_prefix(monkeypatch):
    value, calls = owner(monkeypatch, tokens=513)
    with pytest.raises(ValueError, match="truncated_or_unknown"):
        value.embed(["text"], "document", "experiment")
    assert all(path != "/v1/embeddings" for path, _ in calls)
    value, _ = owner(monkeypatch, bad_model=True)
    with pytest.raises(ValueError, match="response_invalid"):
        value.embed(["text"], "document", "experiment")
    with pytest.raises(ValueError, match="input_invalid"):
        value.embed(["search_query: text"], "query", "experiment")
