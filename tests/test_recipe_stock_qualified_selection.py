import pytest

from local_ai_hub import recipe_nomic_publication as publication
from local_ai_hub import recipe_qualification_signatures as signatures


def test_signed_catalog_variant_is_selected_and_tampered_variant_rejected(tmp_path, monkeypatch):
    import hashlib
    import json
    from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates

    base = next(c for c in selected_stock_recipe_candidates("embedding")
                if c["id"] == "nomic-notebook-cpu-batch8-t4")
    variant = {**base["recipe"], "threads": 2}
    rows = [{"experiment_id": "d" * 64, "receipt_sha256": str(i) * 64,
             "quality_score": .95, "duration_ms": 100} for i in range(1, 4)]
    review = {"schema": "hub-recipe-qualification-review/1", "status": "promotion_ready",
              "activation_authorized": False, "workload_sha256": "c" * 64,
              "candidate_experiment_id": "d" * 64,
              "candidate_receipt_sha256": [r["receipt_sha256"] for r in rows],
              "portable_requirements": {"os": "windows", "architecture": "amd64",
                  "isa_features": ["avx2"], "minimum_logical_cores": 4,
                  "minimum_physical_ram_bytes": 1024}}
    review["review_sha256"] = hashlib.sha256(json.dumps(review, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    signed = {"version": "a" * 64, "candidate_id": base["id"], "role": "embedding",
              "qualification_status": "qualified", "recipe": variant,
              **{k: base[k] for k in ("model_identity", "runtime_identity", "capability_predicates")},
              "qualification_review": review, "benchmark_evidence": rows}
    setup_records(monkeypatch, [signed])
    selected = publication.owned_qualified_stock_candidates(tmp_path, [base], hardware=inventory())
    assert selected[0]["recipe"] == variant and selected[0]["qualification_evidence"] == signed["version"]
    from local_ai_hub.recipe_stock_installation import plan_qualified_stock_installation
    from local_ai_hub.selected_pack_installer import portable_capability_for_profile
    hardware = {**inventory(), "capabilities": {"cpu": True, "avx2": True}}
    target = portable_capability_for_profile(base["source_profile_id"])
    actual = {**target, "driver_major": target["driver_min_major"]}
    plan = plan_qualified_stock_installation(tmp_path, "embedding", hardware=hardware, hardware_ceiling={},
        actual_capabilities=[actual])
    assert plan["recipe"] == variant and plan["qualified_version"] == signed["version"]
    from local_ai_hub import recipe_stock_installation as install
    from local_ai_hub.selected_pack_installer import PortablePackError
    inventory_args = dict(hardware=hardware, hardware_ceiling={}, actual_capabilities=[actual])
    transaction = dict(expected_plan_sha256=plan["plan_sha256"], install_authorized=True, activation_authorized=True,
                       artifact_store=None, model_root="models", runtime_root="runtime", prior_active_revision=None,
                       owner_idle=lambda: True, register=lambda _: {}, unregister=lambda _: True,
                       activate=lambda *_: True, restore_active=lambda _: True)
    with pytest.raises(PortablePackError, match="registry_adapter_required"):
        install.install_qualified_stock_recipe(tmp_path, "embedding", **inventory_args, **transaction)
    monkeypatch.setattr(publication, "ensure_qualified_recipe_local", lambda *a, **k: None)
    monkeypatch.setattr(install, "_record_install_receipt", lambda *a: None)
    def install_stub(*args, **kwargs):
        return kwargs["register"]("stage")
    monkeypatch.setattr(install, "install_managed_stock_pack_from_store", install_stub)
    def register_qualified(stage, candidate, version):
        assert stage == "stage" and candidate["recipe"] == variant and version == signed["version"]
        return "registered"
    assert install.install_qualified_stock_recipe(tmp_path, "embedding", **inventory_args, **transaction,
                                                  register_qualified=register_qualified) == "registered"
    signed["recipe"] = {**variant, "threads": 999}
    assert publication.owned_qualified_stock_candidates(tmp_path, [base], hardware=inventory()) == [base]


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


@pytest.mark.parametrize("cores,compatible", [(4, False), (32, True)])
def test_embedding_cli_api_share_signed_selection_and_fallback(tmp_path, monkeypatch, cores, compatible):
    import json
    from local_ai_hub import state_paths
    from local_ai_hub.http_routes_post import build_recipe_discovery_response
    from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates
    from tools.recipe_discovery import _read_input

    stock = next(c for c in selected_stock_recipe_candidates("embedding")
                 if c["id"] == "nomic-notebook-cpu-batch8-t4")
    signed = record("a", cores=16)
    signed.update(candidate_id=stock["id"], recipe=stock["recipe"],
                  **{key: stock[key] for key in ("model_identity", "runtime_identity", "capability_predicates")})
    setup_records(monkeypatch, [signed])
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path)
    hardware = inventory()
    hardware["static_capabilities"]["logical_cpu_threads"] = cores
    hardware["capabilities"] = {"cpu": True, "cuda": False, "avx2": True}
    payload = {"role": "embedding", "candidate_catalog": "selected_stock_models", "hardware": hardware}
    request = tmp_path / "request.json"
    request.write_text(json.dumps(payload), encoding="utf-8")
    cli = _read_input(str(request), state_dir=str(tmp_path))
    api = build_recipe_discovery_response(payload, config={})
    assert cli["baseline"] == api["baseline"]
    if compatible:
        assert cli["baseline"]["candidate_id"] == stock["id"]
    else:
        for result in (cli, api):
            nearest = result["fallback_guidance"]["nearest_qualified_recipes"][0]
            assert nearest["qualified_version"] == "a" * 64
            assert nearest["differences"] == ["qualified_capabilities_mismatch"]
            assert result["discovery_next_steps"]["model_preference_source"] == "verified_qualified_recipes"


def test_fresh_cli_uses_bundled_embedding_recipe_without_state(tmp_path, monkeypatch):
    import json
    from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates
    from tools.recipe_discovery import _read_input

    stock = next(c for c in selected_stock_recipe_candidates("embedding")
                 if c["id"] == "nomic-notebook-cpu-batch8-t4")
    signed = record("a", cores=4)
    signed.update(candidate_id=stock["id"], recipe=stock["recipe"],
                  **{key: stock[key] for key in ("model_identity", "runtime_identity", "capability_predicates")})
    monkeypatch.setattr(signatures, "bundled_signed_recipes", lambda **k: [{"record": signed}])
    hardware = inventory()
    hardware["capabilities"] = {"cpu": True, "cuda": False, "avx2": True}
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"role": "embedding", "candidate_catalog": "selected_stock_models",
                                   "hardware": hardware}), encoding="utf-8")
    result = _read_input(str(request))
    assert result["baseline"]["candidate_id"] == stock["id"]
    assert result["benchmark"]["measurement_evidence"]["state"] == "verified_measurements"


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
