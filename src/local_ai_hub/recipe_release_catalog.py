"""Build and read reviewed, signed recipe release catalogs."""

import base64
import json
from pathlib import Path

_TRUST_SCHEMA = "hub-recipe-release-trust/1"


def _keys(values) -> tuple[str, ...]:
    if not isinstance(values, (tuple, list)) or not 1 <= len(values) <= 16:
        raise ValueError("recipe_release_keys_invalid")
    for key in values:
        try:
            raw = base64.b64decode(key, validate=True) if type(key) is str else b""
        except ValueError as exc:
            raise ValueError("recipe_release_keys_invalid") from exc
        if len(raw) != 32 or base64.b64encode(raw).decode() != key:
            raise ValueError("recipe_release_keys_invalid")
    if len(set(values)) != len(values):
        raise ValueError("recipe_release_keys_invalid")
    return tuple(sorted(values))


def packaged_recipe_keys() -> tuple[str, ...]:
    """Trust only keys shipped with the reviewed application package."""
    from importlib.resources import files

    entry = files("local_ai_hub").joinpath("data", "qualified_recipe_trust.json")
    if not entry.is_file():
        return ()
    with entry.open("rb") as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("recipe_release_trust_invalid")
    data = json.loads(raw)
    if type(data) is not dict or set(data) != {"schema", "public_keys"} or data["schema"] != _TRUST_SCHEMA:
        raise ValueError("recipe_release_trust_invalid")
    return _keys(data["public_keys"])


def effective_recipe_keys(configured: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*configured, *packaged_recipe_keys())))


def build_recipe_release_catalog(bundles: list[dict], trusted_keys: tuple[str, ...], output: Path) -> dict:
    """Write a new package-data directory from explicitly trusted signed records."""
    from .recipe_qualification_signatures import validate_signed_recipe_bundle
    from .recipe_qualification_gate import valid_portable_requirements
    from .selected_pack_installer import selected_stock_recipe_candidates

    keys = _keys(trusted_keys)
    if not isinstance(bundles, list) or not 1 <= len(bundles) <= 64:
        raise ValueError("recipe_release_bundle_count_invalid")
    validated = {}
    used_keys = set()
    for bundle in bundles:
        if type(bundle) is not dict or not isinstance(bundle.get("signature"), dict):
            raise ValueError("recipe_release_bundle_invalid")
        signer = bundle["signature"].get("public_key")
        if signer not in keys:
            raise ValueError("recipe_release_signer_untrusted")
        record = validate_signed_recipe_bundle(bundle, trusted_public_keys=keys)
        role = record.get("role")
        if role not in ("embedding", "preprocessing", "vision"):
            raise ValueError("recipe_release_role_invalid")
        matches = [c for c in selected_stock_recipe_candidates(role) if c["id"] == record["candidate_id"]]
        fields = ("model_identity", "runtime_identity", "capability_predicates")
        if (len(matches) != 1 or any(record.get(field) != matches[0].get(field) for field in fields)
                or not valid_portable_requirements(record["qualification_review"].get("portable_requirements"))):
            raise ValueError("recipe_release_stock_identity_mismatch")
        if role == "preprocessing":
            from .recipe_preprocessing_publication import _project

            # Validate the same catalog variants and evidence shape used by
            # installation. Device compatibility is checked on the target host.
            if _project(record, matches[0], None) is None:
                raise ValueError("recipe_release_preprocessing_evidence_invalid")
        elif record.get("recipe") != matches[0].get("recipe"):
            raise ValueError("recipe_release_stock_identity_mismatch")
        version = record["version"]
        if version in validated:
            raise ValueError("recipe_release_duplicate_version")
        raw = json.dumps(bundle, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        if len(raw) > 1024 * 1024:
            raise ValueError("recipe_release_bundle_too_large")
        validated[version] = raw
        used_keys.add(signer)
    if not output.is_absolute() or output.resolve() != output or output.exists():
        raise ValueError("recipe_release_output_must_be_new_absolute_directory")
    output.mkdir()
    catalog = output / "qualified_recipes"
    catalog.mkdir()
    for version, raw in sorted(validated.items()):
        with (catalog / (version + ".json")).open("xb") as stream:
            stream.write(raw)
    trust = {"schema": _TRUST_SCHEMA, "public_keys": sorted(used_keys)}
    with (output / "qualified_recipe_trust.json").open("xb") as stream:
        stream.write(json.dumps(trust, sort_keys=True, separators=(",", ":")).encode())
    return {"versions": sorted(validated), "public_keys": sorted(used_keys), "activation_authorized": False}
