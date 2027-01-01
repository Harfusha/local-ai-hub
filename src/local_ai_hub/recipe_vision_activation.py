"""Preview and persist a verified managed vision route without starting it."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def _sha(value):
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _require(value, code):
    if not value:
        raise ValueError("qualified_vision_" + code)


def _verify_runtime(root, members):
    expected = {Path(m.destination).name: (m.size_bytes, m.sha256) for m in members if m.kind == "runtime"}
    _require(expected and root.is_absolute() and root.resolve() == root and root.is_dir(), "runtime_missing")
    actual = {p.name for p in root.iterdir() if p.suffix.lower() in {".dll", ".exe"}}
    _require(actual == set(expected), "runtime_roster_mismatch")
    for name, (size, digest) in expected.items():
        path = root / name
        _require(path.resolve() == path and path.is_file() and path.stat().st_size == size, "runtime_member_invalid")
        with path.open("rb") as stream:
            _require(hashlib.file_digest(stream, "sha256").hexdigest() == digest, "runtime_digest_mismatch")


def preview_vision_activation(config_path: Path, state: Path, *, expected_plan_sha256: str,
                              stage_receipt_sha256: str, smoke_receipt_sha256: str,
                              vram_budget_mib: int) -> dict:
    from .config import load_config, runtime_override_revision
    from .managed_routes import managed_model_names, loopback_url
    from .recipe_staged_stock_smoke import verify_staged_stock_smoke
    from .recipe_stock_installation import _read_evidence, plan_local_qualified_stock_installation
    from .selected_pack_installer import compose_portable_stock_pack, parse_stage_receipt, selected_stock_recipe_candidates, stock
    from .state_paths import configured_state_dir
    from .llama_cpp_runtime import CUDA_VERSION

    _require(config_path.is_absolute() and config_path.is_file() and config_path.resolve() == config_path,
             "config_path_invalid")
    revision = runtime_override_revision(config_path)
    config = load_config(config_path, probe_hardware=False, include_capability_evidence=False)
    _require(configured_state_dir(config, create=False) == state, "state_mismatch")
    features = config.get("features")
    _require(isinstance(features, dict) and features.get("vision") is not False, "vision_disabled")
    discovery = config.get("recipe_discovery", {})
    keys = discovery.get("trusted_public_keys", []) if isinstance(discovery, dict) else []
    _require(isinstance(keys, (list, tuple)) and all(type(k) is str for k in keys), "keys_invalid")
    local = plan_local_qualified_stock_installation(state, "vision", trusted_public_keys=tuple(keys))
    plan, hardware = local["plan"], local["hardware_evidence"]
    _require(plan["plan_sha256"] == expected_plan_sha256 and plan.get("actual_capability", {}).get("backend") == "cuda",
             "plan_changed")
    ceiling = local["hardware_ceiling"].get("vram_mib")
    _require(type(vram_budget_mib) is int and type(ceiling) is int and 512 <= vram_budget_mib <= min(131072, ceiling),
             "vram_budget_invalid")
    smoke = verify_staged_stock_smoke(state, smoke_receipt_sha256, plan=plan, role="vision",
                                      stage_receipt_sha256=stage_receipt_sha256, hardware=hardware)
    stage_raw = _read_evidence(state, "stage", stage_receipt_sha256)
    stage = parse_stage_receipt(stage_raw, expected_sha256=stage_receipt_sha256)
    roots = {kind: {Path(m.destination).parent for m in stage.members if m.kind == kind}
             for kind in ("model", "runtime")}
    _require(all(len(value) == 1 for value in roots.values()), "stage_roots_invalid")
    pack = compose_portable_stock_pack(plan["profile_id"])
    _require(pack.manifest_sha256 == plan["manifest_sha256"], "manifest_mismatch")
    candidate, = [c for c in selected_stock_recipe_candidates("vision") if c["id"] == plan["profile_id"]]
    from .recipe_installed_pack_evidence import verify_recipe_pack
    verify_recipe_pack(candidate, stage_raw, receipt_sha256=stage_receipt_sha256,
                       manifest_bytes=pack.manifest_bytes, model_root=str(next(iter(roots["model"]))),
                       runtime_root=str(next(iter(roots["runtime"]))))
    profile = stock._profile(plan["profile_id"])
    _require(CUDA_VERSION == "b13584" and profile["runtime"]["accelerator"] == "cuda", "runtime_unsupported")
    runtime_dir = state / "runtime" / f"llama.cpp-{CUDA_VERSION}-cuda"
    runtime_root = runtime_dir / "bin"
    from .llama_cpp_runtime import CUDA_WINDOWS_X64
    _require((runtime_dir / ".runtime-sha256").is_file()
             and (runtime_dir / ".runtime-sha256").read_text(encoding="utf-8").strip()
             == ":".join(spec[1] for spec in CUDA_WINDOWS_X64), "runtime_marker_invalid")
    _verify_runtime(runtime_root, stage.members)
    recipe = plan.get("recipe", profile["route_settings"])
    base = profile["route_settings"]
    _require(set(recipe) == set(base) and all(recipe[k] == base[k] for k in
             ("model_filename", "model_sha256", "mmproj_filename", "mmproj_sha256")), "recipe_invalid")
    logical, alias = profile["model"], profile["execution"]["managed_alias"]
    llama = config.get("llama_cpp", {})
    models = llama.get("models", {})
    _require(isinstance(models, dict) and "managed_model_logical" not in llama, "routes_invalid")
    names = managed_model_names(llama)
    _require((not names and not models) or (names and llama.get("mode") == "on"
             and llama.get("backend") == "cuda" and llama.get("lazy_load_models") is True
             and llama.get("fallback_to_ollama") is False and llama.get("allow_cpu_fallback") is False
             and all(llama.get(k) == recipe[k] for k in ("parallel", "threads", "threads_batch"))),
             "shared_runtime_conflict")
    urls = {loopback_url(models.get(n, {}).get("url")) for n in names}
    _require(not names or len(urls) == 1 and "" not in urls, "shared_url_conflict")
    url = next(iter(urls)) if urls else profile["execution"]["managed_url"]
    model_root = next(iter(roots["model"]))
    old_root = Path(llama.get("model_dir") or state / "models" / "llama.cpp").resolve()
    routes = {}
    for name, entry in models.items():
        _require(isinstance(entry, dict) and (name == logical or not entry.get("mmproj_filename")
                 or old_root == model_root), "shared_route_conflict")
        if name != logical and "model_dir" not in entry and old_root != model_root:
            routes[name] = {**entry, "model_dir": str(old_root)}
        _require(name == logical or entry.get("served_model", name) != alias, "alias_conflict")
    route = {k: v for k, v in recipe.items() if k not in ("parallel", "threads", "threads_batch")}
    route.update(url=url, served_model=alias)
    _require(logical not in models or models[logical] == route, "existing_route_conflict")
    routes[logical] = route
    estimates = config.get("scheduler", {}).get("model_vram_estimates_bytes", {})
    _require(isinstance(estimates, dict), "vram_estimates_invalid")
    sections = {"models": {"vision": logical}, "scheduler": {
        "model_vram_estimates_bytes": {**estimates, logical: vram_budget_mib * 1024**2}},
        "llama_cpp": {"mode": "on", "backend": "cuda", "lazy_load_models": True,
            "fallback_to_ollama": False, "allow_cpu_fallback": False,
            "managed_model_logicals": list(dict.fromkeys((*names, logical))),
            "model_dir": str(model_root), "models": {**models, **routes},
            **{k: recipe[k] for k in ("parallel", "threads", "threads_batch")}}}
    projection = {"schema": "hub-vision-route-projection/1", "status": "pending_activation",
        "plan_sha256": plan["plan_sha256"], "stage_receipt_sha256": stage_receipt_sha256,
        "smoke_receipt_sha256": smoke_receipt_sha256, "qualified_version": smoke["qualified_version"],
        "config_revision": revision, "desired_sections": sections, "runtime_active": False}
    _require(runtime_override_revision(config_path) == revision, "config_changed")
    return {**projection, "projection_sha256": _digest(projection)}


def apply_vision_activation(config_path: Path, state: Path, *, expected_projection_sha256: str,
                            settings_write_authorized: bool, **inputs) -> dict:
    from .config import (deep_merge, load_config, restore_runtime_override_bytes, runtime_override_path,
                         runtime_override_revision, runtime_override_snapshot, save_runtime_overrides)
    from .file_locks import exclusive_file_update
    from .process_utils import atomic_write_file

    _require(settings_write_authorized is True and _sha(expected_projection_sha256), "write_authorization_required")
    target = runtime_override_path(config_path)
    _require(not target.is_symlink() and (not target.exists() or target.is_file()), "override_invalid")
    with exclusive_file_update(target, reentrant=True):
        overrides, revision = runtime_override_snapshot(config_path)
        projection = preview_vision_activation(config_path, state, **inputs)
        _require(projection["config_revision"] == revision
                 and projection["projection_sha256"] == expected_projection_sha256, "projection_changed")
        prior = target.read_bytes() if target.exists() else b""
        _require(hashlib.sha256(prior).hexdigest() == revision, "config_changed")
        backup = target.with_name(target.name + ".rollback-" + revision + ".bak")
        _require(not backup.is_symlink() and (not backup.exists() or backup.read_bytes() == prior), "backup_collision")
        if not backup.exists():
            atomic_write_file(backup, prior)
        desired = deep_merge({"local_ai_hub": {"config_schema_version": 1}}, overrides)
        desired = deep_merge(desired, projection["desired_sections"])
        save_runtime_overrides(config_path, desired, expected_revision=revision, replace=True)
        written = runtime_override_revision(config_path)
        try:
            effective = load_config(config_path, probe_hardware=False, include_capability_evidence=False)
            for section, values in projection["desired_sections"].items():
                _require(all(effective[section].get(k) == v for k, v in values.items()), "effective_config_mismatch")
        except Exception:
            restore_runtime_override_bytes(config_path, prior, expected_revision=written)
            raise
    body = {"schema": "hub-vision-settings-receipt/1", "status": "pending_activation",
            "config_path_sha256": _digest(str(config_path)), "previous_revision": revision,
            "written_revision": written, "projection_sha256": expected_projection_sha256, "runtime_active": False}
    return {**body, "receipt_sha256": _digest(body)}


def rollback_vision_activation(config_path: Path, receipt: dict, *, settings_write_authorized: bool) -> dict:
    from .config import restore_runtime_override_bytes, runtime_override_path, runtime_override_revision
    from .file_locks import exclusive_file_update

    body = {k: v for k, v in receipt.items() if k != "receipt_sha256"}
    _require(settings_write_authorized is True and set(body) == {
        "schema", "status", "config_path_sha256", "previous_revision", "written_revision",
        "projection_sha256", "runtime_active"}, "rollback_authorization_required")
    _require(body["schema"] == "hub-vision-settings-receipt/1" and body["status"] == "pending_activation"
             and body["runtime_active"] is False and body["config_path_sha256"] == _digest(str(config_path))
             and all(_sha(body[k]) for k in ("previous_revision", "written_revision", "projection_sha256"))
             and receipt.get("receipt_sha256") == _digest(body), "receipt_invalid")
    _require(config_path.is_absolute() and config_path.is_file() and config_path.resolve() == config_path,
             "config_path_invalid")
    target = runtime_override_path(config_path)
    backup = target.with_name(target.name + ".rollback-" + body["previous_revision"] + ".bak")
    with exclusive_file_update(target, reentrant=True):
        _require(not target.is_symlink() and not backup.is_symlink() and backup.is_file()
                 and runtime_override_revision(config_path) == body["written_revision"], "rollback_changed")
        prior = backup.read_bytes()
        _require(hashlib.sha256(prior).hexdigest() == body["previous_revision"], "backup_invalid")
        restore_runtime_override_bytes(config_path, prior, expected_revision=body["written_revision"])
    return {"status": "settings_restored", "runtime_active": False,
            "config_revision": body["previous_revision"]}
