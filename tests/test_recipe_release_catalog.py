import hashlib
import json

import pytest

from local_ai_hub.recipe_qualification_signatures import (
    bundled_signed_recipes, import_signed_recipe, sign_recipe_record, verify_recipe_record,
)
from local_ai_hub.recipe_release_catalog import build_recipe_release_catalog, packaged_recipe_keys
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def signed_stock(state, *, variant=False):
    state.mkdir()
    candidate = next(c for c in selected_stock_recipe_candidates("preprocessing")
                     if c["id"] == "gemma-cpu-short-4k")
    recipe = dict(candidate["recipe"])
    if variant:
        from local_ai_hub.recipe_stock_command import catalog_recipe_variant
        for option in candidate["experiment_options"]:
            proposed = {**recipe, **option["parameters"]}
            try:
                if catalog_recipe_variant(candidate, proposed):
                    recipe = proposed
                    break
            except ValueError:
                continue
        assert recipe != candidate["recipe"]
    receipts = [c * 64 for c in "ace"]
    review = {"schema": "hub-recipe-qualification-review/1", "status": "promotion_ready",
              "activation_authorized": False, "candidate_receipt_sha256": receipts,
              "workload_sha256": "d" * 64,
              "candidate_experiment_id": "b" * 64,
              "portable_requirements": {"os": "windows", "architecture": "amd64",
                  "isa_features": ["avx2"], "minimum_logical_cores": 4,
                  "minimum_physical_ram_bytes": 8 * 1024**3}}
    review["review_sha256"] = hashlib.sha256(canonical(review)).hexdigest()
    body = {"schema_version": 1, "candidate_id": candidate["id"], "role": "preprocessing",
            "qualification_status": "qualified", "qualification_review": review,
            "benchmark_evidence": [{"receipt_sha256": receipt, "experiment_id": "b" * 64,
                                    "quality_score": 1.0, "duration_ms": 100} for receipt in receipts],
            "recipe": recipe,
            **{key: candidate[key] for key in ("model_identity", "runtime_identity", "capability_predicates")}}
    version = hashlib.sha256(canonical(body)).hexdigest()
    record = {**body, "version": version}
    sign_recipe_record(state, record)
    signature = json.loads((state / "recipe-signing" / "receipts" / (version + ".json")).read_bytes())
    return {"schema": "hub-signed-recipe-bundle/1", "record": record, "signature": signature}


def test_custom_signed_portable_recipe_is_discovered_only_on_compatible_host(tmp_path):
    from local_ai_hub.http_routes_post import build_recipe_discovery_response
    from local_ai_hub.recipe_release_catalog import portable_discovery_declaration
    from tools.recipe_discovery import _read_input

    state = tmp_path / "source"
    bundle = signed_stock(state)
    record = dict(bundle["record"])
    record.pop("version")
    record["candidate_id"] = "custom-cpu"
    declaration = {"model_id": "custom-model", "backend_id": "llama_cpp:custom:cpu",
                   "requires": ["avx2"], "forbids": [], "min_resources": {}}
    candidate = {**declaration, "capability_predicates": {"requires": ["avx2"], "forbids": []}}
    record["capability_predicates"] = candidate["capability_predicates"]
    record["discovery_declaration"] = portable_discovery_declaration(candidate)
    version = hashlib.sha256(canonical(record)).hexdigest()
    record["version"] = version
    sign_recipe_record(state, record)
    signature = json.loads((state / "recipe-signing" / "receipts" / (version + ".json")).read_bytes())
    bundle = {"schema": "hub-signed-recipe-bundle/1", "record": record, "signature": signature}
    key = signature["public_key"]
    hardware = {"capabilities": {"cpu": True, "avx2": True},
                "static_capabilities": {"os": "windows", "architecture": "amd64", "cpu_isa_flags": ["avx2"],
                    "logical_cpu_threads": 8, "installed_physical_ram_bytes": 16 * 1024**3},
                "sample_provenance": {"cpu_isa": {"available": True}}}
    payload = {"role": "preprocessing", "candidates": [], "hardware": hardware,
               "portable_recipe_bundles": [bundle]}
    request = tmp_path / "request.json"
    request.write_text(json.dumps(payload), encoding="utf-8")
    config = {"recipe_discovery": {"trusted_public_keys": [key]}}
    for result in (_read_input(str(request), trusted_public_keys=(key,)),
                   build_recipe_discovery_response(payload, config=config)):
        assert result["baseline"]["candidate_id"] == "custom-cpu"
        assert result["baseline"]["status"] == "signed_portable_compatible_runtime_unverified"
        assert result["baseline"]["qualified_version"] == version
        assert result["baseline"]["provenance"]["model_provenance"]["sha256"] == record["model_identity"]["sha256"]
        assert result["baseline"]["provenance"]["runtime_provenance"]["sha256"] == record["runtime_identity"]["closure_sha256"]
        assert result["baseline"]["activation_authorized"] is False
    with pytest.raises(ValueError, match="untrusted"):
        _read_input(str(request))
    hardware["static_capabilities"]["cpu_isa_flags"] = []
    hardware["capabilities"]["avx2"] = False
    assert build_recipe_discovery_response(payload, config=config)["baseline"] is None
    tampered = {**bundle, "record": {**record, "recipe": {"threads": 999}}}
    with pytest.raises(ValueError, match="untrusted"):
        build_recipe_discovery_response({**payload, "portable_recipe_bundles": [tampered]}, config=config)


