"""Build and read reviewed, signed recipe release catalogs."""

import base64
import json
import os
from pathlib import Path
import shutil
import tempfile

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


def _portable_optimization(candidate: dict) -> dict:
    """Retain bounded, declarative tuning options supported by the recipe tuner."""
    import math
    from .recipe_autotuning import _CATEGORICAL_KNOBS, _EMBEDDING_KNOBS, _KNOBS

    supported = candidate.get("runtime_supported_parameters", [])
    options = candidate.get("experiment_options", [])
    if isinstance(supported, (list, tuple)) and isinstance(options, (list, tuple)) and not supported and not options:
        return {}
    allowed = _KNOBS | _CATEGORICAL_KNOBS.keys() | _EMBEDDING_KNOBS
    if (not isinstance(supported, (list, tuple)) or len(supported) > 64
            or any(type(key) is not str or key not in allowed for key in supported)
            or len(set(supported)) != len(supported)
            or not isinstance(options, (list, tuple)) or len(options) > 16):
        raise ValueError("recipe_portable_optimization_invalid")
    cleaned = []
    ids = set()
    for option in options:
        if not isinstance(option, dict) or set(option) - {
            "id", "parameters", "requires", "expected_gain", "estimated_cost_ms", "expected_benefit", "risks",
        }:
            raise ValueError("recipe_portable_optimization_invalid")
        name, params = option.get("id"), option.get("parameters")
        if (type(name) is not str or not 1 <= len(name) <= 128 or name in ids
                or not isinstance(params, dict) or not params or not set(params) <= set(supported)):
            raise ValueError("recipe_portable_optimization_invalid")
        ids.add(name)
        for key, value in params.items():
            if key in _CATEGORICAL_KNOBS:
                valid = type(value) is str and value in _CATEGORICAL_KNOBS[key]
            elif key == "pooling":
                valid = type(value) is str and value in {"mean", "cls", "last"}
            elif key == "transfer_compression":
                valid = type(value) is str and value in {"none", "fp16", "int8"}
            else:
                valid = type(value) is int and 0 < value <= 2**31 - 1
            if not valid:
                raise ValueError("recipe_portable_optimization_invalid")
        for key in ("requires", "risks"):
            if key in option and (not isinstance(option[key], (list, tuple)) or len(option[key]) > 32
                    or any(type(v) is not str or not 1 <= len(v) <= 256 for v in option[key])):
                raise ValueError("recipe_portable_optimization_invalid")
        if not set(option.get("requires", [])) <= set(candidate.get("requires", [])):
            raise ValueError("recipe_portable_optimization_requires_unbound_capability")
        if "expected_benefit" in option and (type(option["expected_benefit"]) is not str
                or len(option["expected_benefit"]) > 1024):
            raise ValueError("recipe_portable_optimization_invalid")
        for key in ("expected_gain", "estimated_cost_ms"):
            if key in option and (type(option[key]) not in (int, float)
                    or not math.isfinite(option[key]) or option[key] < 0):
                raise ValueError("recipe_portable_optimization_invalid")
        cleaned.append(dict(option))
    return {"runtime_supported_parameters": list(supported), "experiment_options": cleaned}


def portable_discovery_declaration(candidate: dict) -> dict:
    """Capture only constraints that the portable discovery planner understands."""
    import math

    predicates = candidate.get("capability_predicates")
    if not isinstance(predicates, dict) or set(predicates) - {"requires", "forbids", "min_resources"}:
        raise ValueError("recipe_portable_predicates_unsupported")
    for field in ("requires", "forbids"):
        value = predicates.get(field, [])
        actual = candidate.get(field, [])
        if (not isinstance(value, (list, tuple)) or not isinstance(actual, (list, tuple))
                or any(type(v) is not str or not v.strip() for v in value)
                or list(value) != list(actual)):
            raise ValueError("recipe_portable_predicates_mismatch")
    resources = predicates.get("min_resources", {})
    if (not isinstance(resources, dict) or resources != candidate.get("min_resources", {})
            or any(type(k) is not str or not k.strip() or type(v) not in (int, float)
                   or not math.isfinite(v) or v < 0 for k, v in resources.items())):
        raise ValueError("recipe_portable_predicates_mismatch")
    model, backend = candidate.get("model_id"), candidate.get("backend_id")
    if (type(model) is not str or not model.strip() or type(backend) is not str
            or not backend.strip() or "vulkan" in backend.casefold()):
        raise ValueError("recipe_portable_backend_invalid")
    return {"model_id": model, "backend_id": backend,
            "requires": list(predicates.get("requires", [])), "forbids": list(predicates.get("forbids", [])),
            "min_resources": dict(resources), **_portable_optimization(candidate)}


