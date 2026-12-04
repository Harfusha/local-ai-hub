"""Synthetic generated plugin payloads for source/cache integrity tests."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def seal_plugin(root: Path, generation: str = "test-capability-generation") -> dict:
    files = {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
             for path in sorted(root.rglob("*")) if path.is_file() and path.name != "capability-generation.json"}
    basis = {"schema_version": 1, "capability_generation": generation,
             "generator_contract": 2, "files": files}
    marker = {**basis, "content_id": hashlib.sha256(json.dumps(
        basis, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()}
    (root / "capability-generation.json").write_text(json.dumps(marker), encoding="utf-8")
    return marker