def test_incompatible_signed_recipe_remains_visible_to_cli_and_api(tmp_path, monkeypatch):
    from importlib import resources
    from local_ai_hub import state_paths
    from local_ai_hub.http_routes_post import build_recipe_discovery_response
    from tools.recipe_discovery import _read_input

    bundle = signed_stock(tmp_path / "source")
    package = tmp_path / "package"
    package.mkdir()
    build_recipe_release_catalog([bundle], (bundle["signature"]["public_key"],), package / "data")
    monkeypatch.setattr(resources, "files", lambda _: package)
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path / "state")
    hardware = {"capabilities": {"cpu": True, "avx2": False},
                "static_capabilities": {"os": "windows", "architecture": "amd64",
                    "cpu_isa_flags": [], "logical_cpu_threads": 8,
                    "installed_physical_ram_bytes": 16 * 1024**3},
                "sample_provenance": {"cpu_isa": {"available": True}}}
    payload = {"role": "preprocessing", "candidate_catalog": "selected_stock_models", "hardware": hardware}
    request = tmp_path / "request.json"
    request.write_text(json.dumps(payload), encoding="utf-8")
    cli = _read_input(str(request), state_dir=str(tmp_path / "state"))
    fresh_cli = _read_input(str(request))
    api = build_recipe_discovery_response(payload, config={})
    for result in (cli, fresh_cli, api):
        assert result["baseline"] is None
        nearest = result["fallback_guidance"]["nearest_qualified_recipes"][0]
        assert nearest["qualified_version"] == bundle["record"]["version"]
        assert nearest["qualification_evidence"] == "signed_verified"
        assert nearest["differences"] == ["qualified_capabilities_mismatch"]
        assert nearest["compatible_on_this_host"] is False
        assert nearest["activation_authorized"] is False
        assert result["discovery_next_steps"]["model_preference_source"] == "verified_qualified_recipes"
    hardware["capabilities"]["avx2"] = True
    hardware["static_capabilities"]["cpu_isa_flags"] = ["avx2"]
    request.write_text(json.dumps(payload), encoding="utf-8")
    assert _read_input(str(request))["baseline"]["candidate_id"] == "gemma-cpu-short-4k"


def test_release_catalog_is_trusted_on_fresh_install(tmp_path, monkeypatch):
    bundle = signed_stock(tmp_path / "source")
    key = bundle["signature"]["public_key"]
    package = tmp_path / "package"
    package.mkdir()
    build_recipe_release_catalog([bundle], (key,), package / "data")
    from importlib import resources
    monkeypatch.setattr(resources, "files", lambda _: package)
    assert packaged_recipe_keys() == (key,)
    assert bundled_signed_recipes(trusted_public_keys=()) == [bundle]
    from local_ai_hub import recipe_stock_setup, state_paths
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path / "state")
    request = recipe_stock_setup.fresh_stock_staging_request(
        {"server": {"state_dir": str(tmp_path / "state")}, "features": {"pull_models_during_setup": True},
         "recipe_discovery": {"models_root": str(tmp_path / "models")}},
        tmp_path / "new-install", allow_download=True,
    )
    assert request["trusted_public_keys"] == (key,)
    destination = tmp_path / "fresh"
    destination.mkdir()
    import_signed_recipe(destination, bundle, trusted_public_keys=())
    assert verify_recipe_record(destination, bundle["record"])


