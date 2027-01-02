"""Build a non-executing recipe discovery plan from supplied evidence."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from local_ai_hub.recipe_discovery import build_recipe_discovery_plan


def _read_input(path: str, *, hardware_detector=None, state_dir: str | None = None,
                probe_request: str | None = None, trusted_public_keys: tuple[str, ...] = ()) -> dict[str, Any]:
    try:
        raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
        value = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read JSON input: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError("input must be a JSON object")
    if "embedding_comparison" in value:
        from local_ai_hub.recipe_embedding_benchmark import plan_recipe_embedding_comparison
        if set(value) != {"embedding_comparison"}:
            raise ValueError("recipe_embedding_request_invalid")
        return plan_recipe_embedding_comparison(value["embedding_comparison"])
    from local_ai_hub.recipe_discovery_request import local_sampling_options

    sampling_options = local_sampling_options(value)
    hardware = value.get("hardware")
    detected_hardware = None
    if hardware is None:
        if hardware_detector is None:
            from local_ai_hub.physical_memory import detect_local_recipe_hardware
            hardware_detector = detect_local_recipe_hardware
        detected_hardware = hardware_detector(**sampling_options)
        hardware = detected_hardware
    elif not isinstance(hardware, dict):
        raise ValueError("hardware must be a JSON object")
    role = value.get("role")
    if not isinstance(role, str) or not role.strip():
        raise ValueError("role must be a non-empty string")
    candidate_catalog = value.get("candidate_catalog")
    if candidate_catalog is not None:
        if candidate_catalog != "selected_stock_models" or value.get("candidates") is not None:
            raise ValueError("candidate_catalog must be selected_stock_models and cannot be combined with caller candidates")
        from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates
        candidates = selected_stock_recipe_candidates(role.strip())
    else:
        candidates = value.get("candidates")
        if not isinstance(candidates, list) or not all(isinstance(item, dict) for item in candidates):
            raise ValueError("candidates must be a list of JSON objects")
    incompatible_recipes = []
    if state_dir is not None and not Path(state_dir).is_absolute():
        raise ValueError("--state-dir must be an absolute path")
    recipe_state = Path(state_dir) if state_dir is not None else None
    if candidate_catalog == "selected_stock_models" and role.strip() == "preprocessing":
        from local_ai_hub.recipe_preprocessing_publication import qualified_preprocessing_candidates
        candidates = qualified_preprocessing_candidates(
            recipe_state, candidates, hardware, trusted_public_keys=trusted_public_keys,
            preferred_version=value.get("qualified_recipe_version"), incompatible_recipes=incompatible_recipes,
        )
    if candidate_catalog == "selected_stock_models" and role.strip() != "preprocessing":
        from local_ai_hub.recipe_nomic_publication import owned_qualified_stock_candidates
        candidates = owned_qualified_stock_candidates(
            recipe_state, candidates, hardware=hardware, trusted_public_keys=trusted_public_keys,
            preferred_version=value.get("qualified_recipe_version"), incompatible_recipes=incompatible_recipes,
        )
    measurements = value.get("measurements", [])
    if not isinstance(measurements, list) or not all(isinstance(item, dict) for item in measurements):
        raise ValueError("measurements must be a list of JSON objects")
    benchmark_suite = value.get("benchmark_suite")
    if benchmark_suite is not None and not isinstance(benchmark_suite, dict):
        raise ValueError("benchmark_suite must be a JSON object")
    priority = value.get("priority", ["quality", "speed", "energy"])
    if not isinstance(priority, list) or not all(isinstance(item, str) for item in priority):
        raise ValueError("priority must be a list of strings")
    persisted_attempts: list[str] = []
    if state_dir is not None:
        state_path = Path(state_dir)
        if not state_path.is_absolute():
            raise ValueError("--state-dir must be an absolute path")
        from local_ai_hub.recipe_candidate_store import RecipeCandidateStore
        persisted_attempts = RecipeCandidateStore(state_path).list_persisted_experiment_ids()
    supplied_attempts = value.get("attempted_experiment_ids", [])
    if isinstance(supplied_attempts, list) and all(
        isinstance(item, str) and item.strip() for item in supplied_attempts
    ):
        attempted_experiment_ids = sorted(set(supplied_attempts) | set(persisted_attempts))
    else:
        attempted_experiment_ids = supplied_attempts
    result = build_recipe_discovery_plan(
        hardware=hardware,
        candidates=candidates,
        role=role.strip(),
        measurements=([c["qualified_measurement"] for c in candidates if "qualified_measurement" in c]
                      if candidate_catalog == "selected_stock_models" else []) or measurements,
        trusted_measurements=candidate_catalog == "selected_stock_models"
                             and any("qualified_measurement" in c for c in candidates),
        benchmark_suite=benchmark_suite, benchmark_data=value.get("benchmark_data"),
        portable_recipe_bundles=value.get("portable_recipe_bundles", ()), trusted_public_keys=trusted_public_keys,
        priority=priority,
        attempted_experiment_ids=attempted_experiment_ids,
        schedule_candidate_id=value.get("schedule_candidate_id"),
        include_discovery_next_steps=True,
    )
    if "embedding_comparison_plan" in value:
        from local_ai_hub.recipe_embedding_benchmark import attach_scheduled_embedding_comparison
        attach_scheduled_embedding_comparison(result, value["embedding_comparison_plan"])
    if "preprocessing_campaign_plan" in value:
        from local_ai_hub.recipe_preprocessing_campaign import attach_scheduled_preprocessing_campaign
        attach_scheduled_preprocessing_campaign(result, value["preprocessing_campaign_plan"])
    if incompatible_recipes and isinstance(result.get("fallback_guidance"), dict):
        from local_ai_hub.recipe_preprocessing_publication import attach_incompatible_recipes
        attach_incompatible_recipes(result, incompatible_recipes)
    if "tuning_policy" in value:
        from local_ai_hub.recipe_autotuning import plan_discovery_tuning
        from local_ai_hub.recipe_candidate_store import RecipeCandidateStore

        policy = value["tuning_policy"]
        required = {"quality_floor", "maximum_quality_spread", "maximum_duration_ratio"}
        if not isinstance(policy, dict) or not required <= set(policy) or set(policy) - required - {"max_proposals", "priorities"}:
            raise ValueError("recipe_tuning_policy_invalid")
        if state_dir is None:
            raise ValueError("recipe_tuning_state_unavailable")
        result.update(plan_discovery_tuning(RecipeCandidateStore(Path(state_dir)), result, policy))
    if probe_request is not None:
        if candidate_catalog != "selected_stock_models" or probe_request == "-":
            raise ValueError("runtime probe requires the stock catalog and a separate request file")
        from local_ai_hub.recipe_runtime_syntax import attach_stock_runtime_syntax
        from local_ai_hub.recipe_runtime_probe import RuntimeHelpUnavailable
        try:
            observation = _probe_staged_runtime(probe_request)
        except RuntimeHelpUnavailable as exc:
            if exc.observation is None:
                raise
            observation = exc.observation
        result = attach_stock_runtime_syntax(result, candidates, observation)
    if candidate_catalog == "selected_stock_models":
        from local_ai_hub.recipe_discovery_alternatives import plan_discovery_alternatives

        result["discovery_next_steps"] = plan_discovery_alternatives(
            result, candidates, local_model_paths=value.get("local_model_paths"),
            preferred_model_ids=value.get("preferred_model_ids", ()),
        )
        result["catalog_sources"] = {
            "catalog": "selected_stock_models",
            "state": "source_declarations_only",
            "availability_verified": False,
            "activation_authorized": False,
            "external_distribution_allowed": False,
            "profiles": [
                {
                    "candidate_id": candidate["id"],
                    "artifact_set_sha256": candidate["artifact_set_sha256"],
                    "artifact_provenance": candidate["artifact_provenance"],
                    "runtime_identity": candidate.get("runtime_identity"),
                    "runtime_distribution_manifest": candidate["runtime_distribution_manifest"],
                }
                for candidate in candidates
            ],
        }
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore
    from local_ai_hub.recipe_experiment_scheduler import plan_recipe_discovery_experiments

    store = RecipeCandidateStore(Path(state_dir)) if state_dir is not None else None
    result["experiment_schedule_plan"] = plan_recipe_discovery_experiments(
        store,
        result,
        max_experiments=value.get("max_experiments", result["benchmark"]["max_experiments"]),
        candidate_id=value.get("schedule_candidate_id"),
    )
    result["hardware_evidence"] = {
        "source": "local_detection" if detected_hardware is not None else "caller_supplied",
        "verified_physical_device": False,
        "snapshot": hardware,
    }
    result["attempt_history"] = {
        "source": ("caller_and_local_store" if value.get("attempted_experiment_ids") and persisted_attempts
                   else "caller_supplied" if value.get("attempted_experiment_ids")
                   else "local_store" if persisted_attempts else "none"),
        "verified_receipts": False,
        "persistent": bool(persisted_attempts),
        "store_read_succeeded": state_dir is not None,
        "stored_id_count": len(persisted_attempts),
    }
    return result


def _record_attempt(input_path: str, state_dir: str) -> dict[str, Any]:
    state_path = Path(state_dir)
    if not state_path.is_absolute():
        raise ValueError("--state-dir must be an absolute path")
    raw = sys.stdin.read() if input_path == "-" else Path(input_path).read_text(encoding="utf-8")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("experiment input must be a JSON object")
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore

    record = RecipeCandidateStore(state_path).record_experiment(
        value.get("candidate"), value.get("spec"), outcome=value.get("outcome"),
    )
    return {"experiment": record, "execution": {"performed": False, "activation_performed": False}}


def _get_attempt(experiment_id: str, state_dir: str) -> dict[str, Any]:
    state_path = Path(state_dir)
    if not state_path.is_absolute():
        raise ValueError("--state-dir must be an absolute path")
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore

    return {"experiment": RecipeCandidateStore(state_path).find_experiment(experiment_id)}


def _inspect_task_qualification(input_path: str) -> dict[str, Any]:
    raw = sys.stdin.read() if input_path == "-" else Path(input_path).read_text(encoding="utf-8")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("task qualification input must be a JSON object")
    candidate, spec = value.get("candidate"), value.get("spec")
    if not isinstance(candidate, dict) or not isinstance(spec, dict):
        raise ValueError("candidate and spec are required")
    from local_ai_hub.recipe_task_qualification_adapter import inspect_task_qualification_for_recipe

    return {
        "inspection": inspect_task_qualification_for_recipe(
            candidate, spec, value.get("run"), value.get("qualification"),
            run_artifact_id=value.get("run_artifact_id"),
        ),
    }


def _plan_experiments(input_path: str, state_dir: str) -> dict[str, Any]:
    state_path = Path(state_dir)
    if not state_path.is_absolute():
        raise ValueError("--state-dir must be an absolute path")
    raw = sys.stdin.read() if input_path == "-" else Path(input_path).read_text(encoding="utf-8")
    value = json.loads(raw)
    if not isinstance(value, dict) or not isinstance(value.get("experiments"), list):
        raise ValueError("experiment plan must contain an experiments array")
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore
    from local_ai_hub.recipe_experiment_scheduler import plan_recipe_experiment_schedule

    return {
        "schedule": plan_recipe_experiment_schedule(
            RecipeCandidateStore(state_path), value["experiments"],
            max_experiments=value.get("max_experiments", 8),
        ),
    }


def _verify_staged_pack(input_path: str) -> dict[str, Any]:
    from local_ai_hub.recipe_installed_pack_evidence import verify_recipe_pack
    from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates

    def read_metadata(path: str) -> bytes:
        with Path(path).open("rb") as stream:
            data = stream.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError("pack metadata exceeds 1 MiB")
        return data

    raw = sys.stdin.read(1024 * 1024 + 1) if input_path == "-" else read_metadata(input_path)
    if len(raw) > 1024 * 1024:
        raise ValueError("pack verification input exceeds 1 MiB")
    value = json.loads(raw)
    required = ("role", "candidate_id", "receipt_path", "receipt_sha256", "manifest_path",
                "model_root", "runtime_root")
    if not isinstance(value, dict) or any(type(value.get(k)) is not str or not value[k] for k in required):
        raise ValueError("pack verification requires role, candidate_id, receipt_path, receipt_sha256, "
                         "manifest_path, model_root and runtime_root")
    candidates = [c for c in selected_stock_recipe_candidates(value["role"]) if c["id"] == value["candidate_id"]]
    if len(candidates) != 1:
        raise ValueError("stock candidate not found")
    return {"installed_pack_evidence": verify_recipe_pack(
        candidates[0], read_metadata(value["receipt_path"]), receipt_sha256=value["receipt_sha256"],
        manifest_bytes=read_metadata(value["manifest_path"]), model_root=value["model_root"],
        runtime_root=value["runtime_root"],
    )}


def _review_nomic(input_path: str, state_dir: str) -> dict[str, Any]:
    from local_ai_hub.recipe_nomic_review import review_recorded_nomic_observations

    state_path = Path(state_dir)
    if not state_path.is_absolute():
        raise ValueError("--state-dir must be an absolute path")
    limit = 1024 * 1024
    if input_path == "-":
        raw = sys.stdin.read(limit + 1)
    else:
        with Path(input_path).open("r", encoding="utf-8") as stream:
            raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("review input exceeds 1 MiB")
    value = json.loads(raw)
    fields = {"observation_sha256s", "minimum_quality", "maximum_quality_spread", "maximum_duration_ratio"}
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError("review requires observation hashes and explicit quality and duration limits")
    return {"review": review_recorded_nomic_observations(state_path, **value)}


def _tune_plan(input_path: str, state_dir: str) -> dict[str, Any]:
    from local_ai_hub.recipe_autotuning import plan_discovery_tuning, plan_recipe_tuning
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore

    state = Path(state_dir)
    if not state.is_absolute():
        raise ValueError("--state-dir must be an absolute path")
    limit = 1024 * 1024
    if input_path == "-":
        raw = sys.stdin.read(limit + 1)
    else:
        with Path(input_path).open("r", encoding="utf-8") as stream:
            raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("tuning input exceeds 1 MiB")
    value = json.loads(raw)
    if (type(value) is not dict or set(value) not in ({"candidate", "spec", "policy"}, {"discovery", "policy"})
            or type(value["policy"]) is not dict
            or not {"quality_floor", "maximum_quality_spread", "maximum_duration_ratio"} <= set(value["policy"])
            or set(value["policy"]) - {"quality_floor", "maximum_quality_spread", "maximum_duration_ratio",
                                       "max_proposals", "priorities"}):
        raise ValueError("tuning requires candidate/spec or discovery and explicit policy")
    store = RecipeCandidateStore(state)
    if "discovery" in value:
        return plan_discovery_tuning(store, value["discovery"], value["policy"])
    return {"tuning": plan_recipe_tuning(store, value["candidate"], value["spec"], **value["policy"])}


def _signed_recipe(action: str, value: str, state_dir: str, trusted_keys: list[str]) -> dict[str, Any]:
    from local_ai_hub.recipe_qualification_signatures import export_signed_recipe, import_signed_recipe

    state = Path(state_dir)
    if not state.is_absolute():
        raise ValueError("--state-dir must be an absolute path")
    if action == "export":
        return export_signed_recipe(state, value, trusted_public_keys=tuple(trusted_keys))
    if not trusted_keys:
        raise ValueError("--trusted-public-key is required for import")
    limit = 1024 * 1024
    if value == "-":
        raw = sys.stdin.read(limit + 1)
    else:
        with Path(value).open("r", encoding="utf-8") as stream:
            raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("signed recipe bundle exceeds 1 MiB")
    return {"imported": import_signed_recipe(state, json.loads(raw), trusted_public_keys=tuple(trusted_keys))}


def _list_candidates(state_dir: str) -> dict[str, Any]:
    state_path = Path(state_dir)
    if not state_path.is_absolute():
        raise ValueError("--state-dir must be an absolute path")
    from local_ai_hub.recipe_candidate_store import RecipeCandidateStore

    return {
        "candidate_versions": RecipeCandidateStore(state_path).list_versions(),
        "execution": {"performed": False, "activation_performed": False},
    }


def _probe_staged_runtime(input_path: str) -> dict:
    from local_ai_hub.recipe_runtime_probe import probe_staged_recipe_runtime
    from local_ai_hub.selected_pack_installer import parse_stage_receipt

    if input_path == "-":
        raw = sys.stdin.read(65537)
    else:
        with Path(input_path).open("r", encoding="utf-8") as stream:
            raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("runtime probe request exceeds size limit")
    request = json.loads(raw)
    if (type(request) is not dict or set(request) != {"probe_authorized", "stage_receipt_path", "stage_receipt_sha256"}
            or request["probe_authorized"] is not True):
        raise ValueError("runtime probe requires explicit authorization and a stage receipt")
    path = Path(request["stage_receipt_path"])
    if not path.is_absolute() or path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("runtime probe receipt path must be canonical")
    with path.open("rb") as stream:
        receipt = stream.read(1024 * 1024 + 1)
    if len(receipt) > 1024 * 1024:
        raise ValueError("runtime probe receipt exceeds size limit")
    stage = parse_stage_receipt(receipt, expected_sha256=request["stage_receipt_sha256"])
    return probe_staged_recipe_runtime(stage, probe_authorized=True)


def _stage_bundle_qualified_stock_recipe(input_path: str, config_path: str, state_dir: str,
                                          trusted_keys: list[str], *, staging_authorized: bool,
                                          downloads_authorized: bool) -> dict:
    if staging_authorized is not True:
        raise ValueError("qualified_staging_authorization_required")
    if not Path(config_path).is_absolute() or not Path(state_dir).is_absolute():
        raise ValueError("--config-path and --state-dir must be absolute paths")
    with Path(input_path).open("r", encoding="utf-8") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("bundle_stock_staging_request_too_large")
    request = json.loads(raw)
    required = {
        "bundle_manifest_path", "bundle_manifest_sha256", "bundle_preset_id", "expected_plan_sha256",
        "artifact_store_root", "model_root", "runtime_root",
    }
    optional = {"artifact_paths", "selection_policy"}
    if (type(request) is not dict or not required <= set(request) or set(request) - required - optional
            or any(type(request.get(key)) is not str or not request[key] for key in required)
            or ("artifact_paths" in request and type(request["artifact_paths"]) is not dict)
            or ("selection_policy" in request and type(request["selection_policy"]) is not dict)):
        raise ValueError("bundle_stock_staging_request_invalid")

    from local_ai_hub.config import load_config
    from local_ai_hub.model_release_bundle import current_hardware_fingerprint
    from local_ai_hub.model_release_bundle_staging import load_local_model_release_bundle
    from local_ai_hub.model_release_bundle_stock_adapter import (
        current_stock_bundle_route, stage_bound_stock_bundle,
    )

    bundle = load_local_model_release_bundle(
        manifest_path=request["bundle_manifest_path"],
        manifest_sha256=request["bundle_manifest_sha256"],
    )
    config = load_config(config_path)
    preset, current_route = current_stock_bundle_route(
        config, bundle, request["bundle_preset_id"],
    )
    return stage_bound_stock_bundle(
        bundle, preset_id=preset.preset_id,
        hardware_fingerprint=current_hardware_fingerprint(config), current_route=current_route,
        expected_plan_sha256=request["expected_plan_sha256"], state=Path(state_dir),
        artifact_store_root=Path(request["artifact_store_root"]),
        model_root=Path(request["model_root"]), runtime_root=Path(request["runtime_root"]),
        staging_authorized=True, downloads_authorized=downloads_authorized,
        artifact_paths=request.get("artifact_paths"), trusted_public_keys=tuple(trusted_keys),
        selection_policy=request.get("selection_policy"),
    )


def _prepare_bundle_qualified_stock_recipe(input_path: str, config_path: str, state_dir: str,
                                             *, staging_authorized: bool, smoke_authorized: bool,
                                             downloads_authorized: bool, memory_limit_mib: int,
                                             settings_write_authorized: bool = False) -> dict:
    if staging_authorized is not True:
        raise ValueError("qualified_staging_authorization_required")
    if smoke_authorized is not True:
        raise ValueError("qualified_preparation_smoke_authorization_required")
    if (type(memory_limit_mib) is not int or not 512 <= memory_limit_mib <= 32768
            or type(downloads_authorized) is not bool or type(settings_write_authorized) is not bool):
        raise ValueError("bundle_stock_preparation_request_invalid")
    if not Path(config_path).is_absolute() or not Path(state_dir).is_absolute():
        raise ValueError("--config-path and --state-dir must be absolute paths")
    with Path(input_path).open("r", encoding="utf-8") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("bundle_stock_preparation_request_too_large")
    request = json.loads(raw)
    required = {
        "bundle_manifest_path", "bundle_manifest_sha256", "bundle_preset_id", "role", "expected_plan_sha256",
        "artifact_store_root", "model_root", "runtime_root",
    }
    optional = {"artifact_paths", "selection_policy", "expected_config_revision"}
    if (type(request) is not dict or not required <= set(request) or set(request) - required - optional
            or any(type(request.get(key)) is not str or not request[key] for key in required)
            or request["role"] not in {"preprocessing", "embedding", "vision"}
            or ("artifact_paths" in request and type(request["artifact_paths"]) is not dict)
            or ("selection_policy" in request and type(request["selection_policy"]) is not dict)
            or ("expected_config_revision" in request
                and (type(request["expected_config_revision"]) is not str
                     or len(request["expected_config_revision"]) != 64
                     or any(char not in "0123456789abcdef" for char in request["expected_config_revision"])))):
        raise ValueError("bundle_stock_preparation_request_invalid")
    if request.get("trusted_public_keys"):
        raise ValueError("bundle_trust_keys_must_be_configured_in_hub")
    if settings_write_authorized and "expected_config_revision" not in request:
        raise ValueError("qualified_preparation_config_revision_required")

    from datetime import datetime, timedelta, timezone
    from uuid import uuid4
    from local_ai_hub.client import HubClient

    payload = {
        "action": "prepare_bundle_qualified_stock_recipe",
        "confirm": True,
        "run_id": uuid4().hex,
        "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(),
        "role": request["role"],
        "expected_plan_sha256": request["expected_plan_sha256"],
        "artifact_store_root": request["artifact_store_root"],
        "model_root": request["model_root"],
        "runtime_root": request["runtime_root"],
        "authorize_downloads": downloads_authorized,
        "authorize_smoke": True,
        "memory_limit_mib": memory_limit_mib,
        "bundle_manifest_path": request["bundle_manifest_path"],
        "bundle_manifest_sha256": request["bundle_manifest_sha256"],
        "bundle_preset_id": request["bundle_preset_id"],
    }
    if "artifact_paths" in request:
        payload["artifact_paths"] = request["artifact_paths"]
    if "selection_policy" in request:
        payload["selection_policy"] = request["selection_policy"]
    if settings_write_authorized:
        payload["authorize_settings_write"] = True
        payload["expected_config_revision"] = request["expected_config_revision"]

    # Do not start a stopped Hub implicitly; preparation must use its live
    # resource owner, scheduler admission, and recipe staging transaction.
    client = HubClient(config_path=config_path, auto_start=False)
    try:
        return client.post("/api/recipe-discovery", payload, timeout=360.0)
    finally:
        client.close()


def _preview_nomic_config(input_path: str, config_path: str, state_dir: str, trusted_keys: list[str]) -> dict:
    from local_ai_hub.recipe_stock_activation_evidence import preview_owned_nomic_cpu_config

    if input_path == "-":
        raw = sys.stdin.read(65537)
    else:
        with Path(input_path).open("r", encoding="utf-8") as stream:
            raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("qualified preview request exceeds size limit")
    request = json.loads(raw)
    fields = {"verify_local_files", "qualified_version", "install_receipt_sha256", "expected_plan_sha256", "url"}
    if type(request) is not dict or set(request) != fields or request["verify_local_files"] is not True:
        raise ValueError("qualified preview requires explicit local file verification")
    return preview_owned_nomic_cpu_config(
        Path(config_path), Path(state_dir), trusted_public_keys=tuple(trusted_keys),
        **{key: value for key, value in request.items() if key != "verify_local_files"},
    )


def _nomic_settings(input_path: str, config_path: str, state_dir: str, trusted_keys: list[str],
                    write_authorized: bool) -> dict:
    from local_ai_hub.recipe_stock_activation import rollback_qualified_nomic_cpu_config
    from local_ai_hub.recipe_stock_activation_evidence import (
        apply_owned_nomic_cpu_config, preview_owned_nomic_cpu_config,
    )

    with Path(input_path).open("r", encoding="utf-8") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("nomic_settings_request_too_large")
    request = json.loads(raw)
    if type(request) is not dict:
        raise ValueError("nomic_settings_request_invalid")
    action = request.pop("action", None)
    if action == "rollback" and set(request) == {"receipt", "expected_receipt_sha256"}:
        revision = rollback_qualified_nomic_cpu_config(Path(config_path), request["receipt"],
            expected_receipt_sha256=request["expected_receipt_sha256"], rollback_authorized=write_authorized)
        return {"status": "settings_restored", "config_revision": revision, "runtime_active": False}
    fields = {"verify_local_files", "qualified_version", "install_receipt_sha256", "expected_plan_sha256", "url"}
    if action == "apply":
        fields.add("expected_projection_sha256")
    if action not in ("preview", "apply") or set(request) != fields or request["verify_local_files"] is not True:
        raise ValueError("nomic_settings_request_invalid")
    request.pop("verify_local_files")
    if action == "preview":
        return preview_owned_nomic_cpu_config(Path(config_path), Path(state_dir),
                                               trusted_public_keys=tuple(trusted_keys), **request)
    if write_authorized is not True:
        raise ValueError("nomic_settings_write_authorization_required")
    return apply_owned_nomic_cpu_config(Path(config_path), Path(state_dir), trusted_public_keys=tuple(trusted_keys),
                                        settings_write_authorized=True, **request)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create recipe discovery plans or list persisted portable recipe candidates."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--input", default="-", help="JSON input file, or - for stdin (default: -)")
    mode.add_argument("--list-candidates", action="store_true", help="list persisted recipe candidate versions")
    mode.add_argument("--record-attempt", metavar="JSON", help="persist an experiment attempt from JSON file or stdin")
    mode.add_argument("--get-attempt", metavar="SHA256", help="read an experiment by portable identity")
    mode.add_argument("--inspect-task-qualification", metavar="JSON",
                      help="report missing recipe proof in task qualification JSON, without trusting it")
    mode.add_argument("--verify-staged-pack", metavar="JSON",
                      help="hash and verify a staged stock pack without starting a runtime")
    mode.add_argument("--tune-plan", metavar="JSON", help="plan tuning from candidate/spec/policy or discovery/policy JSON")
    mode.add_argument("--export-qualified-version", metavar="SHA256",
                      help="export a verified signed recipe bundle")
    mode.add_argument("--import-qualified", metavar="JSON",
                      help="import a signed recipe bundle without activation")
    mode.add_argument("--probe-staged-runtime", metavar="JSON",
                      help="explicitly probe pinned runtime CLI options without loading a model")
    mode.add_argument("--nomic-settings", metavar="JSON",
                      help="preview, apply or roll back owned Nomic CPU settings")
    mode.add_argument("--preview-nomic-config", metavar="JSON",
                      help="verify local files and preview pending Nomic CPU settings")
    mode.add_argument("--review-nomic", metavar="JSON",
                      help="review three recorded Nomic observations without publishing or activating")
    mode.add_argument("--stage-qualified-install", metavar="JSON",
                      help="stage a signed local recipe without smoke or activation")
    mode.add_argument("--stage-bundle-qualified-stock-recipe", metavar="JSON",
                      help="stage a locally qualified stock recipe bound to a release bundle; never activates")
    mode.add_argument("--prepare-bundle-qualified-stock-recipe", metavar="JSON",
                      help="stage and prepare a bundle-bound recipe through the running Hub owner")
    mode.add_argument("--stage-model-release-bundle", metavar="JSON",
                      help="stage a pinned model release bundle into the canonical CAS without qualification or activation")
    mode.add_argument("--preprocessing-settings", metavar="JSON",
                      help="preview, apply or roll back a qualified preprocessing settings projection")
    mode.add_argument("--vision-settings", metavar="JSON",
                      help="preview, apply or roll back a qualified managed vision settings projection")
    mode.add_argument("--plan-qualified-install", metavar="ROLE",
                      help="select a signed qualified recipe using local hardware, without installing")
    mode.add_argument("--plan-experiments", metavar="JSON",
                      help="plan exact baseline-first experiment identities without running them")
    parser.add_argument("--selection-policy", metavar="JSON",
                        help="JSON priority, quality_floor and comparison_key for qualified install planning")
    parser.add_argument("--probe-request", metavar="JSON",
                        help="explicitly probe a staged runtime while planning stock candidates")
    parser.add_argument("--trusted-public-key", action="append", default=[],
                        help="explicitly trusted base64 Ed25519 public key for signed bundles")
    parser.add_argument("--state-dir", help="absolute Hub state directory for candidate or experiment operations")
    parser.add_argument("--config-path", help="absolute Hub configuration path for settings projections")
    parser.add_argument("--authorize-staging", action="store_true", help="authorize immutable artifact staging")
    parser.add_argument("--authorize-artifact-downloads", action="store_true",
                        help="allow missing pinned artifacts to be downloaded during staging")
    parser.add_argument("--authorize-smoke", action="store_true",
                        help="authorize bounded native smoke for bundle preparation")
    parser.add_argument("--memory-limit-mib", type=int,
                        help="memory limit for explicitly authorized bundle preparation smoke")
    parser.add_argument("--authorize-settings-write", action="store_true",
                        help="authorize the requested local settings write or rollback")
    parser.add_argument("--output", help="write JSON result to this file (default: stdout)")
    args = parser.parse_args(argv)
    if args.selection_policy is not None and args.plan_qualified_install is None:
        parser.error("--selection-policy requires --plan-qualified-install")
    if args.probe_request is not None and any((
        args.list_candidates, args.record_attempt is not None, args.get_attempt is not None,
        args.inspect_task_qualification is not None, args.verify_staged_pack is not None,
        args.tune_plan is not None, args.export_qualified_version is not None, args.import_qualified is not None,
        args.probe_staged_runtime is not None, args.preview_nomic_config is not None,
        args.review_nomic is not None, args.plan_qualified_install is not None, args.plan_experiments is not None,
        args.preprocessing_settings is not None, args.vision_settings is not None,
        args.nomic_settings is not None, args.stage_qualified_install is not None,
        args.stage_model_release_bundle is not None, args.stage_bundle_qualified_stock_recipe is not None,
        args.prepare_bundle_qualified_stock_recipe is not None,
    )):
        parser.error("--probe-request is only valid for discovery planning")
    try:
        if args.list_candidates:
            if not args.state_dir:
                parser.error("--state-dir is required with --list-candidates")
            result = _list_candidates(args.state_dir)
        elif args.record_attempt is not None:
            if not args.state_dir:
                parser.error("--state-dir is required with --record-attempt")
            result = _record_attempt(args.record_attempt, args.state_dir)
        elif args.get_attempt is not None:
            if not args.state_dir:
                parser.error("--state-dir is required with --get-attempt")
            result = _get_attempt(args.get_attempt, args.state_dir)
        elif args.inspect_task_qualification is not None:
            result = _inspect_task_qualification(args.inspect_task_qualification)
        elif args.verify_staged_pack is not None:
            result = _verify_staged_pack(args.verify_staged_pack)
        elif args.tune_plan is not None:
            if not args.state_dir:
                parser.error("--state-dir is required with --tune-plan")
            result = _tune_plan(args.tune_plan, args.state_dir)
        elif args.export_qualified_version is not None or args.import_qualified is not None:
            if not args.state_dir:
                parser.error("--state-dir is required for signed recipes")
            action = "export" if args.export_qualified_version is not None else "import"
            value = args.export_qualified_version if action == "export" else args.import_qualified
            result = _signed_recipe(action, value, args.state_dir, args.trusted_public_key)
        elif args.probe_staged_runtime is not None:
            result = _probe_staged_runtime(args.probe_staged_runtime)
        elif args.stage_model_release_bundle is not None:
            if args.authorize_artifact_downloads:
                parser.error("--authorize-artifact-downloads is not valid with --stage-model-release-bundle")
            if args.trusted_public_key:
                parser.error("--trusted-public-key is not valid with --stage-model-release-bundle")
            if __package__:
                from tools.stage_model_release_bundle import stage_request
            else:
                from stage_model_release_bundle import stage_request
            result = stage_request(
                Path(args.stage_model_release_bundle), staging_authorized=args.authorize_staging,
            )
        elif args.stage_bundle_qualified_stock_recipe is not None:
            if not args.state_dir or not args.config_path:
                parser.error("--state-dir and --config-path are required with --stage-bundle-qualified-stock-recipe")
            if not args.authorize_staging:
                parser.error("--authorize-staging is required with --stage-bundle-qualified-stock-recipe")
            result = _stage_bundle_qualified_stock_recipe(
                args.stage_bundle_qualified_stock_recipe, args.config_path, args.state_dir,
                args.trusted_public_key, staging_authorized=args.authorize_staging,
                downloads_authorized=args.authorize_artifact_downloads,
            )
        elif args.prepare_bundle_qualified_stock_recipe is not None:
            if not args.state_dir or not args.config_path:
                parser.error("--state-dir and --config-path are required with --prepare-bundle-qualified-stock-recipe")
            if not args.authorize_staging or not args.authorize_smoke:
                parser.error("--authorize-staging and --authorize-smoke are required with --prepare-bundle-qualified-stock-recipe")
            if args.trusted_public_key:
                parser.error("--trusted-public-key cannot override Hub bundle trust for --prepare-bundle-qualified-stock-recipe")
            if args.memory_limit_mib is None:
                parser.error("--memory-limit-mib is required with --prepare-bundle-qualified-stock-recipe")
            result = _prepare_bundle_qualified_stock_recipe(
                args.prepare_bundle_qualified_stock_recipe, args.config_path, args.state_dir,
                staging_authorized=args.authorize_staging, smoke_authorized=args.authorize_smoke,
                downloads_authorized=args.authorize_artifact_downloads, memory_limit_mib=args.memory_limit_mib,
                settings_write_authorized=args.authorize_settings_write,
            )
        elif args.stage_qualified_install is not None:
            if not args.state_dir:
                parser.error("--state-dir is required with --stage-qualified-install")
            from local_ai_hub.recipe_stock_staging import stage_local_qualified_stock_recipe
            request_path = Path(args.stage_qualified_install)
            if request_path.stat().st_size > 65536:
                raise ValueError("qualified_staging_request_too_large")
            request = json.loads(request_path.read_text(encoding="utf-8"))
            required = {"role", "expected_plan_sha256", "artifact_store_root", "model_root", "runtime_root"}
            if (not isinstance(request, dict) or not required <= set(request)
                    or set(request) - required - {"artifact_paths", "selection_policy"}):
                raise ValueError("qualified_staging_request_invalid")
            result = stage_local_qualified_stock_recipe(
                Path(args.state_dir), request["role"], expected_plan_sha256=request["expected_plan_sha256"],
                artifact_store_root=Path(request["artifact_store_root"]), model_root=Path(request["model_root"]),
                runtime_root=Path(request["runtime_root"]), artifact_paths=request.get("artifact_paths"),
                staging_authorized=args.authorize_staging, downloads_authorized=args.authorize_artifact_downloads,
                trusted_public_keys=tuple(args.trusted_public_key), selection_policy=request.get("selection_policy"),
            )
        elif args.vision_settings is not None:
            if not args.state_dir or not args.config_path:
                parser.error("--state-dir and --config-path are required with --vision-settings")
            from local_ai_hub.recipe_vision_activation import (
                apply_vision_activation, preview_vision_activation, rollback_vision_activation,
            )
            request_path = Path(args.vision_settings)
            if request_path.stat().st_size > 65536:
                raise ValueError("qualified_vision_request_too_large")
            request = json.loads(request_path.read_text(encoding="utf-8"))
            if not isinstance(request, dict):
                raise ValueError("qualified_vision_request_invalid")
            action = request.pop("action", None)
            config_path, state = Path(args.config_path), Path(args.state_dir)
            if action == "preview":
                required = {"expected_plan_sha256", "stage_receipt_sha256", "smoke_receipt_sha256", "vram_budget_mib"}
                if set(request) != required:
                    raise ValueError("qualified_vision_request_invalid")
                result = preview_vision_activation(config_path, state, **request)
            elif action == "apply":
                required = {"expected_plan_sha256", "stage_receipt_sha256", "smoke_receipt_sha256",
                            "vram_budget_mib", "expected_projection_sha256"}
                if set(request) != required:
                    raise ValueError("qualified_vision_request_invalid")
                projection_sha256 = request.pop("expected_projection_sha256")
                result = apply_vision_activation(
                    config_path, state, expected_projection_sha256=projection_sha256,
                    settings_write_authorized=args.authorize_settings_write, **request,
                )
            elif action == "rollback" and set(request) == {"receipt"} and isinstance(request["receipt"], dict):
                result = rollback_vision_activation(
                    config_path, request["receipt"], settings_write_authorized=args.authorize_settings_write,
                )
            else:
                raise ValueError("qualified_vision_request_invalid")
        elif args.preprocessing_settings is not None:
            if not args.state_dir or not args.config_path:
                parser.error("--state-dir and --config-path are required with --preprocessing-settings")
            from local_ai_hub.recipe_preprocessing_activation import (
                apply_preprocessing_activation, preview_preprocessing_activation, rollback_preprocessing_activation,
            )
            request_path = Path(args.preprocessing_settings)
            if request_path.stat().st_size > 65536:
                raise ValueError("qualified_preprocessing_request_too_large")
            request = json.loads(request_path.read_text(encoding="utf-8"))
            if not isinstance(request, dict):
                raise ValueError("qualified_preprocessing_request_invalid")
            action = request.pop("action", None)
            config_path, state = Path(args.config_path), Path(args.state_dir)
            keys = tuple(args.trusted_public_key)
            if action == "preview":
                result = preview_preprocessing_activation(config_path, state, trusted_public_keys=keys, **request)
            elif action == "apply":
                result = apply_preprocessing_activation(config_path, state, settings_write_authorized=args.authorize_settings_write,
                                                        trusted_public_keys=keys, **request)
            elif action == "rollback" and set(request) == {"receipt"}:
                result = rollback_preprocessing_activation(config_path, request["receipt"],
                    settings_write_authorized=args.authorize_settings_write)
            else:
                raise ValueError("qualified_preprocessing_request_invalid")
        elif args.nomic_settings is not None:
            if not args.state_dir or not args.config_path:
                parser.error("--state-dir and --config-path are required with --nomic-settings")
            result = _nomic_settings(args.nomic_settings, args.config_path, args.state_dir,
                                     args.trusted_public_key, args.authorize_settings_write)
        elif args.preview_nomic_config is not None:
            if not args.state_dir or not args.config_path:
                parser.error("--state-dir and --config-path are required with --preview-nomic-config")
            result = _preview_nomic_config(args.preview_nomic_config, args.config_path,
                                           args.state_dir, args.trusted_public_key)
        elif args.review_nomic is not None:
            if not args.state_dir:
                parser.error("--state-dir is required with --review-nomic")
            result = _review_nomic(args.review_nomic, args.state_dir)
        elif args.plan_qualified_install is not None:
            if not args.state_dir:
                parser.error("--state-dir is required with --plan-qualified-install")
            from local_ai_hub.recipe_stock_installation import plan_local_qualified_stock_installation
            result = plan_local_qualified_stock_installation(
                Path(args.state_dir), args.plan_qualified_install, trusted_public_keys=tuple(args.trusted_public_key),
                **({"selection_policy": json.loads(args.selection_policy)} if args.selection_policy is not None else {}),
            )
        elif args.plan_experiments is not None:
            if not args.state_dir:
                parser.error("--state-dir is required with --plan-experiments")
            result = _plan_experiments(args.plan_experiments, args.state_dir)
        else:
            result = _read_input(args.input, state_dir=args.state_dir, probe_request=args.probe_request,
                                 trusted_public_keys=tuple(args.trusted_public_key))
        output = json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        if args.output:
            Path(args.output).write_text(output, encoding="utf-8")
        else:
            sys.stdout.write(output)
    except (OSError, ValueError) as exc:
        from local_ai_hub.recipe_stock_staging import QualifiedStageReceiptUnconfirmed
        if isinstance(exc, QualifiedStageReceiptUnconfirmed):
            from local_ai_hub.selected_pack_installer import serialize_stage_receipt
            raw, digest = serialize_stage_receipt(exc.receipt)
            sys.stderr.write(json.dumps({"error": str(exc), "stage_receipt_sha256": digest,
                                         "stage_receipt": json.loads(raw)}) + "\n")
            return 2
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
