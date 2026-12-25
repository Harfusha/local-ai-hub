"""Local operator's review queue. Does not start Hub, inference, or training."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from local_ai_hub.config import load_config
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.laya_training_collector import LayaTrainingCollector
from local_ai_hub.retrieval_candidates import RetrievalCandidateStore


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="Existing Hub config (default: normal Hub config)")
    parser.add_argument("--root", type=Path, required=True, help="Exact approved personal repository root")
    actions = parser.add_subparsers(dest="action", required=True)
    listing = actions.add_parser("list", help="List candidate IDs/status only")
    listing.add_argument("--limit", type=int, default=100)
    for action in ("show", "reject", "delete"):
        actions.add_parser(action).add_argument("candidate_id")
    label = actions.add_parser("label", help="Confirm human judgments, not model suggestions")
    label.add_argument("candidate_id")
    label.add_argument("--judgments", required=True, type=Path, help="Local JSON map of document ID to relevant/nonrelevant/unknown")
    label.add_argument("--query-override", help="Optional corrected personal query")
    actions.add_parser("export-train", help="Freeze verified train-only examples; independent evaluation remains required")
    args = parser.parse_args(argv)
    config = load_config(args.config, probe_hardware=False, include_capability_evidence=False)
    capture = config.get("training_capture", {})
    policy = LayaTrainingCollector(enabled=True, mode=capture.get("mode", "metadata"),
        personal_roots=capture.get("personal_roots", []), personal_code_roots=capture.get("personal_code_roots", []))
    store = RetrievalCandidateStore(AgentStateStore(Path(config["server"]["state_dir"]) / "agent_state.sqlite",
        enabled=bool(config.get("agent_state", {}).get("enabled", False))))
    if args.action == "list":
        result = store.list(policy, args.root, limit=args.limit)
    elif args.action == "show":
        result = store.get(policy, args.root, args.candidate_id, include_collection_scope=True)
    elif args.action == "label":
        if args.judgments.stat().st_size > 65536:
            parser.error("judgments file is too large")
        judgments = json.loads(args.judgments.read_text(encoding="utf-8-sig"))
        result = store.label(policy, args.root, args.candidate_id, judgments, query_override=args.query_override)
    elif args.action == "export-train":
        result = store.export_train(policy, args.root)
    else:
        getattr(store, args.action)(policy, args.root, args.candidate_id)
        result = {"success": True, "candidate_id": args.candidate_id, "action": args.action}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
