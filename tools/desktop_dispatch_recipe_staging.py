"""Submit one reviewed stock staging request through the desktop Hub journal."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any
import uuid

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / "src"))

from tools.desktop_dispatch_recipe_preprocessing import send_recipe_request


def prepare_request(args: dict, *, root: Path) -> dict:
    required_args = {"confirmed", "downloads_confirmed", "request_path", "request_sha256"}
    if (type(args) is not dict or not required_args <= set(args)
            or set(args) - required_args - {"smoke_confirmed", "memory_limit_mib", "vram_budget_mib",
                                             "settings_confirmed", "expected_config_revision"}
            or args["confirmed"] is not True or type(args["downloads_confirmed"]) is not bool
            or type(args["request_path"]) is not str or type(args["request_sha256"]) is not str
            or re.fullmatch(r"[a-f0-9]{64}", args["request_sha256"]) is None):
        raise ValueError("Explicit staging confirmation and a pinned request are required.")
    smoke = args.get("smoke_confirmed", False)
    if (type(smoke) is not bool or (not smoke and set(args) & {"memory_limit_mib", "vram_budget_mib"})
            or (smoke and (type(args.get("memory_limit_mib")) is not int
                or not 512 <= args["memory_limit_mib"] <= 32768))
            or ("vram_budget_mib" in args and (type(args["vram_budget_mib"]) is not int
                or not 512 <= args["vram_budget_mib"] <= 131072))):
        raise ValueError("Explicit smoke confirmation and valid resource limits are required.")
    settings = args.get("settings_confirmed", False)
    revision = args.get("expected_config_revision")
    if (type(settings) is not bool or (settings and (not smoke or type(revision) is not str
            or re.fullmatch(r"[a-f0-9]{64}", revision) is None))
            or (not settings and "expected_config_revision" in args)):
        raise ValueError("Explicit settings confirmation and the exact configuration revision are required.")
    path = Path(args["request_path"])
    try:
        resolved, base = path.resolve(strict=True), root.resolve(strict=True)
    except OSError as exc:
        raise ValueError("Request or benchmark directory is unavailable.") from exc
    if not path.is_absolute() or resolved != path or not path.is_relative_to(base) or not path.is_file():
        raise ValueError("Request must be an ordinary file under the benchmark directory.")
    with path.open("rb") as stream:
        raw = stream.read(2_000_001)
    if len(raw) > 2_000_000 or hashlib.sha256(raw).hexdigest() != args["request_sha256"]:
        raise ValueError("Request size or SHA-256 does not match.")
    from local_ai_hub.preprocessing_paired_benchmark import _strict_json
    data = _strict_json(raw.decode("utf-8"))
    required = {"role", "expected_plan_sha256", "artifact_store_root", "model_root", "runtime_root"}
    if (type(data) is not dict or not required <= set(data)
            or set(data) - required - {"artifact_paths", "selection_policy"}
            or data["role"] not in ("embedding", "preprocessing", "vision")
            or type(data["expected_plan_sha256"]) is not str
            or re.fullmatch(r"[a-f0-9]{64}", data["expected_plan_sha256"]) is None):
        raise ValueError("Invalid qualified staging request.")
    if settings and data["role"] != "preprocessing":
        raise ValueError("Combined settings write supports qualified CPU preprocessing only.")
    return {**data, "action": "prepare_qualified_stock_recipe" if smoke else "stage_qualified_stock_recipe",
            **({"authorize_settings_write": True, "expected_config_revision": revision} if settings else {}),
            "confirm": True, "authorize_downloads": args["downloads_confirmed"], "run_id": uuid.uuid4().hex,
            **({"authorize_smoke": True, "memory_limit_mib": args["memory_limit_mib"]} if smoke else {}),
            **({"vram_budget_mib": args["vram_budget_mib"]} if smoke and "vram_budget_mib" in args else {}),
            "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()}


def dispatch_recipe_staging(control: Any, args: dict) -> dict:
    payload = prepare_request(args, root=Path("C:/AI/benchmarks"))
    result = send_recipe_request(control, payload)
    if result.get("error_code") == "recipe_cpu_transport_unconfirmed":
        result["error_code"] = "recipe_staging_transport_unconfirmed"
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True, help="Absolute request file under C:/AI/benchmarks")
    parser.add_argument("--sha256", required=True, help="SHA-256 of the reviewed request")
    parser.add_argument("--config", help="Existing Hub configuration path")
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--authorize-downloads", action="store_true")
    parser.add_argument("--authorize-smoke", action="store_true", help="Run bounded native smoke after staging")
    parser.add_argument("--memory-limit-mib", type=int)
    parser.add_argument("--vram-budget-mib", type=int)
    parser.add_argument("--authorize-settings-write", action="store_true", help="Write pending CPU preprocessing settings")
    parser.add_argument("--expected-config-revision")
    args = parser.parse_args(argv)
    if not args.confirm:
        parser.error("--confirm is required")
    if (args.authorize_smoke != (args.memory_limit_mib is not None)
            or (args.vram_budget_mib is not None and not args.authorize_smoke)):
        parser.error("Smoke requires --authorize-smoke and --memory-limit-mib")
    if (args.authorize_settings_write != (args.expected_config_revision is not None)
            or (args.authorize_settings_write and not args.authorize_smoke)):
        parser.error("Settings write requires smoke authorization and --expected-config-revision")
    from tools.desktop import HubControl
    result = dispatch_recipe_staging(HubControl(args.config), {
        "confirmed": True, "downloads_confirmed": args.authorize_downloads,
        "request_path": args.request, "request_sha256": args.sha256,
        **({"smoke_confirmed": True, "memory_limit_mib": args.memory_limit_mib} if args.authorize_smoke else {}),
        **({"settings_confirmed": True, "expected_config_revision": args.expected_config_revision}
           if args.authorize_settings_write else {}),
        **({"vram_budget_mib": args.vram_budget_mib} if args.vram_budget_mib is not None else {}),
    })
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if result.get("success") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
