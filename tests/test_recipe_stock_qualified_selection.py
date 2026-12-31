import pytest

from local_ai_hub import recipe_nomic_publication as publication
from local_ai_hub import recipe_qualification_signatures as signatures


def candidate():
    return {"id": "stock", "roles": ["embedding"], "model_identity": {"id": "model"},
            "runtime_identity": {"id": "runtime"}, "capability_predicates": {}, "recipe": {}}


def record(version, cores=4, workload="c", duration=100):
    base = candidate()
    return {"version": version * 64, "candidate_id": base["id"], "role": "embedding",
            **{k: base[k] for k in ("model_identity", "runtime_identity", "capability_predicates", "recipe")},
            "qualification_review": {"status": "eligible_for_review", "workload_sha256": workload * 64,
                "portable_requirements": {"os": "windows", "architecture": "amd64", "isa_features": ["avx2"],
                    "minimum_logical_cores": cores, "minimum_physical_ram_bytes": 1024}},
            "benchmark_evidence": [{"quality_score": .9, "duration_ms": duration} for _ in range(3)]}


def inventory():
    return {"static_capabilities": {"os": "windows", "architecture": "x86_64", "cpu_isa_flags": ["avx2"],
                                   "logical_cpu_threads": 8, "installed_physical_ram_bytes": 4096}}


def setup_records(monkeypatch, rows):
    class Store:
        def __init__(self, _state):
            pass

        def list_versions(self):
            return rows

    monkeypatch.setattr(publication, "RecipeCandidateStore", Store)
    monkeypatch.setattr(signatures, "verify_recipe_record", lambda *a, **k: True)
    monkeypatch.setattr(signatures, "bundled_signed_recipes", lambda **k: [])


def test_selects_compatible_measured_version_before_hash_order(tmp_path, monkeypatch):
    setup_records(monkeypatch, [record("f", cores=32), record("b", duration=150), record("a", duration=80)])
    result = publication.owned_qualified_stock_candidates(tmp_path, [candidate()], hardware=inventory())
    assert result[0]["qualification_evidence"] == "a" * 64


def test_incomparable_workloads_require_explicit_version(tmp_path, monkeypatch):
    setup_records(monkeypatch, [record("a", workload="c"), record("b", workload="d")])
    assert publication.owned_qualified_stock_candidates(tmp_path, [candidate()], hardware=inventory()) == [candidate()]
    selected = publication.owned_qualified_stock_candidates(
        tmp_path, [candidate()], hardware=inventory(), preferred_version="a" * 64)
    assert selected[0]["qualification_evidence"] == "a" * 64
    with pytest.raises(ValueError, match="incompatible_or_unavailable"):
        publication.owned_qualified_stock_candidates(
            tmp_path, [candidate()], hardware=inventory(), preferred_version="c" * 64)


def test_notebook_openvino_candidates_are_discoverable_without_implicit_qualification():
    from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates

    candidates = {c["id"]: c for c in selected_stock_recipe_candidates("preprocessing")}
    for profile in ("gemma-notebook-arc-ov-4096", "gemma-notebook-arc-ov-16384"):
        assert candidates[profile]["qualification_status"] == "candidate"
        assert candidates[profile]["activation_authorized"] is False
        assert candidates[profile]["runtime_distribution_manifest"]
