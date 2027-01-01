"""Local operator dispatch for a prepared CPU preprocessing comparison."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
from pathlib import Path
import re
from typing import Any
import uuid


def prepare_request(args: dict, *, root: Path) -> dict:
    required = {"action", "confirmed", "request_path", "request_sha256"}
    if (type(args) is not dict or not required <= set(args) or set(args) - required - {"comparison_kind", "campaign_confirmed"}
            or ("campaign_confirmed" in args and args["campaign_confirmed"] is not True)
            or args["action"] not in {"evaluate_cpu_preprocessing_recipes", "evaluate_cpu_embedding_recipes",
                "evaluate_cuda_preprocessing_recipes", "smoke_staged_cpu_preprocessing", "smoke_staged_cuda_preprocessing",
                "preview_qualified_cpu_preprocessing_settings", "apply_qualified_cpu_preprocessing_settings",
                "rollback_qualified_cpu_preprocessing_settings", "preview_qualified_cuda_preprocessing_settings",
                "apply_qualified_cuda_preprocessing_settings", "rollback_qualified_cuda_preprocessing_settings"}
            or args["confirmed"] is not True
            or type(args["request_path"]) is not str or type(args["request_sha256"]) is not str
            or re.fullmatch(r"[a-f0-9]{64}", args["request_sha256"]) is None):
        raise ValueError("Explicit confirmation and a pinned request file are required.")
    # The desktop's existing comparison gateway also carries the explicit embedding choice.
    kind = args.get("comparison_kind")
    if "comparison_kind" in args and (kind != "embedding" or args["action"] != "evaluate_cpu_preprocessing_recipes"):
        raise ValueError("Invalid comparison kind.")
    selected_action = "evaluate_cpu_embedding_recipes" if kind == "embedding" else args["action"]
    path = Path(args["request_path"])
    try:
        resolved, base = path.resolve(strict=True), root.resolve(strict=True)
    except OSError as exc:
        raise ValueError("Request or benchmark directory is unavailable.") from exc
    if (not path.is_absolute() or resolved != path
            or not path.is_relative_to(base) or not path.is_file()):
        raise ValueError("Request must be an ordinary file under the benchmark directory.")
    with path.open("rb") as stream:
        raw = stream.read(2_000_001)
    if len(raw) > 2_000_000 or hashlib.sha256(raw).hexdigest() != args["request_sha256"]:
        raise ValueError("Request size or SHA-256 does not match.")
    from local_ai_hub.preprocessing_paired_benchmark import _strict_json
    data = _strict_json(raw.decode("utf-8"))
    settings_actions = {"preview_qualified_cpu_preprocessing_settings": "preview",
                        "apply_qualified_cpu_preprocessing_settings": "apply",
                        "rollback_qualified_cpu_preprocessing_settings": "rollback",
                        "preview_qualified_cuda_preprocessing_settings": "preview",
                        "apply_qualified_cuda_preprocessing_settings": "apply",
                        "rollback_qualified_cuda_preprocessing_settings": "rollback"}
    fields = ({"settings_action", "settings_request"} if args["action"] in settings_actions else
              {"expected_plan_sha256", "stage_receipt_sha256", "memory_limit_mib"}
              if args["action"] in {"smoke_staged_cpu_preprocessing", "smoke_staged_cuda_preprocessing"} else
              {"comparison_id", "hardware_sha256", "memory_limit_mib", "arms", "dataset_json", "quality_floor",
               "stage_receipt_b64", "stage_receipt_sha256"}
              if selected_action == "evaluate_cpu_embedding_recipes" else
              {"comparison_id", "hardware_sha256", "memory_limit_mib", "arms", "cases", "output_schema",
               "stage_receipt_b64", "stage_receipt_sha256"})
    if selected_action in {"evaluate_cuda_preprocessing_recipes", "smoke_staged_cuda_preprocessing"}:
        fields |= {"gpu_identity", "gpu_limit_mib"}
    campaign = {"campaign_id", "repetitions"}
    if campaign <= set(data) and args.get("campaign_confirmed") is not True:
        raise ValueError("Explicit confirmation of repeated campaign execution is required.")
    allowed = (fields, fields | campaign) if selected_action in {
        "evaluate_cpu_preprocessing_recipes", "evaluate_cuda_preprocessing_recipes", "evaluate_cpu_embedding_recipes"
    } else (fields,)
    if type(data) is not dict or set(data) not in allowed:
        raise ValueError("Invalid preprocessing request fields.")
    if args["action"] in settings_actions and data["settings_action"] != settings_actions[args["action"]]:
        raise ValueError("Settings operation does not match the confirmed action.")
    action = ("qualified_cuda_preprocessing_settings" if "_cuda_" in selected_action else "qualified_cpu_preprocessing_settings"
              ) if selected_action in settings_actions else selected_action
    return {**data, "action": action, "confirm": True, "run_id": uuid.uuid4().hex,
            "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()}


def dispatch_recipe_preprocessing(control: Any, args: dict) -> dict:
    payload = prepare_request(args, root=Path("C:/AI/benchmarks"))
    return send_recipe_request(control, payload)


def send_recipe_request(control: Any, payload: dict) -> dict:
    """Send one journaled desktop request; uncertain outcomes must not be retried."""
    client = control._client()
    connection = None
    sent = False
    try:
        if not client._online(timeout=2.0):
            return {"success": False, "operation_not_started": True, "terminal": True,
                    "error_code": "hub_unavailable"}
        connection = http.client.HTTPConnection("127.0.0.1", client._http_port, timeout=630)
        headers = {"Content-Type": "application/json", "X-LocalAI-Client": "desktop",
                   "X-LocalAI-Agent": client.agent, "X-LocalAI-Request-ID": payload["run_id"],
                   "X-LocalAI-Cancel-On-Disconnect": "1"}
        body = json.dumps(payload, allow_nan=False).encode("utf-8")
        sent = True
        connection.request("POST", "/api/models/manage", body, headers)
        response = connection.getresponse()
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("Response too large.")
        result = json.loads(raw)
        if type(result) is not dict:
            raise ValueError("Invalid response.")
        return result
    except (OSError, ValueError, http.client.HTTPException):
        return {"success": False, "outcome_unknown": sent, "do_not_retry": sent,
                "error_code": "recipe_cpu_transport_unconfirmed", "run_id": payload["run_id"]}
    finally:
        if connection is not None:
            connection.close()
        client.close()
