"""Build or type-check the native desktop without installing or launching it."""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import os
from pathlib import Path
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
_MANIFEST = "desktop/Cargo.toml"
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _approved_launcher_file(value: str) -> Path:
    path = Path(value)
    try:
        normalized = path.is_absolute() and path.resolve(strict=True) == path
    except RuntimeError as exc:
        raise ValueError("Adaptive Cargo path could not be resolved.") from exc
    if not normalized:
        raise ValueError("Adaptive Cargo paths must be absolute normalized file paths.")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
        raise ValueError("Adaptive Cargo paths must be regular files, not links.")
    return path


def desktop_invocation(
    cargo_args: Sequence[str], env: Mapping[str, str], *, root: Path = ROOT,
) -> tuple[list[str], dict[str, str]]:
    """Construct only a desktop compile command and its private child environment."""
    args = list(cargo_args)
    if not args or args[0] not in ("build", "check", "test", "clippy"):
        raise ValueError("The desktop Cargo adapter accepts only compile commands.")
    end = args.index("--") if "--" in args else len(args)
    manifests = [i for i in range(end) if args[i] == "--manifest-path"]
    if (
        len(manifests) != 1
        or manifests[0] + 1 >= end
        or args[manifests[0] + 1] != _MANIFEST
        or any(arg.startswith("--manifest-path=") for arg in args[:end])
    ):
        raise ValueError("The desktop Cargo manifest must be the exact checkout-relative manifest.")

    child_env = dict(env)
    python_path = child_env.get("ADAPTIVE_CARGO_PYTHON", "")
    launcher_path = child_env.get("ADAPTIVE_CARGO_LAUNCHER", "")
    if not python_path.strip() and not launcher_path.strip():
        if not child_env.get("CARGO_BUILD_JOBS", "").strip():
            child_env["CARGO_BUILD_JOBS"] = "1"
        return ["cargo", *args], child_env
    if not python_path.strip() or not launcher_path.strip():
        raise ValueError("Set both ADAPTIVE_CARGO_PYTHON and ADAPTIVE_CARGO_LAUNCHER, or neither.")
    python = _approved_launcher_file(python_path)
    launcher = _approved_launcher_file(launcher_path)

    # The shared launcher runs from the desktop crate, not the checkout root.
    # Absolute identity binds this caller's checkout; a foreign target or
    # manifest must be refused by the launcher rather than silently relocated.
    args[manifests[0] + 1] = str(root.absolute() / _MANIFEST)
    return [str(python), "-B", str(launcher), "--project", "hub", "--max-jobs", "4", "--", *args], child_env


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--debug", action="store_true", help="Build the existing debug profile instead of release.")
    mode.add_argument("--check", action="store_true",
                      help="Type-check the desktop in the dev profile; do not build a desktop executable or run tests.")
    parser.add_argument("--offline", action="store_true", help="Use cached Cargo dependencies only.")
    parser.add_argument("--timings", action="store_true",
                        help="Ask Cargo for its timing report from this command; no additional build is run.")
    options = parser.parse_args(argv)
    args = ["check" if options.check else "build", "--manifest-path", _MANIFEST]
    if not options.debug and not options.check:
        args.append("--release")
    args.append("--locked")
    if options.offline:
        args.append("--offline")
    if options.timings:
        # Keep Cargo's own report and output path; no second invocation or
        # inferred target location, which may be overridden by the operator.
        args.append("--timings")
    try:
        command, env = desktop_invocation(args, os.environ, root=ROOT)
        completed = subprocess.run(command, cwd=ROOT, env=env)
    except (OSError, ValueError) as exc:
        operation = "check" if options.check else "build"
        parser.exit(2, f"Desktop {operation} could not start: {exc}\n")
    if command[0] != "cargo" and completed.returncode == 75:
        print("Adaptive Cargo resource HOLD; no direct retry.", file=sys.stderr)
    if completed.returncode == 0:
        if options.check:
            print("Desktop source check finished; no desktop executable built or tests run.")
        else:
            profile = "debug" if options.debug else "release"
            print(f"Desktop {profile} build finished; no installation or launch performed.")
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
