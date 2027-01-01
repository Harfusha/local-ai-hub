"""Submit one explicitly approved stock smoke through the desktop journal."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys
import uuid

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / "src"))

from tools.desktop_dispatch_recipe_preprocessing import send_recipe_request


def prepare_request(*, confirmed: bool, plan_sha256: str, stage_sha256: str,
                    memory_limit_mib: int, selection_policy: dict | None = None,
                    role: str = "embedding", vram_budget_mib: int | None = None) -> dict:
    if (confirmed is not True or any(type(v) is not str or re.fullmatch(r"[a-f0-9]{64}", v) is None
                                    for v in (plan_sha256, stage_sha256))
            or type(memory_limit_mib) is not int or not 512 <= memory_limit_mib <= 32768
            or role not in ("embedding", "vision")
            or (role == "vision" and vram_budget_mib is None)
            or (vram_budget_mib is not None and (type(vram_budget_mib) is not int or not 512 <= vram_budget_mib <= 131072))
            or (selection_policy is not None and type(selection_policy) is not dict)):
        raise ValueError("Explicit confirmation, exact digests and a memory budget are required.")
    return {"action": "smoke_staged_stock_recipe", "confirm": True, "role": role,
            **({"vram_budget_mib": vram_budget_mib} if vram_budget_mib is not None else {}),
            "expected_plan_sha256": plan_sha256, "stage_receipt_sha256": stage_sha256,
            "memory_limit_mib": memory_limit_mib, "run_id": uuid.uuid4().hex,
            "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
            **({"selection_policy": selection_policy} if selection_policy is not None else {})}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--stage-sha256", required=True)
    parser.add_argument("--memory-limit-mib", required=True, type=int)
    parser.add_argument("--role", choices=("embedding", "vision"), default="embedding")
    parser.add_argument("--vram-budget-mib", type=int)
    parser.add_argument("--config")
    parser.add_argument("--selection-policy", help="Exact JSON policy used for the reviewed plan")
    parser.add_argument("--confirm", action="store_true")
    args = parser.parse_args(argv)
    try:
        from local_ai_hub.preprocessing_paired_benchmark import _strict_json
        policy = _strict_json(args.selection_policy) if args.selection_policy is not None else None
        payload = prepare_request(confirmed=args.confirm, plan_sha256=args.plan_sha256,
            stage_sha256=args.stage_sha256, memory_limit_mib=args.memory_limit_mib, selection_policy=policy,
            role=args.role, vram_budget_mib=args.vram_budget_mib)
    except ValueError as exc:
        parser.error(str(exc))
    from tools.desktop import HubControl
    result = send_recipe_request(HubControl(args.config), payload)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if result.get("success") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
