"""Submit one explicitly confirmed local CPU preprocessing comparison."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / "src"))

from tools.desktop_dispatch_recipe_preprocessing import dispatch_recipe_preprocessing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True, help="Absolute request file under C:/AI/benchmarks")
    parser.add_argument("--sha256", required=True, help="SHA-256 of the reviewed request file")
    parser.add_argument("--config", help="Existing Hub configuration path")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--smoke-staged", action="store_true", help="Run staged CPU native smoke instead of comparison")
    mode.add_argument("--smoke-cuda", action="store_true", help="Run staged CUDA native smoke")
    mode.add_argument("--embedding", action="store_true", help="Compare the pinned CPU embedding recipes")
    mode.add_argument("--cuda", action="store_true", help="Compare staged Qwen CUDA preprocessing recipes")
    parser.add_argument("--confirm", action="store_true", help="Authorize this exact local operation")
    args = parser.parse_args(argv)
    if not args.confirm:
        parser.error("--confirm is required to execute")
    from tools.desktop import HubControl
    result = dispatch_recipe_preprocessing(HubControl(args.config), {
        "action": ("smoke_staged_cuda_preprocessing" if args.smoke_cuda else
                   "smoke_staged_cpu_preprocessing" if args.smoke_staged else
                   "evaluate_cpu_embedding_recipes" if args.embedding else
                   "evaluate_cuda_preprocessing_recipes" if args.cuda else "evaluate_cpu_preprocessing_recipes"),
        "confirmed": True, "campaign_confirmed": True,
        "request_path": args.request, "request_sha256": args.sha256,
    })
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if result.get("success") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
