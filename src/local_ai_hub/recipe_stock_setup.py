"""Fresh-install staging of trusted stock recipes. Never starts a runtime."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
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
    keys = policy.get("trusted_public_keys", ()) if isinstance(policy, dict) else ()
    if not isinstance(keys, (list, tuple)) or any(type(key) is not str for key in keys):
        return None
    from .recipe_release_catalog import effective_recipe_keys
    keys = effective_recipe_keys(tuple(keys))
    if not keys:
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


def _intent_digest(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _intent_path(state: Path, run_id: str) -> Path:
    if (not state.is_absolute() or state.resolve() != state or type(run_id) is not str
            or re.fullmatch(r"[a-f0-9]{32}", run_id) is None):
        raise ValueError("qualified_setup_intent_invalid")
    path = state / "recipe-setup-intents" / (run_id + ".json")
    if path.resolve() != path or path.is_symlink():
        raise ValueError("qualified_setup_intent_invalid")
    return path


def claim_setup_preparation(state: Path, config: dict, payload: dict) -> bool:
    """Consume an exact one-shot setup intent before the service starts work."""
    from .file_locks import exclusive_file_update
    from .process_utils import atomic_write_file

    policy = config.get("recipe_discovery", {})
    if not isinstance(policy, dict) or policy.get("prepare_on_setup") is not True:
        return False
    role = payload.get("role")
    roles = policy.get("setup_smoke_roles", [])
    if role == "preprocessing":
        if payload.get("authorize_settings_write") is not True:
            return False
    elif (role not in ("embedding", "vision") or not isinstance(roles, list)
          or role not in roles or payload.get("authorize_settings_write") not in (None, False)
          or "expected_config_revision" in payload):
        return False
    limit = policy.get("setup_memory_limit_mib")
    if type(limit) is not int or not 512 <= limit <= 32768 or payload.get("memory_limit_mib") != limit:
        return False
    if "vram_budget_mib" in payload:
        vram = policy.get("setup_vram_budget_mib")
        if type(vram) is not int or not 512 <= vram <= 131072 or payload["vram_budget_mib"] != vram:
            return False
    try:
        path = _intent_path(state, payload.get("run_id"))
        if not path.is_file():
            return False
        with exclusive_file_update(path, reentrant=True):
            if not path.is_file() or path.stat().st_size > 4096:
                return False
            intent = json.loads(path.read_bytes())
            if (type(intent) is not dict or set(intent) != {"schema", "status", "request_sha256"}
                    or intent["schema"] != "hub-stock-setup-intent/1" or intent["status"] != "pending"
                    or type(intent["request_sha256"]) is not str
                    or not hmac.compare_digest(intent["request_sha256"], _intent_digest(payload))):
                return False
            atomic_write_file(path, json.dumps({**intent, "status": "claimed"}, sort_keys=True))
        return True
    except (OSError, ValueError, TypeError):
        return False


def prepare_fresh_preprocessing(request: dict, report: dict, config: dict, config_path: Path) -> dict:
    """Submit the explicitly enabled preprocessing setup preparation."""
    return prepare_fresh_stock_role(request, report, config, config_path, role="preprocessing")


def prepare_fresh_stock_role(request: dict, report: dict, config: dict, config_path: Path, *, role: str) -> dict:
    """Submit one explicitly enabled setup preparation to the running Hub."""
    import http.client
    import uuid
    from datetime import datetime, timedelta, timezone
    from .config import runtime_override_revision
    from .file_locks import exclusive_file_update
    from .process_utils import atomic_write_file

    policy = config.get("recipe_discovery", {})
    staged = report.get("roles", {}).get(role, {})
    from .recipe_cuda_preprocessing_owner import _PROFILES as cuda_preprocessing_profiles

    roles = policy.get("setup_smoke_roles", []) if isinstance(policy, dict) else []
    enabled = role == "preprocessing" or (role in ("embedding", "vision")
              and isinstance(roles, list) and role in roles)
    cpu = staged.get("backend") == "cpu" and (role != "preprocessing"
          or staged.get("profile_id") == "gemma-cpu-short-4k")
    cuda = staged.get("backend") == "cuda" and (role != "preprocessing"
           or staged.get("profile_id") in cuda_preprocessing_profiles)
    if (not isinstance(policy, dict) or policy.get("prepare_on_setup") is not True or not enabled
            or staged.get("status") != "staged_pending_smoke" or not (cpu or cuda)):
        return {"status": "not_selected"}
    vram = policy.get("setup_vram_budget_mib") if cuda else None
    if cuda and (type(vram) is not int or not 512 <= vram <= 131072):
        return {"status": "not_started", "reason": "invalid_setup_vram_budget"}
    limit = policy.get("setup_memory_limit_mib")
    port = config.get("server", {}).get("port", 11435)
    if type(limit) is not int or not 512 <= limit <= 32768 or type(port) is not int or not 1 <= port <= 65535:
        return {"status": "not_started", "reason": "invalid_setup_budget_or_port"}
    state, root = request["state"], request["models_root"]
    run_id = uuid.uuid4().hex
    payload = {"action": "prepare_qualified_stock_recipe", "confirm": True, "run_id": run_id,
               "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(),
               "role": role, "expected_plan_sha256": staged["plan_sha256"],
               "artifact_store_root": str(root / ".hub-cas"), "model_root": str(root),
               "runtime_root": str(state / "runtime"), "authorize_downloads": False,
               "authorize_smoke": True, "memory_limit_mib": limit}
    if role == "preprocessing":
        payload.update(authorize_settings_write=True, expected_config_revision=runtime_override_revision(config_path))
    if cuda:
        payload["vram_budget_mib"] = vram
    if "selection_policy" in staged:
        payload["selection_policy"] = staged["selection_policy"]
    path = _intent_path(state, run_id)
    sent = False
    connection = None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with exclusive_file_update(path, reentrant=True):
            if path.exists():
                raise ValueError("qualified_setup_intent_exists")
            atomic_write_file(path, json.dumps({"schema": "hub-stock-setup-intent/1", "status": "pending",
                                               "request_sha256": _intent_digest(payload)}, sort_keys=True))
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=240)
        sent = True
        connection.request("POST", "/api/models/manage", json.dumps(payload).encode(),
                           {"Content-Type": "application/json", "X-LocalAI-Client": "setup",
                            "X-LocalAI-Agent": "local-ai-hub-setup", "X-LocalAI-Request-ID": run_id,
                            "X-LocalAI-Cancel-On-Disconnect": "1"})
        response = connection.getresponse()
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("qualified_setup_response_oversize")
        result = json.loads(raw)
        if type(result) is not dict:
            raise ValueError("qualified_setup_response_invalid")
        return {"status": result.get("status", "not_confirmed"), "run_id": run_id,
                "success": result.get("success") is True,
                "do_not_retry": result.get("do_not_retry") is True or result.get("outcome_unknown") is True,
                **({"error_code": result["error_code"]} if type(result.get("error_code")) is str else {})}
    except (OSError, ValueError, http.client.HTTPException):
        return {"status": "outcome_unknown" if sent else "not_started", "run_id": run_id, "do_not_retry": sent}
    finally:
        if connection is not None:
            connection.close()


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
        staged = stage_local_qualified_stock_recipe(
            state, role, expected_plan_sha256=local["plan"]["plan_sha256"], artifact_paths=existing or None,
            artifact_store_root=root / ".hub-cas", model_root=root, runtime_root=state / "runtime",
            staging_authorized=True, downloads_authorized=True, trusted_public_keys=keys,
        )
        results[role] = {**staged, "profile_id": local["plan"]["profile_id"],
                         "backend": local["plan"].get("actual_capability", {}).get("backend")}
    staged = any(row.get("status") == "staged_pending_smoke" for row in results.values())
    return {"status": "staged_pending_smoke" if staged else "no_qualified_compatible_recipe",
            "roles": results, "runtime_active": False, "smoke_performed": False}
