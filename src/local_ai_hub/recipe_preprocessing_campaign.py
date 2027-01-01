"""Explicit, locally signed repeated CPU and CUDA preprocessing qualification campaigns.

Each repetition starts and cleans up its own paired native run. Claims survive
failure. Reading or reviewing a campaign never runs a model or activates a route.
"""
from __future__ import annotations

import base64
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any

from .recipe_candidate_store import RecipeCandidateStore, TrustedRecipeEvidence, canonical_experiment_identity
from .recipe_preprocessing_benchmark import preprocessing_comparison_identity, run_recipe_preprocessing_comparison
from .recipe_qualification_signatures import _key

_SHA = re.compile(r"[0-9a-f]{64}\Z")


def _raw(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _sha(value: Any) -> str:
    return hashlib.sha256(_raw(value)).hexdigest()


def preprocessing_campaign_identity(arms: dict, *, cases: list, output_schema: dict,
                                    hardware_sha256: str, repetitions: int) -> str:
    if (type(arms) is not dict or set(arms) != {"baseline", "candidate"}
            or any(not isinstance(arms[arm], dict) or not isinstance(arms[arm].get("candidate"), dict) for arm in arms)):
        raise ValueError("recipe_campaign_candidate_invalid")
    baseline, candidate = (arms[arm]["candidate"] for arm in ("baseline", "candidate"))
    if any(baseline.get(key) != candidate.get(key) for key in
           ("id", "model_identity", "runtime_identity", "capability_predicates", "recipe")):
        raise ValueError("recipe_campaign_candidate_mismatch")
    from .recipe_cuda_preprocessing_owner import _PROFILES
    if (baseline.get("id") not in {"gemma-cpu-short-4k", *_PROFILES}
            or arms["baseline"].get("spec", {}).get("config") != baseline.get("recipe")):
        raise ValueError("recipe_campaign_baseline_required")
    if type(repetitions) is not int or not 3 <= repetitions <= 5:
        raise ValueError("recipe_campaign_repetitions_invalid")
    comparison = preprocessing_comparison_identity(
        arms, cases=cases, output_schema=output_schema, hardware_sha256=hardware_sha256,
    )
    return _sha({"schema": "hub-preprocessing-campaign/1", "comparison_id": comparison,
                 "repetitions": repetitions})


def prepare_scheduled_preprocessing_campaign(
    discovery: dict, *, candidate_id: str, experiment_id: str, cases: list,
    output_schema: dict, hardware_sha256: str, repetitions: int,
) -> dict:
    """Prepare a pinned native campaign from one exact discovery schedule. Never execute."""
    from .preprocessing_paired_benchmark import validate_grounded_cases
    from .recipe_stock_command import resolve_stock_recipe_profile
    from .selected_pack_installer import selected_stock_recipe_candidates

    if not isinstance(discovery, dict) or discovery.get("role") != "preprocessing":
        raise ValueError("recipe_campaign_discovery_invalid")
    validate_grounded_cases(cases, output_schema)
    benchmark = discovery.get("benchmark")
    schedules = benchmark.get("candidate_schedules") if isinstance(benchmark, dict) else None
    if not isinstance(schedules, list):
        raise ValueError("recipe_campaign_discovery_invalid")
    groups = [group for group in schedules if isinstance(group, dict) and group.get("candidate_id") == candidate_id]
    if len(groups) != 1 or not isinstance(groups[0].get("schedule"), list):
        raise ValueError("recipe_campaign_schedule_missing")
    rows = groups[0]["schedule"]
    baselines = [row for row in rows if isinstance(row, dict) and row.get("kind") == "baseline"]
    choices = [row for row in rows if isinstance(row, dict) and row.get("experiment_id") == experiment_id]
    if len(baselines) != 1 or len(choices) != 1 or baselines[0] is choices[0]:
        raise ValueError("recipe_campaign_experiment_missing")
    matches = [c for c in selected_stock_recipe_candidates("preprocessing") if c["id"] == candidate_id]
    if len(matches) != 1:
        raise ValueError("recipe_campaign_candidate_invalid")
    candidate = matches[0]
    arms = {}
    for name, row in (("baseline", baselines[0]), ("candidate", choices[0])):
        source = row.get("scheduler_input")
        if (name == "candidate" and source is None and row.get("status") == "baseline_required"
                and row.get("experiment_identity_type") == "recipe_experiment_store_v1"
                and row.get("missing_runtime_parameters") == []
                and row.get("depends_on_experiment_id") == baselines[0].get("experiment_id")
                and isinstance(row.get("parameters"), dict)):
            # The discovery scheduler withholds execution input until baseline
            # evidence exists. A paired campaign itself measures baseline first.
            base_source = baselines[0].get("scheduler_input")
            if not isinstance(base_source, dict) or not isinstance(base_source.get("spec"), dict):
                raise ValueError("recipe_campaign_schedule_unbound")
            source = {"candidate": base_source.get("candidate"),
                      "spec": {**base_source["spec"], "config": row["parameters"]}}
        if (not isinstance(source, dict) or not isinstance(source.get("candidate"), dict)
                or source["candidate"].get("id") != candidate_id or not isinstance(source.get("spec"), dict)):
            raise ValueError("recipe_campaign_schedule_unbound")
        spec = source["spec"]
        identity = canonical_experiment_identity(candidate, spec)
        if identity != row.get("experiment_id") or canonical_experiment_identity(source["candidate"], spec) != identity:
            raise ValueError("recipe_campaign_experiment_mismatch")
        resolve_stock_recipe_profile(candidate, spec, identity, authorized_experiment_id=identity)
        arms[name] = {"candidate": candidate, "spec": spec}
    inputs = {"cases": cases, "output_schema": output_schema, "hardware_sha256": hardware_sha256}
    comparison_id = preprocessing_comparison_identity(arms, **inputs)
    campaign_id = preprocessing_campaign_identity(arms, repetitions=repetitions, **inputs)
    request = {"arms": {name: {"candidate_id": candidate_id, "spec": arm["spec"]} for name, arm in arms.items()},
               **inputs, "repetitions": repetitions, "comparison_id": comparison_id, "campaign_id": campaign_id}
    cuda = str(candidate.get("backend_id", "")).endswith(":cuda")
    return {"schema": "hub-scheduled-preprocessing-campaign/1", "request": request,
            "execution_cli_template": ["python", "tools/recipe_preprocessing_execute.py",
                                       *(["--cuda"] if cuda else []), "--request", "<reviewed-request-file>",
                                       "--sha256", "<request-file-sha256>", "--confirm"],
            "operator_fields_required": ["memory_limit_mib", "stage_receipt_b64", "stage_receipt_sha256",
                                         *(["gpu_identity", "gpu_limit_mib"] if cuda else [])],
            "execution_authorized": False, "activation_authorized": False}


def attach_scheduled_preprocessing_campaign(discovery: dict, request: dict) -> None:
    required = {"candidate_id", "experiment_id", "cases", "output_schema", "hardware_sha256", "repetitions"}
    if not isinstance(request, dict) or set(request) != required:
        raise ValueError("recipe_campaign_request_invalid")
    discovery["preprocessing_campaign_plan"] = prepare_scheduled_preprocessing_campaign(discovery, **request)


def _directory(state: Path, campaign_id: str, *, create: bool) -> Path:
    root = state / "recipe-preprocessing-campaigns" / campaign_id
    if (not state.is_absolute() or state.resolve() != state or not isinstance(campaign_id, str)
            or not _SHA.fullmatch(campaign_id) or root.resolve() != root):
        raise ValueError("recipe_campaign_path_invalid")
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def _write_receipt(state: Path, root: Path, index: int, body: dict) -> str:
    key = _key(state, create=True)
    envelope = {"body": body, "signature": base64.b64encode(key.sign(_raw(body))).decode()}
    raw = _raw(envelope)
    path = root / f"{index}.json"
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return hashlib.sha256(raw).hexdigest()


def _observed_portable_requirements(hardware_sha256: str, *, cuda: bool = False) -> dict:
    from .hardware import detect_hardware
    from .model_capability_matrix import host_fingerprint
    from .recipe_discovery_hardware import detect_recipe_discovery_hardware

    hardware = detect_hardware("auto", include_openvino=False)
    if host_fingerprint(hardware) != hardware_sha256:
        raise ValueError("recipe_campaign_hardware_changed")
    snapshot = detect_recipe_discovery_hardware(hardware_detector=lambda *_a, **_kw: hardware)
    facts = snapshot["static_capabilities"]
    flags, cores, ram = (facts.get(key) for key in
                         ("cpu_isa_flags", "logical_cpu_threads", "installed_physical_ram_bytes"))
    if (str(facts.get("os")).casefold() != "windows"
            or str(facts.get("architecture")).casefold() not in {"amd64", "x86_64", "x64"}
            or not isinstance(flags, list) or not flags or any(type(flag) is not str for flag in flags)
            or type(cores) is not int or cores <= 0 or type(ram) is not int or ram <= 0):
        raise ValueError("recipe_campaign_portable_capabilities_unreported")
    # Conservative envelope: the full observed host capabilities. No inferred minima.
    result = {"os": "windows", "architecture": "amd64", "isa_features": sorted(set(flags)),
              "minimum_logical_cores": cores, "minimum_physical_ram_bytes": ram}
    if cuda:
        from .recipe_qualification_gate import cuda_portable_facts
        device = cuda_portable_facts(snapshot)
        if device is None:
            raise ValueError("recipe_campaign_cuda_capabilities_unreported")
        result["cuda_device"] = device
    return result


def run_preprocessing_campaign(state: Path, owner: Any, arms: dict, *, cases: list, output_schema: dict,
                               hardware_sha256: str, repetitions: int, authorized_campaign_id: str) -> dict:
    """Run a bounded campaign through the matching native owner with explicit identity consent."""
    from .recipe_cpu_preprocessing_owner import CpuPreprocessingOwner
    from .recipe_cuda_preprocessing_owner import CudaPreprocessingOwner, _PROFILES

    cuda = arms.get("baseline", {}).get("candidate", {}).get("id") in _PROFILES
    if type(owner) is not (CudaPreprocessingOwner if cuda else CpuPreprocessingOwner):
        raise ValueError("recipe_campaign_native_owner_required")
    arms, cases, output_schema = deepcopy((arms, cases, output_schema))
    inputs = dict(cases=cases, output_schema=output_schema, hardware_sha256=hardware_sha256)
    campaign_id = preprocessing_campaign_identity(arms, repetitions=repetitions, **inputs)
    if campaign_id != authorized_campaign_id:
        raise ValueError("recipe_campaign_authorization_required")
    comparison = preprocessing_comparison_identity(arms, **inputs)
    portable = (_observed_portable_requirements(hardware_sha256, cuda=True) if cuda
                else _observed_portable_requirements(hardware_sha256))
    if cuda and owner.portable_device_matches(portable["cuda_device"]) is not True:
        raise ValueError("recipe_campaign_cuda_identity_mismatch")
    ids = {arm: canonical_experiment_identity(value["candidate"], value["spec"]) for arm, value in arms.items()}
    root = _directory(state, campaign_id, create=True)
    store = RecipeCandidateStore(state)
    # Claims are intentionally retained on partial admission, failure or crash.
    for arm in ("baseline", "candidate"):
        if not store.claim_experiment(arms[arm]["candidate"], arms[arm]["spec"]):
            raise ValueError("recipe_campaign_already_claimed_or_attempted")
    receipts = []
    try:
        for index in range(repetitions):
            result = run_recipe_preprocessing_comparison(
                owner, arms, **inputs, authorized_comparison_id=comparison,
            )
            if result.get("cleanup_confirmed") is not True:
                raise ValueError("recipe_campaign_cleanup_unconfirmed")
            if cuda and owner.portable_device_matches(portable["cuda_device"]) is not True:
                raise ValueError("recipe_campaign_cuda_identity_mismatch")
            measurements = {}
            for arm in ("baseline", "candidate"):
                measurement = result["measurements"][arm]
                rows = result["evaluation"]["cases"][arm]
                if measurement.get("experiment_id") != ids[arm] or len(rows) != len(cases):
                    raise ValueError("recipe_campaign_measurement_mismatch")
                if cuda and (type(measurement.get("peak_vram_bytes")) is not int
                             or measurement["peak_vram_bytes"] <= 0):
                    raise ValueError("recipe_campaign_cuda_placement_unconfirmed")
                measurements[arm] = {
                    **measurement,
                    "completed": all(row.get("complete") is True and row.get("schema_pass") is True for row in rows),
                }
            body = {"schema": "hub-preprocessing-campaign-receipt/1", "campaign_id": campaign_id,
                    "comparison_id": comparison, "index": index, "experiment_ids": ids,
                    "hardware_sha256": hardware_sha256, "portable_requirements": portable,
                    "cleanup_confirmed": True, "measurements": measurements}
            receipts.append(_write_receipt(state, root, index, body))
    finally:
        if owner.close() is not True:
            raise ValueError("recipe_campaign_cleanup_unconfirmed")
    return {"campaign_id": campaign_id, "receipt_sha256": receipts, "status": "observed_unreviewed",
            "activation_authorized": False}


def _campaign_evidence(state: Path, arms: dict, *, cases: list, output_schema: dict,
                       hardware_sha256: str, repetitions: int) -> tuple[str, dict, list[str]]:
    from cryptography.exceptions import InvalidSignature

    campaign_id = preprocessing_campaign_identity(
        arms, cases=cases, output_schema=output_schema, hardware_sha256=hardware_sha256, repetitions=repetitions,
    )
    comparison = preprocessing_comparison_identity(
        arms, cases=cases, output_schema=output_schema, hardware_sha256=hardware_sha256,
    )
    ids = {arm: canonical_experiment_identity(value["candidate"], value["spec"]) for arm, value in arms.items()}
    root = _directory(state, campaign_id, create=False)
    key = _key(state, create=False).public_key()
    rows = {"baseline": [], "candidate": []}
    digests = []
    portable = None
    for index in range(repetitions):
        path = root / f"{index}.json"
        if path.is_symlink() or path.resolve() != path or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError("recipe_campaign_receipt_missing_or_invalid")
        raw = path.read_bytes()
        try:
            envelope = json.loads(raw)
            body = envelope["body"]
            if (raw != _raw(envelope) or set(envelope) != {"body", "signature"}
                    or body["schema"] != "hub-preprocessing-campaign-receipt/1"
                    or body["campaign_id"] != campaign_id or body["comparison_id"] != comparison
                    or body["index"] != index or body["experiment_ids"] != ids
                    or body["hardware_sha256"] != hardware_sha256 or body["cleanup_confirmed"] is not True):
                raise ValueError("recipe_campaign_receipt_binding_mismatch")
            key.verify(base64.b64decode(envelope["signature"], validate=True), _raw(body))
        except (KeyError, TypeError, ValueError, InvalidSignature) as exc:
            raise ValueError("recipe_campaign_receipt_verification_failed") from exc
        from .recipe_qualification_gate import valid_portable_requirements
        from .recipe_cuda_preprocessing_owner import _PROFILES
        requirements = body.get("portable_requirements")
        cuda = arms["baseline"]["candidate"].get("id") in _PROFILES
        if not valid_portable_requirements(requirements) or ("cuda_device" in requirements) != cuda:
            raise ValueError("recipe_campaign_portable_capabilities_missing")
        if portable is not None and portable != body["portable_requirements"]:
            raise ValueError("recipe_campaign_portable_capabilities_mismatch")
        portable = body["portable_requirements"]
        digest = hashlib.sha256(raw).hexdigest()
        digests.append(digest)
        for arm in rows:
            measurement = body["measurements"][arm]
            candidate = arms[arm]["candidate"]
            model, runtime = candidate["model_identity"], candidate["runtime_identity"]
            if measurement.get("experiment_id") != ids[arm]:
                raise ValueError("recipe_campaign_measurement_mismatch")
            if "cuda_device" in portable and (type(measurement.get("peak_vram_bytes")) is not int
                                               or measurement["peak_vram_bytes"] <= 0):
                raise ValueError("recipe_campaign_cuda_placement_unconfirmed")
            receipt = _sha([digest, arm])
            rows[arm].append({
                **{k: measurement.get(k) for k in ("quality_score", "duration_ms", "completed",
                    "ttft_ms", "throughput_per_second")},
                "peak_memory_mib": (measurement["peak_ram_bytes"] / 1024**2
                    if type(measurement.get("peak_ram_bytes")) is int and measurement["peak_ram_bytes"] > 0 else None),
                "peak_vram_mib": (measurement["peak_vram_bytes"] / 1024**2
                    if type(measurement.get("peak_vram_bytes")) is int and measurement["peak_vram_bytes"] > 0 else None),
                "measurement_id": receipt, "receipt_sha256": receipt, "experiment_id": ids[arm],
                "candidate_id": candidate["id"], "model_id": model["id"], "model_revision": model["revision"],
                "model_sha256": model["sha256"], "runtime_id": runtime["id"], "runtime_version": runtime["version"],
                "runtime_sha256": runtime["closure_sha256"], "truncated": False, "fallback_used": False,
                "synthetic": False, "native_execution": True, "physical_device_placement": True, "cleanup_confirmed": True,
            })
    return campaign_id, rows, digests, portable


def review_preprocessing_campaign(state: Path, arms: dict, *, thresholds: dict, **inputs: Any) -> dict:
    """Verify local signatures and evaluate the exact repeated campaign without publishing."""
    from .recipe_qualification_gate import evaluate_recipe_qualification

    campaign_id, rows, digests, portable = _campaign_evidence(state, arms, **inputs)
    decision = evaluate_recipe_qualification(
        baseline_spec=arms["baseline"]["spec"], candidate_spec=arms["candidate"]["spec"],
        baseline_measurements=rows["baseline"], candidate_measurements=rows["candidate"],
        thresholds=thresholds, trusted_inputs=True,
    )
    report = {"schema": "hub-preprocessing-campaign-review/1", "campaign_id": campaign_id,
              "receipt_sha256": digests, "portable_requirements": portable,
              "thresholds": thresholds, "decision": decision,
              "activation_authorized": False}
    return {**report, "review_sha256": _sha(report)}


def publish_preprocessing_campaign(state: Path, arms: dict, *, thresholds: dict,
                                   authorized_review_sha256: str, **inputs: Any) -> dict:
    """Publish only an explicitly approved, freshly verified review. Never activate."""
    from .recipe_qualification_gate import qualify_and_publish_recipe_candidate

    report = review_preprocessing_campaign(state, arms, thresholds=thresholds, **inputs)
    if report["review_sha256"] != authorized_review_sha256:
        raise ValueError("recipe_campaign_review_authorization_required")
    _, rows, _, portable = _campaign_evidence(state, arms, **inputs)
    result = qualify_and_publish_recipe_candidate(
        RecipeCandidateStore(state), arms["candidate"]["candidate"],
        baseline_spec=arms["baseline"]["spec"], candidate_spec=arms["candidate"]["spec"],
        baseline_evidence=TrustedRecipeEvidence._from_trusted_caller(rows["baseline"]),
        candidate_evidence=TrustedRecipeEvidence._from_trusted_caller(rows["candidate"]), thresholds=thresholds,
        portable_requirements=portable,
    )
    if result["publication"]["performed"]:
        from .recipe_qualification_signatures import sign_recipe_record
        sign_recipe_record(state, result["publication"]["candidate"])
        result["publication"]["signed"] = True
    return result