def project_portable_recipe_bundle(bundle: dict, *, trusted_keys: tuple[str, ...], role: str) -> dict:
    """Project a trusted portable recipe for discovery only. No runtime is admitted."""
    from .recipe_qualification_signatures import validate_signed_recipe_bundle
    from .recipe_qualification_gate import valid_portable_requirements

    if len(json.dumps(bundle, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()) > 1024 * 1024:
        raise ValueError("recipe_portable_bundle_too_large")
    record = validate_signed_recipe_bundle(bundle, trusted_public_keys=trusted_keys)
    declaration = record.get("discovery_declaration")
    review = record.get("qualification_review")
    if (record.get("role") != role or not isinstance(declaration, dict)
            or not isinstance(review, dict) or not valid_portable_requirements(review.get("portable_requirements"))):
        raise ValueError("recipe_portable_discovery_unavailable")
    required = {"model_id", "backend_id", "requires", "forbids", "min_resources"}
    if set(declaration) not in (required, required | {"runtime_supported_parameters", "experiment_options"}):
        raise ValueError("recipe_portable_discovery_invalid")
    backend_parts = declaration.get("backend_id", "").split(":") if type(declaration.get("backend_id")) is str else []
    if (len(backend_parts) != 3 or backend_parts[0] != "llama_cpp" or not backend_parts[1]
            or backend_parts[2] not in ("cpu", "cuda")
            or (backend_parts[2] == "cuda" and "cuda_device" not in review["portable_requirements"])):
        raise ValueError("recipe_portable_backend_unqualified")
    candidate = {"id": record["candidate_id"], "role": role, "roles": [role],
                 "qualification_status": "qualified", "model_identity": record.get("model_identity"),
                 "runtime_identity": record.get("runtime_identity"),
                 "capability_predicates": record.get("capability_predicates"), "recipe": record.get("recipe"),
                 **declaration}
    if (portable_discovery_declaration(candidate) != declaration
            or not isinstance(candidate["recipe"], dict) or not isinstance(candidate["model_identity"], dict)
            or not isinstance(candidate["runtime_identity"], dict)):
        raise ValueError("recipe_portable_discovery_invalid")
    from .recipe_candidate_store import _identity
    identity = _identity(candidate)
    candidate["model_provenance"] = {"revision": identity["model"]["revision"], "sha256": identity["model"]["sha256"]}
    candidate["runtime_provenance"] = {"version": identity["runtime"]["version"],
                                       "sha256": identity["runtime"]["closure_sha256"]}
    candidate.setdefault("experiment_options", [])
    candidate.update(qualification_evidence=record["version"],
                     qualified_portable_requirements=review["portable_requirements"],
                     activation_authorized=False)
    return candidate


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
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.building-", dir=output.parent))
    try:
        # Temporary directories default to owner-only permissions; package data
        # must remain readable after release packaging.
        os.chmod(stage, 0o755)
        catalog = stage / "qualified_recipes"
        catalog.mkdir()
        for version, raw in sorted(validated.items()):
            with (catalog / (version + ".json")).open("xb") as stream:
                stream.write(raw)
        trust = {"schema": _TRUST_SCHEMA, "public_keys": sorted(used_keys)}
        with (stage / "qualified_recipe_trust.json").open("xb") as stream:
            stream.write(json.dumps(trust, sort_keys=True, separators=(",", ":")).encode())
        stage.rename(output)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return {"versions": sorted(validated), "public_keys": sorted(used_keys), "activation_authorized": False}
