import hashlib
import json
import shutil

import pytest

from local_ai_hub.recipe_qualification_signatures import sign_recipe_record, verify_recipe_record


def test_bundled_recipe_is_verified_without_writing_until_import(tmp_path):
    from local_ai_hub.recipe_qualification_signatures import (
        bundled_signed_recipes, import_signed_recipe, validate_signed_recipe_bundle,
    )

    source, destination, catalog = (tmp_path / name for name in ("source", "destination", "catalog"))
    for directory in (source, destination, catalog):
        directory.mkdir()
    review = {"schema": "hub-nomic-recipe-review/1", "status": "eligible_for_review",
              "activation_authorized": False, "observation_sha256": ["a" * 64]}
    canonical = lambda obj: json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    review["review_sha256"] = hashlib.sha256(canonical(review)).hexdigest()
    body = {"schema_version": 1, "candidate_id": "test", "qualification_status": "qualified",
            "qualification_review": review, "benchmark_evidence": [{"receipt_sha256": "a" * 64}]}
    version = hashlib.sha256(canonical(body)).hexdigest()
    record = {**body, "version": version}
    sign_recipe_record(source, record)
    signature = json.loads((source / "recipe-signing" / "receipts" / (version + ".json")).read_text())
    bundle = {"schema": "hub-signed-recipe-bundle/1", "record": record, "signature": signature}
    (catalog / (version + ".json")).write_bytes(canonical(bundle))
    key = signature["public_key"]
    assert bundled_signed_recipes(trusted_public_keys=(), directory=catalog) == []
    with pytest.raises(ValueError, match="untrusted"):
        bundled_signed_recipes(trusted_public_keys=("wrong-key",), directory=catalog)
    assert bundled_signed_recipes(trusted_public_keys=(key,), directory=catalog) == [bundle]
    assert validate_signed_recipe_bundle(bundle, trusted_public_keys=(key,)) == record
    assert list(destination.iterdir()) == []
    assert import_signed_recipe(destination, bundle, trusted_public_keys=(key,))["version"] == version
    assert verify_recipe_record(destination, record, trusted_public_keys=(key,))


def test_signature_survives_restart_and_requires_explicit_remote_trust(tmp_path):
    source, destination = tmp_path / "source", tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    body = {"schema_version": 1, "candidate_id": "test", "qualification_status": "qualified"}
    version = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False,
                                        separators=(",", ":")).encode()).hexdigest()
    record = {**body, "version": version}
    sign_recipe_record(source, record)
    assert verify_recipe_record(source, record)
    receipt = source / "recipe-signing" / "receipts" / (version + ".json")
    public = json.loads(receipt.read_text(encoding="utf-8"))["public_key"]
    signing = destination / "recipe-signing"
    signing.mkdir(mode=0o700)
    target = signing / "receipts"
    target.mkdir(mode=0o700)
    shutil.copyfile(receipt, target / receipt.name)
    assert not verify_recipe_record(destination, record)
    assert verify_recipe_record(destination, record, trusted_public_keys=(public,))
    assert not verify_recipe_record(destination, {**record, "candidate_id": "changed"}, trusted_public_keys=(public,))
    envelope = json.loads(receipt.read_text(encoding="utf-8"))
    envelope["signature"] = "AAAA"
    (target / receipt.name).write_text(json.dumps(envelope), encoding="utf-8")
    assert not verify_recipe_record(destination, record, trusted_public_keys=(public,))
