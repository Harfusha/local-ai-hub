"""Check a temporary Git-visible source snapshot without touching local runtime data."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from .candidate_check import ROOT, _changed_paths, candidate_identity
else:
    from candidate_check import ROOT, _changed_paths, candidate_identity


def copy_snapshot(root: Path, destination: Path, identity: dict) -> int:
    """Copy only captured files, verifying their content before admission."""
    root = root.resolve()
    copied = 0
    for name in identity["file_fingerprints"]:
        digest = identity["file_content_sha256"].get(name)
        if digest is None:
            continue
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Invalid source path: {name}")
        source = root / relative
        if source.is_symlink() or not source.resolve().is_relative_to(root) or not source.is_file():
            raise ValueError(f"Unsupported source path: {name}")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        with target.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != digest:
            raise ValueError(f"Source changed while copying: {name}")
        copied += 1
    return copied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--expected-version")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    before = candidate_identity(root, include_file_fingerprints=True, include_content_hashes=True)
    with tempfile.TemporaryDirectory(prefix="hub-release-source-") as work:
        copied = copy_snapshot(root, Path(work), before)
        command = [sys.executable, "-B", str(Path(__file__).with_name("release_check.py")),
                   "--root", work, "--strict-tree", "--json"]
        if args.expected_version:
            command.extend(["--expected-version", args.expected_version])
        run = subprocess.run(command, capture_output=True, text=True, timeout=120)
        report = json.loads(run.stdout)
    after = candidate_identity(root, include_file_fingerprints=True, include_content_hashes=True)
    changed = _changed_paths(before, after)
    success = run.returncode == 0 and before == after
    print(json.dumps({"success": success, "candidate": before["sha256"],
                      "unchanged": before == after, "copied_files": copied,
                      "changed_count": len(changed), "changed_paths": changed[:20],
                      "release_exit": run.returncode,
                      "failed_checks": [c["name"] for c in report["checks"] if not c["ok"]],
                      "errors": report.get("errors", [])[:20]}))
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
