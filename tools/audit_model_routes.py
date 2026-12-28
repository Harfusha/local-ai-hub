"""Read effective routing and configured asset presence without loading models."""

# ruff: noqa: E402

import argparse
import json
import stat
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from local_ai_hub.background_gpu import preprocessing_asset_specs, preprocessing_model_roots
from local_ai_hub.basalt_routes import configured_basalt_routes
from local_ai_hub.basalt_distribution import STQ3_REFERENCE
from local_ai_hub.basalt_profiles import MINICPM_PROFILE
from local_ai_hub.config import load_config
from local_ai_hub.model_retirement import default_evaluation_model, is_retired_model_on_host
from local_ai_hub.router import ModelRouter


def audit_preprocessing_assets(config):
    """Inspect registered files only. Size matches do not establish identity."""
    model = config.get("preprocessing", {}).get("model")
    if not isinstance(model, str) or not model:
        return {"status": "model_not_configured"}
    entries = preprocessing_asset_specs(config, model)
    if not entries:
        return {"status": "unregistered_role_graph"}
    # Preserve the actual worker's root precedence while checking identical
    # configured paths only once. This remains an advisory size observation.
    roots = list(dict.fromkeys(preprocessing_model_roots(config)))
    rows = {}
    for name, (filename, size, _digest) in entries.items():
        matches = []
        identities = {}
        for root in roots:
            path = root / filename
            try:
                observed = path.lstat()
                if stat.S_ISREG(observed.st_mode) and observed.st_size == size:
                    matches.append(str(root))
                    if observed.st_ino:
                        identities.setdefault((observed.st_dev, observed.st_ino), []).append(str(root))
            except OSError:
                continue
        rows[name] = {"size_matching_roots": matches, "file_identity_groups": list(identities.values())}
    common = set.intersection(*(set(row["size_matching_roots"]) for row in rows.values()))
    return {"status": "size_matches_present" if common else "no_common_complete_root",
            "roles": rows, "complete_roots": sorted(common),
            "first_size_matching_root": next((str(root) for root in roots if str(root) in common), None),
            "identity_verified": False}


def audit_preprocessing_candidate(config, model):
    """Inspect one alternative without changing the configured role graph."""
    candidate = {**config, "preprocessing": {**config.get("preprocessing", {}),
                                               "model": model, "cascade_enabled": False}}
    return {"model": model, "assets": audit_preprocessing_assets(candidate),
            "scope": "single_model_file_presence_only"}


def audit_basalt_readiness(config, *, verify_receipts=False):
    """Report configured native assets without loading or hashing weights."""
    routes = configured_basalt_routes(config)
    result = {}
    for model, route in routes.items():
        required = ["pack", "executable", "python"]
        if model == STQ3_REFERENCE["logical_model"] or route.get("native_profile") == MINICPM_PROFILE:
            required.append("identity_proof")
        files = {}
        for key in required:
            path = route.get(key)
            try:
                files[key] = "present" if isinstance(path, str) and path and Path(path).is_file() else "missing"
            except OSError:
                files[key] = "unknown"
        result[model] = {"files": files, "missing": [key for key, state in files.items() if state == "missing"],
                         "identity_verified": False, "runtime_verified": False}
        if verify_receipts:
            from types import SimpleNamespace
            from local_ai_hub.basalt_identity import valid_basalt_artifact_proof
            from local_ai_hub.basalt_distribution import WINDOWS_X64_V011

            row = result[model]
            row.update(receipt_stat_valid=False, pinned_identity_matches=None)
            try:
                proof_path = route.get("identity_proof")
                if isinstance(proof_path, str) and proof_path:
                    with Path(proof_path).open("rb") as handle:
                        raw = handle.read(262145)
                    if len(raw) > 262144:
                        raise ValueError("oversized receipt")
                    proof = json.loads(raw)
                    native = SimpleNamespace(pack=Path(route["pack"]), executable=Path(route["executable"]),
                                             native_profile=route.get("native_profile", "stable"))
                    row["receipt_stat_valid"] = valid_basalt_artifact_proof(native, proof)
                    if model == STQ3_REFERENCE["logical_model"]:
                        row["pinned_identity_matches"] = bool(
                            row["receipt_stat_valid"] and proof.get("runtime_version") == WINDOWS_X64_V011["version"]
                            and proof.get("pack", {}).get("sha256") == STQ3_REFERENCE["sha256"]
                            and proof.get("engine", {}).get("sha256") == WINDOWS_X64_V011["engine_sha256"])
                    elif route.get("native_profile") == MINICPM_PROFILE:
                        row["pinned_identity_matches"] = row["receipt_stat_valid"]
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                pass
    return result


def audit_routes(config, *, verify_receipts=False):
    router = ModelRouter(config)
    roles = ("primary", "fast_code", "heavy_code", "opencode", "general", "reasoning",
             "background_code", "draft_code", "context_relevance_model", "vision")
    selected = {role: router.model_for_role(role) or None for role in roles}
    cases = (("code", "Implement a function"), ("review", "Review this function"),
             ("general", "Explain the result"), ("reasoning", "Reason about this invariant"))
    foreground = {}
    for kind, task in cases:
        route = router.classify(task, task_type=kind)
        model = route.get("model") or ""
        foreground[kind] = {"model": model or None, "complexity": route.get("complexity"),
                            "retired_on_host": is_retired_model_on_host(model)}
    assets = {}
    for model, route in config.get("basalt", {}).get("models", {}).items():
        assets[model] = {key + "_exists": bool(isinstance(route.get(key), str) and route[key]
                                              and Path(route[key]).is_file())
                         for key in ("pack", "identity_proof")}
    models = config.get("models", {})
    if not isinstance(models, dict):
        models = {}
    benchmark_roles = {}
    for role in roles:
        value = models.get(role)
        model = value.strip() if isinstance(value, str) else ""
        benchmark_roles[role] = {"model": model or None,
                                 "retired_on_host": is_retired_model_on_host(model) if model else False}
    return {"roles": selected, "foreground": foreground, "basalt_assets": assets,
            "basalt_readiness": audit_basalt_readiness(config, verify_receipts=verify_receipts),
            "benchmark_default": default_evaluation_model(models) or None,
            "benchmark_configured_roles": benchmark_roles,
            "preprocessing_model": config.get("preprocessing", {}).get("model"),
            "preprocessing_assets": audit_preprocessing_assets(config),
            "scope": "configuration_and_file_presence_only"}


def main():
    import local_ai_hub.model_retirement as retirement

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config")
    parser.add_argument("--preprocessing-model", help="Inspect one alternative model without changing configuration")
    parser.add_argument("--verify-receipts", action="store_true", help="Check existing Basalt receipts against file identity without hashing weights")
    args = parser.parse_args()
    source = Path(retirement.__file__).resolve()
    source.relative_to((Path(__file__).resolve().parents[1] / "src").resolve())
    config = load_config(args.config, probe_hardware=False, include_capability_evidence=False)
    report = audit_routes(config, verify_receipts=args.verify_receipts)
    if args.preprocessing_model:
        report["preprocessing_candidate"] = audit_preprocessing_candidate(config, args.preprocessing_model)
    report["source_module"] = str(source)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
