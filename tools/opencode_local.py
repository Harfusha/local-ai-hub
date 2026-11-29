"""Launch the experimental Hub-backed OpenCode profile on Windows."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_SANDBOX_BLOCKER = "\n".join((
    "Managed OpenCode sandbox launch is disabled. Verified blockers:",
    "- Filesystem: no verified project workspace grant; the AppContainer API grants only its private staging directory.",
    "- Network: strict ProcessContainer policy made `opencode run --standalone` fail `Transport: EACCES`; "
    "separate host-to-AppContainer `opencode serve` access also failed. A same-AppContainer serve+client test "
    "with a fake provider passed, but production outbound denial and launcher integration remain unverified; "
    "the named-pipe MCP bridge is isolated-test-only.",
    "- GPU admission: no fresh candidate-bound admission, capacity, and shutdown-owner receipt; inference remains blocked.",
    "- Process cleanup: ManagedAppContainerProcessSession has no production launcher caller; real OpenCode process-tree cleanup is unverified.",
    "- Live Hub: managed MCP tests use fake status callbacks or an isolated fake HTTP server; no live Hub tool receipt exists.",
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
