"""Plan or review a CPU preprocessing campaign without starting a runtime."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from local_ai_hub.recipe_candidate_store import canonical_experiment_identity
from local_ai_hub.recipe_preprocessing_benchmark import preprocessing_comparison_identity
from local_ai_hub.recipe_preprocessing_campaign import (
    preprocessing_campaign_identity, publish_preprocessing_campaign, review_preprocessing_campaign,
)
from local_ai_hub.recipe_stock_command import resolve_stock_recipe_profile
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "review", "publish"))
    parser.add_argument("--request", required=True, help="JSON file containing arms, inputs and repetitions")
    parser.add_argument("--state-dir", help="absolute Hub state directory, required for review and publish")
    parser.add_argument("--review-sha256", help="explicitly approved review digest, required for publish")
    args = parser.parse_args(argv)
    try:
        request = json.loads(Path(args.request).read_text(encoding="utf-8"))
        catalog = {c["id"]: c for c in selected_stock_recipe_candidates("preprocessing")}
        if type(request) is not dict or set(request) - {"arms", "cases", "output_schema", "hardware_sha256",
                                                        "repetitions", "thresholds"}:
            raise ValueError("recipe_campaign_request_invalid")
        arms = {}
        if type(request.get("arms")) is not dict or set(request["arms"]) != {"baseline", "candidate"}:
            raise ValueError("recipe_campaign_request_invalid")
        for arm, value in request["arms"].items():
            if type(value) is not dict or set(value) != {"candidate_id", "spec"}:
                raise ValueError("recipe_campaign_request_invalid")
            candidate, spec = catalog[value["candidate_id"]], value["spec"]
            identity = canonical_experiment_identity(candidate, spec)
            resolve_stock_recipe_profile(candidate, spec, identity, authorized_experiment_id=identity)
            arms[arm] = {"candidate": candidate, "spec": spec}
        inputs = {key: request[key] for key in ("cases", "output_schema", "hardware_sha256", "repetitions")}
        campaign_id = preprocessing_campaign_identity(arms, **inputs)
        if args.action == "plan":
            result = {"campaign_id": campaign_id, "comparison_id": preprocessing_comparison_identity(
                arms, **{key: inputs[key] for key in ("cases", "output_schema", "hardware_sha256")}),
                "activation_authorized": False}
        else:
            if not args.state_dir or not Path(args.state_dir).is_absolute():
                raise ValueError("recipe_campaign_state_dir_required")
            state = Path(args.state_dir)
            if args.action == "review":
                result = review_preprocessing_campaign(state, arms, thresholds=request["thresholds"], **inputs)
            else:
                if not args.review_sha256:
                    raise ValueError("recipe_campaign_review_authorization_required")
                result = publish_preprocessing_campaign(
                    state, arms, thresholds=request["thresholds"],
                    authorized_review_sha256=args.review_sha256, **inputs,
                )
        print(json.dumps(result, sort_keys=True, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
