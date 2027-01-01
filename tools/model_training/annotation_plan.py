"""Plan independent annotation groups from explicit statistical targets."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from tools.model_training.data_readiness import manifest_preflight, readiness


def _probability(value, name):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value < 1:
        raise ValueError(f"{name} must be a finite number between zero and one")
    return value


def plan_groups(policies: dict, confidence: float) -> dict:
    """Conservative bounds per role, with family-wise error across both claims."""
    confidence = _probability(confidence, "confidence")
    if not isinstance(policies, dict) or not 1 <= len(policies) <= 32:
        raise ValueError("one to 32 role policies required")
    alpha = (1 - confidence) / (2 * len(policies))
    result = {}
    for role, policy in policies.items():
        if not isinstance(role, str) or not role.strip() or not isinstance(policy, dict):
            raise ValueError("invalid role policy")
        if set(policy) != {"train_groups", "dev_groups", "accuracy_error", "false_accept_limit"}:
            raise ValueError("unexpected or missing policy fields")
        train, dev = policy["train_groups"], policy["dev_groups"]
        if any(type(n) is not int or n < 1 for n in (train, dev)):
            raise ValueError("train and dev group targets must be positive integers")
        error = _probability(policy["accuracy_error"], "accuracy_error")
        limit = _probability(policy["false_accept_limit"], "false_accept_limit")
        denominator = 2 * error**2
        if denominator == 0 or not math.isfinite(math.log(2 / alpha) / denominator):
            raise ValueError("accuracy_error too small for numeric planning")
        accuracy = math.ceil(math.log(2 / alpha) / denominator)
        negatives = math.ceil(math.log(alpha) / math.log1p(-limit))
        # Negative holdout groups may overlap the accuracy sample only if sampled
        # appropriately for both claims. Budget separately by default.
        result[role] = {
            "train_groups": train, "dev_groups": dev,
            "accuracy_test_groups": accuracy,
            "zero_false_accept_negative_groups": negatives,
            "conservative_total_groups": train + dev + accuracy + negatives,
        }
    return {
        "confidence": confidence, "roles": result,
        "qualification": "not_assessed",
        "assumptions": [
            "Independent representative groups, one outcome per group.",
            "Accuracy uses a two-sided Hoeffding bound; negative risk assumes zero observed false accepts.",
            "Negative holdout is budgeted separately. Any observed false accept requires a new bound.",
            "Train/dev targets are operator choices. Counts do not establish label quality or qualification.",
        ],
    }


def with_readiness(plan: dict, database: Path) -> dict:
    """Attach content-free review counts and actual manifest feasibility."""
    roles = tuple(plan["roles"])
    counts = readiness(database, {r: plan["roles"][r]["conservative_total_groups"] for r in roles})
    splits = manifest_preflight(database, roles)
    for role, row in plan["roles"].items():
        row["reviewed_metadata"] = counts["roles"][role]
        row["manifest_preflight"] = splits["roles"][role]
    return plan


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", type=Path, required=True, help="JSON with confidence and roles")
    parser.add_argument("--database", type=Path, help="optional existing read-only pipeline database")
    args = parser.parse_args()
    try:
        config = json.loads(args.policy.read_text(encoding="utf-8"))
        if not isinstance(config, dict) or set(config) != {"confidence", "roles"}:
            raise ValueError("policy must contain confidence and roles")
        plan = plan_groups(config["roles"], config["confidence"])
        if args.database:
            with_readiness(plan, args.database)
        print(json.dumps(plan, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
