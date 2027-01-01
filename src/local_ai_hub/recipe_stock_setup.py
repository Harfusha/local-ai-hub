"""Fresh-install staging of trusted stock recipes. Never starts a runtime."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys


def fresh_stock_staging_request(config: dict, install_dir: Path, *, allow_download: bool) -> dict | None:
    """Capture setup authority before the installation directory is swapped."""
    if (allow_download is not True or any((install_dir / name).exists() or (install_dir / name).is_symlink()
            for name in ("config.toml", "config.runtime.toml", "tools/service.py"))):
        return None
    if config.get("features", {}).get("pull_models_during_setup") is not True:
        return None
    policy = config.get("recipe_discovery", {})
    keys = policy.get("trusted_public_keys") if isinstance(policy, dict) else None
    if not isinstance(keys, (list, tuple)) or not keys or any(type(key) is not str for key in keys):
        return None
    raw = policy.get("models_root") or os.environ.get("LOCAL_AI_HUB_MODELS_ROOT")
    if raw is None and sys.platform == "win32":
        raw = "C:/AI/models"
    if not isinstance(raw, (str, Path)) or not str(raw).strip():
        raise ValueError("qualified_setup_models_root_required")
    root = Path(raw)
    if not root.is_absolute() or root.resolve() != root:
        raise ValueError("qualified_setup_models_root_invalid")
    from .state_paths import configured_state_dir
    state = configured_state_dir(config, create=False)
    if not state.is_absolute() or state.resolve() != state:
        raise ValueError("qualified_setup_state_invalid")
    from .background_gpu import preprocessing_model_roots
    roots = [root, *preprocessing_model_roots(config)]
    return {"state": state, "models_root": root, "trusted_public_keys": tuple(keys),
            "source_roots": tuple(roots)}


def _existing_stock_artifact_paths(profile_id: str, roots: tuple[Path, ...]) -> dict[str, str]:
    from .selected_pack_installer import compose_portable_stock_pack

    paths = {}
    for member in compose_portable_stock_pack(profile_id).members:
        if member.kind != "model":
            continue
        for root in roots:
            path = root / member.name
            try:
                if (not path.is_absolute() or path.resolve(strict=True) != path or not path.is_file()
                        or path.stat().st_size != member.size_bytes):
                    continue
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest == member.sha256:
                    paths[f"{member.kind}:{member.name}"] = str(path)
                    break
            except OSError:
                continue
    return paths


def stage_fresh_stock_recipes(request: dict) -> dict:
    """Select and stage each compatible signed role using the existing installer."""
    from .recipe_stock_installation import plan_local_qualified_stock_installation
    from .recipe_stock_staging import stage_local_qualified_stock_recipe
    from .selected_pack_installer import PortablePackError

    state, root, keys = request["state"], request["models_root"], request["trusted_public_keys"]
    results = {}
    for role in ("embedding", "preprocessing", "vision"):
        try:
            local = plan_local_qualified_stock_installation(state, role, trusted_public_keys=keys)
        except PortablePackError as exc:
            if str(exc) != "qualified_install_no_compatible_recipe":
                raise
            results[role] = {"status": "no_qualified_compatible_recipe"}
            continue
        existing = _existing_stock_artifact_paths(local["plan"]["profile_id"], request.get("source_roots", (root,)))
        results[role] = stage_local_qualified_stock_recipe(
            state, role, expected_plan_sha256=local["plan"]["plan_sha256"], artifact_paths=existing or None,
            artifact_store_root=root / ".hub-cas", model_root=root, runtime_root=state / "runtime",
            staging_authorized=True, downloads_authorized=True, trusted_public_keys=keys,
        )
    staged = any(row.get("status") == "staged_pending_smoke" for row in results.values())
    return {"status": "staged_pending_smoke" if staged else "no_qualified_compatible_recipe",
            "roles": results, "runtime_active": False, "smoke_performed": False}
