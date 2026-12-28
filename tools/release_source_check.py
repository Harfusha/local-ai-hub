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
    def copy_priority(name: str) -> tuple[int, int]:
        # Frequently edited documentation is vulnerable to changes during the
        # capture-to-copy window. Copy recent docs first; order never changes
        # the required captured digest or the final full identity comparison.
        relative = Path(name)
        if (relative.parts and relative.parts[0] == "docs" and relative.suffix.lower() == ".md"
                and not relative.is_absolute() and ".." not in relative.parts
                and identity["file_content_sha256"].get(name) is not None):
            source = root / relative
            if source.is_symlink() or not source.resolve().is_relative_to(root) or not source.is_file():
                raise ValueError(f"Unsupported source path: {name}")
            return 0, -source.stat().st_mtime_ns
        return 1, 0

    copied = 0
    for name in sorted(identity["file_fingerprints"], key=copy_priority):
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


def source_checks_except_release_status_pass(report: dict, *, release_exit: int, unchanged: bool) -> bool:
    """Classify a stable source candidate without passing the production gate."""
    checks = report.get("checks")
    if (not unchanged or release_exit != 1 or report.get("success") is not False
            or not isinstance(checks, list) or not checks
            or any(not isinstance(check, dict) or type(check.get("ok")) is not bool for check in checks)):
        return False
    failed = [check for check in checks if not check["ok"]]
    return (len(failed) == 1 and failed[0].get("name") == "release-status"
            and failed[0].get("status") == "release-candidate" and failed[0].get("strict") is True
            and report.get("errors") == ["RELEASE.json status must be production-ready"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--expected-version")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    before = candidate_identity(root, include_file_fingerprints=True, include_content_hashes=True)
    with tempfile.TemporaryDirectory(prefix="hub-release-source-") as work:
        try:
            copied = copy_snapshot(root, Path(work), before)
        except (OSError, ValueError) as exc:
            print(json.dumps({"success": False, "candidate": before["sha256"],
                              "unchanged": None, "classification": "source_snapshot_failed",
                              "error": str(exc)}))
            return 1
        command = [sys.executable, "-B", str(Path(work) / "tools" / "release_check.py"),
                   "--root", work, "--strict-tree", "--json"]
        if args.expected_version:
            command.extend(["--expected-version", args.expected_version])
        try:
            run = subprocess.run(command, capture_output=True, text=True, timeout=120)
            report = json.loads(run.stdout)
            if (not isinstance(report, dict) or type(report.get("success")) is not bool
                    or not isinstance(report.get("checks"), list) or not report["checks"]
                    or any(not isinstance(c, dict) or not isinstance(c.get("name"), str)
                           or type(c.get("ok")) is not bool for c in report["checks"])
                    or not isinstance(report.get("errors"), list)):
                raise ValueError("Invalid release checker report")
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            print(json.dumps({"success": False, "candidate": before["sha256"],
                              "unchanged": None, "classification": "release_check_failed",
                              "error": str(exc)}))
            return 1
    after = candidate_identity(root, include_file_fingerprints=True, include_content_hashes=True)
    changed = _changed_paths(before, after)
    success = (run.returncode == 0 and report["success"] is True and not report["errors"]
               and all(c["ok"] for c in report["checks"]) and before == after)
    print(json.dumps({"success": success,
                      "source_checks_except_release_status_pass": source_checks_except_release_status_pass(
                          report, release_exit=run.returncode, unchanged=before == after),
                      "candidate": before["sha256"],
                      "unchanged": before == after, "copied_files": copied,
                      "changed_count": len(changed), "changed_paths": changed[:20],
                      "release_exit": run.returncode,
                      "failed_checks": [c["name"] for c in report["checks"] if not c["ok"]],
                      "errors": report.get("errors", [])[:20]}))
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
