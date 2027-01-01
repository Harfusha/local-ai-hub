"""Build a portable offline package from an existing qualified CPU candidate."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import tempfile

from local_ai_hub.decision_artifact_package import (
    _MAX_ARTIFACT,
    _MAX_PACKAGE,
    _MAX_QUALIFICATION,
    build_decision_candidate_package,
)


def _read_bounded(path: Path, maximum: int, label: str) -> bytes:
    with path.open("rb") as stream:
        value = stream.read(maximum + 1)
    if not value or len(value) > maximum:
        raise ValueError(f"{label} is empty or exceeds its size limit")
    return value


def _write_new_atomically(output: Path, package: bytes) -> None:
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=output.parent, prefix=f".{output.name}.", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(package)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, output)
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--qualification", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.output.expanduser()
    try:
        candidate = _read_bounded(args.candidate.expanduser(), _MAX_ARTIFACT, "candidate artifact")
        qualification = _read_bounded(args.qualification.expanduser(), _MAX_QUALIFICATION, "qualification")
        package, digest = build_decision_candidate_package(candidate, qualification)
        if len(package) > _MAX_PACKAGE:
            raise ValueError("candidate package exceeds its size limit")
        if not output.parent.is_dir():
            raise ValueError("output directory must already exist")
        _write_new_atomically(output, package)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Package export failed: {type(exc).__name__}\n")
    print(json.dumps({"package_sha256": digest, "size_bytes": len(package)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
