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


def signed_stock(state):
    state.mkdir()
    candidate = next(c for c in selected_stock_recipe_candidates("preprocessing")
                     if c["id"] == "gemma-cpu-short-4k")
    review = {"schema": "hub-recipe-qualification-review/1", "status": "promotion_ready",
              "activation_authorized": False, "candidate_receipt_sha256": ["a" * 64],
              "candidate_experiment_id": "b" * 64,
              "portable_requirements": {"os": "windows", "architecture": "amd64",
                  "isa_features": ["avx2"], "minimum_logical_cores": 4,
                  "minimum_physical_ram_bytes": 8 * 1024**3}}
    review["review_sha256"] = hashlib.sha256(canonical(review)).hexdigest()
    body = {"schema_version": 1, "candidate_id": candidate["id"], "role": "preprocessing",
            "qualification_status": "qualified", "qualification_review": review,
            "benchmark_evidence": [{"receipt_sha256": "a" * 64, "experiment_id": "b" * 64}],
            **{key: candidate[key] for key in ("model_identity", "runtime_identity", "capability_predicates", "recipe")}}
    version = hashlib.sha256(canonical(body)).hexdigest()
    record = {**body, "version": version}
    sign_recipe_record(state, record)
    signature = json.loads((state / "recipe-signing" / "receipts" / (version + ".json")).read_bytes())
    return {"schema": "hub-signed-recipe-bundle/1", "record": record, "signature": signature}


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