def test_release_rejects_untrusted_or_changed_bundle_before_writing(tmp_path):
    bundle = signed_stock(tmp_path / "source")
    key = bundle["signature"]["public_key"]
    output = tmp_path / "data"
    with pytest.raises(ValueError):
        build_recipe_release_catalog([bundle], ("AAAA",), output)
    changed = {**bundle, "record": {**bundle["record"], "role": "vision"}}
    with pytest.raises(ValueError):
        build_recipe_release_catalog([changed], (key,), output)
    assert not output.exists()


def test_release_catalog_write_failure_does_not_publish_partial_package(tmp_path, monkeypatch):
    from pathlib import Path

    bundle = signed_stock(tmp_path / "source")
    key = bundle["signature"]["public_key"]
    output = tmp_path / "data"
    original_open = Path.open

    def fail_trust_write(path, *args, **kwargs):
        if path.name == "qualified_recipe_trust.json":
            raise OSError("simulated trust-file write failure")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_trust_write)
    with pytest.raises(OSError, match="simulated trust-file write failure"):
        build_recipe_release_catalog([bundle], (key,), output)

    assert not output.exists()
    assert {path.name for path in tmp_path.iterdir()} == {"source"}


def test_catalog_builder_cli_emits_reviewed_package_data(tmp_path):
    from pathlib import Path
    import subprocess
    import sys

    bundle = signed_stock(tmp_path / "source")
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
    output = tmp_path / "package-data"
    repo_root = Path(__file__).resolve().parents[1]
    command = [
        sys.executable,
        str(repo_root / "tools" / "build_qualified_recipe_catalog.py"),
        "--bundle", str(bundle_path),
        "--trusted-public-key", bundle["signature"]["public_key"],
        "--output", str(output),
    ]

    completed = subprocess.run(
        command, cwd=repo_root, check=True, capture_output=True, text=True, timeout=30
    )
    result = json.loads(completed.stdout)
    version = bundle["record"]["version"]
    assert result == {
        "activation_authorized": False,
        "public_keys": [bundle["signature"]["public_key"]],
        "versions": [version],
    }
    assert json.loads((output / "qualified_recipe_trust.json").read_text(encoding="utf-8")) == {
        "schema": "hub-recipe-release-trust/1",
        "public_keys": [bundle["signature"]["public_key"]],
    }
    assert json.loads(
        (output / "qualified_recipes" / f"{version}.json").read_text(encoding="utf-8")
    ) == bundle


@pytest.mark.parametrize("variant", [False, True])
def test_released_preprocessing_recipe_selects_install_plan(tmp_path, monkeypatch, variant):
    from importlib import resources
    from local_ai_hub.recipe_stock_installation import plan_qualified_stock_installation
    from local_ai_hub.selected_pack_installer import portable_capability_for_profile

    bundle = signed_stock(tmp_path / "source", variant=variant)
    package = tmp_path / "package"
    package.mkdir()
    build_recipe_release_catalog([bundle], (bundle["signature"]["public_key"],), package / "data")
    monkeypatch.setattr(resources, "files", lambda _: package)
    hardware = {"capabilities": {"cpu": True, "avx2": True},
                "static_capabilities": {"os": "windows", "architecture": "amd64",
                    "cpu_isa_flags": ["avx2"], "logical_cpu_threads": 8,
                    "installed_physical_ram_bytes": 16 * 1024**3},
                "sample_provenance": {"cpu_isa": {"available": True}}}
    plan = plan_qualified_stock_installation(
        tmp_path / "fresh-state", "preprocessing", hardware=hardware,
        hardware_ceiling={"ram_mib": 16384},
        actual_capabilities=[{**portable_capability_for_profile("gemma-cpu-short-4k"), "driver_major": None}],
    )
    assert plan["qualified_version"] == bundle["record"]["version"]
    assert plan["recipe"] == bundle["record"]["recipe"]
    assert plan["activation_authorized"] is False
