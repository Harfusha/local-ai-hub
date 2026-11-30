"""Launch the experimental Hub-backed OpenCode profile on Windows."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_SANDBOX_BLOCKER = "\n".join((
    "Managed OpenCode sandbox launch is disabled. Verified blockers:",
    "- Filesystem: managed sessions now use an independent Git-backed snapshot inside the private stage; source ACLs stay untouched. "
    "Patch export checks the source baseline and requires all children stopped, but production launcher does not yet deliver/apply it.",
    "- Network: strict ProcessContainer policy made `opencode run --standalone` fail `Transport: EACCES`; "
    "separate host-to-AppContainer `opencode serve` access also failed. A same-AppContainer serve+client test "
    "with a fake provider passed. OpenCode 2.2.5 completed MCP initialize/tools/list and called live Hub "
    "local_ai_repo search through the named-pipe bridge in a managed AppContainer with a fake provider; a "
    "preflight-heavy test run timed out after tools/list, then two fresh runs passed after isolating live MCP "
    "from unrelated bridge requests. This does not prove general transport reliability or production outbound "
    "denial. The bridge has no production launcher caller.",
    "- GPU admission: no fresh candidate-bound admission, capacity, and shutdown-owner receipt; inference remains blocked.",
    "- Process cleanup: isolated managed-session cleanup passed; production launcher process-tree cleanup remains unverified.",
    "- Live Hub: real `local_ai_repo` search used HubClient(auto_start=False); an isolated temporary TaskStore "
    "covered get/claim/resume/cancel and denied completion without a receipt. Production task/session receipts remain unverified.",
))


def _run_managed(_args: argparse.Namespace) -> int:
    if os.name != "nt":
        print("Experimental launcher currently supports Windows only.", file=sys.stderr)
        return 2
    print(_SANDBOX_BLOCKER, file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Experimental Hub-backed OpenCode launcher")
    parser.add_argument("--model", required=True, help="Explicit installed Ollama model")
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--config", help="Hub configuration path")
    parser.add_argument("--executable", type=Path, help="Verified OpenCode 2.2.5 executable")
    parser.add_argument("--timeout-seconds", type=float, default=28_800)
    args = parser.parse_args(argv)
    return _run_managed(args)


if __name__ == "__main__":
    raise SystemExit(main())
