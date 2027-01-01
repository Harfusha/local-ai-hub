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
    if (type(args) is not dict or set(args) !=
            {"confirmed", "downloads_confirmed", "request_path", "request_sha256"}
            or args["confirmed"] is not True or type(args["downloads_confirmed"]) is not bool
            or type(args["request_path"]) is not str or type(args["request_sha256"]) is not str
            or re.fullmatch(r"[a-f0-9]{64}", args["request_sha256"]) is None):
        raise ValueError("Explicit staging confirmation and a pinned request are required.")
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
    return {**data, "action": "stage_qualified_stock_recipe", "confirm": True,
            "authorize_downloads": args["downloads_confirmed"], "run_id": uuid.uuid4().hex,
            "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()}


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
    args = parser.parse_args(argv)
    if not args.confirm:
        parser.error("--confirm is required")
    from tools.desktop import HubControl
    result = dispatch_recipe_staging(HubControl(args.config), {
        "confirmed": True, "downloads_confirmed": args.authorize_downloads,
        "request_path": args.request, "request_sha256": args.sha256,
    })
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if result.get("success") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
